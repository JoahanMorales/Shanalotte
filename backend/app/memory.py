"""Memoria real (Fase 2) — Mem0 sobre Qdrant + Ollama local.

Va detrás de la interfaz `MemoryProvider` que describe `memory/README.md`: el
resto del backend llama a `search()` y `remember()` y no sabe que hay Mem0
debajo. Cambiar de proveedor es reimplementar este módulo.

Diferencia con el perfil (Fase 1): el perfil es lo que tú escribes a mano;
esto es lo que Shana **extrae sola** de la conversación y recupera cuando
vuelve a ser relevante.
"""
import asyncio
import logging
import os

# Mem0 activa telemetría a PostHog por defecto y la decide al importar el
# módulo, así que esto tiene que ir ANTES del import. Manda versión de cliente,
# de Python, SO y procesador: no son tus recuerdos, pero es tráfico saliente y
# este proyecto promete que nada sale del dispositivo (ver SECURITY.md).
os.environ.setdefault("MEM0_TELEMETRY", "False")

from . import config  # noqa: E402

log = logging.getLogger("shana.memory")

_memory = None
_init_failed = False

# Instrucciones extra para la extracción (Mem0 las añade a su prompt base).
#
# Dos motivos: (1) Mem0 extrae en inglés por defecto, y esos recuerdos acaban
# inyectados en un system prompt español — el modelo empezaba a mezclar idiomas
# ("tu dog es de esta raza"); (2) guardaba ruido del tipo "Assistant noted
# that...", que no es un hecho sobre el usuario. Ver MEMORY.md: guardar todo no
# es recordar.
EXTRACTION_RULES = """
Reglas adicionales obligatorias:
- Escribe SIEMPRE los hechos en español, aunque la conversación mezcle idiomas.
- Guarda solo hechos sobre el USUARIO: quién es, qué tiene, qué prefiere, qué le
  pasa, qué planea. Nunca guardes lo que dijo o hizo el asistente.
- Ignora cortesías, saludos, y preguntas de conocimiento general que no revelen
  nada personal. Si el turno no aporta nada duradero, devuelve una lista vacía.
- Un hecho por entrada, corto y autocontenido, sin pronombres ambiguos.
- Empieza cada hecho con "El usuario". Nunca uses su nombre propio ni posesivos
  en inglés: se escribe "El usuario tiene un perro", no "Joahan's perro".
- Extrae TODOS los hechos personales del turno, no solo el primero: si menciona
  varias cosas distintas, cada una es una entrada.
- Si un hecho ya está en la lista de recuerdos existentes, NO lo vuelvas a
  añadir ni lo reformules; solo añade lo que sea información nueva.
- NUNCA guardes recordatorios, citas ni cosas programadas ("ha programado un
  recordatorio para...", "tiene que hacer X el viernes"). Eso lo gestiona otro
  sistema. Guarda solo hechos duraderos sobre la persona.
"""


def _build():
    """Construye el cliente Mem0. Se llama tarde, no al importar."""
    from mem0 import Memory

    return Memory.from_config({
        # La extracción de recuerdos usa el mismo modelo local que ya está
        # cargado en la GPU: no se paga una segunda carga.
        #
        # OJO: eso solo es cierto si Mem0 pide el MISMO contexto que el resto
        # de Shana. Mem0 llama a Ollama por su cuenta y no expone num_ctx, así
        # que usa el default del servidor — por eso se fija OLLAMA_CONTEXT_LENGTH
        # en infrastructure/ollama-shana.conf. Sin eso Mem0 pedía 4096 mientras
        # el chat pedía 8192, y Ollama recargaba el modelo entero en cada
        # mensaje que tocara la memoria: 58s por respuesta, medido.
        "llm": {
            "provider": "ollama",
            "config": {
                "model": config.SHANA_MODEL,
                "ollama_base_url": config.OLLAMA_URL,
                "temperature": 0.1,
            },
        },
        "embedder": {
            "provider": "ollama",
            "config": {
                "model": config.EMBED_MODEL,
                "ollama_base_url": config.OLLAMA_URL,
                # nomic-embed-text son 768 dims (medido, no asumido). Mem0 pone
                # 512 por defecto y Qdrant crearía la colección con el tamaño
                # equivocado.
                "embedding_dims": config.EMBED_DIMS,
            },
        },
        "vector_store": {
            "provider": "qdrant",
            "config": {
                "url": config.QDRANT_URL,
                "collection_name": "shana_memoria",
                "embedding_model_dims": config.EMBED_DIMS,
            },
        },
    })


def _sin_razonamiento_en_mem0() -> None:
    """Evita que Gemma razone en las llamadas que hace Mem0.

    Mem0 arma el payload de Ollama a mano y nunca manda `think`, así que un
    modelo con razonamiento integrado piensa en cada extracción de recuerdos.
    Medido en la Jetson: las respuestas de Shana alternaban entre 3s y 30s
    según si esa petición tocaba la memoria o no.

    Mem0 tampoco deja pasar parámetros extra —`generate_response` ignora sus
    kwargs al construir el payload—, así que se envuelve el cliente de Ollama.
    Se hace aquí y no parcheando el venv para que sobreviva a un reinstall.

    Solo afecta a Mem0: Shana habla con Ollama por httpx, no por esta librería.
    """
    try:
        from ollama import Client
    except ImportError:
        return

    if getattr(Client.chat, "_shana_envuelto", False):
        return

    original = Client.chat

    def chat(self, *args, **kwargs):
        # setdefault y no asignación directa: si algún día Mem0 empieza a
        # mandar `think`, mandará el suyo y esto no se entromete.
        kwargs.setdefault("think", False)
        return original(self, *args, **kwargs)

    chat._shana_envuelto = True
    Client.chat = chat


def _client():
    """Devuelve el cliente Mem0, o None si no se puede (Qdrant caído, etc.).

    La memoria es una mejora, no un requisito: si falla, Shana debe seguir
    conversando. Se recuerda el fallo para no reintentar en cada mensaje.
    """
    global _memory, _init_failed
    if _memory is not None or _init_failed:
        return _memory
    try:
        _sin_razonamiento_en_mem0()
        _memory = _build()
        log.info("Memoria Mem0 lista (Qdrant en %s)", config.QDRANT_URL)
    except Exception as exc:
        _init_failed = True
        log.warning("Memoria desactivada, no se pudo iniciar Mem0: %s", exc)
    return _memory


async def search(user_id: str, query: str, limit: int = 5) -> list[str]:
    """Devuelve recuerdos relevantes para la consulta. Nunca lanza."""
    client = _client()
    if client is None:
        return []
    try:
        # Mem0 2.x: el usuario va en `filters`, no como argumento suelto, y el
        # tope es `top_k` (no `limit`). Ambas cosas cambiaron respecto a 1.x.
        raw = await asyncio.to_thread(
            client.search,
            query=query,
            filters={"user_id": user_id},
            top_k=limit,
        )
    except Exception as exc:
        log.warning("Fallo al buscar recuerdos: %s", exc)
        return []

    # Mem0 ha cambiado de forma entre versiones: a veces lista, a veces
    # {"results": [...]}. Se aceptan ambas.
    items = raw.get("results", []) if isinstance(raw, dict) else (raw or [])
    out = []
    for item in items:
        text = item.get("memory") if isinstance(item, dict) else str(item)
        if text:
            out.append(text)
    return out


async def remember(user_id: str, messages: list[dict]) -> None:
    """Extrae y guarda lo que valga la pena del turno. Nunca lanza.

    Mem0 hace llamadas extra al LLM para decidir qué merece recordarse, así que
    esto compite por la GPU con el chat. Se llama en segundo plano, después de
    haber respondido — nunca dentro del camino de la respuesta.
    """
    client = _client()
    if client is None:
        return
    try:
        await asyncio.to_thread(
            client.add, messages, user_id=user_id, prompt=EXTRACTION_RULES
        )
    except Exception as exc:
        log.warning("Fallo al guardar recuerdos: %s", exc)


async def listar(user_id: str, limit: int = 200) -> list[dict]:
    """Todos los recuerdos, con su id, para poder revisarlos y borrarlos.

    Hace falta porque la extracción se equivoca: el 3b mezcla atributos entre
    hechos y ha llegado a guardar "revisar su horno Claude" a partir de
    "revisar mi claude". Sin una forma de ver y borrar, esos errores se quedan
    para siempre contaminando cada respuesta.
    """
    client = _client()
    if client is None:
        return []
    try:
        raw = await asyncio.to_thread(
            client.get_all, filters={"user_id": user_id}, limit=limit
        )
    except Exception as exc:
        log.warning("Fallo al listar recuerdos: %s", exc)
        return []
    items = raw.get("results", []) if isinstance(raw, dict) else (raw or [])
    return [
        {"id": i.get("id"), "texto": i.get("memory"), "creado_en": i.get("created_at")}
        for i in items
        if isinstance(i, dict)
    ]


async def borrar(memoria_id: str) -> bool:
    client = _client()
    if client is None:
        return False
    try:
        await asyncio.to_thread(client.delete, memory_id=memoria_id)
        return True
    except Exception as exc:
        log.warning("Fallo al borrar el recuerdo %s: %s", memoria_id, exc)
        return False


def format_for_prompt(memories: list[str]) -> str:
    """Convierte los recuerdos en un bloque para el system prompt."""
    if not memories:
        return ""
    lines = "\n".join(f"- {m}" for m in memories)
    return (
        "\n\nRecuerdas esto de conversaciones anteriores con el usuario:\n"
        f"{lines}\n"
        "Úsalo solo si viene a cuento. Si contradice lo que te acaba de decir, "
        "gana lo que acaba de decir."
    )
