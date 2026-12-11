"""Métricas operativas del sistema (GET /api/metricas).

Junta en una sola respuesta lo que se necesita para operar y para la defensa:

- predicciones por hora y por origen (SageMaker o reserva);
- estado de la base de datos, SageMaker, la cola y el LLM (el mismo health);
- cola: mensajes pendientes, consumidores y mensajes en la DLQ;
- latencia del modelo: p50 y p95 (columna tiempo_ms que escribe el dominio);
- errores: fallas de SageMaker que activaron la reserva, campañas degradadas,
  jobs en la DLQ y respuestas 5xx de esta API;
- modo degradado: si está activo ahora y qué componentes lo causan;
- versión del modelo en uso;
- recomendaciones entregadas y proporción que usó la lista de reserva.

Las fuentes son PostgreSQL (persistente: sobrevive a reinicios) y contadores
en memoria sólo para lo que no tiene tabla (respuestas HTTP de esta API).
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import Settings
from .health import construir_health

logger = logging.getLogger(__name__)


class ContadorHTTP:
    """Respuestas de esta API por familia de estado (2xx, 4xx, 5xx)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.inicio = datetime.now(timezone.utc)
        self.por_familia: dict[str, int] = {"2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0}

    def registrar(self, status: int) -> None:
        familia = f"{status // 100}xx"
        with self._lock:
            self.por_familia[familia] = self.por_familia.get(familia, 0) + 1

    def foto(self) -> dict[str, Any]:
        with self._lock:
            return {
                "desde": self.inicio.isoformat(),
                "por_familia": dict(self.por_familia),
            }


def _redondear(valor: Any, decimales: int = 1) -> float | None:
    if valor is None:
        return None
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    if numero != numero:  # NaN
        return None
    return round(numero, decimales)


def _proporcion(parte: int, total: int) -> float | None:
    return round(parte / total, 4) if total else None


def _horas_completas(
    por_hora: list[dict[str, Any]], ahora: datetime | None, horas: int
) -> list[dict[str, Any]]:
    """Rellena con ceros las horas sin predicciones para que el gráfico sea continuo."""
    indice = {fila["hora"]: fila for fila in por_hora}
    if ahora is None:
        ahora = datetime.now()
    actual = ahora.replace(minute=0, second=0, microsecond=0)
    serie = []
    for i in range(horas - 1, -1, -1):
        hora = actual - timedelta(hours=i)
        fila = indice.get(hora, {})
        serie.append(
            {
                "hora": hora.isoformat(),
                "total": int(fila.get("total", 0)),
                "sagemaker": int(fila.get("sagemaker", 0)),
                "reserva": int(fila.get("reserva", 0)),
            }
        )
    return serie


async def _estadisticas_cola(queue: Any, timeout: float) -> dict[str, Any]:
    estadisticas = getattr(queue, "estadisticas", None)
    if estadisticas is None:
        return {"disponible": False, "detalle": "la cola no expone estadísticas"}
    try:
        datos = await asyncio.wait_for(estadisticas(), timeout=timeout)
        return {"disponible": True, **datos}
    except Exception as exc:
        return {"disponible": False, "detalle": f"{type(exc).__name__}: {exc}"}


async def construir_metricas(
    settings: Settings,
    db: Any,
    queue: Any,
    llm: Any,
    sagemaker: Any,
    contador: ContadorHTTP,
    horas: int,
) -> dict[str, Any]:
    timeout = settings.health_timeout_seconds

    async def _datos_db() -> dict[str, Any] | None:
        try:
            return await asyncio.wait_for(db.obtener_metricas(horas), timeout=timeout)
        except Exception as exc:
            logger.warning("Métricas de PostgreSQL no disponibles: %s", exc)
            return None

    health, crudo, cola = await asyncio.gather(
        construir_health(settings, db, queue, llm, sagemaker),
        _datos_db(),
        _estadisticas_cola(queue, timeout),
    )

    crudo = crudo or {}
    pred = crudo.get("predicciones")
    reco = crudo.get("recomendaciones")
    camp = crudo.get("campanas")

    # -------------------------------------------------------------- predicciones
    if pred is not None:
        serie = _horas_completas(pred.get("por_hora", []), crudo.get("ahora"), horas)
        total_pred = sum(h["total"] for h in serie)
        pred_sagemaker = sum(h["sagemaker"] for h in serie)
        pred_reserva = sum(h["reserva"] for h in serie)
        predicciones: dict[str, Any] = {
            "disponible": True,
            "total": total_pred,
            "por_origen": {
                "sagemaker": pred_sagemaker,
                "reserva": pred_reserva,
                "sin_dato": total_pred - pred_sagemaker - pred_reserva,
            },
            "por_hora": serie,
        }
        lat = pred.get("latencia", {}) or {}
        latencia: dict[str, Any] = {
            "disponible": bool(lat.get("muestras")),
            "fuente": "predicciones.tiempo_ms (latencia del modelo medida en el dominio)",
            "muestras": int(lat.get("muestras") or 0),
            "p50": _redondear(lat.get("p50")),
            "p95": _redondear(lat.get("p95")),
            "promedio": _redondear(lat.get("promedio")),
            "max": _redondear(lat.get("maximo")),
            "objetivo_p95": 200,
            "cumple_objetivo": (
                _redondear(lat.get("p95")) is not None and float(lat["p95"]) < 200
            ),
            "por_origen": {
                fila["origen"]: {
                    "muestras": int(fila["muestras"]),
                    "p50": _redondear(fila["p50"]),
                    "p95": _redondear(fila["p95"]),
                }
                for fila in pred.get("latencia_por_origen", [])
            },
        }
        version_prediccion = {
            "actual": pred.get("ultima_version"),
            "ultima_prediccion": (
                pred["ultima_fecha"].isoformat() if pred.get("ultima_fecha") else None
            ),
            "en_ventana": {
                str(fila["version_modelo"]): int(fila["n"])
                for fila in pred.get("versiones", [])
            },
        }
    else:
        total_pred = pred_reserva = 0
        predicciones = {"disponible": False, "detalle": "tabla predicciones no disponible"}
        latencia = {"disponible": False, "detalle": "sin datos de predicciones"}
        version_prediccion = {"actual": None}

    # ----------------------------------------------------------- recomendaciones
    if reco is not None:
        entregadas = int(reco.get("entregadas") or 0)
        con_reserva = int(reco.get("con_reserva") or 0)
        recomendaciones: dict[str, Any] = {
            "disponible": True,
            "entregadas": entregadas,
            "con_lista_reserva": con_reserva,
            "personalizadas": entregadas - con_reserva,
            "proporcion_lista_reserva": _proporcion(con_reserva, entregadas),
            "productos_mostrados": int(reco.get("productos") or 0),
            "por_origen": reco.get("por_origen", {}),
        }
    else:
        recomendaciones = {"disponible": False, "detalle": "tabla no disponible"}

    # ------------------------------------------------------------------ campañas
    if camp is not None:
        total_camp = int(camp.get("total") or 0)
        degradadas = int(camp.get("degradadas") or 0)
        campanas: dict[str, Any] = {
            "disponible": True,
            "total": total_camp,
            "degradadas": degradadas,
            "proporcion_degradadas": _proporcion(degradadas, total_camp),
            "con_predicciones_guardadas": int(camp.get("con_predicciones_guardadas") or 0),
            "motivos_degradado": camp.get("motivos_degradado", []),
            "modelos_llm": camp.get("modelos_llm", {}),
        }
    else:
        degradadas = 0
        campanas = {"disponible": False, "detalle": "tabla campanas no disponible"}

    # ------------------------------------------------------------------- errores
    http = contador.foto()
    errores = {
        "sagemaker_fallas_con_reserva": pred_reserva,
        "campanas_degradadas": degradadas,
        "jobs_en_dlq": cola.get("mensajes_dlq") if cola.get("disponible") else None,
        "http_5xx_api_campanas": http["por_familia"].get("5xx", 0),
        "dependencias_con_error": sorted(
            nombre for nombre, check in health.checks.items() if check.estado == "error"
        ),
    }

    # ------------------------------------------------------------ modo degradado
    componentes = sorted(
        nombre
        for nombre, check in health.checks.items()
        if check.estado in ("error", "degradado")
    )
    modo_degradado = {
        "activo": health.estado != "ok",
        "componentes": componentes,
        "llm_disponible": health.checks["llm"].estado == "ok",
        "proporcion_predicciones_reserva": _proporcion(pred_reserva, total_pred),
        "proporcion_campanas_degradadas": campanas.get("proporcion_degradadas"),
        "proporcion_recomendaciones_reserva": recomendaciones.get("proporcion_lista_reserva"),
    }

    return {
        "generado_en": datetime.now(timezone.utc).isoformat(),
        "ventana_horas": horas,
        "estado": {
            "global": health.estado,
            "checks": {nombre: check.model_dump() for nombre, check in health.checks.items()},
        },
        "predicciones": predicciones,
        "latencia_ms": latencia,
        "cola": {
            **cola,
            "estado": health.checks["cola"].estado,
            "nombre": settings.rabbitmq_queue,
        },
        "errores": errores,
        "modo_degradado": modo_degradado,
        "version_modelo": {
            "prediccion": version_prediccion,
            "endpoint_sagemaker": (
                settings.sagemaker_endpoint_name or os.getenv("ENDPOINT_MODELO", "") or None
            ),
            "llm": settings.nvidia_model,
            "servicio": settings.app_version,
        },
        "recomendaciones": recomendaciones,
        "campanas": campanas,
        "api_http": http,
    }


class CacheMetricas:
    """Caché corta para que un dashboard que consulta seguido no dispare
    describe_endpoint ni GET /models de NVIDIA en cada petición."""

    def __init__(self, segundos: float) -> None:
        self.segundos = segundos
        self._datos: dict[int, tuple[float, dict[str, Any]]] = {}
        self._lock = asyncio.Lock()

    async def obtener(self, horas: int, producir: Any) -> dict[str, Any]:
        if self.segundos <= 0:
            return await producir()
        async with self._lock:
            guardado = self._datos.get(horas)
            if guardado and time.monotonic() - guardado[0] < self.segundos:
                return guardado[1]
            datos = await producir()
            self._datos[horas] = (time.monotonic(), datos)
            return datos
