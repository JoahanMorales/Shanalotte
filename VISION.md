# Visión — Shanalotte (Shana)

## Qué es

Shanalotte es una plataforma open-source para construir un **asistente personal de IA privado** con memoria permanente, conocimiento contextual y capacidad de actuar sobre las herramientas del usuario.

El primer usuario es su creador, pero está diseñada para que cualquier persona pueda desplegar la suya. La meta última es un **"segundo cerebro digital"**: privado, extensible y personalizado, que ayude a pensar, recordar, crear, aprender y ejecutar tareas.

## El problema que resuelve

Los modelos actuales son muy capaces pero **no conocen realmente al usuario**. Una conversación aislada no representa a una persona. El valor real aparece cuando la IA entiende quién eres, qué sabes, qué proyectos tienes, tus metas, tus decisiones pasadas, cómo trabajas y cómo evolucionas.

Shana resuelve esto con una arquitectura centrada en **memoria + conocimiento + agentes**, no en el modelo.

## No es un chatbot

Un chatbot: preguntas → responde → la conversación termina.

Shana: interactúas → entiende el contexto → consulta tu memoria personal → consulta el conocimiento relevante → actúa → **aprende lo importante y actualiza la memoria.**

## Principios fundamentales

### 1. Privacidad primero
Los datos son del usuario. Prioridad a la ejecución **local** (en una Jetson, PC o servidor propio), control total de datos, transparencia y seguridad. La nube es opt-in explícito, nunca el default.

### 2. El modelo es reemplazable
Shana nunca depende de un solo proveedor. Debe poder usar modelos locales (Ollama, llama.cpp, vLLM) o comerciales (Anthropic, OpenAI, Gemini, Groq) mediante una **capa de proveedores intercambiables**. Un modelo más potente mejora la experiencia, pero nunca es el centro de la arquitectura.

> Nota de pragmatismo: "intercambiable por config" es la *meta*, no el punto de partida. En el MVP se usa un solo proveedor local (Ollama) con buenos defaults; la abstracción se extrae cuando de verdad se añade el segundo proveedor. Ver `ARCHITECTURE.md`.

### 3. Memoria como núcleo
La memoria es el componente más importante. Shana distingue:
- **Memoria del usuario** — perfil estable: nombre, profesión, preferencias, hobbies, metas.
- **Memoria episódica** — eventos y decisiones importantes.
- **Memoria de proyectos** — código, arquitectura, tareas, ideas por contexto.
- **Conocimiento** — documentos, libros, PDFs, notas (via RAG).

Detalle en `MEMORY.md`.

### 4. Arquitectura abierta y modular
Cada componente (memoria, vector DB, LLM, RAG) debe poder reemplazarse. El usuario decide cómo construir su asistente.

## Capacidades esperadas

- **Conversación** natural con contexto permanente y personalidad configurable.
- **Voz** — hablar con Shana, transcripción y síntesis (modo asistente desde el teléfono).
- **Reuniones** (inspirado en Granola) — grabar, transcribir, resumir, extraer tareas y decisiones.
- **Conocimiento** — procesar PDF, documentos, imágenes, código y notas con RAG.
- **Agentes** — sistema multiagente para actuar (post-MVP; ver `AGENTS.md`).

## Inspiraciones

ChatGPT (conversación) · Claude (razonamiento y proyectos) · Granola (reuniones) · Obsidian (conocimiento personal) · NotebookLM (documentos) · Mem0 (memoria persistente) · AnythingLLM (RAG) · Home Assistant (automatización).

## Objetivo final

Que cada persona tenga una IA propia: no una IA genérica, sino una que conozca su historia, entienda su contexto, le ayude a pensar y **crezca junto con ella.**

---

> "Shanalotte, tu nuevo hemisferio."
