"""GET /api/metricas y POST /api/metricas/recomendaciones.

Comprueba que el endpoint entregue todo lo que pide la EP3 (predicciones por
hora, estado de dependencias, cola, p50/p95, errores, modo degradado, versión
del modelo, recomendaciones y proporción con lista de reserva) y que siga
respondiendo cuando una dependencia está caída.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio


async def test_metricas_entrega_todos_los_bloques(cliente) -> None:
    client, *_ = cliente

    respuesta = await client.get("/api/metricas")

    assert respuesta.status_code == 200
    datos = respuesta.json()
    for bloque in (
        "predicciones", "estado", "cola", "latencia_ms", "errores",
        "modo_degradado", "version_modelo", "recomendaciones", "campanas",
    ):
        assert bloque in datos, bloque
    assert datos["ventana_horas"] == 24
    assert set(datos["estado"]["checks"]) == {"base_datos", "sagemaker", "cola", "llm"}


async def test_predicciones_por_hora_continua_y_por_origen(cliente) -> None:
    client, *_ = cliente

    datos = (await client.get("/api/metricas?horas=6")).json()
    pred = datos["predicciones"]

    assert len(pred["por_hora"]) == 6          # horas sin datos van en cero
    assert pred["por_hora"][-1]["hora"].startswith("2026-12-10T20:00")
    assert pred["por_hora"][-1]["total"] == 4
    assert pred["por_hora"][-2]["total"] == 0
    assert pred["total"] == 10
    assert pred["por_origen"] == {"sagemaker": 8, "reserva": 2, "sin_dato": 0}


async def test_latencia_p50_p95(cliente) -> None:
    client, *_ = cliente

    lat = (await client.get("/api/metricas")).json()["latencia_ms"]

    assert lat["p50"] == 42.4
    assert lat["p95"] == 148.1
    assert lat["cumple_objetivo"] is True
    assert lat["por_origen"]["sagemaker"]["p95"] == 148.0


async def test_recomendaciones_y_proporcion_reserva(cliente) -> None:
    client, *_ = cliente

    reco = (await client.get("/api/metricas")).json()["recomendaciones"]

    assert reco["entregadas"] == 20
    assert reco["con_lista_reserva"] == 5
    assert reco["personalizadas"] == 15
    assert reco["proporcion_lista_reserva"] == 0.25


async def test_version_errores_y_cola(cliente) -> None:
    client, *_ = cliente

    datos = (await client.get("/api/metricas")).json()

    assert datos["version_modelo"]["prediccion"]["actual"] == "sagemaker-xgboost"
    assert datos["version_modelo"]["llm"].startswith("nvidia/")
    assert datos["errores"]["sagemaker_fallas_con_reserva"] == 2
    assert datos["errores"]["campanas_degradadas"] == 1
    assert datos["errores"]["jobs_en_dlq"] == 0
    assert datos["cola"]["mensajes_pendientes"] == 2
    assert datos["cola"]["consumidores"] == 1
    assert datos["modo_degradado"]["activo"] is False


async def test_modo_degradado_con_llm_caido(cliente) -> None:
    client, db, queue, llm, sagemaker = cliente
    llm.health_result = ("error", "HTTP 403 de NVIDIA", 120.0)

    datos = (await client.get("/api/metricas")).json()

    assert datos["estado"]["global"] == "degradado"
    assert datos["modo_degradado"]["activo"] is True
    assert datos["modo_degradado"]["componentes"] == ["llm"]
    assert datos["modo_degradado"]["llm_disponible"] is False
    assert datos["errores"]["dependencias_con_error"] == ["llm"]


async def test_metricas_responden_con_base_y_cola_caidas(cliente) -> None:
    client, db, queue, llm, sagemaker = cliente
    db.ping_error = True
    db.metricas_error = True
    queue.health_result = ("error", "RabbitMQ no disponible", 5.0)

    respuesta = await client.get("/api/metricas")

    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["estado"]["global"] == "error"
    assert datos["predicciones"]["disponible"] is False
    assert datos["recomendaciones"]["disponible"] is False
    assert datos["cola"]["disponible"] is False
    assert datos["errores"]["jobs_en_dlq"] is None


async def test_ventana_fuera_de_rango_es_422(cliente) -> None:
    client, *_ = cliente

    assert (await client.get("/api/metricas?horas=0")).status_code == 422
    assert (await client.get("/api/metricas?horas=500")).status_code == 422


async def test_registrar_recomendacion_guarda_hash_y_no_el_id(cliente) -> None:
    client, db, *_ = cliente

    respuesta = await client.post(
        "/api/metricas/recomendaciones",
        json={"usuario_id": "U100000", "cantidad": 8, "con_reserva": True,
              "origen": "regla", "motivo": "Sin consentimiento (RN2)"},
    )

    assert respuesta.status_code == 202
    guardada = db.recomendaciones[-1]
    assert guardada["usuario_hash"].startswith("u_")
    assert "U100000" not in guardada["usuario_hash"]
    assert guardada["con_reserva"] is True and guardada["cantidad"] == 8


async def test_registrar_recomendacion_valida_entrada(cliente) -> None:
    client, *_ = cliente

    assert (await client.post("/api/metricas/recomendaciones",
                              json={"cantidad": 99, "con_reserva": False})).status_code == 422
    assert (await client.post("/api/metricas/recomendaciones",
                              json={"cantidad": 4, "con_reserva": False,
                                    "origen": "otro"})).status_code == 422


async def test_registrar_recomendacion_503_si_base_caida(cliente) -> None:
    client, db, *_ = cliente
    db.metricas_error = True

    respuesta = await client.post(
        "/api/metricas/recomendaciones", json={"cantidad": 4, "con_reserva": False}
    )

    assert respuesta.status_code == 503
    assert "detail" in respuesta.json()


async def test_contador_http_cuenta_errores_5xx(cliente) -> None:
    client, db, *_ = cliente
    db.metricas_error = True
    await client.post("/api/metricas/recomendaciones", json={"cantidad": 4, "con_reserva": False})
    db.metricas_error = False

    datos = (await client.get("/api/metricas")).json()

    assert datos["errores"]["http_5xx_api_campanas"] >= 1
