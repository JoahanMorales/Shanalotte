# Memoria y Conocimiento — Shanalotte

Estos son los **dos sistemas centrales** de Shana. Son distintos pero complementarios:

- **Memoria** responde: *"¿Quién eres?"* — información **sobre** el usuario.
- **Conocimiento** responde: *"¿Qué sabes?"* — información que el usuario **posee o aporta**.

Juntos forman el "segundo cerebro". Ambos usan embeddings + Qdrant para búsqueda semántica, pero con propósitos diferentes.

---

# Parte A — Sistema de Memoria

## Principio fundamental

**Guardar todo no es recordar.** Una memoria humana no almacena cada segundo. Shana necesita selección inteligente:

```
Información → Analizador de importancia → Clasificación → Memoria adecuada → Recuperación cuando se necesita
```

## Capas de memoria

### 1. Perfil (¿quién es esta persona?)
Información estable, alta importancia, baja frecuencia de cambio, **editable a mano**.

```json
{
  "nombre": "...", "profesion": "Ingeniero de Software",
  "idiomas": ["Español", "Inglés"],
  "intereses": ["IA", "programación", "robótica"],
  "preferencias": { "editor": "VS Code", "sistema": "Linux" }
}
```

> En el **MVP (Fase 1)** la memoria es *solo* esta capa: un perfil simple en Postgres que se inyecta en el system prompt. Las capas siguientes llegan en la Fase 2.

### 2. Episódica (¿qué ha ocurrido?)
Eventos importantes con fecha, contexto, participantes, importancia y relación con proyectos.

```json
{ "evento": "Inicio del proyecto Shanalotte", "fecha": "2026-07-19", "tipo": "proyecto", "importancia": 10 }
```

### 3. Semántica (conocimiento consolidado)
Hechos aprendidos, conectada con RAG/Qdrant (ver Parte B).

### 4. Procedimental (¿cómo trabaja el usuario?)
Ej.: prefiere explicaciones con ejemplos, usa arquitectura MVC, documenta antes de programar, prefiere respuestas técnicas detalladas. Permite **adaptar el comportamiento** del asistente.

### 5. De proyectos
Separa conocimiento por contexto. Cada proyecto: nombre, descripción, objetivos, estado, archivos y conversaciones relacionadas.

### 6. Temporal
Información con **fecha de expiración** (una reunión próxima, una tarea, una investigación actual). Expira al completarse.

## Mem0 (Fase 2)

Mem0 será la capa principal de memoria inteligente: detectar recuerdos importantes, extraer, actualizar los existentes, eliminar contradicciones y recuperar lo relevante.

```
Conversación → Memory Extraction → Mem0 → Storage (PostgreSQL + Qdrant)
```

## Política de creación de recuerdos

No todo se guarda. Shana evalúa **importancia** (¿ayudará en el futuro?), **persistencia** (¿temporal o permanente?), **confianza** (¿viene directo del usuario?) y **repetición** (¿lo menciona varias veces?).

- "Hoy estoy cansado." → **no** guardar.
- "Soy programador y trabajo con Python." → guardar.
- "Me gusta VS Code." → guardar como preferencia.

### Qué NO entra en la memoria (regla implementada)

**Si en el turno actuó una herramienta, el turno no se memoriza.** Lo que dice
una herramienta salió de SQLite o de la web; no lo contó el usuario sobre sí
mismo, que es lo único que la memoria debe saber.

Sin esta regla, cada recordatorio y cada nota entraban además como recuerdo
difuso: se duplicaban, perdían la hora exacta y contaminaban las respuestas. Un
caso real: de *"recuérdame revisar mi claude"* Mem0 guardó *"El usuario programó
un recordatorio para revisar su **horno** Claude"*. Y como el modelo veía en su
contexto que el recordatorio "ya estaba", dejaba de llamar a la herramienta.

Corolario: la extracción se equivoca lo bastante como para necesitar limpieza.
`GET /api/memoria` lista los recuerdos con su id y `DELETE /api/memoria/{id}`
borra los inventados.

## Notas: ni memoria ni conocimiento

Una **nota** ("anota que el wifi del taller es TALLER2024") no es ninguna de las
dos cosas de este documento, y por eso tiene su propio almacén
(`backend/app/notes.py`, SQLite + FTS5):

| | Memoria | Conocimiento (RAG) | **Notas** |
|---|---|---|---|
| Origen | inferido de conversaciones | documentos que el usuario sube | el usuario la dicta |
| ¿Se resume? | sí, y se fusiona | sí, se trocea | **no, literal** |
| ¿Se descarta sola? | sí (importancia) | no | **no** |
| Recuperación | semántica | semántica | **por palabras** |
| Coste | embeddings + LLM | embeddings | **cero** |

La pregunta que se le hace a una nota ("¿qué anoté del coche?") es de palabras,
no de parecido semántico: FTS5 la responde exacta, sin gastar una llamada de
embeddings ni un byte de RAM extra. Meterlas en Qdrant habría sido responder a
la pregunta equivocada y pagar por ello. Mismo razonamiento que los
recordatorios en `db.py`.

## Actualización y conflictos

La memoria **evoluciona**, no duplica. Si antes "usaba Java" y ahora "usa Python", se marca Java como experiencia previa y Python como actual. Ante conflictos (ej. cambio de ciudad): mantener historial, marcar lo antiguo, actualizar el estado actual.

## Recuperación

Nunca se envía toda la memoria al modelo:

```
Pregunta → analizar intención → buscar recuerdos relevantes → filtrar → construir contexto → LLM
```

## Memoria por usuario y por agente

- **Por usuario:** perfil, eventos, conocimiento, proyectos, preferencias, permisos.
- **Por agente:** el agente de código recuerda lenguajes/estilo/arquitectura; el de reuniones recuerda formato favorito y personas frecuentes.

---

# Parte B — Sistema de Conocimiento (RAG)

El objetivo **no** es entrenar un modelo con los datos del usuario, sino una capa dinámica con RAG + embeddings + búsqueda semántica, para responder con información **privada** sin enviarla a servicios externos.

## Flujo

```
Documento → Extracción → Chunking → Embeddings → Vector DB (Qdrant) → Retriever → LLM → Respuesta contextual
```

## Formatos soportados

- **Documentos:** PDF, DOCX, XLSX, PPTX, TXT, Markdown.
- **Código:** Python, Java, JS/TS, C#, C++, etc. — entendiendo estructura, archivos relacionados y dependencias.
- **Imágenes:** modelos multimodales (Qwen-VL, LLaVA) para OCR/descripción.
- **Audio:** `Audio → Whisper → Texto → Knowledge Processing → RAG`.

## Knowledge Spaces

Cada usuario organiza su conocimiento en espacios aislados (Personal, Trabajo, Universidad, Programación, Proyectos, Investigación…). Un espacio representa un área; ej. el proyecto Shanalotte contiene su README, arquitectura, código, decisiones e ideas.

## Motor RAG

- **Inicial:** AnythingLLM (referencia) **o** un motor propio ligero — a evaluar por peso en la Jetson (AnythingLLM puede ser pesado para 8GB).
- **Alternativas:** LlamaIndex, LangChain, Haystack.
- **Vector DB:** Qdrant. **Archivos originales:** MinIO / S3-compatible.

## Recuperación inteligente

Nunca enviar todos los documentos al modelo:

```
Pregunta → clasificación → seleccionar Knowledge Spaces → buscar relevante → ranking → construir contexto → LLM
```

## Integraciones previstas

- **Obsidian** — sincronización con vaults Markdown.
- **Git/GitHub** — indexar repos para entender arquitectura, commits, docs y código.
- **Web** — guardar páginas: `URL → extracción → limpieza → embeddings → Knowledge Base`.

## Mantenimiento y seguridad

- Reindexación automática, detección de cambios, eliminación de versiones antiguas, historial.
- Aislamiento por espacio: el conocimiento *Personal* no es accesible por un agente *Laboral* y viceversa. Permisos, cifrado y control de acceso (ver `SECURITY.md`).

---

## Objetivo final

La memoria personal responde *"¿quién eres?"*; el conocimiento responde *"¿qué sabes?"*. Juntos permiten que Shana funcione como un **segundo cerebro digital** que acompaña al usuario durante años. No recordar conversaciones — **recordar a la persona.**
