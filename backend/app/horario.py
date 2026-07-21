"""Horario de clases — SQLite, y el cruce con la hora hecho en Python.

Por qué NO lo resuelve el modelo. La pregunta «¿qué clase tengo ahora y dónde?»
parece de lenguaje, pero por dentro es: saber qué día es hoy, qué hora es,
cruzarlo con una tabla y elegir una fila. De esas cuatro, qwen2.5:3b falla la
primera — devolvía el día de la semana equivocado, que es justo el motivo por
el que existe `fechas.py`. Y un salón inventado es peor que no contestar: te
manda al edificio que no es con toda la seguridad del mundo.

Así que el reparto es el mismo de siempre en esta casa: **el modelo entiende
lenguaje, el código decide**. El modelo extrae («mates los martes de 11 a 13 en
el A-204») y redacta la frase final; qué clase toca ahora lo dice un SELECT.
Esa consulta no gasta tokens, no puede alucinar y tarda microsegundos.

Por qué no vale con notas: las notas buscan por palabras (FTS5), y «qué tengo
ahora» no es una pregunta de palabras sino de tiempo. Es el mismo argumento por
el que los recordatorios están aquí y no en Qdrant.

**Las horas se guardan como 'HH:MM' de reloj local, no como instantes UTC**, al
revés que los recordatorios. Un horario es una regla que se repite («los martes
a las 11»), no un momento concreto: si cambia la hora oficial, la clase sigue
siendo a las 11. Guardarlo en UTC la movería sola.
"""
import logging
import re
from datetime import datetime, timedelta
from difflib import SequenceMatcher

from . import db
from .fechas import DIAS
from .notes import normalizar

log = logging.getLogger("shana.horario")

# Índice -> nombre, para redactar. `datetime.weekday()` usa 0 = lunes.
NOMBRE_DIA = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _dia_a_indice(dia) -> int | None:
    """Acepta 0-6, 'martes', 'Miércoles'... Devuelve None si no se entiende.

    Es tolerante a propósito: esto recibe lo que extrajo un modelo de 3B, y es
    mejor rechazar una fila que guardar una clase el día equivocado.
    """
    if isinstance(dia, bool):
        return None
    if isinstance(dia, int):
        return dia if 0 <= dia <= 6 else None
    texto = normalizar(str(dia or ""))
    if texto.isdigit():
        n = int(texto)
        return n if 0 <= n <= 6 else None
    for nombre, idx in DIAS.items():
        if texto.startswith(nombre):
            return idx
    return None


def _hora_valida(h) -> str | None:
    """Normaliza '9:00', '09:00', '9' -> '09:00'. None si no es una hora.

    Se rellena a dos dígitos porque las comparaciones son de texto: sin el cero,
    '9:00' > '11:00' en orden alfabético y la clase de las 9 parecería la última
    del día.
    """
    t = str(h or "").strip()
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?", t)
    if not m:
        return None
    hora, minuto = int(m.group(1)), int(m.group(2) or 0)
    if not (0 <= hora <= 23 and 0 <= minuto <= 59):
        return None
    return f"{hora:02d}:{minuto:02d}"


def _materias(cx, user_id: str) -> list[tuple[str, str]]:
    """[(materia_norm, materia)] sin repetir, en orden alfabético."""
    filas = cx.execute(
        "SELECT DISTINCT materia_norm, materia FROM horario WHERE user_id = ? "
        "ORDER BY materia",
        (user_id,),
    ).fetchall()
    return [(f[0], f[1]) for f in filas]


def buscar_materia(cx, user_id: str, consulta: str) -> tuple[list[str], list[str]]:
    """Encuentra la materia de la que habla el usuario. (claves_norm, nombres).

    La gente dice «mates», no «Matemáticas». Pero el parecido de texto a secas
    NO sirve aquí, y está medido: «mates»/«matemáticas» puntúa 0.62 mientras que
    «física»/«filosofía» puntúa 0.67 y «historia»/«historieta» 0.89. Las parejas
    peligrosas se parecen MÁS que la buena, así que cualquier umbral que acierte
    el apodo mete el salón en la materia equivocada — que es justo el fallo que
    este módulo existe para no cometer.

    Por eso la red se lanza ancha (prefijo o parecido) pero **si caen varias no
    se elige ninguna**: quien llama debe preguntarle al usuario cuál. Devolver
    dos es un resultado correcto, no un fallo.
    """
    objetivo = normalizar(consulta)
    if not objetivo:
        return [], []
    materias = _materias(cx, user_id)

    # Coincidencia exacta: manda y corta. Es lo que hace seguro el resto — con
    # «física» y «filosofía» en el horario, decir "física" acierta sin dudar.
    exacta = [(n, m) for n, m in materias if n == objetivo]
    if exacta:
        return [exacta[0][0]], [exacta[0][1]]

    candidatas = []
    for norm, nombre in materias:
        if norm.startswith(objetivo) or objetivo.startswith(norm):
            candidatas.append((norm, nombre))
        elif SequenceMatcher(None, objetivo, norm).ratio() >= 0.6:
            candidatas.append((norm, nombre))
    return [c[0] for c in candidatas], [c[1] for c in candidatas]


def guardar(user_id: str, materia: str, dia, inicio: str, fin: str = "",
            salon: str = "", edificio: str = "", profesor: str = "") -> dict:
    """Añade una clase, o actualiza la que ya esté a esa hora ese día.

    La identidad de una clase es (materia, día, hora de inicio): repetir el
    horario no debe duplicar filas, porque el usuario va a dictarlo a trozos y
    corregirse por el camino.
    """
    materia = (materia or "").strip()
    if not materia:
        return {"ok": False, "mensaje": "Falta la materia."}

    idx = _dia_a_indice(dia)
    if idx is None:
        return {"ok": False, "mensaje": f"No entiendo «{dia}» como día de la semana."}

    ini = _hora_valida(inicio)
    if ini is None:
        return {"ok": False, "mensaje": f"No entiendo «{inicio}» como hora."}

    # El fin es opcional: mucha gente dicta "mates el martes a las 11" sin más.
    # Una hora por defecto es mejor que rechazar la clase entera.
    fin_ok = _hora_valida(fin)
    if fin_ok is None or fin_ok <= ini:
        h, m = int(ini[:2]), int(ini[3:])
        fin_ok = f"{(h + 1) % 24:02d}:{m:02d}"

    ahora = datetime.now().astimezone().isoformat()
    with db.conectar() as cx:
        ya = cx.execute(
            "SELECT id FROM horario WHERE user_id = ? AND materia_norm = ? "
            "AND dia = ? AND inicio = ?",
            (user_id, normalizar(materia), idx, ini),
        ).fetchone()
        if ya:
            cx.execute(
                "UPDATE horario SET fin = ?, salon = COALESCE(NULLIF(?,''), salon), "
                "edificio = COALESCE(NULLIF(?,''), edificio), "
                "profesor = COALESCE(NULLIF(?,''), profesor), actualizada_en = ? "
                "WHERE id = ?",
                (fin_ok, salon.strip(), edificio.strip(), profesor.strip(), ahora, ya[0]),
            )
            log.info("Clase #%s actualizada: %s %s %s", ya[0], materia, NOMBRE_DIA[idx], ini)
            return {"ok": True, "id": ya[0], "nueva": False,
                    "mensaje": f"{materia}, {NOMBRE_DIA[idx]} a las {ini}, actualizada."}

        cur = cx.execute(
            "INSERT INTO horario (user_id, materia, materia_norm, dia, inicio, fin, "
            "salon, edificio, profesor, creada_en) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (user_id, materia, normalizar(materia), idx, ini, fin_ok,
             salon.strip(), edificio.strip(), profesor.strip(), ahora),
        )
    log.info("Clase #%s guardada: %s %s %s-%s", cur.lastrowid, materia,
             NOMBRE_DIA[idx], ini, fin_ok)
    return {"ok": True, "id": cur.lastrowid, "nueva": True,
            "mensaje": f"{materia}, {NOMBRE_DIA[idx]} de {ini} a {fin_ok}."}


def situar(user_id: str, materia: str, salon: str = "", edificio: str = "",
           profesor: str = "") -> dict:
    """Pone salón/edificio/profesor a TODAS las sesiones de una materia.

    Este es el caso que motivó el módulo: primero se dicta el horario y días
    después se dice «mates me toca en el A-204». Una materia está siempre en el
    mismo sitio, así que se rellenan todas sus sesiones de una vez en lugar de
    obligar a repetirlo por cada día.
    """
    materia = (materia or "").strip()
    if not materia:
        return {"ok": False, "mensaje": "Falta la materia."}
    if not (salon or edificio or profesor):
        return {"ok": False, "mensaje": "No hay nada que anotar de esa materia."}

    ahora = datetime.now().astimezone().isoformat()
    with db.conectar() as cx:
        claves, nombres = buscar_materia(cx, user_id, materia)
        if not claves:
            return {"ok": False,
                    "mensaje": f"No tengo ninguna clase de «{materia}» en tu horario."}
        # Varias candidatas: preguntar. Escribir el salón en la materia
        # equivocada te manda al edificio que no es, que es peor que no saberlo.
        if len(claves) > 1:
            return {"ok": False, "ambiguo": nombres,
                    "mensaje": "¿Cuál de estas? " + ", ".join(nombres)}
        cur = cx.execute(
            "UPDATE horario SET salon = COALESCE(NULLIF(?,''), salon), "
            "edificio = COALESCE(NULLIF(?,''), edificio), "
            "profesor = COALESCE(NULLIF(?,''), profesor), actualizada_en = ? "
            "WHERE user_id = ? AND materia_norm = ?",
            (salon.strip(), edificio.strip(), profesor.strip(), ahora,
             user_id, claves[0]),
        )
        tocadas = cur.rowcount
        materia = nombres[0]

    if not tocadas:
        return {"ok": False,
                "mensaje": f"No tengo ninguna clase de «{materia}» en tu horario."}
    donde = " ".join(x for x in (salon.strip(), edificio.strip()) if x)
    log.info("Materia %s situada en %r (%d sesiones)", materia, donde, tocadas)
    return {"ok": True, "sesiones": tocadas,
            "mensaje": f"{materia}: {donde or profesor.strip()} ({tocadas} sesiones)."}


def _fila(r) -> dict:
    return {"id": r[0], "materia": r[1], "dia": r[2], "dia_nombre": NOMBRE_DIA[r[2]],
            "inicio": r[3], "fin": r[4], "salon": r[5], "edificio": r[6],
            "profesor": r[7]}


def semana(user_id: str) -> list[dict]:
    """Todo el horario, ordenado como se lee: por día y por hora."""
    with db.conectar() as cx:
        filas = cx.execute(
            "SELECT id, materia, dia, inicio, fin, salon, edificio, profesor "
            "FROM horario WHERE user_id = ? ORDER BY dia, inicio",
            (user_id,),
        ).fetchall()
    return [_fila(f) for f in filas]


def borrar(user_id: str, clase_id: int) -> dict:
    with db.conectar() as cx:
        cur = cx.execute("DELETE FROM horario WHERE user_id = ? AND id = ?",
                         (user_id, clase_id))
    if not cur.rowcount:
        return {"ok": False, "mensaje": "Esa clase no existe."}
    return {"ok": True, "mensaje": "Clase eliminada."}


def vaciar(user_id: str) -> int:
    """Borra el horario entero. Para empezar un semestre nuevo."""
    with db.conectar() as cx:
        cur = cx.execute("DELETE FROM horario WHERE user_id = ?", (user_id,))
    log.info("Horario vaciado (%d clases)", cur.rowcount)
    return cur.rowcount


def consultar(user_id: str, momento: datetime | None = None) -> dict:
    """Qué clase hay ahora mismo y cuál es la siguiente.

    Aquí es donde se gana todo: es un SELECT contra la hora del reloj, así que
    no gasta tokens, no depende del modelo y no puede equivocarse de día.

    Devuelve {"ahora": clase|None, "siguiente": clase|None, "faltan_min": int|None}.
    """
    momento = momento or datetime.now().astimezone()
    hoy, reloj = momento.weekday(), momento.strftime("%H:%M")

    clases = semana(user_id)
    if not clases:
        return {"ahora": None, "siguiente": None, "faltan_min": None, "vacio": True}

    actual = next(
        (c for c in clases if c["dia"] == hoy and c["inicio"] <= reloj < c["fin"]), None
    )

    # La siguiente puede caer más tarde hoy o cualquier día de la semana que
    # viene: se recorren los 7 días en orden dando la vuelta, y la primera que
    # aparece es la buena. Así «el viernes por la tarde» encuentra la del lunes.
    siguiente, faltan = None, None
    for salto in range(8):
        dia = (hoy + salto) % 7
        for c in clases:
            if c["dia"] != dia:
                continue
            if salto == 0 and c["inicio"] <= reloj:
                continue  # ya empezó o ya pasó
            siguiente = c
            break
        if siguiente:
            fecha = (momento + timedelta(days=salto)).replace(
                hour=int(siguiente["inicio"][:2]), minute=int(siguiente["inicio"][3:]),
                second=0, microsecond=0)
            faltan = max(0, int((fecha - momento).total_seconds() // 60))
            break

    return {"ahora": actual, "siguiente": siguiente, "faltan_min": faltan,
            "vacio": False}


def _describir(c: dict) -> str:
    """Una clase en una línea, con el sitio solo si se sabe."""
    partes = [c["materia"], f"{c['inicio']}-{c['fin']}"]
    sitio = " ".join(x for x in (c["salon"], c["edificio"]) if x)
    if sitio:
        partes.append(f"en {sitio}")
    if c["profesor"]:
        partes.append(f"con {c['profesor']}")
    return ", ".join(partes)


def resumen(user_id: str, momento: datetime | None = None) -> str:
    """Texto ya masticado para el modelo: solo tiene que redactarlo.

    Se le da la respuesta hecha en vez de la tabla entera a propósito. Con 4096
    de contexto, volcarle 30 filas para que razone cuál toca es pedirle que se
    equivoque; además dejaría de caber la conversación.
    """
    r = consultar(user_id, momento)
    if r["vacio"]:
        return ("El usuario no tiene horario guardado todavía. Dile que puede "
                "dictárselo (materia, día, hora y salón).")

    lineas = []
    if r["ahora"]:
        lineas.append(f"AHORA MISMO: {_describir(r['ahora'])}.")
    else:
        lineas.append("AHORA MISMO no tiene clase.")

    if r["siguiente"]:
        s = r["siguiente"]
        faltan = r["faltan_min"]
        if faltan is not None and faltan < 60:
            cuando = f"en {faltan} minutos"
        elif faltan is not None and faltan < 24 * 60:
            cuando = f"en {faltan // 60} horas"
        else:
            cuando = f"el {s['dia_nombre']}"
        lineas.append(f"SIGUIENTE: {_describir(s)}, {cuando}.")
    else:
        lineas.append("No tiene más clases esta semana.")

    # Aviso explícito: si el dato falta, que lo diga en vez de rellenarlo.
    faltan_sitio = [c["materia"] for c in (r["ahora"], r["siguiente"])
                    if c and not c["salon"] and not c["edificio"]]
    if faltan_sitio:
        lineas.append("No se sabe el salón de: " + ", ".join(sorted(set(faltan_sitio)))
                      + ". Dilo claramente, NO te lo inventes.")
    return "\n".join(lineas)


def del_dia(user_id: str, dia) -> list[dict]:
    """Las clases de un día concreto, para «¿qué tengo el jueves?»."""
    idx = _dia_a_indice(dia)
    if idx is None:
        return []
    return [c for c in semana(user_id) if c["dia"] == idx]
