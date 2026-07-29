# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Git conventions (repo rule — always applies)

In **this repository**, never attribute yourself (Claude / Claude Code) in any `git commit`, `git push`, `PR`, or `git add`. Concretely:
- **Do not** add a `Co-Authored-By: Claude ...` trailer to commit messages.
- **Do not** add a "🤖 Generated with Claude Code" line to commits or PR bodies.
- **Do not** list Claude as a contributor, co-author, or author anywhere.

This **overrides** the default global instruction to add those trailers. Commits and PRs here are authored solely by the user.

## Project status: Fase 1 validated

Shanalotte has a **working MVP slice**: a FastAPI backend (`backend/`) that streams chat from a local Ollama model (`qwen2.5:3b` on the Jetson GPU) and injects a user profile, plus a no-build PWA chat frontend (`frontend/`) it serves.

**`POST /api/chat` streams NDJSON** — one typed event per line: `{"type":"token"|"tool_start"|"tool_result"|"error"|"done"}`. Do **not** go back to embedding markers in the text stream; the UI must never regex content to find signals. The frontend is vanilla ES modules with an inline SVG icon sprite — **no emojis in the UI**, no build step, no CDN (it must work offline over Tailscale). `frontend/markdown.js` renders model output: it escapes HTML *first*, then applies markdown, and allows only `http/https/mailto` hrefs — model and web-search text is untrusted, per `SECURITY.md`. Keep it that way. Confirmed end-to-end — Shana answers using the profile. `providers/ knowledge/` are placeholders; `memory/` holds the Fase 2 plan (Mem0 + Qdrant); `infrastructure/` has real scripts (swap, systemd service, Tailscale notes). Mobile access (Tailscale) and backend auto-start (systemd) are done. **Web search works**: a single `buscar_web` tool via Ollama tool-calling (`backend/app/websearch.py`), scraping DuckDuckGo's lite endpoint with `httpx` + stdlib — no API key, no extra container, no new dependency. Only result *snippets* are fed back (never whole pages: 4096-token context on a 3B). Toggle with `SHANA_WEB_SEARCH=0`. SearXNG self-hosted remains the privacy upgrade path — swap `websearch.search()`. **Fase 2 (memory) is working**: `backend/app/memory.py` — Mem0 over Qdrant (Docker) + `nomic-embed-text` embeddings at **768 dims** (measured; Mem0 defaults to 512 and would create the collection wrong). Extraction runs in the background after answering so it doesn't compete for the GPU, uses Spanish extraction rules, and degrades to "no memory" if Qdrant is down — never break chat for it. Mem0 telemetry is force-disabled before import. Known limit: the 3B mixes attributes across facts when extracting; see `memory/README.md`. **Reminders work** (pulled forward from Fase 7): `reminders.py` + `db.py` (SQLite) + `push.py` (self-hosted Web Push, VAPID keys in `backend/data/`), scheduled by an async loop inside the backend — **no cron**. Dates are resolved server-side in `fechas.py`, never by the model: the 3B returns the wrong weekday. Push needs HTTPS (`tailscale serve`) and, on iPhone, the PWA installed to the Home Screen.

**Un recordatorio NO es un aviso, es una escalera de avisos** (`reminders.ESCALERA`). Un solo ping a la hora exacta se pierde si llega en mal momento, y adelantarlo solo mueve el problema. Así que `crear()` inserta **varias filas** unidas por `grupo`, a intervalos que se acercan y que escalan con lo que falta: una reunión de mañana avisa 5 veces (9:00, 11:00, 15:00, 16:30, 17:00); un examen a dos meses avisa 8, empezando **un mes antes** para que dé tiempo a estudiar. Consecuencias que hay que respetar al tocar esto: `listar()` agrupa por evento (si no, la lista repite el mismo texto 5 veces), `sin_avisar_en_chat()` filtra a `aviso='ahora'` (si no, el chat lo anuncia 5 veces), la deduplicación compara solo contra `aviso='ahora'`, y los avisos que caen de noche (22:00–08:00) se mueven — **hacia atrás si mover hacia adelante los dejaría después del evento**, que es el caso de un vuelo de madrugada. Las etiquetas ("en 2 horas") se calculan tras mover, no antes.

**Router de intención (`backend/app/router.py`) — así se decide qué hacer.** No se le pasan las herramientas al modelo para que elija sobre la marcha: primero una llamada **clasifica** la intención (`BUSCAR`/`RECORDAR`/`ANOTAR`/`NOTAS`/`NADA`, ~0.8 s, 93% medido), después otra **extrae** los datos con un prompt dedicado (100%), y la llamada final que redacta va **sin `tools`** — lo que además quita ~300 tokens de esquemas de cada petición. Esto arregló los «cuandos» ilegibles (`'in 10 minutes'`, `'unos minutos'`) que obligaban a reintentar en `ollama_client.py`. Es deliberadamente plano: **no** es el multi-agente de `AGENTS.md` (Fase 6) y no hay que convertirlo en uno; se apaga con `SHANA_ROUTER=0` y se vuelve al modo `tools`, que sigue existiendo. **Al tocar cualquier prompt de `router.py`, vuelve a medirlo**: un extractor que describía los campos en vez de dar un ejemplo real sacaba 60%; con ejemplo, 100%.

**Editar recordatorios.** `GET /api/recordatorios/{grupo}` abre la caja y devuelve los avisos uno a uno (`listar()` en cambio agrupa, porque un evento es *una* cosa para el usuario). Cambiar la **fecha rehace la escalera entera** — los previos son relativos al evento — pero **no toca los que ya sonaron**: reescribiría el pasado. El aviso `ahora` **es** el evento y no se puede borrar suelto (dejaría un recordatorio que nunca suena a su hora); para eso está cancelar el grupo. Se pueden añadir avisos sueltos, validando que no sean pasados ni posteriores al evento.

**Notas ↔ recordatorios.** `recordatorios.nota_id` ata un evento a una nota: `POST /api/notas/{id}/recordatorio` lo crea desde la nota, y cada lado enseña al otro. Editar la fecha conserva el vínculo.

**Notas (`backend/app/notes.py`) — SQLite + FTS5, no Qdrant.** "Anota X" lo guarda literal; "¿qué anoté de X?" lo recupera por palabras (`bm25`, tildes plegadas: `camion` encuentra `camión`). Va en SQLite porque una nota es texto que el usuario escribió a propósito y quiere tal cual — no se resume ni se fusiona como hace la memoria — y la consulta es de palabras, no semántica: cuesta 0 MB y 0 llamadas de embeddings. Cada nota tiene **título** (lo genera el extractor del router, sin llamadas extra) porque los enlaces apuntan a títulos. `titulo_norm` existe como columna porque **SQLite no sabe quitar tildes**: con `lower(titulo)`, `[[taller de ramon]]` nunca encontraría «Taller de Ramón».

**Enlaces `[[nota]]` estilo Obsidian, y Shana enlaza sola.** Se guardan en `nota_enlaces` en vez de escanear el texto al vuelo: las dos preguntas útiles van *contra* el texto («¿quién apunta aquí?» y «dame el grafo»). Además del `[[...]]` explícito, al guardar una nota se busca el **título de otras notas mencionado en el texto** y se enlaza con `auto=1` (punteado en el grafo, continuo si lo escribiste tú). Se mira en los **dos sentidos** — la nota nueva hacia las viejas *y* las viejas hacia ella — porque lo normal es anotar algo y dedicarle su nota después. `MIN_TITULO_AUTO=5` y límites de palabra evitan que "ITV" o "café" enlacen medio grafo. `POST /api/notas/reenlazar` recalcula todo (botón "Reconectar"). Un enlace a una nota inexistente es normal y útil — nodo fantasma que **se reconecta solo** al crearla. `GET /api/notas/grafo` se declara **antes** de `/{nota_id}` o FastAPI lee "grafo" como id.

**Interfaz por pestañas** (Chat / Notas / Recordatorios / Grafo): `frontend/notas.js`, `recordatorios.js`, `grafo.js`, con `app.js` cambiando de vista. **Móvil primero**: las pestañas van **abajo** (donde llega el pulgar) y solo suben arriba a partir de 720px, mediante `order` sobre el flex del `body` — no hay marcado duplicado. Objetivos de 56px, `font-size: 16px` en los campos (menos hace que iOS haga zoom al enfocar), y `safe-area-inset-bottom` en la barra. Verificado a 320/390/1200px; **cualquier cambio de layout hay que mirarlo a 320px**, que es donde se desbordó el botón «Nueva». El grafo es una simulación muelle-repulsión escrita a mano (nada de D3: no se puede usar CDN). Dos cosas que costaron y no hay que deshacer: las **posiciones** se estiran al contenedor mientras radios y letra se quedan fijos (agrandar el `viewBox` hace lo contrario de lo que parece — añade hueco en vez de repartir), y las etiquetas cerca de un borde se anclan a ese lado, porque centradas se salían («eunión Santander»).

**PWA: compartir, atajos, offline e insignia.** El `manifest` declara `share_target` (GET) — compartir algo desde otra app abre Shana con el editor de nota relleno — y `shortcuts` para el menú del icono. `app.js › procesarEntrada()` los atiende y **limpia la URL** para que recargar no duplique la nota.

El **service worker cachea con red primero, caché solo como red de seguridad — nunca al revés**. Esto no es preferencia: sirviendo de caché primero, el fallo que ya tumbó la app (HTML viejo + JS nuevo → módulos ES que no arrancan → se cae hasta el chat) pasaría de accidente a comportamiento normal. **Al tocar el frontend hay que subir `VERSION` en `sw.js`**: al activarse borra las cachés viejas y la copia se renueva de golpe, sin mezclar archivos de dos versiones. La recarga tras actualizar **solo ocurre si ya había un service worker** (`habiaControlador`); sin esa condición la primera instalación entra en bucle de recargas — pasó. Verificado offline de verdad: chromium con `--proxy-server=127.0.0.1:1 --proxy-bypass-list='<-loopback>'` y el backend vivo, para que el corte sea del navegador y no un backend caído que systemd resucita.

**Migraciones de SQLite:** `db._migrar()` añade columnas con `ALTER TABLE` — `CREATE TABLE IF NOT EXISTS` no toca una tabla que ya existe. Dos trampas ya pisadas: un `CREATE INDEX` sobre una columna nueva no puede ir en `_ESQUEMA` (corre antes de la migración), y el índice FTS **se reconstruye siempre** — `COUNT(*)` sobre una tabla con `content=` cuenta la tabla real, no el índice, así que "detectar si hace falta" no funciona y deja la base en `database disk image is malformed`.

**El modelo miente sobre haber actuado, y hay que atraparlo en código.** Dos veces en producción dijo «he guardado la nota» y «ya lo agendé» sin llamar a ninguna herramienta. El blindaje del system prompt **no basta con un 3B**. Por eso `main.py › _dice_que_actuo()` comprueba después: si no actuó ninguna herramienta y la respuesta afirma haberlo hecho, se emite un evento `aviso` que la interfaz pinta como corrección. Distingue afirmaciones («lo he agendado», «tu asistente guardó») de promesas y ofertas («te lo recordaré», «¿quieres que lo agende?»), que no deben marcarse. Al tocar ese regex, mira `tests/test_afirma_accion.py`: los negativos importan tanto como los positivos.

**Regla de memoria: si actuó una herramienta, el turno NO se memoriza.** Lo que dice una herramienta salió de SQLite o de la web, no lo dijo el usuario sobre sí mismo. Sin esta regla, las notas y los recordatorios se duplicaban en Mem0 con las horas corrompidas (llegó a guardar *"revisar su horno Claude"* de *"revisar mi claude"*). Hay `GET/DELETE /api/memoria` para revisar y limpiar lo que la extracción se invente.

**Avisos desde fuera: `POST /api/notificar`.** La vía para colgar de Shana servicios que no tienen notificación remota propia: otros programas del tailnet mandan una notificación al teléfono sin pasar por el modelo ni por la memoria — es transporte puro sobre `push.notificar()`. Va protegido por un token que `push.token_avisos()` genera solo en `data/aviso_token.txt` (mismo patrón que las claves VAPID: si no, cualquier cosa del tailnet es un altavoz). Se llama `notificar` y **no** `avisos` a propósito: aquí «aviso» ya es un peldaño de la escalera de un recordatorio, y `DELETE /api/avisos/{id}` ya existe con ese otro significado.

El primer cliente es **el vigilante de sonido** (`infrastructure/vigilante-sonido/`), que corre en **otra máquina** del tailnet, no aquí. Resuelve un hueco general: apps de escritorio que solo avisan en local —un sonido y un icono en la bandeja, sin API ni webhook— en un equipo que se opera en remoto y sin altavoces, donde el aviso sencillamente no llega a nadie.

**Qué detector sirve se mide, no se supone.** El script trae tres y lo normal es que solo uno valga. Con la app de referencia: `HSHELL_FLASH` (el parpadeo de la barra) **no valía** — el enganche funcionaba, se veían los eventos de otras aplicaciones, pero esa app no emitía ninguno; el **sondeo de ventanas era contraproducente** — de sus *35* ventanas (casi todas `tooltips_class32` invisibles) ninguna cambiaba al recibir un aviso, y en cambio saltaba al abrir cualquier diálogo suyo; y en disco no había pista, solo binarios. Quedó el **pico de la sesión de audio por WASAPI**: `0,30` al empezar, decayendo a `0,01` en ~2 s, con el ruido de fondo en `0,0005` — de ahí `umbralAudio: 0.02` y arrancarlo con `-SinSondeo -SinParpadeo`. **Depende de que el sonido de aviso siga activado en la app**; si se apaga, el vigilante se queda ciego sin protestar.

El bucle late a **250 ms** aunque el sondeo de ventanas siga cada 2 s: el pitido dura ~2 s y con el ritmo lento se perdía entero, pero enumerar 35 ventanas cuatro veces por segundo sería tirar CPU.

**Dos caminos descartados, y por qué.** (1) Escuchar en la Jetson el audio reenviado por el escritorio remoto: elegante y sin tocar la otra máquina, pero **esa conexión se cae constantemente** y al caerse se lleva el canal del aviso — fallaría justo cuando hace falta. Se vigila la fuente. (2) Escribirlo en Python: en aquella máquina **no había Python**, solo un `py.exe` huérfano (`py -0` → *No Installed Pythons Found*). Está en **PowerShell**, que viene con Windows y no pide permisos; el Win32 entra por `Add-Type` con C#, y el bucle de mensajes del enganche va en su propio hilo STA para no bloquear el sondeo. Se escribió primero en Python y se borró al descubrirlo: **no dejar las dos versiones**, que una sin ejecutar solo sirve para pudrirse.

Cuatro trampas de Windows PowerShell 5.1 ya pisadas y arregladas ahí: `` `u{...} `` es sintaxis de PS 6+ y hay que usar `[char]0x1F`; `$pid` es variable automática y asignarla la pisa; 5.1 negocia TLS 1.0, así que sin fijar `Tls12` el POST al `.ts.net` falla con un error que no menciona TLS; y **el `.ps1` tiene que llevar BOM de UTF-8** — sin él, 5.1 lo lee como ANSI y todos los acentos salen como `rÃ¡faga`. Si alguna vez se reescribe el fichero desde Linux, hay que volver a ponerle el BOM. Las pruebas (`-Pruebas`) corren **en la máquina vigilada**, porque en la Jetson no hay PowerShell para ejecutarlas.

Next up: Fase 3 (meetings).

### Commands

Ollama runs **natively** on the Jetson (not in Docker) so it uses the GPU. The backend runs from a venv. Full ops + memory troubleshooting in `RUNBOOK.md`.

```bash
# Model (once): native Ollama + small model
curl -fsSL https://ollama.com/install.sh | sh && ollama pull qwen2.5:3b
ollama ps                                              # PROCESSOR should read "100% GPU"

# Backend (venv)
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
SHANA_MODEL=qwen2.5:3b .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
# -> http://localhost:8000  (health: /health, API under /api/*)

python3 -m py_compile backend/app/*.py                 # comprobación rápida de sintaxis

# Tests (unittest de la stdlib — sin pytest, sin dependencias nuevas)
cd backend && .venv/bin/python -m unittest discover -s tests -t .
```

**No cambies de modelo sin medir.** `backend/bench_modelos.py` compara candidatos sobre nuestros fallos reales. Se probaron nueve modelos (incluidos los de 2026: `qwen3.5`, `granite4.1`, `gemma4`) y **`qwen2.5:3b` se queda** — pero no por ser el mejor. El mejor es `qwen3.5:4b`: **100%** con `"think": false`, y arregla los «cuandos» ilegibles de los recordatorios. Se descarta por un límite que no sale en ningún benchmark: **Ollama lo desaloja al pedir un embedding** (`nomic-embed-text`), pese a `keep_alive: -1`, y la extracción de memoria corre tras *cada* respuesta. `qwen2.5:3b` (2.1 GB) sí convive — verificado con el control, que es lo que hace válida la prueba. **La causa no es el tamaño ni la fragmentación**, las dos hipótesis que parecían obvias y que se midieron y se descartaron (con las cachés recién tiradas y 5.6 GB libres declarados, Ollama proyecta 2.8 GB, dice «cabe con 2.8 GB de margen» y aun así revienta con `CUDA error: out of memory`). Es que **`qwen3.5:4b` es multimodal**: `ollama show` le ve `vision`, el registro delata `projector: qwen3vl_merger`, e intenta reservar **738 MiB** de proyector antes de reintentar en CPU. Son 4.7B de parámetros (no 4B) más un proyector de imágenes que Shana no usa jamás. Pista para el futuro: si sale una compilación **solo texto** de qwen3.5, se ahorra ese proyector y merece volver a `bench_modelos.py`. **El criterio en esta máquina no es el acierto, es cuánto deja libre para el resto.** Los 7B ni cargan; `gemma4` mínimo pesa 7.2 GB (es MoE — "2B activos" ≠ 2 GB de pesos). Tabla completa en `RUNBOOK.md`. La palanca que más rindió fue el *prompt*, no el modelo: acortar las descripciones de herramientas subió el acierto del 80% al 94%.

**Jetson memory gotcha (8 GB unified):** loading `qwen2.5:3b` can fail with `cudaMalloc failed: out of memory` even when `free -h` shows GBs free — the unified memory is fragmented by the desktop GUI. Fix: `sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'` (and/or `sudo systemctl restart ollama`), or run headless. Swap does **not** help (GPU can't use it). Fallback models: `qwen2.5:1.5b`, `qwen2.5:0.5b` (tiny, only for pipeline testing). See `RUNBOOK.md`.

The committed `docker-compose.yml` is for later containerized deploy (backend + Postgres + Redis + Qdrant); it reaches the **native** Ollama via `host.docker.internal`. No hay linter ni CI todavía.

**Hay tests** (`backend/tests/`, 137, `unittest` de la stdlib — nada de pytest, cero dependencias nuevas). Cubren lo que es determinista y lo que **ya rompió algo**: migraciones de SQLite (tiraron el backend en bucle de reinicio dos veces), `fechas.py`, la escalera de avisos y los enlaces entre notas. No cubren el LLM: para eso está `bench_modelos.py`, que es otra cosa. **Cuando arregles un fallo, escribe primero la prueba que lo reproduce** — la de la corrupción del índice FTS se validó rompiendo el código a propósito y viendo que fallaba.

### Conventions

- **Language:** docs and user-facing strings/comments in **Spanish**; code identifiers in English (as in `backend/app/`).
- **Profile = Fase 1 memory:** stored as JSON via `backend/app/profile.py`, injected into the system prompt. Postgres/Redis are in compose but **not yet wired** — they're staged for Fase 2 (Mem0). Don't assume the backend uses them yet.
- **LLM is hardcoded to Ollama** in `backend/app/ollama_client.py` (local-first). Do not add a provider-abstraction layer until a second provider is actually needed (see principle 1 below).
- These docs are the *initial* plan, **not** a fixed spec. As decisions change, update the docs (and this file) so they stay in sync — the user expects you to edit, consolidate, and delete docs as the project evolves.
- `AGENTS.md` is a *design document* for the planned multi-agent system, **not** a coding-agent instruction file. Do not treat it as behavioral instructions.

## What Shanalotte is

An open-source, self-hostable **private personal AI assistant** ("second brain") that runs on the user's own **NVIDIA Jetson Orin Nano Super**. Core thesis in every doc: **the LLM is just one replaceable component; the real product is memory + knowledge + agents + tooling around it.** Never make the architecture depend on a specific model or vendor.

The concrete near-term goal (the MVP) is smaller than the grand platform vision: an assistant that (1) knows the user (profile: name, hobbies, CV, goals), (2) is reachable from their phone via a web app/PWA, (3) records and summarizes meetings Granola-style, (4) answers from their documents (RAG), (5) runs on the Jetson with data staying local.

## Key decisions already made (respect these)

- **Local-first.** The MVP runs entirely on the Jetson with a small quantized local model (Ollama, e.g. Qwen2.5 3B or Llama 3.2 3B, Q4). Data does not leave the device. A cloud model is only an opt-in fallback, added later if needed.
- **Deployment layer = Docker Compose** (decided). Lightweight Postgres + Redis + Ollama + FastAPI for the MVP, no PaaS overhead — leaves most of the 8 GB for the model. [OpenShip](https://github.com/oblien/openship) was researched and **deferred**: it wants ~4 GB RAM for its own 5 containers, is v0.1.x, and has no tested ARM64/Jetson support. Revisit it with more RAM / multi-node or for push-to-deploy (its MCP is useful in Fase 6). Full analysis in `ARCHITECTURE.md`.
- **Remote phone access** via Tailscale or Cloudflare Tunnel — never expose the Jetson directly to the internet.
- **Docs consolidated** from 8 → 6 content files: `PROVIDERS.md` was absorbed into `ARCHITECTURE.md`; `KNOWLEDGE.md` was merged into `MEMORY.md`.

## Two non-negotiable architectural principles

1. **Provider abstraction (see `ARCHITECTURE.md` › Capa de proveedores).** Nothing in core talks to a concrete service directly — every external capability sits behind an interface (`LLMProvider`, `MemoryProvider`, `VectorProvider`, `KnowledgeProvider`, `STTProvider`, `TTSProvider`, `StorageProvider`), selectable by config. **Pragmatism caveat:** this is the end goal, not the starting point. The MVP hardcodes a single local provider (Ollama); extract an interface only when you add the *second* implementation. Don't build abstraction layers with one implementation behind them.

2. **Memory vs. Knowledge are distinct systems (both in `MEMORY.md`).**
   - **Memory** answers *"Who is the user?"* — profile, episodic, procedural, per-project, temporal. Mem0 over PostgreSQL + Qdrant (Fase 2). Rule: *storing everything is not remembering* — an importance analyzer decides what persists; memory updates and resolves conflicts rather than duplicating. In the MVP (Fase 1) memory is *just* the profile in Postgres, injected into the system prompt.
   - **Knowledge** answers *"What does the user know?"* — documents/PDFs/code ingested via RAG into Qdrant, organized into isolated "Knowledge Spaces." Never send whole documents to the model; always retrieve → rank → build context.

## Intended system architecture

Request flow: `Clients → API Layer → Shanalotte Core → {Memory, Agents, Knowledge, Tools} → LLM Providers`.

- **Backend:** Python + FastAPI (REST + WebSockets).
- **Multi-agent system (see `AGENTS.md`) — post-MVP (Fase 6+).** A **Supervisor Agent** delegates to specialists (Memory, Coding, Research, Meeting, Personal, Calendar, Email, Automation). No single giant agent; each has scoped permissions. Tools reach external systems via MCP (OpenShip exposes MCP).
- **Data stores:** PostgreSQL (structured), Redis (cache/sessions/queues), Qdrant (vectors), S3-compatible storage (files). The MVP can start on SQLite and add heavier services per phase.
- **Voice:** faster-whisper (STT), Piper/Kokoro (TTS).

## Hardware constraint (drives most tradeoffs)

Jetson Orin Nano Super = **8 GB shared CPU+GPU RAM**. The full stack (Postgres + Redis + Qdrant + MinIO + Ollama + AnythingLLM + Mem0 + monitoring) does **not** fit at once alongside a useful model. Run only the minimal services each phase needs; keep the model small (3–4B Q4). Be skeptical of any plan that assumes the whole stack runs concurrently.

## Security model (see `SECURITY.md`)

- Three privacy modes: **Local** (default; data never leaves device), **Hybrid** (user chooses what may go to external APIs), **Cloud** (explicit opt-in only).
- **Prompt-injection defense hierarchy:** System > User > Tools > External documents. Ingested documents must **never** override system or user instructions.
- Dangerous actions (send email, delete files, run commands, modify servers) require explicit human confirmation and logging; safe actions run automatically.
- Secrets in env vars / secret managers, never in code. Code execution and automations run isolated.

## Build order (see `ROADMAP.md`) — strictly bottom-up

`Fase 0 Infra (Jetson + OpenShip + Ollama + remote access)` → `Fase 1 Core chat that knows me (MVP)` → `Fase 2 Memory (Mem0)` → `Fase 3 Meetings (Granola-style)` → `Fase 4 Knowledge/RAG` → `Fase 5 Voice` → `Fase 6 Multi-agent` → `Fase 7 Automation` → `Fase 8+ Open platform`.

Litmus test for any feature: *"Does this make Shanalotte know the user better or help them better?"* If not, it likely doesn't belong in the core yet. Do not build later layers before earlier ones are used daily.

## Directory layout

Created: `backend/` (FastAPI) · `frontend/` (PWA) · `providers/ memory/ knowledge/ infrastructure/` (placeholders) · `docker-compose.yml`. Still planned per roadmap: `agents/`. Design docs live at repo root (see map below), not under `docs/`.

## Documentation map

`README.md` (overview + MVP + doc index) · `VISION.md` (why + principles) · `ARCHITECTURE.md` (stack, providers, OpenShip/Jetson infra) · `MEMORY.md` (Memory **and** Knowledge subsystems) · `AGENTS.md` (multi-agent design + web-search tool, post-MVP) · `SECURITY.md` (privacy, permissions, injection defense) · `ROADMAP.md` (realistic phased plan) · `RUNBOOK.md` (Jetson ops: commands, models, memory troubleshooting).
