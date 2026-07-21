"""Recordatorios — almacén con vencimiento y planificador.

Esto es *push*: se dispara a una hora concreta, digas lo que digas. La memoria
(`memory.py`) es *pull*: sólo aparece si preguntas algo parecido. Son sistemas
distintos y por eso no viven en Qdrant.
"""
import asyncio
import logging
import uuid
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


# --- Avisos persistentes ---------------------------------------------------
#
# Un solo aviso a la hora exacta no sirve para no olvidarse de algo: si llega
# mientras conduces o tienes el móvil en silencio, se pierde y ya no hay otro.
# Adelantarlo tampoco arregla nada, solo mueve el problema.
#
# Así que un recordatorio no es un aviso, es una **escalera** de avisos que se
# van acercando. Cuanto más lejos está el evento, antes empieza a sonar — así un
# examen dentro de un mes se anuncia con tiempo para estudiar, y una reunión de
# mañana no te avisa treinta veces.
ESCALERA = [
    (timedelta(0), "ahora"),
    (timedelta(minutes=30), "en 30 minutos"),
    (timedelta(hours=2), "en 2 horas"),
    (timedelta(hours=6), "en 6 horas"),
    (timedelta(days=1), "mañana"),
    (timedelta(days=3), "en 3 días"),
    (timedelta(weeks=1), "en 1 semana"),
    (timedelta(weeks=2), "en 2 semanas"),
    (timedelta(days=30), "en 1 mes"),
]

# Por debajo de esto no se escalona: si pides algo "en 45 minutos" ya lo tienes
# presente, no hace falta un aviso previo.
UMBRAL_ESCALERA = timedelta(hours=3)

# Aviso de "hoy" a primera hora, para eventos de por la tarde: sirve para
# planear el día, que es distinto de que te avise justo antes.
HORA_MANANA = 9

# Nadie quiere una notificación a las 4 de la madrugada. Los avisos previos que
# caen de noche se mueven a la mañana; el aviso de la hora exacta no se toca,
# porque esa hora la eligió el usuario.
NOCHE_DESDE, NOCHE_HASTA = 22, 8

MAX_AVISOS = 10


def _es_noche(local: datetime) -> bool:
    return local.hour >= NOCHE_DESDE or local.hour < NOCHE_HASTA


def _fuera_de_noche(dt: datetime, vence: datetime) -> datetime:
    """Saca un aviso de la franja nocturna, adelante o atrás.

    Lo normal es empujarlo a las 8:00. Pero para un evento de madrugada (un
    vuelo a las 6) todos los avisos previos caen de noche, y empujarlos los
    dejaría *después* del vuelo — se perderían todos justo cuando más falta
    hacen. En ese caso se retrocede a la tarde anterior.
    """
    local = _local(dt)
    if not _es_noche(local):
        return dt

    if local.hour >= NOCHE_DESDE:
        manana = (local + timedelta(days=1)).replace(
            hour=NOCHE_HASTA, minute=0, second=0, microsecond=0
        )
    else:
        manana = local.replace(hour=NOCHE_HASTA, minute=0, second=0, microsecond=0)

    if manana.astimezone(timezone.utc) <= vence:
        return manana.astimezone(timezone.utc)

    # Hacia atrás: la tarde anterior, justo antes de que empiece la franja.
    tarde = local.replace(hour=NOCHE_DESDE - 1, minute=0, second=0, microsecond=0)
    if local.hour < NOCHE_HASTA:
        tarde -= timedelta(days=1)
    return tarde.astimezone(timezone.utc)


def _etiqueta_restante(falta: timedelta) -> str:
    """Cuánto falta, en español. Se recalcula tras mover los avisos nocturnos:
    si no, un aviso empujado de las 5:00 a las 8:00 seguiría diciendo
    "en 6 horas" cuando ya solo quedan 3."""
    seg = max(0, int(falta.total_seconds()))
    if seg < 60:
        return "ahora"
    minutos = seg // 60
    if minutos < 60:
        return f"en {minutos} minutos"
    horas = minutos / 60
    if horas < 24:
        h = round(horas)
        return "en 1 hora" if h == 1 else f"en {h} horas"
    dias = round(horas / 24)
    if dias == 1:
        return "mañana"
    if dias < 7:
        return f"en {dias} días"
    semanas = round(dias / 7)
    if semanas == 1:
        return "en 1 semana"
    if semanas < 5:
        return f"en {semanas} semanas"
    meses = round(dias / 30)
    return "en 1 mes" if meses == 1 else f"en {meses} meses"


def planificar_avisos(vence: datetime, ahora: datetime | None = None) -> list[tuple[datetime, str]]:
    """Escalera de avisos para un evento. Siempre incluye la hora exacta.

    Devuelve [(cuándo_avisar, cómo_llamarlo)], de más lejano a más cercano.
    """
    ahora = ahora or _ahora()
    falta = vence - ahora

    # El aviso de la hora exacta no se mueve ni se filtra nunca: es el que pidió.
    avisos: dict[str, tuple[datetime, str]] = {}

    def añadir(cuando: datetime, nocturno_ok: bool = False) -> None:
        if not nocturno_ok:
            cuando = _fuera_de_noche(cuando, vence)
        # Que no se adelante al pasado ni se pase del evento.
        if cuando <= ahora or cuando >= vence:
            return
        # La etiqueta se calcula aquí, con la hora ya definitiva.
        etiqueta = _etiqueta_restante(vence - cuando)
        # Redondeado al minuto: al mover los nocturnos, varios caen a la misma
        # hora y no tiene sentido mandar el mismo aviso tres veces.
        clave = cuando.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        avisos.setdefault(clave, (cuando, etiqueta))

    if falta < UMBRAL_ESCALERA:
        return [(vence, "ahora")]

    for delta, _ in ESCALERA:
        if timedelta(0) < delta < falta:
            añadir(vence - delta)

    # "Hoy a primera hora", solo si el evento es lo bastante tarde como para que
    # ese aviso aporte algo.
    manana_del_evento = _local(vence).replace(
        hour=HORA_MANANA, minute=0, second=0, microsecond=0
    ).astimezone(timezone.utc)
    if vence - manana_del_evento >= timedelta(hours=3):
        añadir(manana_del_evento, nocturno_ok=True)

    orden = sorted(avisos.values(), key=lambda x: x[0])
    # Si salen demasiados, se quitan los del medio: los primeros dan margen para
    # prepararse y los últimos son los que evitan el olvido.
    if len(orden) > MAX_AVISOS - 1:
        orden = orden[: (MAX_AVISOS - 1) // 2] + orden[-((MAX_AVISOS - 1) // 2):]

    return orden + [(vence, "ahora")]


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


def crear(user_id: str, texto: str, cuando: str, nota_id: int | None = None) -> dict:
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
                f"No se ha podido interpretar «{cuando}» como una fecha, así que "
                "el recordatorio no se guardó. Hace falta que el usuario diga el "
                "día y la hora."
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
    # Se compara solo contra el aviso de la hora exacta: los previos de la
    # escalera están a propósito a horas distintas y no son el evento.
    with db.conectar() as cx:
        ya = cx.execute(
            "SELECT id, vence_en FROM recordatorios "
            "WHERE user_id = ? AND lower(texto) = lower(?) AND notificado_en IS NULL "
            "AND (aviso IS NULL OR aviso = 'ahora')",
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
                # Solo el hecho: los modelos pequeños repiten en voz alta
                # cualquier instrucción que venga en el resultado de la
                # herramienta. Las instrucciones van en el system prompt.
                "mensaje": f"Ese recordatorio ya estaba puesto para el {legible(vence)}.",
            }

    # Un recordatorio no es una fila, es la escalera entera: varios avisos que
    # se van acercando, unidos por `grupo` para poder listarlos y cancelarlos
    # juntos. Ver ESCALERA.
    grupo = uuid.uuid4().hex
    avisos = planificar_avisos(vence, ahora)
    with db.conectar() as cx:
        for cuando, etiqueta in avisos:
            cur = cx.execute(
                "INSERT INTO recordatorios "
                "(user_id, texto, vence_en, creado_en, grupo, aviso, nota_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (user_id, texto, cuando.isoformat(), ahora.isoformat(), grupo,
                 etiqueta, nota_id),
            )
            if etiqueta == "ahora":
                rid = cur.lastrowid

    local = _local(vence)
    log.info(
        "Recordatorio #%s para %s (%d avisos): %s", rid, local.isoformat(), len(avisos), texto
    )
    # Sin números en el texto que lee el modelo: con "Antes le avisará 7 veces"
    # el 3b contestaba "al 7 días siguientes a esa fecha". La cuenta exacta va
    # en el evento, que la pinta la interfaz.
    detalle = " También recibirá avisos antes." if len(avisos) > 1 else ""
    return {
        "ok": True,
        "id": rid,
        "grupo": grupo,
        "avisos": len(avisos),
        "cuando_local": local.isoformat(),
        "cuando_legible": legible(vence),
        "mensaje": f"Recordatorio guardado para el {legible(vence)}.{detalle}",
    }


def listar(user_id: str, solo_pendientes: bool = True) -> list[dict]:
    """Un elemento por **evento**, no por aviso.

    Si no, la lista mostraría cinco veces "Reunión Santander" —  que por dentro
    son cinco filas, pero para el usuario es una sola cosa que recordar.
    """
    sql = (
        "SELECT id, texto, vence_en, notificado_en, grupo, aviso, activo, nota_id "
        "FROM recordatorios WHERE user_id = ?"
    )
    if solo_pendientes:
        sql += " AND notificado_en IS NULL"
    sql += " ORDER BY vence_en"
    with db.conectar() as cx:
        filas = cx.execute(sql, (user_id,)).fetchall()

    eventos: dict[str, dict] = {}
    for rid, texto, vence_en, notificado, grupo, aviso, activo, nota_id in filas:
        clave = grupo or f"suelto-{rid}"
        ev = eventos.setdefault(clave, {
            "id": rid, "texto": texto, "vence_en": vence_en,
            "notificado_en": notificado, "grupo": grupo, "avisos_pendientes": 0,
            "proximo_aviso": vence_en, "activo": bool(activo),
            "nota_id": nota_id,
        })
        ev["avisos_pendientes"] += 1
        # La hora del evento es la del aviso "ahora"; el resto son previos.
        if aviso == "ahora" or aviso is None:
            ev.update(id=rid, vence_en=vence_en, notificado_en=notificado)
        if vence_en < ev["proximo_aviso"]:
            ev["proximo_aviso"] = vence_en

    return sorted(eventos.values(), key=lambda e: e["vence_en"])


def obtener(user_id: str, grupo: str) -> dict | None:
    """Un evento con TODOS sus avisos, para poder verlos y tocarlos uno a uno.

    `listar()` agrupa a propósito (un evento es una cosa para el usuario); aquí
    se abre la caja porque es justo lo que hay que editar.
    """
    with db.conectar() as cx:
        filas = cx.execute(
            "SELECT id, texto, vence_en, aviso, notificado_en, activo, nota_id "
            "FROM recordatorios WHERE user_id = ? AND grupo = ? ORDER BY vence_en",
            (user_id, grupo),
        ).fetchall()
    if not filas:
        return None

    avisos = [
        {
            "id": f[0],
            "vence_en": f[2],
            "aviso": f[3],
            "notificado": f[4] is not None,
            # El aviso de la hora exacta es el evento en sí: no se puede borrar
            # suelto, para eso está cancelar el evento entero.
            "es_evento": f[3] in (None, "ahora"),
        }
        for f in filas
    ]
    principal = next((a for a in avisos if a["es_evento"]), avisos[-1])
    return {
        "grupo": grupo,
        "texto": filas[0][1],
        "vence_en": principal["vence_en"],
        "activo": bool(filas[0][5]),
        "nota_id": filas[0][6],
        "avisos": avisos,
    }


def editar(user_id: str, grupo: str, texto: str | None = None,
           cuando: str | None = None) -> dict:
    """Cambia el texto y/o la fecha de un evento.

    Si cambia la fecha se rehace la escalera entera: los avisos previos son
    relativos al evento y dejarlos donde estaban no tendría ningún sentido. Se
    respetan los que ya sonaron — borrarlos reescribiría el pasado.
    """
    actual = obtener(user_id, grupo)
    if actual is None:
        return {"ok": False, "mensaje": "No existe ese recordatorio."}

    nuevo_texto = (texto or actual["texto"]).strip()
    if not nuevo_texto:
        return {"ok": False, "mensaje": "El texto no puede quedar vacío."}

    if cuando is None:
        with db.conectar() as cx:
            cx.execute(
                "UPDATE recordatorios SET texto = ? WHERE user_id = ? AND grupo = ?",
                (nuevo_texto, user_id, grupo),
            )
        return {"ok": True, "mensaje": "Recordatorio actualizado.", **(obtener(user_id, grupo) or {})}

    try:
        vence = parsear_fecha(cuando)
    except (ValueError, TypeError):
        return {"ok": False, "mensaje": f"No se entiende «{cuando}» como fecha."}

    ahora = _ahora()
    if vence < ahora - timedelta(minutes=1):
        return {"ok": False, "mensaje": f"Esa fecha ({_local(vence):%d/%m/%Y %H:%M}) ya pasó."}

    with db.conectar() as cx:
        cx.execute(
            "DELETE FROM recordatorios WHERE user_id = ? AND grupo = ? AND notificado_en IS NULL",
            (user_id, grupo),
        )
        for cuando_aviso, etiqueta in planificar_avisos(vence, ahora):
            cx.execute(
                "INSERT INTO recordatorios "
                "(user_id, texto, vence_en, creado_en, grupo, aviso, activo, nota_id) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (user_id, nuevo_texto, cuando_aviso.isoformat(), ahora.isoformat(),
                 grupo, etiqueta, 1 if actual["activo"] else 0, actual["nota_id"]),
            )
    log.info("Recordatorio %s reprogramado para %s", grupo[:8], _local(vence).isoformat())
    return {"ok": True, "mensaje": f"Reprogramado para el {legible(vence)}.",
            **(obtener(user_id, grupo) or {})}


def anadir_aviso(user_id: str, grupo: str, cuando: str) -> dict:
    """Añade un aviso suelto a un evento que ya existe."""
    actual = obtener(user_id, grupo)
    if actual is None:
        return {"ok": False, "mensaje": "No existe ese recordatorio."}
    try:
        momento = parsear_fecha(cuando)
    except (ValueError, TypeError):
        return {"ok": False, "mensaje": f"No se entiende «{cuando}» como fecha."}

    ahora = _ahora()
    if momento < ahora:
        return {"ok": False, "mensaje": "Ese momento ya pasó."}
    evento = datetime.fromisoformat(actual["vence_en"])
    if momento > evento:
        return {"ok": False, "mensaje": "Un aviso no puede ser posterior al recordatorio."}

    clave = momento.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")
    for a in actual["avisos"]:
        if datetime.fromisoformat(a["vence_en"]).astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M"
        ) == clave:
            return {"ok": False, "mensaje": "Ya hay un aviso a esa hora."}

    with db.conectar() as cx:
        cx.execute(
            "INSERT INTO recordatorios "
            "(user_id, texto, vence_en, creado_en, grupo, aviso, activo, nota_id) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (user_id, actual["texto"], momento.isoformat(), ahora.isoformat(), grupo,
             _etiqueta_restante(evento - momento), 1 if actual["activo"] else 0,
             actual["nota_id"]),
        )
    return {"ok": True, "mensaje": "Aviso añadido.", **(obtener(user_id, grupo) or {})}


def borrar_aviso(user_id: str, aviso_id: int) -> dict:
    """Quita un aviso previo. El de la hora exacta no se puede quitar suelto."""
    with db.conectar() as cx:
        fila = cx.execute(
            "SELECT grupo, aviso FROM recordatorios WHERE id = ? AND user_id = ?",
            (aviso_id, user_id),
        ).fetchone()
        if fila is None:
            return {"ok": False, "mensaje": "No existe ese aviso."}
        if fila[1] in (None, "ahora"):
            return {"ok": False, "mensaje": (
                "Ese es el recordatorio en sí, no un aviso previo. "
                "Para quitarlo, borra el recordatorio entero."
            )}
        cx.execute("DELETE FROM recordatorios WHERE id = ?", (aviso_id,))
    return {"ok": True, "mensaje": "Aviso quitado.", **(obtener(user_id, fila[0]) or {})}


def enlazar_nota(user_id: str, grupo: str, nota_id: int | None) -> bool:
    """Ata un evento a una nota (o lo desata con None)."""
    with db.conectar() as cx:
        cur = cx.execute(
            "UPDATE recordatorios SET nota_id = ? WHERE user_id = ? AND grupo = ?",
            (nota_id, user_id, grupo),
        )
    return cur.rowcount > 0


def por_nota(user_id: str, nota_id: int) -> list[dict]:
    """Eventos atados a una nota, para enseñarlos dentro de ella."""
    return [e for e in listar(user_id, solo_pendientes=False) if e.get("nota_id") == nota_id]


def activar(user_id: str, grupo: str, activo: bool) -> int:
    """Silencia o reactiva un evento entero sin borrarlo.

    Desactivar no borra: el evento sigue en la lista, con sus fechas, y se puede
    volver a encender. Borrar es otra cosa y tiene su propia función.
    """
    with db.conectar() as cx:
        cur = cx.execute(
            "UPDATE recordatorios SET activo = ? WHERE user_id = ? AND grupo = ?",
            (1 if activo else 0, user_id, grupo),
        )
    log.info("Recordatorio %s -> %s", grupo[:8], "activo" if activo else "silenciado")
    return cur.rowcount


def cancelar(user_id: str, grupo: str) -> int:
    """Borra un evento entero con todos sus avisos. Devuelve cuántos quitó."""
    with db.conectar() as cx:
        cur = cx.execute(
            "DELETE FROM recordatorios WHERE user_id = ? AND grupo = ?", (user_id, grupo)
        )
    log.info("Recordatorio %s cancelado (%d avisos)", grupo, cur.rowcount)
    return cur.rowcount


def sin_avisar_en_chat(user_id: str) -> list[dict]:
    """Recordatorios que ya vencieron y aún no se han mencionado en el chat.

    Red de seguridad: si el push falla (permiso denegado, PWA desinstalada, el
    móvil apagado) el recordatorio se perdería en silencio. Así al menos Shana
    lo suelta la próxima vez que hables con ella.
    """
    # Solo el aviso de la hora exacta. Los previos de la escalera no son el
    # evento: mencionarlos en el chat repetiría "Reunión Santander" cinco veces.
    with db.conectar() as cx:
        filas = cx.execute(
            "SELECT id, texto, vence_en FROM recordatorios "
            "WHERE user_id = ? AND vence_en <= ? AND visto_en IS NULL "
            "AND (aviso IS NULL OR aviso = 'ahora') AND activo = 1 "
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
            "SELECT id, texto, aviso, vence_en FROM recordatorios "
            "WHERE vence_en <= ? AND notificado_en IS NULL AND activo = 1 "
            "ORDER BY vence_en",
            (_ahora().isoformat(),),
        ).fetchall()

    for rid, texto, aviso, _vence in filas:
        # El aviso previo dice cuánto falta; el de la hora exacta no necesita
        # prefijo. Sin esto los cinco avisos del mismo evento son idénticos y no
        # sabes si vas con tiempo o ya llegas tarde.
        titulo = "Shana — recordatorio" if aviso in (None, "ahora") else f"Shana — {aviso}"
        entregadas = await push.notificar(titulo, texto, url="/")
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
