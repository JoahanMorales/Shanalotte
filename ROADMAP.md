# Roadmap — Shanalotte

## Regla de oro

Construir en **rebanadas verticales que funcionen y se usen**, no capas horizontales perfectas. Cada función debe responder: *"¿Hace que Shana me conozca mejor o me ayude mejor?"* Si no, no pertenece al núcleo todavía.

Orden natural de crecimiento: **Core → Memoria → Reuniones/Conocimiento → Voz → Agentes → Automatización → Plataforma.** No se construye un agente autónomo antes de tener una memoria confiable.

## Realidades que condicionan el plan

- **Hardware:** Jetson Orin Nano Super = **8GB de RAM compartida (CPU+GPU)**. No caben todos los servicios a la vez junto a un modelo útil. Se es selectivo: modelo pequeño cuantizado + los servicios mínimos de cada fase.
- **Modelo:** decisión **local-first**. Todo corre en la Jetson; los datos no salen. Se acepta calidad limitada a cambio de privacidad. Un proveedor cloud como fallback se añade solo si hace falta y de forma opt-in.
- **Abstracción:** se hardcodean buenos defaults al inicio; las interfaces de proveedor se extraen cuando se añade la 2ª implementación, no antes.

---

## Fase 0 — Fundación (infraestructura)

**Objetivo:** Jetson lista como servidor y repo estructurado.

- Jetson con JetPack + Docker funcionando.
- **Capa de despliegue: Docker Compose** (decisión tomada). Ligero y predecible: Postgres + Redis + Ollama + FastAPI, sin el overhead de un PaaS. Deja la mayor parte de los 8GB para el modelo.
  - **OpenShip aparcado** para más adelante (más RAM/multi-nodo o para el flujo push-to-deploy; su MCP es útil en Fase 6). Análisis en `ARCHITECTURE.md`.
- **Ollama** con un modelo pequeño cuantizado (Qwen2.5 3B o Llama 3.2 3B, Q4). Probar tokens/seg reales en la Jetson.
- **Acceso remoto seguro** para el teléfono: Tailscale o Cloudflare Tunnel.
- Estructura del repo: `backend/ frontend/ providers/ memory/ knowledge/ infrastructure/ docs/`.

**Hecho cuando:** puedes hacer una petición al modelo local desde tu teléfono a través de la Jetson.

## Fase 1 — Core: chat que me conoce (MVP mínimo usable)

**Objetivo:** dejar de ser un chatbot; que Shana te conozca.

- Backend **FastAPI** con endpoint de chat (streaming) contra Ollama.
- **Web app (PWA)** con chat, buena en móvil, instalable en el teléfono.
- **Perfil de usuario** simple: nombre, hobbies, CV, metas → guardado en Postgres, inyectado en el system prompt en cada conversación.
- Persistencia de conversaciones.

**Hecho cuando:** hablas con Shana desde el teléfono y responde teniendo en cuenta quién eres.

> ✅ **Validado (jul 2026):** backend FastAPI con chat en streaming + inyección de perfil, contra `qwen2.5:3b` nativo en la GPU de la Jetson. Shana ya responde usando el perfil ("te llamas Joahan…"). Falta: acceso móvil (Tailscale) y auto-arranque (systemd) — ver `infrastructure/` y `RUNBOOK.md`.

## Fase 2 — Memoria real ✅ funcionando

**Objetivo:** que recuerde lo importante y evolucione.

- **Mem0 + Qdrant** en `backend/app/memory.py`, con embeddings locales
  (`nomic-embed-text`, 768 dims) y extracción con el mismo qwen2.5:3b.
- Extracción en segundo plano tras responder, para no competir por la GPU.
- **Analizador de importancia:** funciona — la charla trivial no genera recuerdos.
- Degrada sola si Qdrant no está. Detalles y gotchas en `memory/README.md`.

**Validado:** se le cuenta algo en una conversación y lo recupera en otra distinta
con el historial vacío.

**Pendiente de la fase:** el 3b mezcla atributos entre hechos al extraer y llega a
inventar datos al recuperarlos (caso real en `memory/README.md`). Es límite del
modelo, no de configuración → refuerza la necesidad del **fallback a modelo en la
nube** para tareas de extracción.

### Capacidad transversal: recordatorios ✅ hecha (adelantada de Fase 7)

Shana programa recordatorios y avisa por **Web Push autohospedado** (claves VAPID
en la Jetson, sin Telegram ni ningún tercero). Segunda herramienta de tool
calling, reusando la fontanería de `buscar_web`.

- **Almacén:** SQLite (`backend/app/db.py`). Un recordatorio se consulta por
  "¿cuál vence antes de ahora?", que es una consulta exacta — Qdrant responde
  "parecido a", que es la pregunta equivocada.
- **Planificador dentro del backend**, no cron: ya es un servicio permanente y
  un proceso aparte sería otra ruta de fallo.
- **Fechas resueltas en el servidor** (`fechas.py`, 17 casos en verde). El 3b
  daba el día de la semana equivocado, y un recordatorio mal puesto se guarda
  sin protestar y suena cuando no toca.
- **Red de seguridad:** si el push no llega, el recordatorio vencido se le
  inyecta a Shana en la siguiente conversación.

Límites del 3b (se salta la herramienta, o la llama de más) y su mitigación, en
`RUNBOOK.md`.

## Fase 3 — Reuniones (estilo Granola)

**Objetivo:** grabar y entender reuniones/sesiones.

- Grabar audio desde la PWA (push-to-record).
- **faster-whisper** local → transcripción.
- LLM → **resumen + tareas + decisiones**.
- Guardar el resultado en memoria/conocimiento.

**Hecho cuando:** grabas una reunión y obtienes resumen y tareas automáticamente.

## Fase 4 — Conocimiento (RAG)

**Objetivo:** el cerebro externo; responder con tus documentos.

- Subida de documentos: PDF, Markdown, código.
- Chunking → embeddings → Qdrant → recuperación → contexto → LLM.
- **Knowledge Spaces** aislados (Personal, Trabajo, Proyectos…).
- Motor: propio ligero **o** AnythingLLM (evaluar peso en la Jetson).

**Hecho cuando:** subes un PDF y Shana responde preguntas sobre él sin enviarlo a la nube.

## Fase 5 — Voz

**Objetivo:** conversación hablada desde el teléfono.

- STT ya disponible (Whisper de la Fase 3).
- Añadir **TTS** (Piper / Kokoro) para respuestas habladas.
- Modo conversación push-to-talk en la PWA.

**Hecho cuando:** le hablas y te responde con voz.

## Fase 6 — Sistema multiagente y herramientas

**Objetivo:** que Shana pueda actuar, no solo responder. (Ver `AGENTS.md`.)

- **Supervisor Agent** + especialistas (Memory, Coding, Research, Meeting, Calendar…).
- Herramientas vía **MCP** (OpenShip ya expone MCP), con allowlist y permisos por agente.

### Capacidad transversal: búsqueda web — versión ligera ✅ hecha

Se adelantó la versión ligera (una sola herramienta, sin sistema multiagente):
`pregunta → el modelo llama a buscar_web → backend busca → responde citando fuentes`.

- **Implementación:** `backend/app/websearch.py` + `tools` en `ollama_client.py`. Validado: qwen2.5:3b llama la herramienta cuando toca y no busca para preguntas de perfil o conocimiento general.
- **Buscador:** endpoint *lite* de DuckDuckGo vía `httpx` + parser de la stdlib. Sin API key, sin contenedor, sin dependencias nuevas. Se filtran los resultados patrocinados (si no, el modelo cita anuncios como si fueran información).
- **Sólo snippets, nunca páginas completas:** con 4096 tokens de contexto en un 3b, descargar páginas enteras ahoga al modelo. Éste es el límite real de la versión ligera.
- **Privacidad:** las consultas salen del dispositivo → **modo Híbrido** (ver `SECURITY.md`). Se apaga con `SHANA_WEB_SEARCH=0`, que devuelve a Shana al modo estrictamente local (admite lo que no sabe en vez de inventar).

**Pendiente para research serio:** SearXNG self-hosted (aislamiento total; basta reimplementar `websearch.search()`) y **fallback a modelo en la nube** — leer varias páginas completas necesita mucho más contexto del que da el 3b en 8 GB. Eso es lo que justifica la capa de proveedores.

## Fase 7 — Automatización personal

- Ejecutar tareas: crear documentos, organizar calendario, preparar reportes, analizar correos.
- Siempre con **confirmación humana** para acciones peligrosas, permisos y logs (ver `SECURITY.md`).

## Fase 8+ — Plataforma abierta

- Instalación simple (`git clone` + `openship up` / `docker compose up`).
- Selección de proveedores por config (aquí sí se paga la deuda de la abstracción).
- Multiusuario, roles, organizaciones. Marketplace de agentes/providers/herramientas.

---

## Prioridad actual

1. **Fase 0** (Jetson + OpenShip + Ollama + acceso remoto).
2. **Fase 1** (core chat que me conoce).
3. Memoria → Reuniones → Conocimiento → Voz.

Todo lo demás es futuro. No adelantar complejidad antes de que lo anterior se use a diario.
