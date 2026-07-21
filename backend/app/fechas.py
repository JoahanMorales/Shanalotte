"""Interpretación de fechas en español, determinista.

Por qué existe: se le pidió a qwen2.5:3b que convirtiera "el viernes a las 6"
a ISO8601 y devolvió `2026-07-29`, que era miércoles. Un modelo pequeño no hace
aritmética de calendario de forma fiable, y una fecha mal calculada es peor que
un error: el recordatorio se guarda tan campante y suena el día equivocado.

Así que el modelo pasa el texto tal cual («el viernes a las 6 de la tarde») y
aquí se resuelve con reglas. Es aburrido, pero es correcto y se puede testear.
"""
import re
import unicodedata
from datetime import datetime, timedelta

DIAS = {
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3,
    "viernes": 4, "sabado": 5, "domingo": 6,
}
MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}
UNIDADES = {
    "minuto": "minutes", "minutos": "minutes", "min": "minutes",
    "hora": "hours", "horas": "hours",
    "dia": "days", "dias": "days",
    "semana": "weeks", "semanas": "weeks",
}
NUMEROS = {
    "un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
    "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "media": 0.5,
}

HORA_POR_DEFECTO = (9, 0)  # si dice un día pero no una hora


def _normalizar(texto: str) -> str:
    """Minúsculas y sin tildes, para no duplicar cada patrón."""
    sin_tildes = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in sin_tildes if unicodedata.category(c) != "Mn")


def _cantidad(txt: str) -> float | None:
    txt = txt.strip()
    if txt.isdigit():
        return int(txt)
    return NUMEROS.get(txt)


def _extraer_hora(t: str) -> tuple[int, int] | None:
    """Devuelve (hora, minuto) o None."""
    if "mediodia" in t:
        return (12, 0)
    if "medianoche" in t:
        return (0, 0)

    # "a las 18:30", "18:30", "a las 6"
    m = re.search(r"(?:a\s+la?s?\s+)?(\d{1,2})[:.](\d{2})", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        # "18:00" o "00:00" son notación de 24h explícita: el usuario ya dijo
        # exactamente qué hora quiere y no hay que adivinarle nada.
        explicita = True
    else:
        m = re.search(r"a\s+la?s?\s+(\d{1,2})(?!\d)", t)
        if not m:
            return None
        h, mi = int(m.group(1)), 0
        explicita = False

    if re.search(r"y\s+media", t):
        mi = 30
    elif re.search(r"y\s+cuarto", t):
        mi = 15

    # "de la tarde/noche" -> 12h a 24h. Sin sufijo, una hora <= 7 suele ser
    # tarde en el habla normal ("a las 6" rara vez son las 6 AM).
    if re.search(r"(de\s+la|por\s+la)\s+(tarde|noche)", t) or "pm" in t:
        if h < 12:
            h += 12
    elif re.search(r"(de\s+la|por\s+la)\s+(manana|madrugada)", t) or "am" in t:
        if h == 12:
            h = 0
    elif h <= 7 and not explicita:
        h += 12

    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return (h, mi)


def parsear(texto: str, ahora: datetime | None = None) -> datetime | None:
    """Convierte texto español a un datetime local con zona. None si no se entiende."""
    if not texto:
        return None
    ahora = ahora or datetime.now().astimezone()
    t = _normalizar(texto)

    # 1) ISO8601, por si el modelo acierta a darlo hecho.
    try:
        dt = datetime.fromisoformat(texto.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.astimezone()
    except ValueError:
        pass

    # 2) Relativo: "en 2 horas", "dentro de 3 dias" y también "10 minutos" a
    # secas — el modelo manda a menudo la cantidad sin la preposición, y
    # rechazarlo hacía fallar recordatorios que estaban bien pedidos.
    m = re.search(r"(?:(?:en|dentro\s+de)\s+)?\b([\w]+)\s*(minutos?|min|horas?|dias?|semanas?)\b", t)
    if m:
        n = _cantidad(m.group(1))
        unidad = UNIDADES.get(m.group(2))
        if n is not None and unidad:
            destino = ahora + timedelta(**{unidad: n})
            # "en 5 dias a las 11" son las 11 de ese dia, no la hora a la que se
            # pidio. Antes se tiraba la hora y el aviso caia a la hora en que
            # hablaste con Shana: pedirle un examen "en 5 dias a las 11" a la una
            # de la tarde avisaba a la una. Solo vale para dias y semanas —
            # "en 3 horas a las 5" se contradice, y ahi manda el desplazamiento.
            if unidad in ("days", "weeks"):
                explicita = _extraer_hora(t)
                if explicita:
                    destino = destino.replace(
                        hour=explicita[0], minute=explicita[1], second=0, microsecond=0
                    )
            return destino

    hora = _extraer_hora(t)

    # 3) Día explícito por número: "el 24 de julio", "24/07", "24/07/2026"
    fecha_base = None
    m = re.search(r"(\d{1,2})\s+de\s+([a-z]+)(?:\s+de\s+(\d{4}))?", t)
    if m and m.group(2) in MESES:
        dia, mes = int(m.group(1)), MESES[m.group(2)]
        anio = int(m.group(3)) if m.group(3) else ahora.year
        try:
            fecha_base = ahora.replace(year=anio, month=mes, day=dia)
            # Sin año explícito y ya pasada -> el año que viene.
            if not m.group(3) and fecha_base.date() < ahora.date():
                fecha_base = fecha_base.replace(year=anio + 1)
        except ValueError:
            return None
    else:
        m = re.search(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)
        if m:
            dia, mes = int(m.group(1)), int(m.group(2))
            anio = int(m.group(3) or ahora.year)
            if anio < 100:
                anio += 2000
            try:
                fecha_base = ahora.replace(year=anio, month=mes, day=dia)
            except ValueError:
                return None

    # 4) Días relativos por nombre
    if fecha_base is None:
        # "mañana" es el día siguiente Y también un periodo del día. En "mañana
        # por la mañana a las 7" aparecen las dos: se quitan las que son periodo
        # y si aún queda alguna, esa es el día. (La detección de AM/PM sigue
        # usando el texto completo.)
        sin_periodo = re.sub(r"(de|por)\s+la\s+manana", " ", t)
        if "pasado manana" in t:
            fecha_base = ahora + timedelta(days=2)
        elif re.search(r"\bmanana\b", sin_periodo):
            fecha_base = ahora + timedelta(days=1)
        elif "hoy" in t or "esta noche" in t or "esta tarde" in t:
            fecha_base = ahora
        else:
            for nombre, idx in DIAS.items():
                if re.search(rf"\b{nombre}\b", t):
                    delta = (idx - ahora.weekday()) % 7
                    # "el viernes" dicho un viernes = el que viene, salvo que
                    # la hora indicada aún no haya pasado hoy.
                    if delta == 0:
                        if hora and (hora[0], hora[1]) > (ahora.hour, ahora.minute):
                            pass
                        else:
                            delta = 7
                    if re.search(rf"proximo\s+{nombre}|{nombre}\s+que\s+viene", t):
                        delta += 7 if delta < 7 else 0
                    fecha_base = ahora + timedelta(days=delta)
                    break

    # 5) Solo hora, sin día: hoy si aún no ha pasado; si no, mañana.
    if fecha_base is None:
        if hora is None:
            return None
        candidato = ahora.replace(hour=hora[0], minute=hora[1], second=0, microsecond=0)
        return candidato if candidato > ahora else candidato + timedelta(days=1)

    h, mi = hora if hora else HORA_POR_DEFECTO
    return fecha_base.replace(hour=h, minute=mi, second=0, microsecond=0)
