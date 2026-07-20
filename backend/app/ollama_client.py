"""Cliente mínimo para hablar con Ollama (modelo local)."""
import json
from collections.abc import AsyncIterator

import httpx

from . import config


async def stream_chat(messages: list[dict]) -> AsyncIterator[str]:
    """Envía mensajes a Ollama y va devolviendo el texto de la respuesta token a token.

    `messages` es una lista de {"role": "system"|"user"|"assistant", "content": str}.
    """
    # keep_alive=-1: el modelo queda cargado en la GPU indefinidamente. En la Jetson
    # (8GB, memoria fragmentada) recargar un modelo grande falla por OOM, así que evitamos
    # que se descargue. Ver RUNBOOK.md.
    payload = {
        "model": config.SHANA_MODEL,
        "messages": messages,
        "stream": True,
        "keep_alive": -1,
    }

    async with httpx.AsyncClient(timeout=None) as client:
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
                token = chunk.get("message", {}).get("content", "")
                if token:
                    yield token
                if chunk.get("done"):
                    break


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
