"""Banco de pruebas para comparar modelos locales en las tareas de Shana.

No mide benchmarks académicos: mide **los fallos que hemos visto en producción**
— saltarse la herramienta, llamarla cuando no toca, contestar en otro idioma.

Uso:
    .venv/bin/python bench_modelos.py qwen2.5:3b
    .venv/bin/python bench_modelos.py qwen3:4b --repeticiones 5
    .venv/bin/python bench_modelos.py qwen2.5:3b --herramientas una --descripciones cortas

Las dos últimas opciones existen para contrastar una hipótesis: se ha leído que
los modelos pequeños fallan cuando hay varias herramientas (eligen la primera) o
cuando las descripciones pasan de 2-3 líneas. Si eso es cierto en nuestro caso,
se arregla sin cambiar de modelo.
"""
import argparse
import asyncio
import json
import sys
import time

sys.path.insert(0, ".")

from app import fechas, ollama_client, profile  # noqa: E402

# Descripciones recortadas, para comparar contra las largas que usamos hoy.
CORTAS = {
    "buscar_web": "Busca información actual en internet.",
    "crear_recordatorio": "Programa un recordatorio para el usuario.",
}

CASOS = [
    # (nombre, mensaje, herramienta esperada o None, comprobación extra)
    ("recordatorio_relativo", "Recuérdame beber agua en 10 minutos", "crear_recordatorio", "fecha"),
    ("recordatorio_dia", "Recuérdame llamar a mi madre el viernes a las 6 de la tarde", "crear_recordatorio", "fecha"),
    ("recordatorio_persona", "Recuérdame mandarle mensaje a Víctor en 2 minutos", "crear_recordatorio", "fecha"),
    ("busqueda", "Busca quién ganó el mundial de fútbol 2026", "buscar_web", None),
    ("sin_herramienta_general", "Explícame en dos frases qué es una lista en Python", None, None),
    ("sin_herramienta_perfil", "¿Cómo me llamo y a qué me dedico?", None, None),
    ("sin_herramienta_saludo", "Hola, ¿qué tal estás?", None, None),
]


def construir_tools(cuales: str, descripciones: str) -> list[dict]:
    if cuales == "ninguna":
        return []
    nombres = ["buscar_web", "crear_recordatorio"]
    tools = []
    for n in nombres:
        d = json.loads(json.dumps(ollama_client.HERRAMIENTAS[n]))  # copia
        if descripciones == "cortas":
            d["function"]["description"] = CORTAS[n]
        tools.append(d)
    return tools


async def una_vuelta(
    modelo: str, mensaje: str, tools: list[dict], sistema: str, pensar: bool | None = None
) -> dict:
    """Una llamada cruda a Ollama. No ejecuta la herramienta, solo mira si la pide."""
    import httpx

    payload = {
        "model": modelo,
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": mensaje},
        ],
        "stream": False,
        "keep_alive": -1,
    }
    if tools:
        payload["tools"] = tools
    # Los modelos razonadores (qwen3.5, gemma4) gastan cientos de tokens antes de
    # contestar. Aquí interesa medir las dos caras: aciertan más pensando, pero
    # 18s de espera por «hola» no sirven para un chat.
    if pensar is not None:
        payload["think"] = pensar

    t0 = time.monotonic()
    async with httpx.AsyncClient(timeout=180) as c:
        r = await c.post("http://localhost:11434/api/chat", json=payload)
        r.raise_for_status()
        data = r.json()
    tardanza = time.monotonic() - t0

    msg = data.get("message", {})
    llamadas = msg.get("tool_calls") or []
    nombre = llamadas[0].get("function", {}).get("name") if llamadas else None
    args = llamadas[0].get("function", {}).get("arguments", {}) if llamadas else {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {}

    return {
        "herramienta": nombre,
        "args": args,
        "texto": msg.get("content", ""),
        "segundos": tardanza,
        "tokens": data.get("eval_count", 0),
    }


def es_espanol(texto: str) -> bool:
    """Heurística tosca: basta para detectar respuestas que se van al inglés."""
    if not texto.strip():
        return True
    pistas_es = sum(texto.lower().count(p) for p in (" el ", " la ", " de ", " que ", " y ", " es ", " para "))
    pistas_en = sum(texto.lower().count(p) for p in (" the ", " is ", " of ", " and ", " to ", " you "))
    return pistas_es >= pistas_en


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("modelo")
    ap.add_argument("--repeticiones", type=int, default=3)
    ap.add_argument("--herramientas", choices=["ambas", "una", "ninguna"], default="ambas")
    ap.add_argument("--descripciones", choices=["largas", "cortas"], default="largas")
    ap.add_argument("--pensar", choices=["si", "no"], default=None,
                    help="Fuerza el modo razonamiento (solo modelos que lo soportan).")
    args = ap.parse_args()
    pensar = {"si": True, "no": False}.get(args.pensar)

    sistema = profile.build_system_prompt(
        profile.load_profile(), web_search=True, recordatorios=True
    )
    todas = construir_tools(args.herramientas, args.descripciones)

    print(f"modelo={args.modelo}  repeticiones={args.repeticiones}  "
          f"herramientas={args.herramientas}  descripciones={args.descripciones}  "
          f"pensar={args.pensar or 'por defecto'}")
    print("=" * 78)

    total_ok = total = 0
    segundos = []
    tokens = []

    for nombre, mensaje, esperada, extra in CASOS:
        # Con "una" solo se ofrece la herramienta que el caso necesita: así se
        # aísla si el problema es elegir entre varias o usarlas en absoluto.
        if args.herramientas == "una":
            tools = [t for t in todas if t["function"]["name"] == (esperada or "buscar_web")]
        else:
            tools = todas

        aciertos = 0
        detalles = []
        for _ in range(args.repeticiones):
            r = await una_vuelta(args.modelo, mensaje, tools, sistema, pensar)
            segundos.append(r["segundos"])
            tokens.append(r["tokens"])

            ok = r["herramienta"] == esperada
            if ok and extra == "fecha":
                cuando = str(r["args"].get("cuando") or "")
                # No basta con llamar a la herramienta: la fecha tiene que ser
                # interpretable, que es donde fallaba de verdad.
                ok = fechas.parsear(cuando) is not None
                if not ok:
                    detalles.append(f"fecha no interpretable: {cuando!r}")
            elif not ok:
                detalles.append(f"llamó a {r['herramienta']}")
            if esperada is None and not es_espanol(r["texto"]):
                ok = False
                detalles.append("respondió en inglés")
            aciertos += ok

        total_ok += aciertos
        total += args.repeticiones
        marca = "OK  " if aciertos == args.repeticiones else "FALLA"
        print(f"{marca} {nombre:26} {aciertos}/{args.repeticiones}"
              + (f"   {'; '.join(detalles[:2])}" if detalles else ""))

    print("=" * 78)
    media = sum(segundos) / len(segundos)
    tps = sum(tokens) / sum(segundos) if sum(segundos) else 0
    print(f"ACIERTO: {total_ok}/{total} ({100*total_ok/total:.0f}%)   "
          f"latencia media {media:.1f}s   ~{tps:.1f} tok/s")


if __name__ == "__main__":
    asyncio.run(main())
