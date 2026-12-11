"""Consultas SQL de las métricas contra un PostgreSQL real.

Se ejecuta en el CI con un servicio postgres (TEST_DATABASE_URL). En local se
salta si la variable no está definida.
"""

from __future__ import annotations

import os

import pytest

from app.config import Settings
from app.database import Database

DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL no definida"),
]

# Igual que carga/cargar.py (versión sin la columna origen).
TABLA_PREDICCIONES = """
    CREATE TABLE predicciones (
        id SERIAL PRIMARY KEY,
        usuario_id VARCHAR(50) NOT NULL,
        sku VARCHAR(50) NOT NULL,
        categoria VARCHAR(100) NOT NULL,
        prediccion FLOAT NOT NULL,
        propension VARCHAR(20) NOT NULL,
        version_modelo VARCHAR(20) NOT NULL,
        tiempo_ms FLOAT NOT NULL,
        fecha TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
"""


@pytest.fixture
async def db():
    base = Database(Settings(_env_file=None, database_url=DSN))
    await base.connect(attempts=3, delay=1)
    async with base.pool.acquire() as conn:
        await conn.execute(
            "DROP TABLE IF EXISTS predicciones, campanas, recomendaciones_entregadas"
        )
        await conn.execute(TABLA_PREDICCIONES)
    yield base
    await base.close()


async def test_schema_agrega_origen_y_tablas(db) -> None:
    await db.ensure_schema()
    await db.ensure_schema()  # idempotente

    async with db.pool.acquire() as conn:
        columnas = {
            r["column_name"]
            for r in await conn.fetch(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'predicciones'"
            )
        }
        assert "origen" in columnas
        assert await conn.fetchval("SELECT to_regclass('recomendaciones_entregadas') IS NOT NULL")


async def test_metricas_reales(db) -> None:
    await db.ensure_schema()
    async with db.pool.acquire() as conn:
        # 20 predicciones en la última hora: latencias 10, 20, ..., 200 ms
        for i in range(1, 21):
            await conn.execute(
                """INSERT INTO predicciones (usuario_id, sku, categoria, prediccion, propension,
                                             version_modelo, tiempo_ms, origen, fecha)
                   VALUES ('U1', 'N/A', 'audio', 0.5, 'media', $1, $2, $3,
                           LOCALTIMESTAMP - interval '5 minutes')""",
                "sagemaker-xgboost" if i <= 16 else "1.0.0",
                float(i * 10),
                "sagemaker" if i <= 16 else "reserva",
            )
        # Una predicción fuera de la ventana y una con NaN (no deben contar en p50/p95)
        await conn.execute(
            """INSERT INTO predicciones (usuario_id, sku, categoria, prediccion, propension,
                                         version_modelo, tiempo_ms, fecha)
               VALUES ('U1', 'N/A', 'audio', 0.5, 'media', 'viejo', 999, LOCALTIMESTAMP - interval '3 days'),
                      ('U1', 'N/A', 'audio', 0.5, 'media', '1.0.0', 'NaN', LOCALTIMESTAMP)"""
        )
    for reserva in (True, False, False, False):
        await db.registrar_recomendacion("u_x", 8, reserva, "regla" if reserva else "personalizado", None)
    await db.guardar_campana({
        "job_id": "11111111-1111-1111-1111-111111111111", "usuario_id": "U1", "canal": "email",
        "asunto": "a", "mensaje": "m", "degradado": True, "motivo_degradado": "HTTP 403",
        "recomendaciones": [{"categoria": "audio", "origen": "predicciones_db"}],
        "modelo_llm": "nvidia/x",
    })

    datos = await db.obtener_metricas(24)

    pred = datos["predicciones"]
    assert pred["con_origen"] is True
    assert sum(h["total"] for h in pred["por_hora"]) == 21
    assert sum(h["reserva"] for h in pred["por_hora"]) == 4
    assert pred["latencia"]["muestras"] == 20
    assert pred["latencia"]["p50"] == pytest.approx(105.0)
    assert pred["latencia"]["p95"] == pytest.approx(190.5)
    assert pred["ultima_version"] == "1.0.0"
    reco = datos["recomendaciones"]
    assert (reco["entregadas"], reco["con_reserva"], reco["productos"]) == (4, 1, 32)
    camp = datos["campanas"]
    assert (camp["total"], camp["degradadas"], camp["con_predicciones_guardadas"]) == (1, 1, 1)


async def test_metricas_sin_columna_origen(db) -> None:
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO predicciones (usuario_id, sku, categoria, prediccion, propension,
                                         version_modelo, tiempo_ms) VALUES ('U1','N/A','audio',0.5,'media','1.0.0',50)"""
        )

    datos = await db.obtener_metricas(1)

    assert datos["predicciones"]["con_origen"] is False
    assert datos["predicciones"]["por_hora"][0]["total"] == 1
    assert datos["recomendaciones"] is None  # tabla aún no creada
