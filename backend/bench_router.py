"""Mide el clasificador de intención. Correr SIEMPRE tras tocar sus prompts.

El router pasó de 5 intenciones a 7 al añadir el horario, y con un modelo de 3B
eso no sale gratis: cuantas más opciones parecidas, más se equivoca. Lo que hay
que vigilar no es solo que acierte lo nuevo, sino que **no haya roto lo viejo** —
en particular HORARIO contra RECORDAR, que se parecen mucho ("los martes tengo
mates a las 11" lleva día y hora, igual que agendar algo).

    cd backend && .venv/bin/python bench_router.py
"""
import asyncio
import time
from collections import Counter

from app import router

# (mensaje, intención esperada). Los de HORARIO/CLASE salen de cómo habla el
# usuario de verdad ("mates", "me toca", "ahorita"), no de español de manual.
CASOS = [
    # --- CLASES (contar): dictar o corregir -------------------------------
    ("los martes tengo matemáticas de 11 a 13", router.CLASES),
    ("los lunes y miércoles tengo física de 7 a 9", router.CLASES),
    ("mates me toca en el salón A-204 del edificio 3", router.CLASES),
    ("química es en el laboratorio 2", router.CLASES),
    ("agrega programación los jueves a las 4", router.CLASES),
    ("el profesor de cálculo es Ramón", router.CLASES),
    ("este semestre llevo historia los viernes de 9 a 11", router.CLASES),
    ("cambia física al edificio 1", router.CLASES),
    # --- CLASES (preguntar) ---------------------------------
    ("¿qué clase tengo ahora?", router.CLASES),
    ("¿dónde me toca ahorita?", router.CLASES),
    ("¿qué me toca el jueves?", router.CLASES),
    ("¿a qué hora es mi próxima clase?", router.CLASES),
    ("en qué salón tengo la siguiente clase", router.CLASES),
    ("¿tengo clases mañana?", router.CLASES),
    # --- RECORDAR: lo que NO debe irse a HORARIO -------------------------
    ("recuérdame llamar a mi madre el viernes a las 6", router.RECORDAR),
    ("avísame en 10 minutos", router.RECORDAR),
    ("agenda una reunión con Víctor el jueves a las 5", router.RECORDAR),
    ("tengo junta el miércoles a las 11, agéndalo", router.RECORDAR),
    ("recuérdame entregar la tarea de mates el lunes", router.RECORDAR),
    ("ponme el dentista el martes a las 4", router.RECORDAR),
    # --- ANOTAR ----------------------------------------------------------
    ("anota que el wifi del taller es TALLER2024", router.ANOTAR),
    ("guarda que Melanie cumple el 27 de febrero", router.ANOTAR),
    ("ten en cuenta que mi jefe se llama Ramón", router.ANOTAR),
    ("agrega una nota de que el coche es un Iveco", router.ANOTAR),
    # --- NOTAS -----------------------------------------------------------
    ("¿qué anoté sobre el wifi?", router.NOTAS),
    ("qué tenía apuntado del camión", router.NOTAS),
    ("dime qué guardé sobre Marta", router.NOTAS),
    # --- BUSCAR ----------------------------------------------------------
    ("busca quién ganó el mundial de 2026", router.BUSCAR),
    ("¿salió ya la nueva versión de Python?", router.BUSCAR),
    ("qué tiempo hace en Madrid", router.BUSCAR),
    # --- NADA ------------------------------------------------------------
    ("hola, ¿qué tal estás?", router.NADA),
    ("explícame qué es una lista en Python", router.NADA),
    ("gracias, eres un sol", router.NADA),
    ("¿cómo me llamo?", router.NADA),
    ("estoy cansado", router.NADA),
]


async def main() -> None:
    aciertos = 0
    fallos = []
    por_intencion = Counter()
    total_por_intencion = Counter()
    t0 = time.monotonic()

    for mensaje, esperado in CASOS:
        total_por_intencion[esperado] += 1
        t = time.monotonic()
        obtenido = await router.clasificar(mensaje)
        dt = time.monotonic() - t
        if obtenido == esperado:
            aciertos += 1
            por_intencion[esperado] += 1
            print(f"  ok    {esperado:9} {dt:4.1f}s  {mensaje[:48]}")
        else:
            fallos.append((mensaje, esperado, obtenido))
            print(f"  FALLA {esperado:9} -> {obtenido:9} {dt:4.1f}s  {mensaje[:40]}")

    total = len(CASOS)
    print("=" * 72)
    print(f"ACIERTO {aciertos}/{total} ({100 * aciertos // total}%)   "
          f"{time.monotonic() - t0:.0f}s en total")
    print()
    for intencion in sorted(total_por_intencion):
        n, d = por_intencion[intencion], total_por_intencion[intencion]
        marca = "" if n == d else "   <-- mirar"
        print(f"  {intencion:9} {n}/{d}{marca}")
    if fallos:
        print()
        print("Fallos:")
        for mensaje, esperado, obtenido in fallos:
            print(f"  {esperado} -> {obtenido}: {mensaje}")


if __name__ == "__main__":
    asyncio.run(main())
