"""Router de intención — decidir primero, actuar después.

Por qué existe. Hasta ahora se le pasaban las herramientas al modelo y él
decidía sobre la marcha, mientras además redactaba la respuesta. Un 3b hace mal
varias cosas a la vez: medido, devolvía «cuandos» que `fechas.py` no sabía leer
('in 10 minutes' en inglés, 'unos minutos', 'el minuto siguiente'), llamaba a
`buscar_web` para saludar, o no llamaba a nada cuando tocaba.

Aquí se parte en llamadas pequeñas con **un solo trabajo cada una**:

    mensaje -> clasificar (0.8s, ~5 tokens) -> extraer datos (1.7s) -> actuar

Medido sobre qwen2.5:3b: la clasificación acierta 90% y la extracción 20/20,
frente a los fallos de fecha del modo anterior. Y sale casi gratis en tiempo
porque clasificar genera una palabra, no un párrafo.

Además **ahorra tokens**: como la intención ya está decidida, la llamada final
que redacta la respuesta va sin `tools`, y se quitan ~300 tokens de esquemas
JSON de cada petición. En un contexto de 4096 eso es espacio real.

Es deliberadamente tonto y plano: no hay supervisor, ni registro de agentes, ni
abstracciones. Eso es la Fase 6 (ver AGENTS.md) y todavía no toca. Esto se borra
de un tirón poniendo SHANA_ROUTER=0.
"""
import asyncio
import json
import logging

import httpx

from . import config

log = logging.getLogger("shana.router")

# Intenciones. Deliberadamente pocas y muy separadas entre sí: cuantas más
# opciones parecidas se le den a un modelo pequeño, más se equivoca.
NADA = "NADA"
BUSCAR = "BUSCAR"
RECORDAR = "RECORDAR"
ANOTAR = "ANOTAR"
NOTAS = "NOTAS"

_VALIDAS = (BUSCAR, RECORDAR, ANOTAR, NOTAS, NADA)

# Si el modelo tarda más que esto, se sigue sin router en vez de dejar al usuario
# esperando. Clasificar tarda ~0.8s; 20s es un fallo, no una lentitud.
TIMEOUT_S = 20

# La distinción difícil es RECORDAR contra ANOTAR, porque en español «recuerda
# que...» sirve para las dos cosas. Se resuelve con ejemplos contrastados y no
# con más reglas: medido, el 3b sigue mucho mejor un ejemplo que una definición.
_PROMPT_CLASIFICAR = """Clasifica el mensaje del usuario en una acción:

BUSCAR - pide información actual de internet (noticias, resultados, precios, versiones)
RECORDAR - quiere que le AVISES en un momento futuro, o que le AGENDES algo
ANOTAR - quiere que GUARDES un dato para consultarlo luego; no hay que avisarle
NOTAS - pregunta por algo que él guardó antes
NADA - saludos, charla, preguntas sobre sí mismo y conocimiento general

RECORDAR o ANOTAR se decide por si pide un aviso o guardar un dato:
"recuérdame llamar a mi madre el viernes a las 6" -> RECORDAR (quiere que suene)
"avísame en 10 minutos" -> RECORDAR
"agenda una reunión con Víctor el jueves a las 5" -> RECORDAR
"tengo junta el miércoles a las 11, agéndalo" -> RECORDAR
"ponme el dentista en el calendario el martes" -> RECORDAR
"recuerda que Melanie cumple el 27 de febrero" -> ANOTAR (es un dato)
"guarda que el wifi es TALLER2024" -> ANOTAR
"agrega una nota de que el coche es un Iveco" -> ANOTAR
"ten en cuenta que mi jefe se llama Ramón" -> ANOTAR
"¿qué anoté sobre el wifi?" -> NOTAS
"explícame qué es una lista en Python" -> NADA

Responde SOLO con una palabra: BUSCAR, RECORDAR, ANOTAR, NOTAS o NADA."""

# Los prompts de extracción usan un **ejemplo real** en vez de describir los
# campos. Describiéndolos, el modelo copiaba la descripción dentro del JSON
# ("texto": "qué recordarle, en segunda persona"): 60% de acierto. Con ejemplo,
# 100%. Si tocas estos prompts, vuelve a medirlos.
_PROMPT_RECORDATORIO = """Extrae los datos de un recordatorio y devuelve SOLO un JSON.

Ejemplo:
Usuario: "recuérdame comprar pan mañana a las 8"
Respuesta: {"texto": "Comprar pan", "cuando": "mañana a las 8"}

En "cuando" copia las palabras del usuario tal cual, en español, sin traducir ni
reformular: si dijo "en 10 minutos" escribe "en 10 minutos", nunca "in 10 minutes"
ni "unos minutos". No calcules fechas ni horas."""

_PROMPT_NOTA = """Extrae la nota que el usuario quiere guardar y devuelve SOLO un JSON.

Ejemplo:
Usuario: "anota que el wifi del taller es TALLER2024"
Respuesta: {"titulo": "Wifi del taller", "texto": "El wifi del taller es TALLER2024"}

En "texto" guarda el dato completo, sin resumirlo ni quitarle detalles (números,
nombres, contraseñas). Quita solo la orden ("anota", "apunta").
En "titulo" pon un nombre corto, de 2 a 5 palabras, que diga de qué trata."""

_PROMPT_BUSQUEDA = """Extrae qué hay que buscar en internet y devuelve SOLO un JSON.

Ejemplo:
Usuario: "busca quién ganó el mundial de 2026"
Respuesta: {"consulta": "quién ganó el mundial de fútbol 2026"}"""


async def _llamar(sistema: str, mensaje: str, json_salida: bool, num_predict: int) -> str:
    payload = {
        "model": config.SHANA_MODEL,
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": mensaje},
        ],
        "stream": False,
        "keep_alive": -1,
        # temperature 0: clasificar y extraer no son tareas creativas, y así el
        # mismo mensaje da siempre el mismo resultado (se puede reproducir un fallo).
        "options": {"temperature": 0, "num_predict": num_predict},
    }
    if json_salida:
        payload["format"] = "json"  # Ollama fuerza JSON válido por gramática.
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as c:
        r = await c.post(f"{config.OLLAMA_URL}/api/chat", json=payload)
        r.raise_for_status()
        return r.json()["message"]["content"]


async def clasificar(mensaje: str) -> str:
    """Devuelve una de las intenciones. NADA ante cualquier duda."""
    salida = (await _llamar(_PROMPT_CLASIFICAR, mensaje, False, 8)).strip().upper()
    # Se acepta que la envuelva en texto, pero si aparece más de una etiqueta no
    # se ha decidido: se trata como NADA y responde con normalidad.
    encontradas = [i for i in _VALIDAS if i in salida]
    if len(encontradas) == 1:
        return encontradas[0]
    log.info("Clasificación ambigua (%r) -> NADA", salida[:40])
    return NADA


async def _extraer(sistema: str, mensaje: str) -> dict:
    crudo = await _llamar(sistema, mensaje, True, 200)
    try:
        datos = json.loads(crudo)
    except json.JSONDecodeError:
        log.warning("Extracción no devolvió JSON: %r", crudo[:120])
        return {}
    return datos if isinstance(datos, dict) else {}


async def planificar(mensaje: str) -> dict | None:
    """Decide qué hacer con el mensaje.

    Devuelve None si no hay que ejecutar nada (charla normal), o
    {"herramienta": str, "args": dict} listo para `ollama_client.ejecutar`.
    """
    if not mensaje.strip():
        return None

    try:
        intencion = await clasificar(mensaje)
    except (httpx.HTTPError, asyncio.TimeoutError, KeyError) as exc:
        # Sin router se sigue conversando: es una mejora, no un requisito.
        log.warning("El router no pudo clasificar (%s); se responde sin él", exc)
        return None

    log.info("Intención: %s", intencion)
    if intencion == NADA:
        return None

    try:
        if intencion == RECORDAR:
            datos = await _extraer(_PROMPT_RECORDATORIO, mensaje)
            return {"herramienta": "crear_recordatorio", "args": {
                "texto": datos.get("texto", ""), "cuando": datos.get("cuando", "")}}

        if intencion == ANOTAR:
            datos = await _extraer(_PROMPT_NOTA, mensaje)
            # Si la extracción se queda en blanco se guarda el mensaje entero:
            # perder una nota que el usuario dictó es peor que guardarla con la
            # orden delante.
            return {"herramienta": "crear_nota",
                    "args": {"texto": datos.get("texto") or mensaje,
                             "titulo": datos.get("titulo") or ""}}

        if intencion == BUSCAR:
            datos = await _extraer(_PROMPT_BUSQUEDA, mensaje)
            return {"herramienta": "buscar_web",
                    "args": {"consulta": datos.get("consulta") or mensaje}}

        if intencion == NOTAS:
            # Consultar notas no necesita una segunda llamada: la búsqueda de
            # texto completo se apaña con el mensaje tal cual, y así se ahorra
            # ~1.7s y una llamada al modelo.
            return {"herramienta": "buscar_notas", "args": {"consulta": mensaje}}
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        log.warning("El router no pudo extraer datos (%s); se responde sin él", exc)
        return None

    return None
