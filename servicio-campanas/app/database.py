"""Acceso a PostgreSQL para perfiles, predicciones y campañas."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import asyncpg

from .config import Settings

logger = logging.getLogger(__name__)

ESTADOS_COMPRA = ("pagado", "completado", "entregado", "aprobado")


class Database:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pool: asyncpg.Pool | None = None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("La base de datos no está conectada")
        return self._pool

    async def connect(self, attempts: int = 10, delay: float = 2.0) -> None:
        ultimo_error: Exception | None = None
        for intento in range(1, attempts + 1):
            try:
                self._pool = await asyncpg.create_pool(
                    dsn=self.settings.database_dsn,
                    min_size=self.settings.db_pool_min_size,
                    max_size=self.settings.db_pool_max_size,
                    command_timeout=self.settings.db_timeout_seconds,
                )
                await self.ping()
                logger.info("Conectado a PostgreSQL (%s)", self.settings.db_host)
                return
            except Exception as exc:
                ultimo_error = exc
                logger.warning("PostgreSQL intento %s/%s: %s", intento, attempts, exc)
                if intento < attempts:
                    await asyncio.sleep(delay)
        raise RuntimeError(f"No se pudo conectar a PostgreSQL: {ultimo_error}")

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def ping(self) -> float:
        import time

        inicio = time.monotonic()
        async with self.pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return (time.monotonic() - inicio) * 1000

    async def ensure_schema(self) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS campanas (
                    id SERIAL PRIMARY KEY,
                    job_id UUID NOT NULL UNIQUE,
                    usuario_id VARCHAR(50) NOT NULL,
                    canal VARCHAR(50) NOT NULL,
                    asunto VARCHAR(200) NOT NULL,
                    mensaje TEXT NOT NULL,
                    recomendaciones JSONB NOT NULL DEFAULT '[]'::jsonb,
                    degradado BOOLEAN NOT NULL DEFAULT FALSE,
                    motivo_degradado VARCHAR(300),
                    modelo_llm VARCHAR(100),
                    creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_campanas_usuario ON campanas(usuario_id, creado_en DESC)"
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_campanas_job ON campanas(job_id)"
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_campanas_creado ON campanas(creado_en)"
            )
            # Recomendaciones que el front entregó y si usó la lista de reserva
            # (más vendidos). Se guarda el hash del usuario, nunca el id real.
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS recomendaciones_entregadas (
                    id BIGSERIAL PRIMARY KEY,
                    usuario_hash VARCHAR(64),
                    cantidad SMALLINT NOT NULL,
                    con_reserva BOOLEAN NOT NULL,
                    origen VARCHAR(20) NOT NULL,
                    motivo VARCHAR(300),
                    creado_en TIMESTAMP NOT NULL DEFAULT LOCALTIMESTAMP
                )
                """
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_recomendaciones_creado "
                "ON recomendaciones_entregadas(creado_en)"
            )
            # La tabla predicciones la crea la carga y la escribe el dominio.
            # Si ya existe, se asegura la columna origen (sagemaker/reserva) y el
            # índice por fecha que usan las métricas. Si no existe, no se toca.
            if await conn.fetchval("SELECT to_regclass('public.predicciones') IS NOT NULL"):
                await conn.execute(
                    "ALTER TABLE predicciones ADD COLUMN IF NOT EXISTS origen VARCHAR(20)"
                )
                await conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_predicciones_fecha ON predicciones(fecha)"
                )

    # ------------------------------------------------------------------
    # Métricas (GET /api/metricas)
    # ------------------------------------------------------------------
    async def registrar_recomendacion(
        self,
        usuario_hash: str | None,
        cantidad: int,
        con_reserva: bool,
        origen: str,
        motivo: str | None,
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO recomendaciones_entregadas
                    (usuario_hash, cantidad, con_reserva, origen, motivo)
                VALUES ($1, $2, $3, $4, $5)
                """,
                usuario_hash,
                cantidad,
                con_reserva,
                origen,
                (motivo or "")[:300] or None,
            )

    async def obtener_metricas(self, horas: int) -> dict[str, Any]:
        """Datos crudos de las métricas en la ventana de las últimas `horas`.

        Cada bloque se calcula por separado: si una tabla no existe (por
        ejemplo, la carga aún no corrió), ese bloque queda en None y el resto
        se responde igual.
        """
        datos: dict[str, Any] = {
            "ahora": None,
            "predicciones": None,
            "recomendaciones": None,
            "campanas": None,
        }
        async with self.pool.acquire() as conn:
            datos["ahora"] = await conn.fetchval("SELECT LOCALTIMESTAMP")
            tablas = await conn.fetchrow(
                """
                SELECT to_regclass('public.predicciones') IS NOT NULL AS predicciones,
                       to_regclass('public.recomendaciones_entregadas') IS NOT NULL AS recomendaciones,
                       to_regclass('public.campanas') IS NOT NULL AS campanas,
                       EXISTS (
                           SELECT 1 FROM information_schema.columns
                           WHERE table_schema = 'public' AND table_name = 'predicciones'
                             AND column_name = 'origen'
                       ) AS con_origen
                """
            )
            if tablas["predicciones"]:
                datos["predicciones"] = await self._metricas_predicciones(
                    conn, horas, bool(tablas["con_origen"])
                )
            if tablas["recomendaciones"]:
                datos["recomendaciones"] = await self._metricas_recomendaciones(conn, horas)
            if tablas["campanas"]:
                datos["campanas"] = await self._metricas_campanas(conn, horas)
        return datos

    @staticmethod
    async def _metricas_predicciones(
        conn: Any, horas: int, con_origen: bool
    ) -> dict[str, Any]:
        origen = "origen" if con_origen else "NULL::varchar"
        desde = "LOCALTIMESTAMP - make_interval(hours => $1)"
        por_hora = await conn.fetch(
            f"""
            SELECT date_trunc('hour', fecha) AS hora,
                   COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE {origen} = 'sagemaker') AS sagemaker,
                   COUNT(*) FILTER (WHERE {origen} = 'reserva') AS reserva
            FROM predicciones
            WHERE fecha >= {desde}
            GROUP BY 1
            ORDER BY 1
            """,
            horas,
        )
        latencia = await conn.fetchrow(
            f"""
            SELECT COUNT(tiempo_ms) AS muestras,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY tiempo_ms) AS p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY tiempo_ms) AS p95,
                   AVG(tiempo_ms) AS promedio,
                   MAX(tiempo_ms) AS maximo
            FROM predicciones
            WHERE fecha >= {desde} AND tiempo_ms IS NOT NULL AND tiempo_ms <> 'NaN'::float
            """,
            horas,
        )
        latencia_por_origen = await conn.fetch(
            f"""
            SELECT COALESCE({origen}, 'sin_dato') AS origen,
                   COUNT(*) AS muestras,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY tiempo_ms) AS p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY tiempo_ms) AS p95
            FROM predicciones
            WHERE fecha >= {desde} AND tiempo_ms IS NOT NULL AND tiempo_ms <> 'NaN'::float
            GROUP BY 1
            ORDER BY 1
            """,
            horas,
        )
        versiones = await conn.fetch(
            f"""
            SELECT version_modelo, COUNT(*) AS n, MAX(fecha) AS ultima
            FROM predicciones
            WHERE fecha >= {desde}
            GROUP BY version_modelo
            ORDER BY MAX(fecha) DESC
            """,
            horas,
        )
        ultima = await conn.fetchrow(
            "SELECT version_modelo, fecha FROM predicciones ORDER BY fecha DESC NULLS LAST LIMIT 1"
        )
        return {
            "con_origen": con_origen,
            "por_hora": [dict(fila) for fila in por_hora],
            "latencia": dict(latencia) if latencia else {},
            "latencia_por_origen": [dict(fila) for fila in latencia_por_origen],
            "versiones": [dict(fila) for fila in versiones],
            "ultima_version": ultima["version_modelo"] if ultima else None,
            "ultima_fecha": ultima["fecha"] if ultima else None,
        }

    @staticmethod
    async def _metricas_recomendaciones(conn: Any, horas: int) -> dict[str, Any]:
        fila = await conn.fetchrow(
            """
            SELECT COUNT(*) AS entregadas,
                   COUNT(*) FILTER (WHERE con_reserva) AS con_reserva,
                   COALESCE(SUM(cantidad), 0) AS productos
            FROM recomendaciones_entregadas
            WHERE creado_en >= LOCALTIMESTAMP - make_interval(hours => $1)
            """,
            horas,
        )
        por_origen = await conn.fetch(
            """
            SELECT origen, COUNT(*) AS n
            FROM recomendaciones_entregadas
            WHERE creado_en >= LOCALTIMESTAMP - make_interval(hours => $1)
            GROUP BY origen
            ORDER BY n DESC
            """,
            horas,
        )
        return {
            **dict(fila),
            "por_origen": {r["origen"]: r["n"] for r in por_origen},
        }

    @staticmethod
    async def _metricas_campanas(conn: Any, horas: int) -> dict[str, Any]:
        # creado_en de campanas usa CURRENT_TIMESTAMP de la sesión; LOCALTIMESTAMP
        # da la misma hora local, así la ventana es consistente.
        fila = await conn.fetchrow(
            """
            SELECT COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE degradado) AS degradadas,
                   COUNT(*) FILTER (
                       WHERE recomendaciones @> '[{"origen": "predicciones_db"}]'::jsonb
                   ) AS con_predicciones_guardadas
            FROM campanas
            WHERE creado_en >= LOCALTIMESTAMP - make_interval(hours => $1)
            """,
            horas,
        )
        motivos = await conn.fetch(
            """
            SELECT LEFT(motivo_degradado, 120) AS motivo, COUNT(*) AS n
            FROM campanas
            WHERE degradado
              AND creado_en >= LOCALTIMESTAMP - make_interval(hours => $1)
            GROUP BY 1
            ORDER BY n DESC
            LIMIT 5
            """,
            horas,
        )
        modelos = await conn.fetch(
            """
            SELECT modelo_llm, COUNT(*) AS n
            FROM campanas
            WHERE creado_en >= LOCALTIMESTAMP - make_interval(hours => $1)
            GROUP BY modelo_llm
            ORDER BY n DESC
            """,
            horas,
        )
        return {
            **dict(fila),
            "motivos_degradado": [dict(r) for r in motivos],
            "modelos_llm": {str(r["modelo_llm"]): r["n"] for r in modelos},
        }

    async def get_usuario(self, usuario_id: str) -> dict[str, Any] | None:
        query = """
            SELECT
                u.usuario_id,
                u.edad,
                u.acepta_marketing,
                u.region,
                u.comuna,
                COALESCE((
                    SELECT COUNT(DISTINCT t.pedido_id)
                    FROM transacciones t
                    WHERE t.usuario_id = u.usuario_id
                      AND t.estado = ANY($2::text[])
                ), 0) AS frecuencia_compra,
                COALESCE((
                    SELECT AVG(t.total)
                    FROM transacciones t
                    WHERE t.usuario_id = u.usuario_id
                      AND t.estado = ANY($2::text[])
                ), 0) AS ticket_promedio
            FROM usuarios u
            WHERE u.usuario_id = $1
        """
        async with self.pool.acquire() as conn:
            fila = await conn.fetchrow(query, usuario_id, list(ESTADOS_COMPRA))
        if fila is None:
            return None
        return dict(fila)

    async def get_predicciones(
        self, usuario_id: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        query = """
            SELECT categoria, prediccion, propension
            FROM (
                SELECT DISTINCT ON (categoria)
                    categoria, prediccion, propension, fecha
                FROM predicciones
                WHERE usuario_id = $1
                ORDER BY categoria, fecha DESC
            ) ultimas
            ORDER BY prediccion DESC
            LIMIT $2
        """
        async with self.pool.acquire() as conn:
            filas = await conn.fetch(query, usuario_id, limit)
        return [dict(fila) for fila in filas]

    async def get_features_categoria(
        self, usuario_id: str, categoria: str
    ) -> dict[str, Any]:
        query = """
            SELECT
                COALESCE(COUNT(*) FILTER (
                    WHERE t.estado = ANY($3::text[])
                ), 0) AS num_compras_categoria,
                COALESCE(SUM(t.total) FILTER (
                    WHERE t.estado = ANY($3::text[])
                ), 0) AS total_gastado_categoria,
                COALESCE(
                    EXTRACT(EPOCH FROM (
                        NOW() - MAX(t.fecha) FILTER (
                            WHERE t.estado = ANY($3::text[])
                        )
                    )) / 86400,
                    999
                ) AS dias_ultima_compra
            FROM transacciones t
            JOIN productos p ON p.sku = t.sku
            WHERE t.usuario_id = $1 AND p.categoria = $2
        """
        async with self.pool.acquire() as conn:
            fila = await conn.fetchrow(
                query, usuario_id, categoria, list(ESTADOS_COMPRA)
            )
        if fila is None:
            return {
                "num_compras_categoria": 0,
                "total_gastado_categoria": 0.0,
                "dias_ultima_compra": 999,
            }
        datos = dict(fila)
        datos["num_vistas_categoria"] = 0
        datos["num_clics_categoria"] = 0
        datos["dias_ultima_compra"] = int(datos.get("dias_ultima_compra") or 999)
        return datos

    async def guardar_campana(self, campana: dict[str, Any]) -> None:
        query = """
            INSERT INTO campanas (
                job_id, usuario_id, canal, asunto, mensaje, recomendaciones,
                degradado, motivo_degradado, modelo_llm
            ) VALUES ($1::uuid, $2, $3, $4, $5, $6::jsonb, $7, $8, $9)
            ON CONFLICT (job_id) DO UPDATE SET
                asunto = EXCLUDED.asunto,
                mensaje = EXCLUDED.mensaje,
                recomendaciones = EXCLUDED.recomendaciones,
                degradado = EXCLUDED.degradado,
                motivo_degradado = EXCLUDED.motivo_degradado,
                modelo_llm = EXCLUDED.modelo_llm
        """
        async with self.pool.acquire() as conn:
            await conn.execute(
                query,
                campana["job_id"],
                campana["usuario_id"],
                campana["canal"],
                campana["asunto"][:200],
                campana["mensaje"],
                json.dumps(campana.get("recomendaciones", []), ensure_ascii=False),
                bool(campana.get("degradado", False)),
                (campana.get("motivo_degradado") or "")[:300] or None,
                campana.get("modelo_llm", ""),
            )

    async def get_ultima_campana(self, usuario_id: str) -> dict[str, Any] | None:
        query = """
            SELECT job_id, usuario_id, canal, asunto, mensaje, recomendaciones,
                   degradado, motivo_degradado, modelo_llm, creado_en
            FROM campanas
            WHERE usuario_id = $1
            ORDER BY creado_en DESC
            LIMIT 1
        """
        async with self.pool.acquire() as conn:
            fila = await conn.fetchrow(query, usuario_id)
        if fila is None:
            return None
        datos = dict(fila)
        recomendaciones = datos.get("recomendaciones")
        if isinstance(recomendaciones, str):
            try:
                datos["recomendaciones"] = json.loads(recomendaciones)
            except json.JSONDecodeError:
                datos["recomendaciones"] = []
        datos["job_id"] = str(datos["job_id"])
        return datos

    async def get_campana_por_job(self, job_id: str) -> dict[str, Any] | None:
        query = """
            SELECT job_id, usuario_id, canal, asunto, mensaje, recomendaciones,
                   degradado, motivo_degradado, modelo_llm, creado_en
            FROM campanas WHERE job_id = $1::uuid
        """
        async with self.pool.acquire() as conn:
            fila = await conn.fetchrow(query, job_id)
        if fila is None:
            return None
        datos = dict(fila)
        if isinstance(datos.get("recomendaciones"), str):
            try:
                datos["recomendaciones"] = json.loads(datos["recomendaciones"])
            except json.JSONDecodeError:
                datos["recomendaciones"] = []
        datos["job_id"] = str(datos["job_id"])
        return datos
