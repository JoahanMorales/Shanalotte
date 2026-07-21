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

CREATE TABLE IF NOT EXISTS notas (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id   TEXT NOT NULL,
    texto     TEXT NOT NULL,
    creada_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notas_usuario ON notas (user_id, creada_en);

-- Índice de texto completo sobre `notas`. `content=` evita duplicar el texto:
-- FTS5 guarda solo el índice y lee el contenido de la tabla real.
-- remove_diacritics 2 hace que "camion" encuentre "camión", que es como se
-- escribe de verdad cuando dictas rápido desde el móvil.
CREATE VIRTUAL TABLE IF NOT EXISTS notas_fts USING fts5(
    texto,
    content='notas',
    content_rowid='id',
    tokenize="unicode61 remove_diacritics 2"
);

-- Disparadores para mantener el índice en sincronía con la tabla.
CREATE TRIGGER IF NOT EXISTS notas_ai AFTER INSERT ON notas BEGIN
    INSERT INTO notas_fts (rowid, texto) VALUES (new.id, new.texto);
END;
CREATE TRIGGER IF NOT EXISTS notas_ad AFTER DELETE ON notas BEGIN
    INSERT INTO notas_fts (notas_fts, rowid, texto) VALUES ('delete', old.id, old.texto);
END;
CREATE TRIGGER IF NOT EXISTS notas_au AFTER UPDATE ON notas BEGIN
    INSERT INTO notas_fts (notas_fts, rowid, texto) VALUES ('delete', old.id, old.texto);
    INSERT INTO notas_fts (rowid, texto) VALUES (new.id, new.texto);
END;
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


# Columnas añadidas después de que la tabla ya existiera con datos dentro.
# `CREATE TABLE IF NOT EXISTS` no las añade a una tabla que ya está creada, así
# que hay que hacerlo a mano. (tabla, columna, definición)
_COLUMNAS_NUEVAS = [
    # Une los avisos de un mismo evento: un recordatorio son varias filas
    # (ver reminders.ESCALERA), y hay que poder listarlos y cancelarlos juntos.
    ("recordatorios", "grupo", "TEXT"),
    # Cuánto faltaba cuando se programó ese aviso: "en 2 horas", "mañana".
    ("recordatorios", "aviso", "TEXT"),
]


def _migrar(cx) -> None:
    for tabla, columna, tipo in _COLUMNAS_NUEVAS:
        existentes = {f[1] for f in cx.execute(f"PRAGMA table_info({tabla})").fetchall()}
        if columna not in existentes:
            cx.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")


def inicializar() -> None:
    with conectar() as cx:
        cx.executescript(_ESQUEMA)
        _migrar(cx)
