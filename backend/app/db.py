"""SQLite local — recordatorios y suscripciones push.

Por qué SQLite y no Qdrant ni Postgres: un recordatorio se consulta por
"¿cuáles vencen antes de ahora?", que es una consulta exacta sobre una columna
ordenada. Qdrant responde "parecido a", que es la pregunta equivocada. Y
Postgres sería otro servicio permanente comiéndose RAM de los 8 GB para
guardar unas pocas filas. Ver ARCHITECTURE.md.
"""
import sqlite3
from contextlib import contextmanager

from . import config

_RUTA = config.DATA_DIR / "shana.db"

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS recordatorios (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      TEXT NOT NULL,
    texto        TEXT NOT NULL,
    vence_en     TEXT NOT NULL,          -- ISO8601 en UTC
    creado_en    TEXT NOT NULL,
    notificado_en TEXT,                  -- NULL = aún no ha sonado
    visto_en     TEXT                    -- NULL = aún no se le ha dicho en el chat
);
CREATE INDEX IF NOT EXISTS idx_rec_pendientes ON recordatorios (vence_en, notificado_en);

CREATE TABLE IF NOT EXISTS suscripciones (
    endpoint   TEXT PRIMARY KEY,
    datos      TEXT NOT NULL,
    creada_en  TEXT NOT NULL
);
"""


@contextmanager
def conectar():
    """Conexión con commit automático. Cada llamada abre y cierra.

    SQLite no admite compartir una conexión entre hilos, y aquí se entra desde
    `asyncio.to_thread`, así que reusar una global daría errores intermitentes.
    """
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    cx = sqlite3.connect(_RUTA, timeout=10)
    try:
        cx.execute("PRAGMA journal_mode=WAL")  # lecturas sin bloquear escrituras
        yield cx
        cx.commit()
    finally:
        cx.close()


def inicializar() -> None:
    with conectar() as cx:
        cx.executescript(_ESQUEMA)
