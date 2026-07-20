"""Cliente mínimo para hablar con Ollama (modelo local)."""
import json
from collections.abc import AsyncIterator

import httpx

from . import config, websearch

# Herramienta que se le ofrece al modelo. Ollama pasa `tools` al modelo y qwen2.5
# decide solo si la llama. Ver ROADMAP.md › Fase 6 y websearch.py.
BUSCAR_WEB = {
    "type": "function",
    "function": {
        "name": "buscar_web",
        "description": (
            "Busca información actual en internet. Úsala siempre que la pregunta "
            "dependa de hechos recientes o posteriores a tu entrenamiento: noticias, "
            "resultados deportivos, precios, versiones de software, quién ganó algo, "
            "qué pasó en una fecha. No respondas de memoria en esos casos."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "consulta": {
                    "type": "string",
                    "description": "Qué buscar, en lenguaje natural (ej. 'quién ganó el mundial 2026').",
                }
            },
            "required": ["consulta"],
        },
    },
}

# Cuántas veces se le deja pedir herramientas antes de obligarlo a responder.
# Con un 3b conviene ser estricto: si no le sirvió una búsqueda, encadenar más
# sólo llena el contexto de 4096 tokens y empeora la respuesta.
MAX_TOOL_ROUNDS = 2


async def _stream_round(
    client: httpx.AsyncClient, messages: list[dict], tools: list[dict] | None
) -> AsyncIterator[tuple[str, object]]:
    """Una llamada a /api/chat. Emite ("texto", token) y ("tool_call", llamada)."""
    # keep_alive=-1: el modelo queda cargado en la GPU indefinidamente. En la Jetson
    # (8GB, memoria fragmentada) recargar un modelo grande falla por OOM, así que evitamos
    # que se descargue. Ver RUNBOOK.md.
    payload: dict = {
        "model": config.SHANA_MODEL,
        "messages": messages,
        "stream": True,
        "keep_alive": -1,
    }
    if tools:
        payload["tools"] = tools

    async with client.stream(
        "POST", f"{config.OLLAMA_URL}/api/chat", json=payload
    ) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = chunk.get("message", {})
            token = message.get("content", "")
            if token:
                yield "texto", token
            for call in message.get("tool_calls") or []:
                yield "tool_call", call
            if chunk.get("done"):
                break


def _tool_query(call: dict) -> str:
    """Saca la consulta de una llamada a herramienta, tolerando formatos raros."""
    args = call.get("function", {}).get("arguments", {})
    if isinstance(args, str):
        # Algunos modelos devuelven los argumentos como JSON en texto.
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return args.strip()
    if isinstance(args, dict):
        return str(args.get("consulta") or args.get("query") or "").strip()
    return ""


async def stream_chat(
    messages: list[dict], allow_tools: bool = False
) -> AsyncIterator[dict]:
    """Envía mensajes a Ollama y emite **eventos tipados** de la respuesta.

    `messages` es una lista de {"role": "system"|"user"|"assistant", "content": str}.
    Si `allow_tools`, el modelo puede pedir `buscar_web`; se ejecuta la búsqueda,
    se le devuelve el resultado y se vuelve a llamar para que redacte la respuesta.

    Eventos emitidos (la interfaz los consume como NDJSON, ver main.py):
      {"type": "token",       "text": str}        fragmento de la respuesta
      {"type": "tool_start",  "query": str}       empezó una búsqueda web
      {"type": "tool_result", "sources": [...]}   fuentes encontradas

    Van tipados a propósito: incrustar marcadores dentro del texto obligaría a la
    interfaz a adivinar con regex qué es contenido y qué es señal, y se rompería
    en cuanto el modelo escribiera algo parecido al marcador.
    """
    conversation = list(messages)

    async with httpx.AsyncClient(timeout=None) as client:
        for round_number in range(MAX_TOOL_ROUNDS + 1):
            # En la última vuelta se retiran las herramientas: así se garantiza que
            # el modelo produzca una respuesta en vez de pedir otra búsqueda.
            tools = [BUSCAR_WEB] if allow_tools and round_number < MAX_TOOL_ROUNDS else None

            pending: list[dict] = []
            async for kind, item in _stream_round(client, conversation, tools):
                if kind == "texto":
                    yield {"type": "token", "text": item}
                else:
                    pending.append(item)  # type: ignore[arg-type]

            if not pending:
                return

            conversation.append({"role": "assistant", "content": "", "tool_calls": pending})
            for call in pending:
                query = _tool_query(call)
                if not query:
                    conversation.append({
                        "role": "tool",
                        "name": "buscar_web",
                        "content": "La herramienta se llamó sin consulta. Pídele al usuario que aclare.",
                    })
                    continue

                yield {"type": "tool_start", "query": query}
                result, sources = await websearch.run(query)
                yield {"type": "tool_result", "sources": sources}
                conversation.append(
                    {"role": "tool", "name": "buscar_web", "content": result}
                )


async def warmup() -> None:
    """Precarga el modelo en la GPU y lo fija (keep_alive=-1). Best-effort."""
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            await client.post(
                f"{config.OLLAMA_URL}/api/generate",
                json={
                    "model": config.SHANA_MODEL,
                    "prompt": "ok",
                    "stream": False,
                    "keep_alive": -1,
                },
            )
    except httpx.HTTPError:
        pass


async def is_ready() -> bool:
    """Comprueba si Ollama responde (para el health check)."""
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{config.OLLAMA_URL}/api/tags")
            return r.status_code == 200
    except httpx.HTTPError:
        return False
