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
import re
import secrets
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (config, db, horario, imagenes, memory, notes, ollama_client,
               profile, push, reminders, router, voz)

# Los logs de la app se emiten a INFO. Por defecto el logger raíz está en
# WARNING y no se veía nada de lo que hacen la memoria, los recordatorios ni el
# push — justo lo que hace falta para saber por qué algo no sonó.
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("shana").setLevel(logging.INFO)
log = logging.getLogger("shana.main")

app = FastAPI(title="Shanalotte", version="0.1.0")

# CORS abierto en desarrollo (el frontend puede servirse aparte).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# Frases con las que el modelo afirma haber actuado. En pretérito y en primera
# persona a propósito: «te lo recordaré» o «puedo agendarlo» son promesas o
# ofertas, no afirmaciones de haberlo hecho, y marcarlas daría falsos avisos en
# conversación normal.
_AFIRMA_ACCION = re.compile(
    r"\b("
    r"(?:he|ya he|lo he|la he|te lo he)\s+(?:guardad|anotad|apuntad|agendad|program|añadid|registrad)"
    r"|(?:queda|ha quedado|está|ha sido)\s+(?:guardad|anotad|apuntad|agendad|program|registrad)"
    r"|(?:lo|la)\s+(?:he\s+)?(?:guardé|anoté|apunté|agendé|programé|añadí|registré)"
    # También en tercera persona: el 3b se refiere a sí mismo como «tu asistente
    # guardó este evento». Es la misma afirmación con otro sujeto.
    r"|\b(?:guardé|anoté|apunté|agendé|programé|añadí|registré"
    r"|guardó|anotó|apuntó|agendó|programó|añadió|registró)\b"
    r"|(?:guardado|anotado|apuntado|agendado|programado|registrado)\s+(?:con éxito|correctamente)"
    r"|se\s+(?:ha\s+)?(?:guardado|anotado|apuntado|agendado|programado|registrado)"
    r")",
    re.IGNORECASE,
)


def _dice_que_actuo(texto: str) -> bool:
    return bool(_AFIRMA_ACCION.search(texto or ""))


def herramientas_activas(hay_imagenes: bool = False) -> list[str]:
    """Qué herramientas puede usar este turno, según lo que esté encendido.

    Esta lista es también el **filtro del router**: `planificar()` devuelve un
    plan y solo se ejecuta si su herramienta está aquí. Por eso olvidarse de
    añadir una no da error — el plan se descarta en silencio y el modelo se
    queda redactando una respuesta sobre algo que nunca ocurrió. Pasó con el
    horario: `router.py` llevaba semanas devolviendo `guardar_horario` y aquí
    no estaba, así que las clases no se guardaban nunca desde el chat y solo la
    red de seguridad de `_dice_que_actuo()` lo delataba. De ahí
    `tests/test_herramientas.py`, que compara esta lista con lo que el router
    puede pedir.

    Con una imagen de por medio no se enruta ni se ofrecen herramientas: la
    intención es "mira esto", que no es ninguna de las del router, y el
    clasificador solo ve el texto — que suele ser un "¿qué es esto?" vacío de
    señal. Va directo al modelo, que es quien puede verla.
    """
    if hay_imagenes:
        return []
    nombres: list[str] = []
    if config.WEB_SEARCH:
        nombres.append("buscar_web")
    if config.RECORDATORIOS:
        nombres.append("crear_recordatorio")
    if config.NOTAS:
        nombres += ["crear_nota", "buscar_notas"]
    if config.HORARIO:
        nombres += ["guardar_horario", "consultar_horario"]
    return nombres


class Message(BaseModel):
    role: str
    content: str
    # Imágenes en base64, sin el prefijo `data:image/...;base64,`. Ollama las
    # acepta en el propio mensaje y Gemma 4 las lee con su proyector de visión
    # (que ya viene cargado: es ~1 GB del proceso).
    #
    # Solo tienen sentido en mensajes del usuario. OJO: si el modelo no fuera
    # multimodal, Ollama las ignoraría **en silencio** y Shana contestaría sobre
    # una foto que no ha visto. `GET /health` publica el modelo en uso;
    # `ollama show <modelo>` es lo que dice si tiene `vision`.
    images: list[str] | None = None
    # Ids de imágenes ya subidas con POST /api/imagenes. Es la vía normal: el
    # navegador las sube al elegirlas, así el historial guarda una URL corta en
    # vez de la foto entera y sobreviven a recargar la página.
    imagen_ids: list[str] | None = None


class ChatRequest(BaseModel):
    messages: list[Message]


@app.on_event("startup")
async def _startup() -> None:
    # Precarga el modelo en segundo plano (no bloquea el arranque del servidor).
    asyncio.create_task(ollama_client.warmup())
    db.inicializar()
    if config.NOTAS:
        notes.rellenar_titulos()
    if config.RECORDATORIOS:
        asyncio.create_task(reminders.bucle())


@app.get("/api/push/clave")
async def push_clave() -> dict[str, str]:
    """Clave pública VAPID que el navegador necesita para suscribirse."""
    return {"clave": push.claves()["publica"]}


@app.post("/api/push/suscribir")
async def push_suscribir(cuerpo: dict[str, Any]) -> dict[str, Any]:
    # `dispositivo` viaja junto a la suscripción pero no forma parte de ella: se
    # saca antes de guardar para que lo que se le pasa a pywebpush siga siendo
    # exactamente el objeto que dio el navegador.
    datos = dict(cuerpo)
    dispositivo = str(datos.pop("dispositivo", "") or "")
    try:
        push.guardar_suscripcion(datos, dispositivo)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Podar después de guardar, nunca antes: la fila que acaba de llegar tiene
    # `vista_en` de hace un instante y así no puede caer en su propia poda.
    push.podar()
    return {"ok": True}


class Notificacion(BaseModel):
    cuerpo: str
    titulo: str = "Shana"
    url: str = "/"


@app.post("/api/notificar")
async def post_notificar(
    aviso: Notificacion, x_shana_token: str = Header(default="")
) -> dict[str, Any]:
    """Manda una notificación al teléfono desde otro programa del tailnet.

    Es la vía para colgar de Shana servicios que solo avisan en local y no
    tienen notificación remota propia. El primer cliente es el vigilante de
    sonido (`infrastructure/vigilante-sonido/`), que corre en otra máquina y
    detecta por el audio los avisos de una app que no expone nada consultable.

    Se llama `notificar` y no `avisos` a propósito — aquí «aviso» ya es un
    peldaño de la escalera de un recordatorio, y son cosas distintas.

    Nada de esto pasa por el modelo ni se memoriza: es transporte puro.
    """
    if not secrets.compare_digest(x_shana_token, push.token_avisos()):
        # 401 escueto: decir en qué falla el token ayuda sobre todo a quien lo
        # está adivinando.
        raise HTTPException(status_code=401, detail="token inválido")
    cuerpo = aviso.cuerpo.strip()
    if not cuerpo:
        raise HTTPException(status_code=400, detail="cuerpo vacío")
    entregadas = await push.notificar(aviso.titulo.strip() or "Shana", cuerpo, aviso.url)
    return {"ok": True, "entregadas": entregadas}


@app.get("/api/recordatorios")
async def get_recordatorios() -> list[dict[str, Any]]:
    return reminders.listar(config.MEMORY_USER_ID)


class RecordatorioEdicion(BaseModel):
    texto: str | None = None
    cuando: str | None = None
    nota_id: int | None = None


class AvisoNuevo(BaseModel):
    cuando: str


@app.get("/api/recordatorios/{grupo}")
async def get_recordatorio(grupo: str) -> dict[str, Any]:
    """El evento con todos sus avisos, uno a uno."""
    ev = reminders.obtener(config.MEMORY_USER_ID, grupo)
    if ev is None:
        raise HTTPException(status_code=404, detail="No existe ese recordatorio.")
    return ev


@app.put("/api/recordatorios/{grupo}")
async def put_recordatorio(grupo: str, cambio: RecordatorioEdicion) -> dict[str, Any]:
    res = reminders.editar(config.MEMORY_USER_ID, grupo, cambio.texto, cambio.cuando)
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["mensaje"])
    if cambio.nota_id is not None:
        reminders.enlazar_nota(config.MEMORY_USER_ID, grupo, cambio.nota_id or None)
        res = {**res, **(reminders.obtener(config.MEMORY_USER_ID, grupo) or {})}
    return res


@app.post("/api/recordatorios/{grupo}/avisos")
async def post_aviso(grupo: str, aviso: AvisoNuevo) -> dict[str, Any]:
    res = reminders.anadir_aviso(config.MEMORY_USER_ID, grupo, aviso.cuando)
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["mensaje"])
    return res


@app.delete("/api/avisos/{aviso_id}")
async def delete_aviso(aviso_id: int) -> dict[str, Any]:
    res = reminders.borrar_aviso(config.MEMORY_USER_ID, aviso_id)
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["mensaje"])
    return res


@app.patch("/api/recordatorios/{grupo}")
async def patch_recordatorio(grupo: str, cambio: dict[str, Any]) -> dict[str, Any]:
    """Activa o silencia un evento entero sin borrarlo."""
    activo = bool(cambio.get("activo", True))
    if not reminders.activar(config.MEMORY_USER_ID, grupo, activo):
        raise HTTPException(status_code=404, detail="No existe ese recordatorio.")
    return {"ok": True, "activo": activo}


@app.delete("/api/recordatorios/{grupo}")
async def delete_recordatorio(grupo: str) -> dict[str, Any]:
    """Cancela un evento con todos sus avisos."""
    quitados = reminders.cancelar(config.MEMORY_USER_ID, grupo)
    if not quitados:
        raise HTTPException(status_code=404, detail="No existe ese recordatorio.")
    return {"ok": True, "avisos_cancelados": quitados}


class NotaEntrada(BaseModel):
    titulo: str = ""
    texto: str


@app.get("/api/horario")
async def get_horario() -> dict[str, Any]:
    """La semana entera más qué toca ahora, que es lo que abre la pestaña."""
    return {"clases": horario.semana(config.MEMORY_USER_ID),
            "ahora": horario.consultar(config.MEMORY_USER_ID)}


@app.post("/api/horario")
async def post_horario(clase: dict[str, Any]) -> dict[str, Any]:
    """Alta o corrección a mano. Es la red de seguridad del parseo del modelo:
    si entendió mal una clase, aquí se arregla sin pelearse con el chat."""
    res = horario.guardar(
        config.MEMORY_USER_ID,
        str(clase.get("materia") or ""), clase.get("dia"),
        str(clase.get("inicio") or ""), str(clase.get("fin") or ""),
        str(clase.get("salon") or ""), str(clase.get("edificio") or ""),
        str(clase.get("profesor") or ""))
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["mensaje"])
    return res


@app.delete("/api/horario/{clase_id}")
async def delete_horario(clase_id: int) -> dict[str, Any]:
    res = horario.borrar(config.MEMORY_USER_ID, clase_id)
    if not res["ok"]:
        raise HTTPException(status_code=404, detail=res["mensaje"])
    return res


@app.get("/api/notas")
async def get_notas(q: str = "") -> list[dict[str, Any]]:
    """Notas del usuario. Con `?q=` busca; sin nada, devuelve todas."""
    if q.strip():
        return notes.buscar(config.MEMORY_USER_ID, q, limite=50)
    return notes.listar(config.MEMORY_USER_ID)


@app.post("/api/notas")
async def post_nota(nota: NotaEntrada) -> dict[str, Any]:
    res = notes.crear(config.MEMORY_USER_ID, nota.texto, nota.titulo)
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["mensaje"])
    return notes.obtener(config.MEMORY_USER_ID, res["id"]) or res


@app.post("/api/notas/reenlazar")
async def post_reenlazar() -> dict[str, Any]:
    """Recalcula los enlaces de todas las notas (incluidos los que deduce Shana)."""
    return {"ok": True, "enlaces": notes.reconstruir_enlaces(config.MEMORY_USER_ID)}


@app.get("/api/notas/grafo")
async def get_grafo() -> dict[str, Any]:
    """Nodos y aristas para la vista de grafo. Antes que /{nota_id}: si no,
    FastAPI intentaría interpretar "grafo" como un id y devolvería un 422."""
    return notes.grafo(config.MEMORY_USER_ID)


class RecordatorioDesdeNota(BaseModel):
    cuando: str
    texto: str = ""


@app.get("/api/notas/{nota_id}")
async def get_nota(nota_id: int) -> dict[str, Any]:
    nota = notes.obtener(config.MEMORY_USER_ID, nota_id)
    if nota is None:
        raise HTTPException(status_code=404, detail="No existe esa nota.")
    # Los recordatorios que nacieron de esta nota, para verlos dentro de ella.
    nota["recordatorios"] = reminders.por_nota(config.MEMORY_USER_ID, nota_id)
    return nota


@app.post("/api/notas/{nota_id}/recordatorio")
async def post_recordatorio_de_nota(
    nota_id: int, datos: RecordatorioDesdeNota
) -> dict[str, Any]:
    """Programa un aviso para una nota, atado a ella."""
    nota = notes.obtener(config.MEMORY_USER_ID, nota_id)
    if nota is None:
        raise HTTPException(status_code=404, detail="No existe esa nota.")
    res = reminders.crear(
        config.MEMORY_USER_ID, datos.texto.strip() or nota["titulo"], datos.cuando, nota_id
    )
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res["mensaje"])
    return res


@app.put("/api/notas/{nota_id}")
async def put_nota(nota_id: int, nota: NotaEntrada) -> dict[str, Any]:
    actualizada = notes.actualizar(
        config.MEMORY_USER_ID, nota_id, nota.titulo, nota.texto
    )
    if actualizada is None:
        raise HTTPException(status_code=404, detail="No existe esa nota.")
    return actualizada


@app.delete("/api/notas/{nota_id}")
async def delete_nota(nota_id: int) -> dict[str, Any]:
    if not notes.borrar(config.MEMORY_USER_ID, nota_id):
        raise HTTPException(status_code=404, detail="No existe esa nota.")
    return {"ok": True}


@app.get("/api/memoria")
async def get_memoria() -> list[dict[str, Any]]:
    return await memory.listar(config.MEMORY_USER_ID)


@app.delete("/api/memoria/{memoria_id}")
async def delete_memoria(memoria_id: str) -> dict[str, Any]:
    if not await memory.borrar(memoria_id):
        raise HTTPException(status_code=404, detail="No se pudo borrar ese recuerdo.")
    return {"ok": True}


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
    # Memoria (Fase 2): se recupera lo relevante para *este* mensaje y se añade
    # al system prompt. El perfil es lo que el usuario escribió a mano; esto es
    # lo que Shana ha ido aprendiendo sola.
    turno = []
    for m in req.messages:
        msg: dict = {"role": m.role, "content": m.content}
        fotos = list(m.images or [])
        for ident in (m.imagen_ids or []):
            try:
                fotos.append(imagenes.como_base64(ident))
            except imagenes.ImagenError as exc:
                # Una imagen que ya no está no debe tumbar el mensaje entero.
                log.warning("imagen %s no disponible: %s", ident, exc)
        if fotos:
            msg["images"] = fotos
        turno.append(msg)
    hay_imagenes = any(m.get("images") for m in turno)

    system_prompt = profile.build_system_prompt(
        profile.load_profile(),
        web_search=config.WEB_SEARCH,
        recordatorios=config.RECORDATORIOS,
        notas=config.NOTAS,
        horario=config.HORARIO,
        con_imagen=hay_imagenes,
    )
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

    herramientas = herramientas_activas(hay_imagenes)

    async def event_stream():
        def encode(event: dict) -> str:
            return json.dumps(event, ensure_ascii=False) + "\n"

        respuesta = []
        # Si en el turno actuó una herramienta, NO se memoriza. La memoria sirve
        # para saber quién es el usuario, y lo que dice una herramienta no lo
        # dijo él: salió de SQLite o de la web. Memorizarlo duplicaba las notas y
        # los recordatorios en Mem0 con las horas corrompidas ("revisar su horno
        # Claude"), y encima gastaba llamadas al LLM en segundo plano.
        uso_herramienta = False
        try:
            # Router (ver router.py): se decide la acción *antes* de responder.
            # Si decide algo, se ejecuta aquí y la llamada final va sin `tools`
            # — el modelo solo tiene que redactar, que es lo que hace bien.
            plan = None
            if config.ROUTER and ultimo_usuario:
                plan = await router.planificar(ultimo_usuario)

            mensajes_modelo = messages
            # Si el router opinó, se le hace caso también cuando dice «nada»: la
            # llamada final va sin herramientas. Dejárselas «por si acaso» hacía
            # que el modelo buscara en internet en mitad de una charla — medido
            # con «hoy hace mucho calor», que disparó una búsqueda web. Además
            # así se ahorran ~300 tokens de esquemas en cada mensaje.
            usar_tools = [] if (config.ROUTER and ultimo_usuario) else herramientas
            if plan and plan["herramienta"] in herramientas:
                inicio, resultado = await ollama_client.ejecutar(
                    plan["herramienta"], plan["args"],
                    config.MEMORY_USER_ID, ultimo_usuario,
                )
                yield encode(inicio)
                contenido = resultado.pop("contenido", "")
                yield encode(resultado)
                uso_herramienta = True
                # La pareja assistant+tool la arma ollama_client: un mensaje
                # `tool` suelto lo descarta la plantilla de Gemma 4 y el modelo
                # contesta como si la herramienta no hubiera devuelto nada.
                mensajes_modelo = messages + ollama_client.mensajes_de_herramienta(
                    plan["herramienta"], plan["args"], contenido
                )
                usar_tools = []

            async for event in ollama_client.stream_chat(
                mensajes_modelo, herramientas=usar_tools, user_id=config.MEMORY_USER_ID
            ):
                if event.get("type") == "token":
                    respuesta.append(event["text"])
                elif event.get("type") == "tool_start":
                    uso_herramienta = True
                yield encode(event)

            # Ya se los ha dicho: no se repiten en el siguiente turno.
            reminders.marcar_vistos([r["id"] for r in vencidos])

            # Red de seguridad contra respuestas que se inventan haber actuado.
            # Ha pasado dos veces: «he guardado la nota», «ya lo agendé», sin
            # que se llamara a ninguna herramienta y sin quedar nada. Pedírselo
            # por prompt no basta con un modelo de 3B, así que se comprueba
            # aquí, que es determinista: si no actuó ninguna herramienta y aun
            # así dice que sí, se avisa al usuario en vez de dejarle creer que
            # su cosa está a salvo.
            texto_respuesta = "".join(respuesta)
            if not uso_herramienta and _dice_que_actuo(texto_respuesta):
                log.warning("Respuesta afirma haber actuado sin herramienta: %r",
                            texto_respuesta[:120])
                yield encode({
                    "type": "aviso",
                    "message": "Shana ha dicho que lo guardó, pero no se guardó nada. "
                               "Vuelve a pedírselo empezando por «recuérdame…» o «anota que…».",
                })

            # Extraer recuerdos cuesta llamadas extra al LLM y compite por la
            # GPU: se lanza en segundo plano, ya con la respuesta entregada.
            texto = "".join(respuesta).strip()
            if config.MEMORY and ultimo_usuario and texto and not uso_herramienta:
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


class EstaticosRevalidados(StaticFiles):
    """Estáticos que siempre preguntan al servidor antes de reusarse.

    Sin `Cache-Control` el navegador decide solo cuánto tiempo se queda con un
    archivo, y ahí aparece el fallo peor de todos: se queda con el `index.html`
    viejo y se baja el `app.js` nuevo. El JS busca elementos que ese HTML no
    tiene, revienta, y como es un módulo se cae la aplicación **entera** — no
    solo la parte nueva. Pasó, y desde fuera se ve como «no funciona nada».

    `no-cache` no significa «no guardes», significa «pregunta antes de usar».
    Con el ETag que ya se manda, la respuesta normal es un 304 sin cuerpo: por
    Tailscale son unos pocos bytes.
    """

    def file_response(self, *args, **kwargs):
        respuesta = super().file_response(*args, **kwargs)
        respuesta.headers["Cache-Control"] = "no-cache"
        return respuesta


# El frontend estático se monta al final para no tapar las rutas /api.


# ── Imágenes ────────────────────────────────────────────────────────────────


class ImagenNueva(BaseModel):
    datos: str          # base64 sin el prefijo data:
    mime: str = "image/jpeg"


@app.post("/api/imagenes")
async def imagen_subir(req: ImagenNueva) -> dict:
    try:
        return imagenes.guardar(req.datos, req.mime, config.MEMORY_USER_ID)
    except imagenes.ImagenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/imagenes/{ident}")
async def imagen_ver(ident: str) -> Response:
    try:
        crudo, mime = imagenes.leer(ident)
    except imagenes.ImagenError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # Inmutables: el id es un uuid y el contenido nunca cambia, así que el
    # navegador puede quedárselas para siempre y no volver a pedirlas.
    return Response(content=crudo, media_type=mime,
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


# ── Voz ─────────────────────────────────────────────────────────────────────


class AudioRequest(BaseModel):
    # WAV 16 kHz mono en base64, sin el prefijo `data:`. El navegador ya lo
    # remuestrea (frontend/app.js): así el servidor no necesita ffmpeg.
    audio: str


class HablarRequest(BaseModel):
    texto: str


class VozNueva(BaseModel):
    nombre: str
    voice_id: str


@app.get("/api/voz/estado")
async def voz_estado() -> dict:
    """Qué puede hacer esta instalación. La interfaz oculta lo que no hay."""
    cat = voz.listar_voces()
    return {
        "escuchar": voz.transcripcion_disponible(),
        "hablar": voz.voz_disponible(),
        "hay_api_key": bool(config.ELEVENLABS_API_KEY),
        "voces": cat["voces"],
        "activa": cat["activa"],
    }


@app.post("/api/voz/transcribir")
async def voz_transcribir(req: AudioRequest) -> dict:
    try:
        return {"texto": await voz.transcribir(req.audio)}
    except voz.VozError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/voz/hablar")
async def voz_hablar(req: HablarRequest) -> Response:
    try:
        return Response(content=await voz.sintetizar(req.texto),
                        media_type="audio/mpeg")
    except voz.VozError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/voz/catalogo")
async def voz_catalogo() -> dict:
    return voz.listar_voces()


@app.post("/api/voz/catalogo")
async def voz_catalogo_agregar(req: VozNueva) -> dict:
    try:
        return voz.agregar_voz(req.nombre, req.voice_id)
    except voz.VozError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/voz/catalogo/{voice_id}")
async def voz_catalogo_borrar(voice_id: str) -> dict:
    return voz.borrar_voz(voice_id)


@app.post("/api/voz/catalogo/{voice_id}/activar")
async def voz_catalogo_activar(voice_id: str) -> dict:
    try:
        return voz.activar_voz(voice_id)
    except voz.VozError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/voz/elevenlabs")
async def voz_elevenlabs() -> dict:
    """Voces que hay en la cuenta de ElevenLabs, para añadirlas de un clic."""
    try:
        return {"voces": await voz.voces_disponibles()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


if config.FRONTEND_DIR.is_dir():
    app.mount(
        "/", EstaticosRevalidados(directory=str(config.FRONTEND_DIR), html=True), name="frontend"
    )
