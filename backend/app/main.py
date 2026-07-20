"""Shanalotte — backend del MVP (Fase 1).

Expone:
  GET  /health          -> estado del backend y de Ollama
  GET  /api/profile     -> perfil del usuario
  PUT  /api/profile     -> actualiza el perfil
  POST /api/chat        -> chat con Shana (respuesta en streaming)
  /                     -> frontend estático (PWA)
"""
import asyncio
import json
import logging
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, memory, ollama_client, profile, push, reminders

# Los logs de la app se emiten a INFO. Por defecto el logger raíz está en
# WARNING y no se veía nada de lo que hacen la memoria, los recordatorios ni el
# push — justo lo que hace falta para saber por qué algo no sonó.
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("shana").setLevel(logging.INFO)

app = FastAPI(title="Shanalotte", version="0.1.0")

# CORS abierto en desarrollo (el frontend puede servirse aparte).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class Message(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]


@app.on_event("startup")
async def _startup() -> None:
    # Precarga el modelo en segundo plano (no bloquea el arranque del servidor).
    asyncio.create_task(ollama_client.warmup())
    db.inicializar()
    if config.RECORDATORIOS:
        asyncio.create_task(reminders.bucle())


@app.get("/api/push/clave")
async def push_clave() -> dict[str, str]:
    """Clave pública VAPID que el navegador necesita para suscribirse."""
    return {"clave": push.claves()["publica"]}


@app.post("/api/push/suscribir")
async def push_suscribir(sub: dict[str, Any]) -> dict[str, Any]:
    try:
        push.guardar_suscripcion(sub)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@app.get("/api/recordatorios")
async def get_recordatorios() -> list[dict[str, Any]]:
    return reminders.listar(config.MEMORY_USER_ID)


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "model": config.SHANA_MODEL,
        "ollama_ready": await ollama_client.is_ready(),
    }


@app.get("/api/profile")
async def get_profile() -> dict[str, Any]:
    return profile.load_profile()


@app.put("/api/profile")
async def put_profile(update: dict[str, Any]) -> dict[str, Any]:
    return profile.save_profile(update)


@app.post("/api/chat")
async def chat(req: ChatRequest) -> StreamingResponse:
    """Responde en streaming, inyectando el perfil del usuario como system prompt.

    El cuerpo es **NDJSON**: un evento JSON por línea (ver ollama_client.stream_chat).
    Además de los eventos del modelo, aquí se añaden `error` y `done`.
    """
    system_prompt = profile.build_system_prompt(
        profile.load_profile(),
        web_search=config.WEB_SEARCH,
        recordatorios=config.RECORDATORIOS,
    )

    # Memoria (Fase 2): se recupera lo relevante para *este* mensaje y se añade
    # al system prompt. El perfil es lo que el usuario escribió a mano; esto es
    # lo que Shana ha ido aprendiendo sola.
    turno = [{"role": m.role, "content": m.content} for m in req.messages]
    ultimo_usuario = next(
        (m["content"] for m in reversed(turno) if m["role"] == "user"), ""
    )
    if config.MEMORY and ultimo_usuario:
        recuerdos = await memory.search(config.MEMORY_USER_ID, ultimo_usuario)
        system_prompt += memory.format_for_prompt(recuerdos)

    # Red de seguridad de los recordatorios: si el push no llegó (permiso
    # denegado, PWA desinstalada, móvil apagado), al menos se los decimos aquí.
    vencidos: list[dict] = []
    if config.RECORDATORIOS:
        vencidos = reminders.sin_avisar_en_chat(config.MEMORY_USER_ID)
        system_prompt += reminders.formato_para_prompt(vencidos)

    messages = [{"role": "system", "content": system_prompt}] + turno

    herramientas: list[str] = []
    if config.WEB_SEARCH:
        herramientas.append("buscar_web")
    if config.RECORDATORIOS:
        herramientas.append("crear_recordatorio")

    async def event_stream():
        def encode(event: dict) -> str:
            return json.dumps(event, ensure_ascii=False) + "\n"

        respuesta = []
        uso_recordatorio = False
        try:
            async for event in ollama_client.stream_chat(
                messages, herramientas=herramientas, user_id=config.MEMORY_USER_ID
            ):
                if event.get("type") == "token":
                    respuesta.append(event["text"])
                elif event.get("tool") == "crear_recordatorio":
                    uso_recordatorio = True
                yield encode(event)

            # Ya se los ha dicho: no se repiten en el siguiente turno.
            reminders.marcar_vistos([r["id"] for r in vencidos])

            # Extraer recuerdos cuesta llamadas extra al LLM y compite por la
            # GPU: se lanza en segundo plano, ya con la respuesta entregada.
            # Los turnos que programan un recordatorio NO se memorizan: el
            # recordatorio ya vive en SQLite, que es la fuente de verdad.
            # Guardarlo además como recuerdo difuso lo duplicaba, le corrompía la
            # hora, y hacía que al pedir uno nuevo el modelo respondiera que ya
            # estaba puesto y no llamara a la herramienta.
            texto = "".join(respuesta).strip()
            if config.MEMORY and ultimo_usuario and texto and not uso_recordatorio:
                asyncio.create_task(
                    memory.remember(
                        config.MEMORY_USER_ID,
                        [
                            {"role": "user", "content": ultimo_usuario},
                            {"role": "assistant", "content": texto},
                        ],
                    )
                )
        except httpx.HTTPError as exc:
            # El error viaja como evento para que la interfaz lo pinte como aviso
            # y no como si fuera texto dicho por Shana.
            yield encode({
                "type": "error",
                "message": f"No se pudo hablar con el modelo ({type(exc).__name__}). "
                           "Revisa que Ollama esté levantado.",
            })
        yield encode({"type": "done"})

    return StreamingResponse(
        event_stream(), media_type="application/x-ndjson; charset=utf-8"
    )


# El frontend estático se monta al final para no tapar las rutas /api.
if config.FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend")
