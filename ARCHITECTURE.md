# Arquitectura — Shanalotte

Shana es una **plataforma modular**, no una app monolítica. Cada capacidad es un módulo independiente que puede evolucionar, reemplazarse o escalar por separado. Debe permitir ejecución local, en servidor propio, en la nube o híbrida.

## Principios arquitectónicos

1. **Modularidad.** Ningún módulo depende de una implementación concreta. Núcleo: `Memory · Knowledge · Agents · LLM Providers · Voice · Tools · Auth · API · Clients`.
2. **Basada en proveedores.** El núcleo no habla con un servicio concreto, sino con una **interfaz**. Cambiar de proveedor no debería requerir cambiar código.
3. **Pragmatismo primero (regla del MVP).** La abstracción total es la meta, no el arranque. Se empieza con **un** proveedor local hardcodeado (Ollama) y la interfaz se extrae al añadir el segundo. No construir capas de abstracción con una sola implementación detrás.

## Vista general

```
Clientes (Web/PWA, Desktop, Móvil, Extensión)
        │
    API Layer  (FastAPI: REST + WebSockets, auth)
        │
   Shanalotte Core
        │
 ┌──────┬────────┬──────────┬───────┐
Memory  Agents  Knowledge   Tools
 (Mem0) (motor)  (RAG)       (MCP)
        │
   LLM Providers  (Ollama local / OpenAI / Claude / Gemini)
```

Ciclo de una petición: **interpretar intención → consultar memoria → consultar conocimiento → seleccionar herramientas/agentes → ejecutar → validar → responder → aprender.**

## Backend

- **Lenguaje:** Python. **Framework:** FastAPI (REST + WebSockets).
- Responsabilidades: autenticación, API, comunicación entre módulos, gestión de usuarios, ejecución de agentes, gestión de memoria.

## Infraestructura y despliegue

**Hardware objetivo inicial:** NVIDIA Jetson Orin Nano Super — servidor personal, inferencia local, memoria y backend.

> **Restricción clave:** 8GB de RAM compartida CPU+GPU (**memoria unificada**). **No caben** todos los servicios a la vez con un modelo útil. Se corren los mínimos por fase (ver `ROADMAP.md`). Un modelo 3–4B Q4 ya ocupa buena parte de la memoria.

### Memoria y swap

La Jetson usa memoria **unificada**: CPU y GPU comparten los 8GB. La inferencia de Ollama/llama.cpp corre en la **GPU (CUDA)**, y **la GPU no puede usar swap** — solo lo usan los procesos de CPU.

Implicaciones:
- **El modelo debe caber en RAM.** El swap **no** permite cargar un modelo más grande en la GPU; si no cabe, falla o cae a CPU (lentísimo) y hace *thrashing*. Regla firme: modelo **3–4B en Q4**.
- **El swap sí sirve como red de seguridad** contra el OOM killer: evita que Linux mate Postgres/Redis/backend o un `docker build` pesado cuando la RAM se agota. Es un airbag, no un motor.

Configuración recomendada (swap en el NVMe):
- Swapfile de ~16–32GB en el NVMe (`/etc/fstab` para que persista tras reiniciar).
- `vm.swappiness=10` (en `/etc/sysctl.conf`) para swapear solo cuando de verdad hace falta.
- La Jetson ya trae **zram** (swap comprimido en RAM) por JetPack; el swap en disco lo complementa.

### Capa de despliegue: OpenShip

[OpenShip](https://github.com/oblien/openship) es una plataforma de despliegue self-hosted (PaaS) con push-to-deploy. Se usa como **capa de infraestructura** sobre la Jetson, aportando:

- contenedores y CI/CD (deploy con `git push`, sin YAML manual),
- bases de datos gestionadas (**Postgres, Redis**), storage, workers, WebSockets,
- **SSL** automático (Let's Encrypt), backups programados, dominios,
- **MCP** integrado para agentes de IA (útil para la Fase 6).

**Hallazgos de la investigación (jul 2026):**

- **Requisitos oficiales:** mínimo 2 cores / **2GB RAM** / 20GB disco / Ubuntu 22.04+; recomendado 4+ cores / **4+GB RAM** / 50GB SSD / Ubuntu 24.04. Corre **5 contenedores** (Postgres, Redis, api `:4000`, dashboard `:3001`, web/marketing).
- **ARM64/Jetson:** **sin soporte oficial ni probado** — no hay documentación ni issues sobre ARM/Jetson/Raspberry. Pero las apps (api/dashboard/web) se **compilan localmente** desde Dockerfiles (base `oven/bun`, Debian; Postgres/Redis son alpine multi-arch), sin pasos amd64-específicos → **debería compilar en arm64**. Riesgo: alguna dependencia nativa del monorepo (ej. `packages/db/drizzle`) que no compile.
- **Madurez:** proyecto **muy nuevo (v0.1.x, docs work-in-progress)** — riesgo de depender de él como infra central.
- **Encaje en 8GB:** recomiendan ~4GB solo para OpenShip → deja ~4GB para Ollama (3–4B ≈ 3–4GB) + FastAPI + Qdrant. **Muy apretado.** Además, un PaaS con CI/CD y dominios es probablemente **sobredimensionado** para un solo asistente en un solo nodo.

**Decisión tomada:** el MVP usa **Docker Compose** (más ligero y predecible); OpenShip queda **aparcado** para cuando haya más RAM/multi-nodo o se quiera el flujo push-to-deploy (su MCP integrado es útil en Fase 6). Si algún día se retoma: `git clone` + `docker compose up -d` (build local arm64), vigilando RAM y el build de `packages/db`.

### Acceso remoto seguro

Para hablarle desde el teléfono: **Tailscale** (VPN de malla) o **Cloudflare Tunnel**. Nunca exponer la Jetson directa a internet sin túnel/TLS.

## Almacenamiento de datos

| Servicio | Rol | Alternativas |
|----------|-----|--------------|
| **PostgreSQL** | Datos estructurados: usuarios, config, permisos, agentes, conversaciones, metadatos. | MySQL, SQLite (para arrancar) |
| **Redis** | Datos temporales: sesiones, cache, colas, tareas. | Valkey |
| **Qdrant** | Memoria vectorial: embeddings, conocimiento, recuerdos semánticos. | Chroma, Weaviate, Milvus, pgvector |
| **Storage (S3-compat)** | Archivos: PDFs, imágenes, audios, grabaciones. | MinIO, S3, GCS |

> En el MVP se puede arrancar con **SQLite** y sin Qdrant; los servicios pesados entran cuando su fase los necesita.

## Capa de proveedores (Providers)

Los providers abstraen servicios externos para que Shana sea independiente de cualquier empresa. La pregunta no es *"¿qué API usa esto?"* sino *"¿qué capacidad necesito?"*.

Interfaces conceptuales:

```python
class LLMProvider:      # generate(), stream(), embed(), available_models()
class MemoryProvider:   # remember(), search(), update(), forget()
class VectorProvider:   # insert(), search(), delete()
class KnowledgeProvider:# ingest(), search(), summarize()
class STTProvider:      # transcribe(audio)
class TTSProvider:      # speak(text)
class StorageProvider:  # upload(), download(), delete()
```

Proveedores previstos por capacidad:

- **LLM — local (prioridad):** Ollama (Qwen, Llama, Gemma, Mistral, DeepSeek), llama.cpp, vLLM (servidores GPU), LM Studio. **Cloud (opt-in):** OpenAI, Anthropic Claude, Gemini, Groq.
- **Memoria:** Mem0 (inicial). Alt: Letta, Zep, propio.
- **Vector DB:** Qdrant (inicial). Alt: Chroma, Weaviate, Milvus, pgvector.
- **Conocimiento/RAG:** AnythingLLM (referencia) o propio ligero. Alt: LlamaIndex, LangChain, Haystack.
- **STT:** Whisper / faster-whisper / whisper.cpp. Cloud: Deepgram, AssemblyAI.
- **TTS:** Piper, Kokoro, XTTS. Cloud: ElevenLabs, OpenAI TTS.
- **Storage:** MinIO / S3-compatible.

Configuración por archivo (meta, fase 8):

```yaml
llm:       { provider: ollama, model: qwen2.5:3b }
memory:    { provider: mem0 }
vector:    { provider: qdrant }
knowledge: { provider: anythingllm }
```

## Voz

- **STT:** Whisper / faster-whisper / whisper.cpp (local).
- **TTS:** Piper / Kokoro / XTTS (local).
- Flujo: `Audio → STT → Texto → Agente → Respuesta (→ TTS)`.

## Clientes

- **Web/PWA (prioridad):** chat, documentos, memoria, config. Instalable en el teléfono.
- **Desktop (Tauri/Electron):** comandos globales, micrófono, captura de pantalla.
- **Móvil:** primero PWA; nativo mucho después.
- **Extensión de navegador:** contexto de páginas, resúmenes, guardar conocimiento.

## Sistemas centrales (detalle en otros docs)

- **Memoria y Conocimiento** → `MEMORY.md`
- **Agentes y MCP** → `AGENTS.md`
- **Seguridad y privacidad** → `SECURITY.md`

## Escalabilidad futura

De una Jetson personal a un cluster distribuido (servidores de IA, de memoria, bases distribuidas, balanceadores) **sin cambiar la experiencia del usuario**. Kubernetes/K3s solo cuando se supere el nodo único.
