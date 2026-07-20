# Shanalotte (Shana)

**Tu asistente personal de IA privado, con memoria permanente, que se ejecuta en tu propio hardware.**

Shanalotte no es otro chatbot. Es una capa de inteligencia personal que te conoce (tu nombre, tus hobbies, tu CV, tus metas), recuerda lo importante a lo largo del tiempo, procesa tus documentos y reuniones, y te acompaña desde el teléfono o la web — todo corriendo en tu propia **NVIDIA Jetson Orin Nano Super** como servidor.

> Estado del proyecto: **Fase 1 validada.** Shana ya chatea desde una web/PWA usando un modelo local (`qwen2.5:3b` en la GPU de la Jetson) e **inyecta tu perfil** para conocerte. En curso: acceso móvil (Tailscale), auto-arranque (systemd) y Fase 2 (memoria real). Ver `ROADMAP.md` y `RUNBOOK.md`.

---

## La idea en una frase

El modelo de lenguaje es solo un componente reemplazable. El valor real está en la **memoria**, el **conocimiento** y la **integración** alrededor de él. Shana está diseñada memoria-primero, privacidad-primero.

## Qué quiero que haga (MVP)

Esto es lo primero que se va a construir, en este orden:

1. **Que me conozca.** Le doy mi perfil (nombre, hobbies, CV, metas) y siempre lo tiene en cuenta.
2. **Que le hable desde el teléfono.** Web app (PWA) accesible de forma segura desde el celular, con chat y voz.
3. **Que grabe y resuma reuniones** (estilo Granola): grabar → transcribir → resumen + tareas + decisiones.
4. **Que se alimente de mis documentos** y responda usando mi información privada (RAG).
5. **Que corra en mi Jetson** como servidor, con los datos siempre en mi poder.

Lo grande (sistema multiagente, marketplace, multiusuario) es el *destino*, no el primer paso. Ver `ROADMAP.md`.

## Índice de documentación

| Documento | Contenido |
|-----------|-----------|
| `VISION.md` | Por qué existe Shana, filosofía y principios. |
| `ARCHITECTURE.md` | Cómo se construye: stack, capa de proveedores, infraestructura (OpenShip + Jetson). |
| `MEMORY.md` | Los dos sistemas centrales: **Memoria** ("¿quién eres?") y **Conocimiento** ("¿qué sabes?"). |
| `AGENTS.md` | Diseño del sistema multiagente (objetivo post-MVP). |
| `SECURITY.md` | Privacidad, permisos, secretos, defensa contra prompt injection. |
| `ROADMAP.md` | Plan realista por fases, del MVP a la plataforma. |
| `RUNBOOK.md` | Operación en la Jetson: comandos, modelos y solución de problemas de memoria. |
| `CLAUDE.md` | Guía para instancias de Claude Code trabajando en el repo. |

## Stack objetivo (resumen)

- **Backend:** Python + FastAPI.
- **Modelo (local-first):** Ollama con un modelo pequeño cuantizado (Qwen / Llama 3.2 3–4B).
- **Datos:** PostgreSQL (estructurado), Redis (cache/colas), Qdrant (vectores), almacenamiento de archivos.
- **Memoria:** Mem0 (fase 2). **Conocimiento/RAG:** propio ligero o AnythingLLM.
- **Voz:** Whisper / faster-whisper (STT), Piper (TTS).
- **Infraestructura / despliegue:** [OpenShip](https://github.com/oblien/openship) sobre la Jetson (plan B: Docker Compose).
- **Acceso remoto seguro:** Tailscale o Cloudflare Tunnel.

## Cómo correr (MVP)

Ollama corre **nativo** en la Jetson (usa la GPU); el backend en un venv. Detalle y solución
de problemas de memoria en **`RUNBOOK.md`**.

```bash
# 1) Modelo (una vez): Ollama nativo + modelo pequeño
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:3b

# 2) Backend
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
SHANA_MODEL=qwen2.5:3b .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Abre **http://localhost:8000** (o la IP de la Jetson vía Tailscale desde el teléfono).
Toca 👤 para llenar tu perfil; Shana lo usará en cada respuesta.
Para que arranque solo: `sudo bash infrastructure/setup-backend-service.sh`.

Estructura del código:

```
backend/    FastAPI: chat en streaming + perfil (sirve el frontend)
frontend/   PWA de chat (sin build, HTML/CSS/JS)
providers/ memory/ knowledge/ infrastructure/   placeholders (ver su README)
docker-compose.yml   Ollama + backend + Postgres + Redis
```

## Nota

Estos documentos son la planeación inicial, no una regla fija. A medida que el proyecto avance se editan para no perder el hilo. La documentación se escribe en **español**.
