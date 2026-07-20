"""Recordatorios — almacén con vencimiento y planificador.

Esto es *push*: se dispara a una hora concreta, digas lo que digas. La memoria
(`memory.py`) es *pull*: sólo aparece si preguntas algo parecido. Son sistemas
distintos y por eso no viven en Qdrant.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from . import config, db, fechas, push

log = logging.getLogger("shana.recordatorios")

# Cada cuánto se revisan los vencimientos. 30s da una precisión más que
# suficiente para recordatorios humanos y no gasta nada.
INTERVALO_S = 30


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _local(dt: datetime) -> datetime:
    return dt.astimezone()


# En vez de `strftime("%A %B")`, que depende del locale del sistema (aquí está
# en inglés y salía "Friday 24 de July") y de que el locale español esté
# instalado, cosa que en una Jetson recién flasheada no se puede dar por hecha.
_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]


def legible(dt: datetime) -> str:
    """'viernes 24 de julio a las 18:00', siempre en español."""
    d = _local(dt)
    return f"{_DIAS[d.weekday()]} {d.day} de {_MESES[d.month - 1]} a las {d:%H:%M}"


def parsear_fecha(texto: str) -> datetime:
    """Convierte lenguaje natural español a datetime UTC. Lanza ValueError.

    El cálculo lo hace `fechas.py`, no el modelo: qwen2.5:3b devolvía fechas
    del día de la semana equivocado, y un recordatorio mal puesto se guarda sin
    protestar y suena cuando no toca.
    """
    dt = fechas.parsear(texto)
    if dt is None:
        raise ValueError(f"no se entiende la fecha: {texto!r}")
    return dt.astimezone(timezone.utc)


def crear(user_id: str, texto: str, cuando: str) -> dict:
    """Crea un recordatorio. Devuelve {'ok': bool, 'mensaje': str}.

    Valida en el servidor a propósito: el 3b calcula fechas mal, y es mejor
    devolverle un error que pueda leer y corregir que guardar una fecha absurda.
    """
    texto = (texto or "").strip()
    if not texto:
        return {"ok": False, "mensaje": "Falta el texto del recordatorio."}

    try:
        vence = parsear_fecha(cuando)
    except (ValueError, TypeError):
        # Se registra literal lo que mandó el modelo: si el parser falla, hay
        # que poder ver qué frase exacta no supo interpretar.
        log.warning("Fecha no interpretable, el modelo envió: %r", cuando)
        return {
            "ok": False,
            "mensaje": (
                f"No se entiende cuándo es «{cuando}». Pregúntale al usuario el "
                "día y la hora con naturalidad (por ejemplo 'el viernes a las 6 "
                "de la tarde'). No le pidas formatos técnicos ni fechas ISO."
            ),
        }

    ahora = _ahora()
    if vence < ahora - timedelta(minutes=1):
        local = _local(vence).strftime("%d/%m/%Y %H:%M")
        return {
            "ok": False,
            "mensaje": (
                f"Esa fecha ({local}) ya pasó. Pregúntale al usuario a qué "
                "fecha futura se refiere en vez de inventar una."
            ),
        }
    if vence > ahora + timedelta(days=365 * 2):
        return {"ok": False, "mensaje": "Esa fecha está a más de dos años; confirma con el usuario."}

    # Deduplicación. El 3b llama a la herramienta cuando no debe: en un turno de
    # "hola, ¿qué tal?" reprogramó un recordatorio que ya existía, sacándolo de
    # su memoria. Sin esto, acabas con el mismo aviso sonando varias veces.
    with db.conectar() as cx:
        ya = cx.execute(
            "SELECT id, vence_en FROM recordatorios "
            "WHERE user_id = ? AND lower(texto) = lower(?) AND notificado_en IS NULL",
            (user_id, texto),
        ).fetchall()
    for rid_previo, vence_previo in ya:
        try:
            diferencia = abs(
                (datetime.fromisoformat(vence_previo) - vence).total_seconds()
            )
        except ValueError:
            continue
        if diferencia < 3600:  # mismo texto y a menos de una hora: es el mismo
            log.info("Recordatorio duplicado ignorado (#%s ya existe)", rid_previo)
            return {
                "ok": True,
                "id": rid_previo,
                "cuando_local": _local(vence).isoformat(),
                "cuando_legible": legible(vence),
                "duplicado": True,
                "mensaje": (
                    f"Ese recordatorio ya estaba puesto para el {legible(vence)}. "
                    "Díselo al usuario, no lo dupliques."
                ),
            }

    with db.conectar() as cx:
        cur = cx.execute(
            "INSERT INTO recordatorios (user_id, texto, vence_en, creado_en) VALUES (?,?,?,?)",
            (user_id, texto, vence.isoformat(), ahora.isoformat()),
        )
        rid = cur.lastrowid

    local = _local(vence)
    log.info("Recordatorio #%s para %s: %s", rid, local.isoformat(), texto)
    return {
        "ok": True,
        "id": rid,
        "cuando_local": local.isoformat(),
        "cuando_legible": legible(vence),
        "mensaje": (
            f"Recordatorio guardado para el {legible(vence)}. "
            "Confírmale al usuario esa fecha y hora exactas para que pueda corregirte."
        ),
    }


def listar(user_id: str, solo_pendientes: bool = True) -> list[dict]:
    sql = "SELECT id, texto, vence_en, notificado_en FROM recordatorios WHERE user_id = ?"
    if solo_pendientes:
        sql += " AND notificado_en IS NULL"
    sql += " ORDER BY vence_en"
    with db.conectar() as cx:
        filas = cx.execute(sql, (user_id,)).fetchall()
    return [
        {"id": f[0], "texto": f[1], "vence_en": f[2], "notificado_en": f[3]} for f in filas
    ]


def sin_avisar_en_chat(user_id: str) -> list[dict]:
    """Recordatorios que ya vencieron y aún no se han mencionado en el chat.

    Red de seguridad: si el push falla (permiso denegado, PWA desinstalada, el
    móvil apagado) el recordatorio se perdería en silencio. Así al menos Shana
    lo suelta la próxima vez que hables con ella.
    """
    with db.conectar() as cx:
        filas = cx.execute(
            "SELECT id, texto, vence_en FROM recordatorios "
            "WHERE user_id = ? AND vence_en <= ? AND visto_en IS NULL "
            "ORDER BY vence_en",
            (user_id, _ahora().isoformat()),
        ).fetchall()
    return [{"id": f[0], "texto": f[1], "vence_en": f[2]} for f in filas]


def marcar_vistos(ids: list[int]) -> None:
    if not ids:
        return
    with db.conectar() as cx:
        cx.executemany(
            "UPDATE recordatorios SET visto_en = ? WHERE id = ?",
            [(_ahora().isoformat(), i) for i in ids],
        )


def formato_para_prompt(pendientes: list[dict]) -> str:
    if not pendientes:
        return ""
    lineas = []
    for r in pendientes:
        try:
            cuando = _local(datetime.fromisoformat(r["vence_en"])).strftime("%d/%m %H:%M")
        except ValueError:
            cuando = r["vence_en"]
        lineas.append(f"- {r['texto']} (era para el {cuando})")
    return (
        "\n\nRecordatorios del usuario que ya vencieron y aún no le has mencionado:\n"
        + "\n".join(lineas)
        + "\nDíselos al principio de tu respuesta, de forma breve y natural."
    )


async def _revisar_una_vez() -> None:
    with db.conectar() as cx:
        filas = cx.execute(
            "SELECT id, texto FROM recordatorios "
            "WHERE vence_en <= ? AND notificado_en IS NULL ORDER BY vence_en",
            (_ahora().isoformat(),),
        ).fetchall()

    for rid, texto in filas:
        entregadas = await push.notificar("Shana — recordatorio", texto, url="/")
        # Se marca como notificado aunque no haya suscripciones: si no, cada
        # 30 s reintentaría eternamente. La red de seguridad del chat
        # (`sin_avisar_en_chat`) es la que cubre ese caso.
        with db.conectar() as cx:
            cx.execute(
                "UPDATE recordatorios SET notificado_en = ? WHERE id = ?",
                (_ahora().isoformat(), rid),
            )
        log.info("Recordatorio #%s disparado (%s entregas push)", rid, entregadas)


async def bucle() -> None:
    """Planificador. Vive dentro del backend, que ya es un servicio permanente.

    Un cron externo sería otro proceso, otra ruta de fallo y otro sitio donde
    mirar cuando algo no dispare.
    """
    log.info("Planificador de recordatorios en marcha (cada %ss)", INTERVALO_S)
    while True:
        try:
            await _revisar_una_vez()
        except Exception as exc:
            # Nunca se muere el bucle: un fallo puntual no debe dejar todos los
            # recordatorios futuros sin disparar.
            log.warning("Fallo al revisar recordatorios: %s", exc)
        await asyncio.sleep(INTERVALO_S)
