# memory/

Sistema de memoria (perfil, episódica, procedimental, proyectos, temporal). Ver `MEMORY.md`.

## Estado

- **Fase 1 (hecho):** la memoria es solo el **perfil**, en `backend/app/profile.py` (JSON), inyectado en el system prompt. Validado — Shana ya usa el perfil.
- **Fase 2 (empezando):** memoria real con Mem0 + Qdrant, más allá del perfil estático.

## Plan de la Fase 2

Objetivo: que Shana **extraiga y recuerde** cosas de la conversación (no solo lo que llenas a mano) y las **recupere** cuando sean relevantes.

### Piezas

- **Qdrant** — vector DB (ya en `docker-compose.yml`). Guarda embeddings de los recuerdos.
- **Mem0** — capa de memoria inteligente: extrae recuerdos de la conversación, actualiza, resuelve conflictos y busca los relevantes. Puede correr contra **Ollama local** (LLM de extracción) + Qdrant.
- **Embeddings** — un modelo de embeddings pequeño vía Ollama (ej. `nomic-embed-text`).

### Flujo objetivo

```
Conversación → Mem0.add() → extrae hechos importantes → embeddings → Qdrant
Nueva pregunta → Mem0.search() → recuerdos relevantes → contexto → LLM
```

### Interfaz (encaja con la capa de proveedores, ver PROVIDERS en ARCHITECTURE.md)

```python
class MemoryProvider:
    def remember(user_id, messages): ...   # extrae y guarda
    def search(user_id, query, k=5): ...   # recupera lo relevante
    def update(memory_id, data): ...
    def forget(memory_id): ...
```

El backend, en `/api/chat`, además de inyectar el perfil, llamará a `search()` para
añadir recuerdos relevantes al contexto, y a `remember()` tras cada turno.

### ⚠️ Realidad de memoria (8GB)

Mem0 hace **llamadas extra al LLM** para extraer recuerdos. En la Jetson eso compite con
el chat por la GPU/RAM. Opciones: extraer en segundo plano (cola en Redis), usar el 3b para
extracción con contexto corto, o hacer la extracción con un modelo aún más pequeño. Medir
antes de dar por bueno el flujo síncrono. Ver `RUNBOOK.md`.

### Primer paso concreto

1. `docker compose up -d qdrant` y `ollama pull nomic-embed-text`.
2. Añadir `mem0ai` al backend y un `MemoryProvider` sobre Mem0+Qdrant+Ollama.
3. Integrar `search()`/`remember()` en `/api/chat` detrás de un flag (opt-in) para medir impacto.
