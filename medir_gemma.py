"""Compara los dos caminos de Shana sobre Gemma 4.

  ROUTER  (SHANA_ROUTER=1) — clasifica la intención en una llamada aparte.
  TOOLS   (SHANA_ROUTER=0) — le pasa las herramientas al modelo y él decide.

Shana usa ROUTER por defecto porque qwen2.5:3b hacía mal el tool calling. Gemma 4
sí lo hace bien, pero siempre razona antes de responder, y el router presupuesta
num_predict=8 esperando una sola palabra. Esto mide cuál gana de verdad.
"""
import json
import os
import re
import time
import urllib.request

OLLAMA = "http://127.0.0.1:11434"
# Se puede apuntar a otro modelo sin tocar el archivo, para comparar candidatos:
#     MODELO_BANCO=dommage/gemma4-e4b-qat python3 medir_gemma.py
MODELO = os.getenv("MODELO_BANCO", "gemma4:e2b-it-qat")
# Tiene que coincidir con el contexto con el que se cargó el modelo. Si no,
# Ollama lo recarga entero en la primera petición —indexa por (modelo,
# contexto)— y en una Jetson al límite eso es un OOM, no una recarga lenta.
CTX = int(os.getenv("CTX_BANCO", "8192"))

_src = open("/home/joahan/Proyectos/Shanalotte/backend/app/router.py").read()
PROMPT_CLASIFICAR = re.search(
    r'_PROMPT_CLASIFICAR = """(.*?)"""', _src, re.DOTALL
).group(1)

INTENCIONES = ["CLASES", "RECORDAR", "ANOTAR", "NOTAS", "BUSCAR", "NADA"]

CASOS = [
    ("¿qué clase tengo ahora?", "CLASES"),
    ("los jueves tengo física de 7 a 9", "CLASES"),
    ("recuérdame sacar la basura en 20 minutos", "RECORDAR"),
    ("avísame el viernes a las 6 de la tarde", "RECORDAR"),
    ("guarda que la contraseña del router es ABC123", "ANOTAR"),
    ("¿cómo se llamaba el wifi que anoté?", "NOTAS"),
    ("busca el precio del dólar hoy", "BUSCAR"),
    ("qué versión salió de Python", "BUSCAR"),
    ("hola, cómo vas", "NADA"),
    ("explícame qué es la fotosíntesis", "NADA"),
]

# Las herramientas equivalentes, para el modo TOOLS.
HERRAMIENTAS = [
    {"type": "function", "function": {
        "name": "consultar_horario", "description": "Consulta o guarda clases del horario escolar",
        "parameters": {"type": "object", "properties": {"consulta": {"type": "string"}}, "required": ["consulta"]}}},
    {"type": "function", "function": {
        "name": "crear_recordatorio", "description": "Avisa al usuario a una hora concreta",
        "parameters": {"type": "object", "properties": {
            "texto": {"type": "string"},
            "cuando": {"type": "string", "description": "las palabras del usuario tal cual, sin traducir"}},
            "required": ["texto", "cuando"]}}},
    {"type": "function", "function": {
        "name": "guardar_nota", "description": "Guarda un dato para consultarlo despues",
        "parameters": {"type": "object", "properties": {"texto": {"type": "string"}}, "required": ["texto"]}}},
    {"type": "function", "function": {
        "name": "leer_notas", "description": "Busca en las notas que el usuario guardo antes",
        "parameters": {"type": "object", "properties": {"tema": {"type": "string"}}, "required": ["tema"]}}},
    {"type": "function", "function": {
        "name": "buscar_web", "description": "Busca informacion actual en internet",
        "parameters": {"type": "object", "properties": {"consulta": {"type": "string"}}, "required": ["consulta"]}}},
]

# Qué herramienta corresponde a cada intención. NADA = no llamar ninguna.
ESPERADO_TOOL = {
    "CLASES": "consultar_horario", "RECORDAR": "crear_recordatorio",
    "ANOTAR": "guardar_nota", "NOTAS": "leer_notas",
    "BUSCAR": "buscar_web", "NADA": "NINGUNA",
}


def _pedir(payload):
    r = urllib.request.Request(
        f"{OLLAMA}/api/chat", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=400).read())


def modo_router():
    ok, toks, fallos = 0, 0, []
    t0 = time.time()
    for texto, esperado in CASOS:
        d = _pedir({"model": MODELO, "keep_alive": -1, "stream": False,
                    "think": False,
                    "messages": [{"role": "system", "content": PROMPT_CLASIFICAR},
                                 {"role": "user", "content": texto}],
                    "options": {"temperature": 0, "num_predict": 16, "num_ctx": CTX}})
        toks += d.get("eval_count", 0)
        c = (d.get("message", {}).get("content") or "").strip().upper()
        got = next((v for v in INTENCIONES if v in c), c[:16] or "VACIO")
        if got == esperado:
            ok += 1
        else:
            fallos.append(f"     '{texto[:34]}' esp={esperado} -> {got}")
    return ok, (time.time() - t0) / len(CASOS), toks / len(CASOS), fallos


def modo_tools():
    ok, toks, fallos = 0, 0, []
    t0 = time.time()
    for texto, intencion in CASOS:
        esperado = ESPERADO_TOOL[intencion]
        d = _pedir({"model": MODELO, "keep_alive": -1, "stream": False,
                    "think": False,
                    "messages": [{"role": "user", "content": texto}],
                    "tools": HERRAMIENTAS,
                    "options": {"temperature": 0, "num_ctx": CTX}})
        toks += d.get("eval_count", 0)
        tc = d.get("message", {}).get("tool_calls")
        got = tc[0]["function"]["name"] if tc else "NINGUNA"
        if got == esperado:
            ok += 1
        else:
            fallos.append(f"     '{texto[:34]}' esp={esperado} -> {got}")
    return ok, (time.time() - t0) / len(CASOS), toks / len(CASOS), fallos


for nombre, fn in (("ROUTER (SHANA_ROUTER=1)", modo_router),
                   ("TOOLS  (SHANA_ROUTER=0)", modo_tools)):
    try:
        ok, seg, tk, fallos = fn()
        print(f"\n{nombre}: {ok}/{len(CASOS)} · {seg:.1f}s por mensaje · {tk:.0f} tokens generados")
        for f in fallos:
            print(f)
    except Exception as exc:
        print(f"\n{nombre}: FALLO — {exc}")

print("\nReferencia medida antes: qwen2.5:3b en ROUTER = 9/10 con 8 tokens.")
