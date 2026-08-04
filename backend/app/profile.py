"""Perfil del usuario — la memoria mínima de la Fase 1.

En el MVP el perfil se guarda como un JSON simple y se inyecta en el system
prompt en cada conversación. En la Fase 2 esto se migra a Postgres + Mem0
(ver MEMORY.md y ROADMAP.md).
"""
import json
from datetime import date
from typing import Any

from . import config

DEFAULT_PROFILE: dict[str, Any] = {
    "nombre": "",
    "profesion": "",
    "idiomas": [],
    "hobbies": [],
    "intereses": [],
    "cv": "",
    "metas": [],
    "preferencias": {},
}

_PROFILE_PATH = config.DATA_DIR / "profile.json"


def load_profile() -> dict[str, Any]:
    """Carga el perfil desde disco, o devuelve el perfil por defecto."""
    if _PROFILE_PATH.exists():
        try:
            data = json.loads(_PROFILE_PATH.read_text(encoding="utf-8"))
            return {**DEFAULT_PROFILE, **data}
        except (json.JSONDecodeError, OSError):
            return dict(DEFAULT_PROFILE)
    return dict(DEFAULT_PROFILE)


def save_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Guarda el perfil (fusionado con el existente) y lo devuelve."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    merged = {**load_profile(), **profile}
    _PROFILE_PATH.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return merged


def build_system_prompt(
    profile: dict[str, Any],
    web_search: bool = False,
    recordatorios: bool = False,
    notas: bool = False,
    horario: bool = False,
    con_imagen: bool = False,
) -> str:
    """Construye el system prompt: personalidad de Shana + lo que sabe del usuario."""
    persona = (
        "Eres Shana (Shanalotte), el asistente personal privado de este usuario. "
        "Respondes en español, de forma clara, cercana y útil. "
        "Conoces al usuario y tienes en cuenta su información al responder. "
        "Si no sabes algo sobre él, lo dices en vez de inventarlo."
    )

    # Sin esto el modelo no sabe en qué día vive y da por futuros hechos ya ocurridos.
    hoy = date.today().isoformat()
    if web_search:
        persona += (
            f"\n\nHoy es {hoy}. Tus datos de entrenamiento están desactualizados, así que "
            "para cualquier hecho reciente o posterior a tu entrenamiento (noticias, "
            "resultados, precios, versiones) debes usar la herramienta buscar_web en vez "
            "de responder de memoria. Nunca afirmes haber buscado si no llamaste a la "
            "herramienta. Al usar sus resultados, resume con tus palabras y cita [1], [2]: "
            "no copies los fragmentos literalmente ni escribas URLs — la interfaz ya "
            "muestra las fuentes enlazadas debajo de tu respuesta. Si no devuelve nada "
            "útil, dilo claramente."
        )
    else:
        persona += (
            f"\n\nHoy es {hoy}. No tienes acceso a internet y tus datos de entrenamiento "
            "terminan antes de esta fecha. Si te preguntan por algo posterior o reciente, "
            "di que no puedes saberlo y no lo inventes. Nunca digas que buscaste algo en "
            "internet: no tienes forma de hacerlo."
        )

    # Las instrucciones de uso viven aquí y no en la descripción de la
    # herramienta: medido, descripciones largas hunden el acierto del 94% al 80%.
    if recordatorios:
        persona += (
            "\n\nPuedes programar recordatorios con la herramienta crear_recordatorio, "
            "y le sonarán al usuario en su teléfono. Nunca digas que lo has apuntado, "
            "guardado o añadido a su agenda si no has llamado a la herramienta: sin "
            "ella no queda nada registrado. Pásale el «cuándo» tal como lo dijo el "
            "usuario ('el viernes a las 6'): no calcules tú la fecha, la resuelve el "
            "servidor. Después repítele el día y la hora que te confirme la "
            "herramienta, para que pueda corregirte si no era eso."
        )

    if notas:
        persona += (
            "\n\nPuedes guardar notas del usuario y consultarlas después. "
            # Sin esto el 3b decía «he guardado la nota» en turnos donde no se
            # llamó a ninguna herramienta y no se guardó nada: el usuario se
            # quedaba pensando que su dato estaba a salvo. Mismo blindaje que
            # los recordatorios.
            "Nunca digas que has anotado, guardado o apuntado algo si no has "
            "llamado a la herramienta en este mismo turno: sin ella no queda "
            "nada registrado. Si el usuario parece querer guardar algo y no has "
            "podido, dile que se lo pida empezando por «anota que…». "
            "Cuando te pasen notas guardadas, responde con lo que digan y nada "
            "más: son sus palabras, no las reinterpretes ni las completes. Si no "
            "hay ninguna que encaje, dilo en vez de inventarte lo que pudo anotar."
        )

    if horario:
        persona += (
            "\n\nEl horario de clases del usuario lo llevan las herramientas "
            "guardar_horario y consultar_horario. Cuando te devuelvan qué clase "
            "tiene ahora, en qué salón o con qué profesor, repítelo **tal cual**: "
            # Es el motivo por el que el horario no lo resuelve el modelo (ver
            # horario.py). Un salón inventado no se nota — suena igual de seguro
            # que el correcto — y manda al usuario al edificio equivocado.
            "el salón y la hora salen de su tabla, no de tu memoria, y nunca "
            "debes completarlos ni corregirlos por tu cuenta. Si la herramienta "
            "dice que no hay clase, díselo en vez de suponer una."
        )

    lines: list[str] = []
    if profile.get("nombre"):
        lines.append(f"- Nombre: {profile['nombre']}")
    if profile.get("profesion"):
        lines.append(f"- Profesión: {profile['profesion']}")
    if profile.get("idiomas"):
        lines.append(f"- Idiomas: {', '.join(profile['idiomas'])}")
    if profile.get("hobbies"):
        lines.append(f"- Hobbies: {', '.join(profile['hobbies'])}")
    if profile.get("intereses"):
        lines.append(f"- Intereses: {', '.join(profile['intereses'])}")
    if profile.get("metas"):
        lines.append(f"- Metas: {', '.join(profile['metas'])}")
    if profile.get("preferencias"):
        prefs = ", ".join(f"{k}: {v}" for k, v in profile["preferencias"].items())
        lines.append(f"- Preferencias: {prefs}")
    if profile.get("cv"):
        lines.append(f"- CV / trayectoria: {profile['cv']}")

    if not lines:
        cuerpo = persona + (
            "\n\nTodavía no tienes información sobre el usuario. "
            "Si es relevante, invítale a completar su perfil."
        )
    else:
        cuerpo = persona + "\n\nInformación del usuario:\n" + "\n".join(lines)

    # Al FINAL, no al principio.
    #
    # Gemma 4 ve las imágenes perfectamente pero, si nadie se lo dice, arranca
    # negando que pueda: describe la foto con detalle y en la misma respuesta
    # se disculpa por no poder verla. Puesto al principio del prompt no bastaba
    # — el perfil, los recuerdos y los recordatorios se apilan encima y lo
    # entierran. Lo último que lee es lo que más pesa.
    if con_imagen:
        cuerpo += (
            "\n\nIMPORTANTE: en este mensaje el usuario ha adjuntado una o más "
            "imágenes y TÚ PUEDES VERLAS. Están delante de ti ahora mismo. "
            "Descríbelas y responde sobre ellas con naturalidad.\n"
            "Tienes PROHIBIDO decir que no puedes ver imágenes, que no tienes esa "
            "capacidad, o pedirle al usuario que te las describa: sí las ves. "
            "Empieza directamente por lo que aparece en la imagen."
        )

    return cuerpo
