"""Configuración del backend, leída de variables de entorno."""
import os
from pathlib import Path


# El .env vive en la raíz del repo, pero el servicio corre desde backend/, así
# que hay que apuntarlo a mano: `load_dotenv()` a secas busca en el directorio
# actual y no lo encontraba. Sin esto, el .env solo lo leía docker-compose y
# cualquier secreto puesto ahí se ignoraba en silencio — que es justo lo que
# pasó con la API key de ElevenLabs.
#
# override=False a propósito: lo que ponga el unit de systemd (Environment=)
# gana sobre el archivo. La configuración explícita del servicio manda.
try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
except ImportError:  # sin python-dotenv se sigue con las vars del entorno
    pass


# URL del servicio Ollama (modelo local). En compose: http://ollama:11434.
OLLAMA_URL: str = os.getenv("OLLAMA_URL", "http://localhost:11434")

# Modelo por defecto. Pequeño y cuantizado para caber en la Jetson (8GB).
SHANA_MODEL: str = os.getenv("SHANA_MODEL", "qwen2.5:3b")

# Los modelos con razonamiento integrado (Gemma 4) piensan antes de contestar,
# aunque la tarea sea devolver una palabra. Medido en la Jetson con gemma4:e2b
# clasificando una intención del router:
#
#     razonando   9.8s · 247 tokens
#     think=false 1.3s ·   3 tokens   (misma respuesta correcta)
#
# El razonamiento no mejoró ninguna clasificación y multiplica el tiempo por
# siete, así que va apagado. Ollama ignora el campo en modelos que no razonan,
# así que dejarlo puesto no rompe nada con qwen.
PENSAR: bool = os.getenv("SHANA_PENSAR", "0").lower() not in ("0", "false", "no")

# Tamaño de contexto. Ollama usa 4096 por defecto; Gemma 4 aguanta mucho más y
# 8192 da aire al historial sin costar memoria apreciable (el KV cache va en
# q8_0 por OLLAMA_KV_CACHE_TYPE).
#
# No subirlo a la ligera. Medido en la Jetson, cargando el modelo con la page
# cache llena: 8192 carga 2 de cada 3 intentos y 16384 falla siempre. No es el
# tamaño del contexto en sí — es que cudaMalloc no fuerza el reclaim de la page
# cache y necesita memoria realmente libre. Por eso el modelo se precarga al
# arrancar el servicio, cuando la memoria todavía está limpia (ver el
# ExecStartPre en infrastructure/shana-gemma4.conf).
#
# IMPORTANTE: este valor tiene que coincidir con el de la precarga. Ollama
# indexa el modelo cargado por (modelo, contexto): si no coinciden, lo recarga
# entero en la primera petición y ahí es cuando revienta.
NUM_CTX: int = int(os.getenv("SHANA_NUM_CTX", "8192"))

# Dónde se guarda el perfil del usuario (Fase 1 de memoria).
DATA_DIR: Path = Path(os.getenv("SHANA_DATA_DIR", "./data"))

# --- Memoria (Fase 2): Mem0 + Qdrant + embeddings locales ---

# Se apaga con SHANA_MEMORY=0. Si Qdrant no responde, la memoria se desactiva
# sola y el chat sigue funcionando (ver memory.py).
MEMORY: bool = os.getenv("SHANA_MEMORY", "1").lower() not in ("0", "false", "no")

QDRANT_URL: str = os.getenv("QDRANT_URL", "http://localhost:6333")

EMBED_MODEL: str = os.getenv("SHANA_EMBED_MODEL", "nomic-embed-text")

# 768 para nomic-embed-text, medido contra Ollama. Si cambias de modelo de
# embeddings tienes que cambiar esto Y borrar la colección de Qdrant: la
# dimensión se fija al crearla.
EMBED_DIMS: int = int(os.getenv("SHANA_EMBED_DIMS", "768"))

# Identificador del dueño de los recuerdos. Hoy hay un solo usuario; cuando
# haya varios, esto sale de la sesión.
MEMORY_USER_ID: str = os.getenv("SHANA_USER_ID", "joahan")

# --- Recordatorios y notificaciones push ---

RECORDATORIOS: bool = os.getenv("SHANA_RECORDATORIOS", "1").lower() not in ("0", "false", "no")

# --- Notas y router de intención ---

NOTAS: bool = os.getenv("SHANA_NOTAS", "1").lower() not in ("0", "false", "no")

# Horario de clases (ver horario.py). Mismo patrón que las demás: apagarlo quita
# las herramientas del chat, pero /api/horario sigue existiendo para la interfaz.
HORARIO: bool = os.getenv("SHANA_HORARIO", "1").lower() not in ("0", "false", "no")

# Router: clasifica la intención en una llamada aparte antes de responder, en vez
# de darle las herramientas al modelo y que decida sobre la marcha (ver router.py).
# Cuesta ~0.8s por mensaje y a cambio quita ~300 tokens de esquemas de la llamada
# final. Con SHANA_ROUTER=0 se vuelve al modo `tools`, que sigue funcionando.
ROUTER: bool = os.getenv("SHANA_ROUTER", "1").lower() not in ("0", "false", "no")

# Contacto del claim `sub` de VAPID. Apple valida el formato y devuelve
# 403 BadJwtToken si el dominio no es real: `mailto:shana@localhost` se
# rechazaba. Acepta un mailto: o un https:// completo; si se pone algo sin
# esquema se asume mailto:. No hace falta que sea una dirección tuya real —
# el servicio push solo comprueba que sea un URI válido.
PUSH_CONTACTO: str = os.getenv("SHANA_PUSH_CONTACTO", "mailto:shana@example.com")

# Token que protege `POST /api/notificar`, la puerta para que otros programas del
# tailnet manden un aviso al teléfono (ver infrastructure/vigilante-sonido/). Si
# se deja vacío se genera uno solo y se guarda en data/aviso_token.txt.
AVISO_TOKEN: str = os.getenv("SHANA_AVISO_TOKEN", "")

# Búsqueda web (herramienta `buscar_web`). Buscar saca la consulta del dispositivo
# — es modo Híbrido, no Local (ver SECURITY.md). Poner SHANA_WEB_SEARCH=0 para
# volver al modo estrictamente local, donde Shana admite lo que no sabe.
WEB_SEARCH: bool = os.getenv("SHANA_WEB_SEARCH", "1").lower() not in ("0", "false", "no")

# Directorio del frontend estático. Por defecto, ../frontend respecto al repo.
_default_frontend = Path(__file__).resolve().parent.parent.parent / "frontend"
FRONTEND_DIR: Path = Path(os.getenv("FRONTEND_DIR", str(_default_frontend)))


# --- Voz: escuchar (Whisper local) y hablar (ElevenLabs) ---

# whisper.cpp compilado para CPU. Se lanza como proceso al llegar un audio y
# muere al terminar, así que no ocupa RAM el resto del tiempo — que en esta
# Jetson, con el modelo de chat en 4 GB, es la única forma viable.
_WHISPER_DIR = os.getenv("SHANA_WHISPER_DIR", "/home/joahan/Proyectos/whisper.cpp")
WHISPER_BIN: str = os.getenv("SHANA_WHISPER_BIN", f"{_WHISPER_DIR}/build/bin/whisper-cli")

# Medido en esta máquina transcribiendo 10s de audio con 6 hilos:
#     ggml-base.bin  (148 MB) -> 1.7s
#     ggml-small.bin (465 MB) -> 5.4s
# `base` mantiene el turno de voz en ~8s; `small` lo sube a ~12s. Se deja base
# por defecto y small a un cambio de variable, porque en español base confunde
# más y puede compensar la espera segun el uso.
WHISPER_MODELO: str = os.getenv("SHANA_WHISPER_MODELO", f"{_WHISPER_DIR}/models/ggml-base.bin")
WHISPER_IDIOMA: str = os.getenv("SHANA_WHISPER_IDIOMA", "es")
WHISPER_HILOS: int = int(os.getenv("SHANA_WHISPER_HILOS", "6"))
WHISPER_TIMEOUT_S: float = float(os.getenv("SHANA_WHISPER_TIMEOUT", "120"))

# ElevenLabs. Sin key, Shana simplemente no habla y todo lo demas sigue igual.
# OJO: esto es modo Hibrido (ver SECURITY.md) — el texto de la respuesta sale
# del dispositivo. La transcripcion en cambio es 100% local.
ELEVENLABS_API_KEY: str = os.getenv("ELEVENLABS_API_KEY", "")
ELEVENLABS_VOICE_ID: str = os.getenv("ELEVENLABS_VOICE_ID", "")
ELEVENLABS_MODELO: str = os.getenv("ELEVENLABS_MODELO", "eleven_multilingual_v2")
ELEVENLABS_TIMEOUT_S: float = float(os.getenv("ELEVENLABS_TIMEOUT", "60"))
# Los creditos se gastan por caracter: un tope evita que una respuesta larga se
# lleve un pellizco grande de la cuota en un solo mensaje.
ELEVENLABS_MAX_CARACTERES: int = int(os.getenv("ELEVENLABS_MAX_CARACTERES", "1200"))
