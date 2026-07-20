# memory/

Sistema de memoria (perfil, episódica, procedimental, proyectos, temporal). Ver `MEMORY.md`.

## Estado

- **Fase 1 (hecho):** la memoria es solo el **perfil**, en `backend/app/profile.py` (JSON), inyectado en el system prompt. Validado — Shana ya usa el perfil.
- **Fase 2 (funcionando):** memoria real en `backend/app/memory.py` (Mem0 + Qdrant + embeddings locales). Validado end-to-end: se le cuenta algo en una conversación y lo recuerda en otra distinta con el historial vacío.

## Cómo quedó (decisiones reales, no planeadas)

- **Embeddings:** `nomic-embed-text` vía Ollama, **768 dimensiones** (medido contra la API, no asumido). Mem0 pone 512 por defecto y con ese valor Qdrant crea la colección con el tamaño equivocado. Si cambias de modelo, cambia `SHANA_EMBED_DIMS` **y borra la colección**: la dimensión se fija al crearla.
- **Telemetría de Mem0 desactivada.** Viene activada por defecto y manda versión de cliente, Python, SO y procesador a PostHog. No manda recuerdos, pero contradice el modo Local (`SECURITY.md`). Se apaga con `MEM0_TELEMETRY` **antes** del import, porque Mem0 lo decide al importar.
- **La librería `ollama` es obligatoria.** El embedder de Mem0 llama a `input()` si falta, lo que dentro de FastAPI cuelga el proceso esperando stdin para siempre.
- **Extracción en segundo plano**, después de responder. Hace llamadas extra al LLM y competiría por la GPU con el chat.
- **Reglas de extracción propias** (`EXTRACTION_RULES`): en español, solo hechos del usuario, sin duplicar. Sin ellas Mem0 extrae en inglés y el modelo empieza a mezclar idiomas al responder.
- **Degrada sola:** si Qdrant no responde, la memoria se desactiva y el chat sigue. Es una mejora, no un requisito.

### Límite conocido: el 3b extrae mal

qwen2.5:3b **mezcla atributos entre hechos**. Ejemplo real: de "mi perro es un husky, y aprendo bajo desde marzo" sacó *"El usuario tiene un perro husky **desde marzo**"*, y al recuperarlo Shana afirmó que el perro *"fue adoptado en marzo"* — un dato inventado que nunca se dijo.

No es un fallo de configuración: es la capacidad del modelo. Las reglas del prompt lo redujeron (antes también duplicaba y escribía en spanglish) pero no lo eliminan. **Es el argumento más fuerte para el fallback a modelo en la nube** (ver `ARCHITECTURE.md` › capa de proveedores): la extracción de memoria es una tarea puntual y de bajo volumen, ideal para delegarla a un modelo grande sin comprometer el modo local del chat.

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
