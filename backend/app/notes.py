"""Notas — lo que el usuario dicta para consultarlo después, literal.

Por qué no van en Mem0/Qdrant, que es el sistema de memoria: una nota es un
texto **que el usuario escribió a propósito** y quiere recuperar tal cual. La
memoria es difusa y decide sola qué merece guardarse; una nota no se resume, no
se fusiona y no se descarta. Y la pregunta que se le hace ("¿qué anoté del
coche?") es de palabras, no de parecido semántico: FTS5 la responde exacta, en
memoria cero y sin gastar una llamada de embeddings. Ver MEMORY.md.
"""
import logging
import re
from datetime import datetime, timezone

from . import db

log = logging.getLogger("shana.notas")

# Cuántas notas se le pasan al modelo como contexto. Cuatro caben de sobra en
# los 4096 tokens y evitan que una consulta amplia le llene el contexto.
LIMITE_CONSULTA = 4

MAX_LARGO = 4000


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat()


def crear(user_id: str, texto: str) -> dict:
    """Guarda una nota. Devuelve {'ok': bool, 'mensaje': str}."""
    texto = (texto or "").strip()
    if not texto:
        return {"ok": False, "mensaje": "La nota venía vacía, no se guardó."}
    if len(texto) > MAX_LARGO:
        texto = texto[:MAX_LARGO]

    with db.conectar() as cx:
        # Misma nota exacta ya guardada hoy: no se duplica. El 3b a veces llama
        # dos veces seguidas con el mismo contenido.
        ya = cx.execute(
            "SELECT id FROM notas WHERE user_id = ? AND lower(texto) = lower(?)",
            (user_id, texto),
        ).fetchone()
        if ya:
            return {"ok": True, "id": ya[0], "duplicada": True,
                    "mensaje": "Esa nota ya estaba guardada."}
        cur = cx.execute(
            "INSERT INTO notas (user_id, texto, creada_en) VALUES (?,?,?)",
            (user_id, texto, _ahora()),
        )
        nid = cur.lastrowid

    log.info("Nota #%s guardada (%d caracteres)", nid, len(texto))
    return {"ok": True, "id": nid, "mensaje": "Nota guardada."}


# Palabras que aparecen en cualquier consulta y no discriminan nada. Sin quitarlas,
# "¿qué anoté sobre el coche?" traería todas las notas que contengan "que" o "el".
_VACIAS = {
    "que", "qué", "de", "del", "la", "el", "los", "las", "un", "una", "unos",
    "unas", "sobre", "acerca", "mi", "mis", "me", "yo", "anote", "anoté",
    "apunte", "apunté", "note", "nota", "notas", "dije", "guarde", "guardé",
    "tengo", "hay", "algo", "cosa", "cual", "cuál", "cuales", "cuáles", "es",
    "son", "para", "por", "con", "y", "o", "a", "en", "lo", "se", "dime",
    "dijiste", "recuerdas", "sabes",
}


def _consulta_fts(texto: str) -> str:
    """Convierte lenguaje natural en una consulta FTS5 segura.

    Se construye a mano en vez de pasar el texto del usuario directo: FTS5 tiene
    su propia sintaxis (comillas, `*`, `NEAR`, `OR`) y un apóstrofo o un guion
    sueltos hacen que la consulta reviente con un error de sintaxis.
    """
    palabras = re.findall(r"\w+", texto.lower(), flags=re.UNICODE)
    utiles = [p for p in palabras if p not in _VACIAS and len(p) > 2]
    # Si al filtrar no queda nada, se usa lo que había: mejor buscar de más que
    # no buscar nada.
    if not utiles:
        utiles = [p for p in palabras if len(p) > 2]
    if not utiles:
        return ""
    # OR y no AND: el usuario rara vez recuerda las palabras exactas que usó.
    # El ranking de FTS5 (bm25) ya sube las que coinciden en más términos.
    return " OR ".join(f'"{p}"' for p in utiles)


def buscar(user_id: str, consulta: str, limite: int = LIMITE_CONSULTA) -> list[dict]:
    """Busca notas por palabras. Ordenadas por relevancia (bm25)."""
    fts = _consulta_fts(consulta)
    if not fts:
        return listar(user_id, limite)
    try:
        with db.conectar() as cx:
            filas = cx.execute(
                "SELECT n.id, n.texto, n.creada_en FROM notas_fts f "
                "JOIN notas n ON n.id = f.rowid "
                "WHERE notas_fts MATCH ? AND n.user_id = ? "
                "ORDER BY bm25(notas_fts) LIMIT ?",
                (fts, user_id, limite),
            ).fetchall()
    except Exception as exc:
        # Nunca se rompe el chat por una consulta rara: se cae a listar las
        # últimas, que es una respuesta útil aunque no sea la mejor.
        log.warning("Consulta FTS fallida (%s); se listan las últimas", exc)
        return listar(user_id, limite)
    return [{"id": f[0], "texto": f[1], "creada_en": f[2]} for f in filas]


def listar(user_id: str, limite: int = LIMITE_CONSULTA) -> list[dict]:
    with db.conectar() as cx:
        filas = cx.execute(
            "SELECT id, texto, creada_en FROM notas WHERE user_id = ? "
            "ORDER BY creada_en DESC LIMIT ?",
            (user_id, limite),
        ).fetchall()
    return [{"id": f[0], "texto": f[1], "creada_en": f[2]} for f in filas]


def borrar(user_id: str, nota_id: int) -> bool:
    with db.conectar() as cx:
        cur = cx.execute(
            "DELETE FROM notas WHERE id = ? AND user_id = ?", (nota_id, user_id)
        )
    return cur.rowcount > 0


def _fecha_corta(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%d/%m/%Y")
    except ValueError:
        return iso[:10]


def formato_para_modelo(notas: list[dict]) -> str:
    """Las notas encontradas, como hechos para que el modelo responda con ellas.

    Solo hechos, sin instrucciones: los modelos pequeños repiten en voz alta
    cualquier orden que venga en el resultado de una herramienta.
    """
    if not notas:
        return "No hay ninguna nota guardada que coincida con eso."
    lineas = [f"- ({_fecha_corta(n['creada_en'])}) {n['texto']}" for n in notas]
    # "Notas encontradas" y no "notas del usuario": con lo segundo el modelo
    # contestaba en tercera persona ("El usuario guardó la nota que...") en vez
    # de hablarle directamente.
    return "Notas encontradas:\n" + "\n".join(lineas)
