"""Cliente mínimo para hablar con Ollama (modelo local)."""
import json
from collections.abc import AsyncIterator

import httpx

from . import config


async def stream_chat(messages: list[dict]) -> AsyncIterator[str]:
    """Envía mensajes a Ollama y va devolviendo el texto de la respuesta token a token.

    `messages` es una lista de {"role": "system"|"user"|"assistant", "content": str}.
    """
    payload = {"model": config.SHANA_MODEL, "messages": messages, "stream": True}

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


async def is_ready() -> bool:
    """Comprueba si Ollama responde (para el health check)."""
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{config.OLLAMA_URL}/api/tags")
            return r.status_code == 200
    except httpx.HTTPError:
        return False
