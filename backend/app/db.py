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

-- Imágenes que el usuario adjunta al chat.
--
-- Los bytes van a disco (DATA_DIR/imagenes/) y aquí solo los metadatos: meter
-- base64 en SQLite hincharía la base varios MB por foto y haría lento cualquier
-- SELECT. Guardar la ruta permite además servirlas con caché del navegador.
CREATE TABLE IF NOT EXISTS imagenes (
    id         TEXT PRIMARY KEY,          -- uuid4, es también el nombre del archivo
    user_id    TEXT NOT NULL,
    mime       TEXT NOT NULL,
    bytes      INTEGER NOT NULL,
    creada_en  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS suscripciones (
    endpoint   TEXT PRIMARY KEY,
    datos      TEXT NOT NULL,
    creada_en  TEXT NOT NULL
);

-- Horario de clases. Las horas van como 'HH:MM' de reloj local y NO como
-- instantes UTC, al revés que los recordatorios: un horario es una regla que
-- se repite («los martes a las 11»), no un momento. Guardarlo en UTC haría que
-- la clase se moviera sola al cambiar la hora oficial.
-- El relleno a dos dígitos importa porque se compara como texto: sin el cero,
-- '9:00' > '11:00' en orden alfabético.
CREATE TABLE IF NOT EXISTS horario (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        TEXT NOT NULL,
    materia        TEXT NOT NULL,
    -- Sin tildes ni mayúsculas: SQLite no sabe quitar tildes, y «Matemáticas»
    -- tiene que encontrarse diciendo «matematicas». Mismo motivo que
    -- notas.titulo_norm.
    materia_norm   TEXT NOT NULL DEFAULT '',
    dia            INTEGER NOT NULL,        -- 0 lunes .. 6 domingo (weekday())
    inicio         TEXT NOT NULL,           -- 'HH:MM' local
    fin            TEXT NOT NULL,
    salon          TEXT NOT NULL DEFAULT '',
    edificio       TEXT NOT NULL DEFAULT '',
    profesor       TEXT NOT NULL DEFAULT '',
    creada_en      TEXT NOT NULL,
    actualizada_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_horario_dia ON horario (user_id, dia, inicio);

CREATE TABLE IF NOT EXISTS notas (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       TEXT NOT NULL,
    titulo        TEXT NOT NULL DEFAULT '',
    titulo_norm   TEXT NOT NULL DEFAULT '',
    texto         TEXT NOT NULL,
    creada_en     TEXT NOT NULL,
    actualizada_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_notas_usuario ON notas (user_id, creada_en);
-- El índice sobre `titulo_norm` NO va aquí: en una base que ya existía, esa
-- columna la añade `_migrar`, que corre después, y el CREATE INDEX fallaría.

-- Enlaces [[nota]] entre notas, estilo Obsidian. Se guardan aparte y no se
-- calculan al vuelo: los retroenlaces ("¿quién apunta aquí?") y el grafo
-- necesitan preguntar por destino, y escanear el texto de todas las notas en
-- cada consulta no escala.
-- `destino_norm` es el título sin tildes ni mayúsculas: [[taller de ramon]]
-- tiene que encontrar la nota "Taller de Ramón".
-- `destino_id` es NULL si la nota enlazada aún no existe — en Obsidian eso es
-- normal y útil: enlazas primero y creas la nota después.
CREATE TABLE IF NOT EXISTS nota_enlaces (
    origen_id    INTEGER NOT NULL,
    destino_norm TEXT NOT NULL,
    -- Tal y como se escribió dentro de [[...]]: para que un enlace a una nota
    -- que aún no existe se muestre «Comprar herramientas» y no en minúsculas.
    destino_titulo TEXT NOT NULL DEFAULT '',
    destino_id   INTEGER,
    auto         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (origen_id, destino_norm),
    FOREIGN KEY (origen_id) REFERENCES notas(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_enlaces_destino ON nota_enlaces (destino_norm);
"""

# El índice de texto completo se crea aparte porque, a diferencia del resto, hay
# que rehacerlo cuando cambian sus columnas (ver `_migrar`).
_ESQUEMA_FTS = """
-- `content=` evita duplicar el texto: FTS5 guarda solo el índice y lee el
-- contenido de la tabla real. remove_diacritics 2 hace que "camion" encuentre
-- "camión", que es como se escribe de verdad cuando dictas rápido desde el móvil.
CREATE VIRTUAL TABLE IF NOT EXISTS notas_fts USING fts5(
    titulo,
    texto,
    content='notas',
    content_rowid='id',
    tokenize="unicode61 remove_diacritics 2"
);

CREATE TRIGGER IF NOT EXISTS notas_ai AFTER INSERT ON notas BEGIN
    INSERT INTO notas_fts (rowid, titulo, texto) VALUES (new.id, new.titulo, new.texto);
END;
CREATE TRIGGER IF NOT EXISTS notas_ad AFTER DELETE ON notas BEGIN
    INSERT INTO notas_fts (notas_fts, rowid, titulo, texto)
    VALUES ('delete', old.id, old.titulo, old.texto);
END;
CREATE TRIGGER IF NOT EXISTS notas_au AFTER UPDATE ON notas BEGIN
    INSERT INTO notas_fts (notas_fts, rowid, titulo, texto)
    VALUES ('delete', old.id, old.titulo, old.texto);
    INSERT INTO notas_fts (rowid, titulo, texto) VALUES (new.id, new.titulo, new.texto);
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
    # Desactivar un recordatorio sin borrarlo: 1 activo, 0 silenciado.
    ("recordatorios", "activo", "INTEGER NOT NULL DEFAULT 1"),
    # Nota a la que pertenece el evento, si nació de una. Permite saltar de la
    # nota a sus avisos y al revés.
    ("recordatorios", "nota_id", "INTEGER"),
    # Título de la nota — necesario para poder enlazarla con [[título]].
    ("notas", "titulo", "TEXT NOT NULL DEFAULT ''"),
    ("notas", "actualizada_en", "TEXT"),
    # Título sin tildes ni mayúsculas. Existe como columna porque SQLite no sabe
    # quitar tildes: con `lower(titulo)` el enlace [[taller de ramon]] jamás
    # encontraría la nota «Taller de Ramón». Lo mantiene notes.py.
    ("notas", "titulo_norm", "TEXT NOT NULL DEFAULT ''"),
    # 1 = el enlace lo dedujo Shana al ver el título de otra nota mencionado en
    # el texto; 0 = lo escribió el usuario con [[...]]. Se distinguen para
    # poder pintarlos distinto y para que un enlace explícito no se pise.
    ("nota_enlaces", "auto", "INTEGER NOT NULL DEFAULT 0"),
    # Qué aparato es. El endpoint no sirve para identificarlo: al reinstalar la
    # PWA el navegador emite uno nuevo, y la fila vieja se quedaba viva haciendo
    # que el mismo aviso sonara varias veces en el mismo teléfono (pasó: cuatro
    # suscripciones, tres entregas de un solo recordatorio). Lo pone el cliente.
    ("suscripciones", "dispositivo", "TEXT"),
    # Última vez que el cliente dio señales de vida. Reinstalar borra el
    # localStorage y con él el `dispositivo`, así que esa capa sola no basta:
    # las suscripciones que nadie refresca se retiran por edad. Ver push.podar().
    ("suscripciones", "vista_en", "TEXT"),
]


def _migrar(cx) -> None:
    for tabla, columna, tipo in _COLUMNAS_NUEVAS:
        existentes = {f[1] for f in cx.execute(f"PRAGMA table_info({tabla})").fetchall()}
        if columna not in existentes:
            cx.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")

    # Ahora que las columnas existen seguro, sus índices.
    cx.execute("CREATE INDEX IF NOT EXISTS idx_notas_titulo ON notas (titulo_norm)")

    # Una suscripción anterior a esta columna nunca se ha "visto"; se le da la
    # fecha de creación para que envejezca desde ahí en vez de quedar en NULL,
    # que la poda no sabría comparar y la dejaría viva para siempre.
    cx.execute("UPDATE suscripciones SET vista_en = creada_en WHERE vista_en IS NULL")

    # El índice FTS pasó de indexar solo `texto` a indexar también `titulo`. Una
    # tabla virtual no admite ALTER, así que se tira y se reconstruye — no se
    # pierde nada, es un índice derivado de `notas`.
    fts = cx.execute("PRAGMA table_info(notas_fts)").fetchall()
    if fts and "titulo" not in {f[1] for f in fts}:
        for t in ("notas_ai", "notas_ad", "notas_au"):
            cx.execute(f"DROP TRIGGER IF EXISTS {t}")
        cx.execute("DROP TABLE IF EXISTS notas_fts")

    cx.executescript(_ESQUEMA_FTS)

    # `rebuild` repuebla el índice desde la tabla real, siempre.
    #
    # No se intenta detectar "si hace falta": con `content=`, un
    # `SELECT COUNT(*) FROM notas_fts` cuenta la tabla de contenido, no el
    # índice, así que da el mismo número aunque el índice esté vacío. Con esa
    # comprobación el índice se quedaba sin reconstruir y el primer UPDATE
    # moría con «database disk image is malformed», porque el disparador
    # intentaba borrar de un índice donde no había nada.
    #
    # Reconstruir cuesta un recorrido de la tabla y aquí son unas pocas notas.
    cx.execute("INSERT INTO notas_fts (notas_fts) VALUES ('rebuild')")


def inicializar() -> None:
    with conectar() as cx:
        cx.executescript(_ESQUEMA)
        _migrar(cx)
