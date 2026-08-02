"""Voz: transcribir lo que dice el usuario y hacer hablar a Shana.

Dos mitades independientes, y cada una se puede apagar por su cuenta:

  ESCUCHAR — whisper.cpp en CPU, local. Se lanza como proceso al llegar un
             audio y muere al terminar: cero RAM permanente. En una Jetson
             donde el modelo de chat ya ocupa 4 GB, tener otro residente no
             era opción.

  HABLAR   — ElevenLabs, en la nube. Esto es modo **Híbrido** (ver
             SECURITY.md): el texto de la respuesta sale del dispositivo.
             Apagado por defecto; se enciende poniendo la API key.

Por qué whisper.cpp en CPU y no en GPU: `cudaMalloc` en Jetson no reclama la
page cache y falla si no hay memoria realmente libre. Meter Whisper en la GPU
competiría con el modelo de chat justo en el momento peor. Los 6 núcleos están
ociosos y transcriben 10s de audio en 1.7s con el modelo `base`.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import tempfile
from pathlib import Path

import httpx

from . import config

log = logging.getLogger("shana.voz")

# Límite del audio que se acepta. Una nota de voz larga tarda una eternidad en
# transcribirse y además llena el contexto del modelo.
MAX_SEGUNDOS = 120
MAX_BYTES = 16 * 1024 * 1024


class VozError(RuntimeError):
    """Falló transcribir o sintetizar. El chat debe seguir funcionando."""


# ── Escuchar ────────────────────────────────────────────────────────────────


def transcripcion_disponible() -> bool:
    return bool(config.WHISPER_BIN and os.path.exists(config.WHISPER_BIN)
                and os.path.exists(config.WHISPER_MODELO))


async def transcribir(audio_wav_b64: str) -> str:
    """WAV 16 kHz mono en base64 -> texto.

    El navegador manda WAV ya remuestreado (ver frontend/app.js). Se hace ahí y
    no aquí a propósito: convertir en el servidor exigiría ffmpeg, que no está
    instalado y necesitaría sudo. El navegador ya trae el decodificador.
    """
    if not transcripcion_disponible():
        raise VozError("whisper.cpp no está disponible en este servidor")

    try:
        crudo = base64.b64decode(audio_wav_b64, validate=True)
    except Exception as exc:
        raise VozError(f"audio no es base64 válido: {exc}") from exc

    if not crudo:
        raise VozError("audio vacío")
    if len(crudo) > MAX_BYTES:
        raise VozError("audio demasiado grande")

    # NamedTemporaryFile con delete=False: whisper-cli abre el archivo por su
    # cuenta, así que tiene que existir en disco mientras corre.
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    try:
        tmp.write(crudo)
        tmp.close()

        proc = await asyncio.create_subprocess_exec(
            config.WHISPER_BIN,
            "-m", config.WHISPER_MODELO,
            "-f", tmp.name,
            "-l", config.WHISPER_IDIOMA,
            "-nt",              # sin marcas de tiempo, solo el texto
            "-t", str(config.WHISPER_HILOS),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            salida, err = await asyncio.wait_for(
                proc.communicate(), timeout=config.WHISPER_TIMEOUT_S
            )
        except asyncio.TimeoutError:
            proc.kill()
            raise VozError("la transcripción tardó demasiado")

        if proc.returncode != 0:
            log.warning("whisper falló (%s): %s", proc.returncode, err.decode()[:200])
            raise VozError("no se pudo transcribir el audio")

        texto = salida.decode("utf-8", "replace").strip()
        return _limpiar(texto)
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


_MARCADOR = re.compile(r"[\[(][^\])]*[\])]")


def _limpiar(texto: str) -> str:
    """Quita los marcadores de no-habla que inventa Whisper.

    Ante silencio o ruido, Whisper no devuelve vacío: devuelve "[Música]",
    "(claro)", "[BLANK_AUDIO]" y cosas así. Pasárselas a Shana como si el
    usuario las hubiera dicho la hace responder a algo que nadie dijo.

    Solo se descarta si el mensaje entero son marcadores: dentro de una frase
    real pueden ser parte de lo que se dijo.
    """
    if not texto:
        return ""
    if not _MARCADOR.sub("", texto).strip():
        return ""
    return texto


# ── Hablar ──────────────────────────────────────────────────────────────────


def voz_disponible() -> bool:
    """Hay key y hay una voz elegida (del catálogo o del .env)."""
    return bool(config.ELEVENLABS_API_KEY and voice_id_activa())


async def sintetizar(texto: str) -> bytes:
    """Texto -> mp3 con la voz configurada en ElevenLabs.

    Devuelve los bytes del audio. Quien llame decide si lo sirve o lo descarta:
    que Shana no pueda hablar nunca debe impedir que responda por escrito.
    """
    vid = voice_id_activa()
    if not config.ELEVENLABS_API_KEY or not vid:
        raise VozError("ElevenLabs no está configurado")

    texto = texto.strip()
    if not texto:
        raise VozError("nada que decir")
    # Los créditos se gastan por carácter. Cortar aquí evita que una respuesta
    # larguísima se lleve media cuota en un solo mensaje.
    texto = texto[: config.ELEVENLABS_MAX_CARACTERES]

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{vid}"
    try:
        async with httpx.AsyncClient(timeout=config.ELEVENLABS_TIMEOUT_S) as c:
            r = await c.post(
                url,
                headers={"xi-api-key": config.ELEVENLABS_API_KEY,
                         "accept": "audio/mpeg"},
                json={"text": texto,
                      "model_id": config.ELEVENLABS_MODELO,
                      "voice_settings": {"stability": 0.5,
                                         "similarity_boost": 0.75}},
            )
            if r.status_code != 200:
                # El cuerpo del error de ElevenLabs dice si es cuota agotada,
                # voz inexistente o key inválida. Vale la pena verlo en el log.
                log.warning("ElevenLabs %s: %s", r.status_code, r.text[:200])
                raise VozError(f"ElevenLabs respondió {r.status_code}")
            return r.content
    except httpx.HTTPError as exc:
        raise VozError(f"no se pudo hablar con ElevenLabs: {exc}") from exc


async def voces_disponibles() -> list[dict]:
    """Lista las voces de la cuenta. Para elegir voice_id sin salir de aquí."""
    if not config.ELEVENLABS_API_KEY:
        raise VozError("falta ELEVENLABS_API_KEY")
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get("https://api.elevenlabs.io/v1/voices",
                        headers={"xi-api-key": config.ELEVENLABS_API_KEY})
        r.raise_for_status()
        return [{"voice_id": v["voice_id"], "nombre": v.get("name", "")}
                for v in r.json().get("voices", [])]


# ── Catálogo de voces ───────────────────────────────────────────────────────
#
# La API key vive en el .env porque es un secreto. Los voice_id no lo son, así
# que se guardan aquí y se administran desde la interfaz: añadir una voz nueva
# es pegar su id y ponerle un nombre, sin tocar archivos ni reiniciar nada.

_VOCES_PATH: Path = config.DATA_DIR / "voces.json"


def _leer_catalogo() -> dict:
    if _VOCES_PATH.exists():
        try:
            d = json.loads(_VOCES_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return {"voces": d.get("voces", []), "activa": d.get("activa", "")}
        except (json.JSONDecodeError, OSError):
            pass
    return {"voces": [], "activa": ""}


def _guardar_catalogo(cat: dict) -> None:
    _VOCES_PATH.parent.mkdir(parents=True, exist_ok=True)
    _VOCES_PATH.write_text(
        json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def listar_voces() -> dict:
    """Voces guardadas y cuál está activa."""
    return _leer_catalogo()


def agregar_voz(nombre: str, voice_id: str) -> dict:
    nombre, voice_id = nombre.strip(), voice_id.strip()
    if not nombre or not voice_id:
        raise VozError("hacen falta nombre y voice_id")

    cat = _leer_catalogo()
    # Actualizar en vez de duplicar si el id ya estaba: así renombrar una voz
    # es volver a añadirla con otro nombre.
    for v in cat["voces"]:
        if v["voice_id"] == voice_id:
            v["nombre"] = nombre
            break
    else:
        cat["voces"].append({"nombre": nombre, "voice_id": voice_id})

    # La primera voz que se añade queda activa: si no, se guarda una voz y
    # Shana sigue muda sin explicación.
    if not cat["activa"]:
        cat["activa"] = voice_id
    _guardar_catalogo(cat)
    return cat


def borrar_voz(voice_id: str) -> dict:
    cat = _leer_catalogo()
    cat["voces"] = [v for v in cat["voces"] if v["voice_id"] != voice_id]
    if cat["activa"] == voice_id:
        cat["activa"] = cat["voces"][0]["voice_id"] if cat["voces"] else ""
    _guardar_catalogo(cat)
    return cat


def activar_voz(voice_id: str) -> dict:
    cat = _leer_catalogo()
    if voice_id and not any(v["voice_id"] == voice_id for v in cat["voces"]):
        raise VozError("esa voz no está en el catálogo")
    cat["activa"] = voice_id
    _guardar_catalogo(cat)
    return cat


def voice_id_activa() -> str:
    """La voz elegida en la interfaz; si no hay, la del .env como respaldo."""
    return _leer_catalogo()["activa"] or config.ELEVENLABS_VOICE_ID
