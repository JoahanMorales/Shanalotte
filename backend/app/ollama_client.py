"""Cliente mínimo para hablar con Ollama (modelo local)."""
import json
from collections.abc import AsyncIterator

import httpx

from . import config, horario, notes, reminders, websearch

# Herramienta que se le ofrece al modelo. Ollama pasa `tools` al modelo y qwen2.5
# decide solo si la llama. Ver ROADMAP.md › Fase 6 y websearch.py.
BUSCAR_WEB = {
    "type": "function",
    "function": {
        "name": "buscar_web",
        # Descripción deliberadamente corta. Medido: con descripciones de 5-6
        # líneas el acierto de las herramientas caía del 94% al 80%, y el caso
        # "recuérdame X el viernes a las 6" fallaba 5 de 5 veces. Un modelo de
        # 3b se satura con instrucciones aquí; su sitio es el system prompt.
        "description": "Busca información actual en internet.",
        "parameters": {
            "type": "object",
            "properties": {
                "consulta": {
                    "type": "string",
                    "description": "Qué buscar, en lenguaje natural (ej. 'quién ganó el mundial 2026').",
                }
            },
            "required": ["consulta"],
        },
    },
}

# Cuántas veces se le deja pedir herramientas antes de obligarlo a responder.
# Con un 3b conviene ser estricto: si no le sirvió una búsqueda, encadenar más
# sólo llena el contexto de 4096 tokens y empeora la respuesta.
MAX_TOOL_ROUNDS = 2


async def _stream_round(
    client: httpx.AsyncClient, messages: list[dict], tools: list[dict] | None
) -> AsyncIterator[tuple[str, object]]:
    """Una llamada a /api/chat. Emite ("texto", token) y ("tool_call", llamada)."""
    # keep_alive=-1: el modelo queda cargado en la GPU indefinidamente. En la Jetson
    # (8GB, memoria fragmentada) recargar un modelo grande falla por OOM, así que evitamos
    # que se descargue. Ver RUNBOOK.md.
    payload: dict = {
        "model": config.SHANA_MODEL,
        "messages": messages,
        "stream": True,
        "keep_alive": -1,
        # Razonar solo cuando hay herramientas.
        #
        # Medido con bench_modelos.py sobre gemma4:e2b, 3 repeticiones:
        #
        #     con tools, pensando ....... 95% acierto, 13.6s
        #     con tools, sin pensar ..... 57% acierto,  2.9s
        #
        # Sin razonar deja de llamar a crear_recordatorio: no es que elija mal
        # la herramienta, es que no llama a ninguna. Pero para redactar prosa el
        # razonamiento no aporta nada y multiplica el tiempo por siete, así que
        # se apaga cuando no hay herramientas — que con SHANA_ROUTER=1 es
        # siempre, porque el router ya decidió y la llamada final va sin tools.
        "think": True if tools else config.PENSAR,
        "options": {"num_ctx": config.NUM_CTX},
    }
    if tools:
        payload["tools"] = tools

    async with client.stream(
        "POST", f"{config.OLLAMA_URL}/api/chat", json=payload
    ) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = chunk.get("message", {})
            token = message.get("content", "")
            if token:
                yield "texto", token
            for call in message.get("tool_calls") or []:
                yield "tool_call", call
            if chunk.get("done"):
                break


CREAR_RECORDATORIO = {
    "type": "function",
    "function": {
        "name": "crear_recordatorio",
        "description": "Programa un recordatorio para el usuario.",
        "parameters": {
            "type": "object",
            "properties": {
                "texto": {
                    "type": "string",
                    "description": "Qué recordarle, en segunda persona (ej. 'Comprar croquetas para Kuma').",
                },
                "cuando": {
                    "type": "string",
                    "description": "Cuándo, tal cual lo dijo el usuario: 'el viernes a las 6'.",
                },
            },
            "required": ["texto", "cuando"],
        },
    },
}

CREAR_NOTA = {
    "type": "function",
    "function": {
        "name": "crear_nota",
        "description": "Guarda información que el usuario quiere consultar después.",
        "parameters": {
            "type": "object",
            "properties": {
                "texto": {
                    "type": "string",
                    "description": "El contenido a guardar, completo (ej. 'El wifi del taller es TALLER2024').",
                },
                "titulo": {
                    "type": "string",
                    "description": "Nombre corto de la nota (ej. 'Wifi del taller').",
                },
            },
            "required": ["texto"],
        },
    },
}

BUSCAR_NOTAS = {
    "type": "function",
    "function": {
        "name": "buscar_notas",
        "description": "Consulta las notas que el usuario guardó antes.",
        "parameters": {
            "type": "object",
            "properties": {
                "consulta": {
                    "type": "string",
                    "description": "Sobre qué busca (ej. 'el wifi del taller').",
                },
            },
            "required": ["consulta"],
        },
    },
}

GUARDAR_HORARIO = {
    "type": "function",
    "function": {
        "name": "guardar_horario",
        "description": "Guarda o corrige las clases de la escuela del usuario.",
        "parameters": {
            "type": "object",
            "properties": {
                "clases": {
                    "type": "array",
                    "description": "Cada clase con lo que se sepa: materia, dia, inicio, fin, salon, edificio, profesor.",
                    "items": {"type": "object"},
                },
            },
            "required": ["clases"],
        },
    },
}

CONSULTAR_HORARIO = {
    "type": "function",
    "function": {
        "name": "consultar_horario",
        "description": "Dice qué clase tiene el usuario ahora y cuál es la siguiente.",
        "parameters": {
            "type": "object",
            "properties": {
                "consulta": {
                    "type": "string",
                    "description": "La pregunta tal cual (ej. '¿qué clase tengo ahora?').",
                },
            },
            "required": [],
        },
    },
}

# Nombre -> definición. `stream_chat` recibe qué nombres están habilitados.
HERRAMIENTAS = {
    "buscar_web": BUSCAR_WEB,
    "crear_recordatorio": CREAR_RECORDATORIO,
    "crear_nota": CREAR_NOTA,
    "buscar_notas": BUSCAR_NOTAS,
    "guardar_horario": GUARDAR_HORARIO,
    "consultar_horario": CONSULTAR_HORARIO,
}


def mensajes_de_herramienta(nombre: str, args: dict, contenido: str) -> list[dict]:
    """Cómo se le cuenta al modelo lo que hizo una herramienta.

    Van **siempre en pareja**: primero el `assistant` que dice que la llamó, y
    después el `tool` con el resultado. Un mensaje `tool` suelto parece
    equivalente —lleva el mismo texto— y no lo es: la plantilla de chat de
    Gemma 4 **descarta** un `tool` que no venga precedido de su `tool_calls`, y
    el modelo responde como si la herramienta no hubiera devuelto nada.

    Se notó al cambiar de modelo. Con qwen2.5 el mensaje suelto colaba, así que
    el router llevaba tiempo mandándolo así; con Gemma, `buscar_notas`
    encontraba la nota y Shana contestaba «no tengo ninguna nota guardada».
    Medido contra Ollama con el mismo contenido: sin la pareja no lo ve, con la
    pareja lo lee y lo cita.

    Por eso vive aquí y no en `main.py`: el modo `tools` de `stream_chat` ya
    construye la pareja con las llamadas reales del modelo, y las dos rutas
    tienen que hablarle a Ollama igual.
    """
    return [
        {"role": "assistant", "content": "",
         "tool_calls": [{"function": {"name": nombre, "arguments": args or {}}}]},
        {"role": "tool", "name": nombre, "content": contenido},
    ]


def _tool_args(call: dict) -> dict:
    """Saca los argumentos de una llamada, tolerando formatos raros."""
    args = call.get("function", {}).get("arguments", {})
    if isinstance(args, str):
        # Algunos modelos devuelven los argumentos como JSON en texto.
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return {}
    return args if isinstance(args, dict) else {}


async def _ejecutar(
    nombre: str, args: dict, user_id: str, mensaje_usuario: str = ""
) -> tuple[dict, dict]:
    """Ejecuta una herramienta. Devuelve (evento_inicio, evento_resultado).

    El evento de resultado lleva `contenido`, que es lo que se le devuelve al
    modelo, y el resto de campos son para pintar la interfaz.
    """
    if nombre == "buscar_web":
        consulta = str(args.get("consulta") or args.get("query") or "").strip()
        if not consulta:
            return ({"type": "tool_start", "tool": nombre, "detalle": ""},
                    {"type": "tool_result", "tool": nombre, "sources": [],
                     "contenido": "Se llamó buscar_web sin consulta. Pide aclaración."})
        texto, fuentes = await websearch.run(consulta)
        return ({"type": "tool_start", "tool": nombre, "detalle": consulta},
                {"type": "tool_result", "tool": nombre, "sources": fuentes,
                 "contenido": texto})

    if nombre == "crear_recordatorio":
        texto = str(args.get("texto") or "").strip()
        cuando = str(args.get("cuando") or "").strip()
        # El 3b a veces llama a la herramienta pero se deja el «cuándo» vacío
        # (1 de cada 3 veces, medido). Antes de rendirse, se intenta sacar la
        # fecha del mensaje original del usuario, que es donde estaba.
        if not cuando and mensaje_usuario:
            cuando = mensaje_usuario
        res = reminders.crear(user_id, texto or mensaje_usuario, cuando)
        # Segundo intento sobre el mensaje original: el modelo a veces manda
        # basura en «cuando» ('ahora', 'pronto') teniendo la fecha delante.
        if not res["ok"] and mensaje_usuario and cuando != mensaje_usuario:
            res = reminders.crear(user_id, texto or mensaje_usuario, mensaje_usuario)
        return ({"type": "tool_start", "tool": nombre, "detalle": texto},
                {"type": "tool_result", "tool": nombre, "ok": res["ok"],
                 "cuando": res.get("cuando_local"), "detalle": texto,
                 "avisos": res.get("avisos", 1),
                 "contenido": res["mensaje"]})

    if nombre == "crear_nota":
        texto = str(args.get("texto") or "").strip() or mensaje_usuario
        res = notes.crear(user_id, texto, str(args.get("titulo") or ""))
        return ({"type": "tool_start", "tool": nombre, "detalle": texto[:80]},
                {"type": "tool_result", "tool": nombre, "ok": res["ok"],
                 "detalle": res.get("titulo") or texto[:80],
                 "nota_id": res.get("id"), "contenido": res["mensaje"]})

    if nombre == "guardar_horario":
        crudas = args.get("clases")
        if isinstance(crudas, dict):
            crudas = [crudas]
        if not isinstance(crudas, list):
            crudas = []

        hechas, fallos = [], []
        for c in crudas:
            if not isinstance(c, dict):
                continue
            materia = str(c.get("materia") or "").strip()
            if not materia:
                continue
            salon = str(c.get("salon") or "")
            edificio = str(c.get("edificio") or "")
            profesor = str(c.get("profesor") or "")
            # Sin día ni hora, esto no es una clase nueva sino un dato sobre una
            # que ya existe («mates me toca en el A-204»). Es el `if` que evita
            # tener que enseñarle al modelo a distinguir dos operaciones.
            if not c.get("dia") and not c.get("inicio"):
                res = horario.situar(user_id, materia, salon, edificio, profesor)
            else:
                res = horario.guardar(
                    user_id, materia, c.get("dia"), str(c.get("inicio") or ""),
                    str(c.get("fin") or ""), salon, edificio, profesor)
            (hechas if res["ok"] else fallos).append(res["mensaje"])

        if not hechas and not fallos:
            return ({"type": "tool_start", "tool": nombre, "detalle": ""},
                    {"type": "tool_result", "tool": nombre, "ok": False,
                     "contenido": "No se entendió ninguna clase. Pide que lo repita "
                                  "con materia, día y hora."})
        partes = []
        if hechas:
            partes.append("Guardado: " + " ".join(hechas))
        if fallos:
            # Los fallos se le devuelven al modelo para que los cuente, en vez de
            # tragárselos: callar aquí es lo que hace creer que quedó guardado.
            partes.append("No se pudo: " + " ".join(fallos))
        return ({"type": "tool_start", "tool": nombre,
                 "detalle": f"{len(hechas)} clase(s)"},
                {"type": "tool_result", "tool": nombre, "ok": bool(hechas),
                 "detalle": f"{len(hechas)} guardada(s), {len(fallos)} con problema",
                 "contenido": " ".join(partes)})

    if nombre == "consultar_horario":
        texto = horario.resumen(user_id)
        return ({"type": "tool_start", "tool": nombre, "detalle": ""},
                {"type": "tool_result", "tool": nombre, "ok": True,
                 "detalle": "horario", "contenido": texto})

    if nombre == "buscar_notas":
        consulta = str(args.get("consulta") or "").strip() or mensaje_usuario
        encontradas = notes.buscar(user_id, consulta)
        return ({"type": "tool_start", "tool": nombre, "detalle": consulta[:80]},
                {"type": "tool_result", "tool": nombre, "ok": True,
                 "encontradas": len(encontradas),
                 "contenido": notes.formato_para_modelo(encontradas)})

    return ({"type": "tool_start", "tool": nombre, "detalle": ""},
            {"type": "tool_result", "tool": nombre,
             "contenido": f"La herramienta {nombre} no existe."})


async def ejecutar(nombre: str, args: dict, user_id: str, mensaje_usuario: str = "") -> tuple[dict, dict]:
    """Ejecuta una herramienta desde fuera (lo usa `router.py`).

    Misma implementación que usa el modo con `tools`, para que las dos rutas no
    se separen: si se arregla un caso raro aquí, se arregla en las dos.
    """
    return await _ejecutar(nombre, args, user_id, mensaje_usuario)


async def stream_chat(
    messages: list[dict],
    herramientas: list[str] | None = None,
    user_id: str = "",
) -> AsyncIterator[dict]:
    """Envía mensajes a Ollama y emite **eventos tipados** de la respuesta.

    `messages` es una lista de {"role": "system"|"user"|"assistant", "content": str}.
    Si `allow_tools`, el modelo puede pedir `buscar_web`; se ejecuta la búsqueda,
    se le devuelve el resultado y se vuelve a llamar para que redacte la respuesta.

    Eventos emitidos (la interfaz los consume como NDJSON, ver main.py):
      {"type": "token",       "text": str}        fragmento de la respuesta
      {"type": "tool_start",  "query": str}       empezó una búsqueda web
      {"type": "tool_result", "sources": [...]}   fuentes encontradas

    Van tipados a propósito: incrustar marcadores dentro del texto obligaría a la
    interfaz a adivinar con regex qué es contenido y qué es señal, y se rompería
    en cuanto el modelo escribiera algo parecido al marcador.
    """
    conversation = list(messages)
    disponibles = [HERRAMIENTAS[n] for n in (herramientas or []) if n in HERRAMIENTAS]
    ultimo_usuario = next(
        (m["content"] for m in reversed(messages) if m.get("role") == "user"), ""
    )

    async with httpx.AsyncClient(timeout=None) as client:
        for round_number in range(MAX_TOOL_ROUNDS + 1):
            # En la última vuelta se retiran las herramientas: así se garantiza que
            # el modelo produzca una respuesta en vez de pedir otra llamada.
            tools = disponibles if disponibles and round_number < MAX_TOOL_ROUNDS else None

            pending: list[dict] = []
            async for kind, item in _stream_round(client, conversation, tools):
                if kind == "texto":
                    yield {"type": "token", "text": item}
                else:
                    pending.append(item)  # type: ignore[arg-type]

            if not pending:
                return

            conversation.append({"role": "assistant", "content": "", "tool_calls": pending})
            for call in pending:
                nombre = call.get("function", {}).get("name", "")
                inicio, resultado = await _ejecutar(
                    nombre, _tool_args(call), user_id, ultimo_usuario
                )
                yield inicio
                contenido = resultado.pop("contenido", "")
                yield resultado
                conversation.append(
                    {"role": "tool", "name": nombre, "content": contenido}
                )


async def warmup() -> None:
    """Precarga el modelo en la GPU y lo fija (keep_alive=-1). Best-effort."""
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            await client.post(
                f"{config.OLLAMA_URL}/api/generate",
                json={
                    "model": config.SHANA_MODEL,
                    "prompt": "ok",
                    "stream": False,
                    "keep_alive": -1,
                    # El contexto TIENE que ser el mismo que usan el chat y el
                    # router. Ollama indexa el modelo cargado por (modelo,
                    # contexto): si el warmup lo carga a 4096 y luego llega una
                    # petición a 8192, recarga el modelo entero y la respuesta
                    # tarda 40s en vez de 2s. Medido.
                    "options": {"num_ctx": config.NUM_CTX},
                },
            )
    except httpx.HTTPError:
        pass


async def is_ready() -> bool:
    """Comprueba si Ollama responde (para el health check)."""
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{config.OLLAMA_URL}/api/tags")
            return r.status_code == 200
    except httpx.HTTPError:
        return False
