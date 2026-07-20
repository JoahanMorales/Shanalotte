# Sistema de Agentes — Shanalotte

> **Estado: arquitectura objetivo (post-MVP, Fase 6+).** El MVP es un asistente de un solo agente. El sistema multiagente se construye **después** de tener memoria y conocimiento confiables. Este documento define hacia dónde vamos, no lo primero que se codifica.

## Filosofía

Un modelo de lenguaje por sí solo no es un asistente. Un asistente necesita: **modelo + memoria + herramientas + contexto + objetivos + permisos + acciones.**

Los agentes son la capa de razonamiento y acción. Un agente interpreta objetivos, consulta memoria y conocimiento, usa herramientas, ejecuta acciones y se comunica con otros agentes. Shana **no** depende de un único agente general: usa una arquitectura multiagente con responsabilidades claras.

## Arquitectura general

```
Usuario → Shanalotte Core → Supervisor Agent
                                   │
   ┌──────────┬──────────┬─────────┬──────────┐
 Memory     Coding    Research   Meeting    Personal
 Agent      Agent      Agent      Agent      Agent
                                   │
                              Tools / MCP
```

## Supervisor Agent

El agente principal. Su función **no** es hacer todas las tareas, sino **coordinar**: entender la intención, decidir qué agente usar, combinar respuestas, gestionar contexto y validar resultados.

> Ej. — Usuario: *"Analiza esta reunión y crea tareas."* → Supervisor delega en Meeting Agent + Memory Agent + Calendar Agent.

## Agentes especialistas

| Agente | Responsabilidad |
|--------|-----------------|
| **Memory** | Crear/actualizar/eliminar recuerdos, recuperar contexto personal. |
| **Knowledge** | Buscar documentos, RAG, resumir, comparar fuentes. |
| **Coding** | Analizar/crear/revisar código, explicar arquitectura, trabajar con repos (GitHub, Git, terminal). |
| **Meeting** | Grabar, transcribir (Whisper), resumir, extraer tareas y decisiones. (Estilo Granola.) |
| **Research** | Buscar y comparar fuentes, generar reportes, analizar documentos. |
| **Personal** | Objetivos, hábitos, planificación, recordatorios (usa calendario, memoria, tareas). |
| **Calendar** | Consultar agenda, crear eventos, recordar fechas. |
| **Email** | Analizar correos, resumir, redactar respuestas, detectar importancia. |
| **Automation** | Ejecutar acciones (mensajes, archivos, workflows) — con **permisos estrictos**. |

## Agentes personalizados

Shana debe permitir crear agentes nuevos definidos por: nombre, descripción, modelo, herramientas, memoria, permisos e instrucciones.

## Herramientas y MCP

Los agentes usan herramientas a través de un **Tool Router** y de **MCP (Model Context Protocol)** para conectar con sistemas externos: Filesystem, Database, Browser, Calendar, GitHub, Docker, APIs.

> OpenShip (la capa de despliegue, ver `ARCHITECTURE.md`) ya expone MCP integrado — se puede aprovechar aquí.

```
Agent → MCP Server → GitHub / Calendar / Filesystem / Database
```

### Búsqueda web (Research Agent)

Para que Shana investigue en internet como Claude, se le da una herramienta `buscar_web` vía **tool calling** (Ollama soporta `tools`; qwen2.5 hace function-calling):

```
pregunta → el modelo decide llamar a buscar_web(consulta)
        → backend busca (SearXNG self-hosted) y limpia las páginas
        → devuelve fragmentos → el modelo responde citando fuentes
```

Consideraciones: la búsqueda **saca la consulta del dispositivo** (modo Híbrido, opt-in — ver `SECURITY.md`); y el research serio necesita más contexto del que da el 3b en 8GB, por lo que conviene un **fallback a modelo en la nube**. Se puede adelantar como herramienta suelta antes del sistema multiagente completo. Ver `ROADMAP.md` › Fase 6.

## Permisos (ver `SECURITY.md`)

Ningún agente tiene acceso ilimitado. Cada uno tiene permisos explícitos.

- **Coding Agent:** puede leer código y crear archivos; **no** puede enviar correos ni tocar producción.
- **Automation Agent:** puede ejecutar tareas; **necesita confirmación** para eliminar archivos o cambiar servidores.

## Comunicación entre agentes

Los agentes intercambian información: *Meeting Agent* detecta una tarea → se la pasa al *Task/Personal Agent* → este crea el recordatorio.

## Ciclo de ejecución

```
Usuario → Interpretación → Planificación → Selección de agentes → Ejecución → Validación → Respuesta → Aprendizaje
```

## Memoria por agente

Cada agente puede tener memoria específica: el de código recuerda lenguajes/estilo/arquitectura; el de reuniones recuerda formato preferido y personas frecuentes.

## Objetivo

Que Shana no solo responda preguntas, sino que **comprenda objetivos, planifique acciones y ayude activamente** — un ecosistema de agentes especializados, no un chatbot.
