# Runbook — operación de Shanalotte en la Jetson

Guía práctica para levantar y operar Shana. Complementa `ARCHITECTURE.md` (diseño) con los comandos reales y lo aprendido en la Jetson Orin Nano Super (8GB).

## Arranque rápido (Fase 1)

Ollama corre nativo (servicio systemd, arranca solo). El backend, en un venv:

```bash
cd ~/Proyectos/Shanalotte/backend
SHANA_MODEL=qwen2.5:3b .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
# -> http://<ip-jetson>:8000   (chat + perfil, sirve la PWA)
```

Con el servicio systemd instalado (ver más abajo) basta:
```bash
sudo systemctl start shanalotte-backend
```

## Ollama y modelos

Ollama es **nativo** (no Docker) porque así usa bien la GPU de la Jetson. Comprobar:
```bash
ollama ps        # PROCESSOR debe decir "100% GPU"
ollama list      # modelos descargados
```

Modelos usados y su realidad en 8GB (memoria unificada CPU+GPU):

| Modelo | Peso | ¿Carga con GUI encendida? |
|--------|------|---------------------------|
| `qwen2.5:3b`   | ~1.9GB | Sí, **tras soltar caché** (ver abajo) o headless. Es el objetivo. |
| `qwen2.5:1.5b` | ~1.0GB | A veces; depende de la fragmentación. Fallback. |
| `qwen2.5:0.5b` | ~0.5GB | Siempre, pero es tonto: solo para probar la tubería. |

### Comparativa de modelos (medida, no de fichas técnicas)

`backend/bench_modelos.py` mide **los fallos que hemos visto en producción**: saltarse
la herramienta, llamarla cuando no toca, y dar un «cuándo» que `fechas.py` no sabe leer.

```bash
cd backend && .venv/bin/python bench_modelos.py qwen2.5:3b --repeticiones 3 --descripciones cortas
```

| Modelo | Acierto | Latencia | Veredicto |
|--------|---------|----------|-----------|
| **`gemma4:e2b-it-qat`** | **95%** | 13.6s | **En uso.** Necesita razonar para el tool calling; sin razonar baja a 57%. Ver abajo. |
| `qwen2.5:3b` | 93% | 2.4s | Anterior. Sigue siendo el más rápido; se cambió por precisión y memoria. |
| `qwen3.5:4b` | **100%** | 6.1s | **El mejor, pero no cabe con la memoria.** Ver abajo. |
| `granite4.1:3b` | 86% | 2.5s | Cabe y no es razonador, pero se salta la herramienta en «recuérdame mandarle mensaje a Víctor». |
| `qwen3.5:2b` | 64% | 4.2s | El 2B no hereda nada del 4B: se salta la herramienta y busca en internet para «¿cómo me llamo?». |
| `llama3.2:3b` | 57% | 3.1s | Descartado: 12/12 en los casos con herramienta, pero llama a `buscar_web` en **9 de 9** en los que no tocaba — hasta con «Hola, ¿qué tal estás?». |
| `qwen3:4b` | — | 43s | Descartado: es un modelo razonador. 724 tokens de «pensamiento» para decir «hola»; `think=False` y `/no_think` no lo desactivan en Ollama. |
| `gemma3:4b` | — | — | Descartado: `{"error":"gemma3:4b does not support tools"}`. Sin tool-calling no puede buscar ni crear recordatorios. |
| `gemma4:e4b` (solo texto) | — | — | **Cabe pero no se usa.** Ver «El E4B y el proyector» abajo. |
| `qwen2.5:7b` | — | — | **No cabe.** Pide un buffer CUDA de 4.37GB y falla con 5.9GB libres. |
| `mistral:7b` | — | — | **No cabe.** Igual: 4.30GB, OOM con 5.9GB libres y 258Mi de caché. |

## Gemma 4: cuándo razonar y cuándo no

Gemma 4 razona antes de contestar. Eso se puede apagar con `think: false`, y la
decisión **no es la misma para todas las tareas**. Medido con `bench_modelos.py`,
3 repeticiones:

| Tarea | Con razonamiento | Sin razonamiento |
|---|---|---|
| Tool calling | **95%**, 13.6s | **57%**, 2.9s |
| Clasificar intención (router) | 9/10, 9.8s | **9/10, 1.3s** |
| Extraer hechos (Mem0) | 5/5 hechos | **5/5 hechos, igual** |
| Redactar prosa | igual | **igual, 7x más rápido** |

Sin razonar, el tool calling no es que elija mal la herramienta: **no llama a
ninguna**. Los tres casos de recordatorio devuelven `None`.

Por eso `ollama_client.py` razona **solo cuando hay herramientas** en el payload.
Con `SHANA_ROUTER=1` eso no pasa nunca —el router ya decidió y la llamada final
va sin tools— así que en la práctica Shana corre siempre sin razonar. Si alguien
pone `SHANA_ROUTER=0`, el razonamiento se enciende solo y el tool calling sigue
funcionando.

**Cuidado con Mem0.** Arma su payload a mano y nunca manda `think`, así que hacía
razonar a Gemma en cada extracción: las respuestas alternaban entre 3s y 30s
según si esa petición tocaba la memoria. Se envuelve `Client.chat` desde
`memory.py`; no se parchea el venv para que sobreviva a un reinstall.

## El contexto tiene que ser el mismo en todas partes

Ollama indexa el modelo cargado por **(modelo, contexto)**. Dos clientes que
pidan contextos distintos hacen que recargue el modelo entero entre una petición
y otra: ~12s, o un OOM si la page cache está sucia.

Pasó dos veces mientras se migraba a Gemma:

1. `warmup()` cargaba sin `num_ctx` (4096) y el chat pedía 8192.
2. Mem0 no expone `num_ctx`, así que usaba el default del servidor.

El segundo no se puede arreglar desde Shana. La solución es fijar
`OLLAMA_CONTEXT_LENGTH=8192` en el servidor
(`infrastructure/ollama-shana.conf`): así todos los clientes coinciden sin que
ninguno tenga que saberlo. Tiene que ser el mismo valor que `SHANA_NUM_CTX`.

Ese archivo también pone `OLLAMA_KEEP_ALIVE=-1`. Con el default de 5m el modelo
se descargaba tras un rato de silencio y la recarga siguiente arriesgaba OOM.

## El E4B y el proyector

El `gemma4:e4b-it-qat` oficial no cabe: 5.15GB de pesos + 0.99GB de proyector de
visión. Pero Shana solo maneja texto, así que ese proyector es peso muerto. Se
puede construir una variante sin él (`infrastructure/Modelfile.e4b-texto`,
partiendo de la cuantización de `dommage/gemma4-e4b-qat`, 4.22GB de pesos):

| Variante | Total | ¿Carga? | Libre después |
|---|---|---|---|
| E4B oficial | 6.14GB | No | — |
| E4B de dommage | 5.21GB | No | — |
| **E4B solo texto** | **4.2GB** | **Sí** | **160 MiB** |

Y en el router saca **10/10**, mejor que el 9/10 del E2B.

**Aun así no se usa.** Bajar el contexto de 8192 a 4096 solo liberó 25 MiB: el
techo no es el KV cache, es el modelo. No hay ningún contexto que deje margen
decente, y a 8192 murió pidiendo un buffer de 154 MiB cuando había 135. Un
asistente que corre todo el día a 150 MiB del borde se cae con el primer pico.

Señal amarilla adicional: esa cuantización comunitaria saca 5/10 en tool calling
frente al 8/10 del E2B. No afecta con `ROUTER=1`, pero sugiere que el recorte le
hizo daño a algo.

Los 7B no son viables con el escritorio encendido, y no por poco. Ambos fallan con
la caché recién soltada (258Mi) y 5.9GB libres pidiendo ~4.3GB. Los pesos son solo
una parte: encima van la caché KV, el grafo de cómputo y el contexto de CUDA
(~600MB), y todo eso compite con los ~1.3GB que ya ocupan escritorio y servicios
sobre un total de 7.4GB. `OLLAMA_KV_CACHE_TYPE=q8_0` no rescata esto: encoge la
caché KV, no los **pesos**, que son lo que no entra.

Bajar a q3 sí cabría, pero no se ha probado a propósito: la cuantización agresiva
degrada primero la salida estructurada (JSON de tool-calling), que es justo lo que
medimos. Un 7B en q3 que se equivoque al llamar herramientas es peor que el 3B en q4.

La única vía real para un 7B es **headless** (abajo), que libera el ~1.5GB del
escritorio y da un arranque sin fragmentar. Coste: se pierde el escritorio remoto
(RustDesk); se administra por SSH sobre Tailscale.

### El límite real no es el acierto: es convivir con el embedder

`qwen3.5:4b` **es mejor modelo**: 42/42, y arregla justo los fallos que sufrimos en
producción (devolvía `'in 10 minutes'` en inglés, `'unos minutos'`, `'el minuto
siguiente'` — «cuandos» que `fechas.py` no puede leer). Con `"think": false` mantiene
el 100% y baja de 18.3s a 6.1s. En `qwen3:4b` desactivar el pensamiento no funcionaba;
en `qwen3.5` sí.

Y aun así **no se adopta**, por algo que no sale en ningún benchmark:

```bash
# qwen3.5:4b cargado (2.9GB), se pide un embedding... y Ollama lo DESALOJA
curl -s -X POST localhost:11434/api/embed -d '{"model":"nomic-embed-text","input":"x"}'
ollama ps    # solo queda nomic-embed-text; el modelo de chat ya no está
```

`qwen2.5:3b` (2.1GB) + `nomic-embed-text` (323MB) conviven sin problema; con 2.9GB
Ollama decide que no caben y expulsa el de chat, **pese a `keep_alive: -1`**. Como la
extracción de memoria corre en segundo plano después de *cada* respuesta, el 4B se
estaría recargando continuamente — y recargar es justo la operación que revienta por
OOM en esta máquina.

Conclusión: el techo de la Jetson no está en el acierto del modelo, está en **cuánto
deja libre para el resto del sistema**. Si algún día se pasa a headless, `qwen3.5:4b`
es el candidato inmediato: ahí sí cabría junto al embedder, y el 100% se traduciría en
recordatorios que dejan de fallar por fechas ilegibles.

Conclusión práctica: **la mejora no está en el modelo local, está en el prompt**.
Recortar las descripciones de las herramientas subió el acierto del 80% al 94% sin
cambiar de modelo. Para tareas que un 3B no puede hacer, el camino es el fallback
opt-in a modelo cloud de `ARCHITECTURE.md`, no forzar un 7B en 8GB compartidos.

## ⚠️ Problema de memoria (y su solución)

En la Jetson la RAM es **unificada** y se **fragmenta** con el escritorio (GNOME, Chrome, anydesk, Xorg). Síntoma al cargar un modelo:

```
cudaMalloc failed: out of memory
alloc_tensor_range: failed to allocate CUDA0 buffer of size ...
```

Aunque `free -h` muestre GB libres, no hay un **bloque contiguo** suficiente. Soluciones, de menor a mayor impacto:

1. **Soltar la caché** (rápido, no pierdes la sesión gráfica):
   ```bash
   sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'
   sudo systemctl restart ollama    # opcional: limpia el asignador de Ollama
   ```
2. **Cerrar apps pesadas** (Chrome, editores).
3. **Headless (solución definitiva para un servidor):**
   ```bash
   sudo systemctl set-default multi-user.target   # arranca sin escritorio
   sudo reboot                                    # entra luego por SSH / Tailscale
   # volver al escritorio: sudo systemctl set-default graphical.target
   ```

> El **swap NO ayuda** a cargar el modelo: la GPU no usa swap (ver `ARCHITECTURE.md` › *Memoria y swap*). El swap solo evita que se caigan otros procesos por OOM.

### Modelo siempre cargado (evita recargas que fallan)

El backend pide el modelo con `keep_alive: -1` y hace una **precarga** al arrancar, para que el
modelo quede fijado en la GPU y no se descargue por inactividad (recargarlo suele fallar por OOM).

El `keep_alive` **global** de Ollama, en cambio, es de 5 minutos, en
`/etc/systemd/system/ollama.service.d/shana.conf`:

```ini
[Service]
Environment=OLLAMA_KEEP_ALIVE=5m
Environment=OLLAMA_FLASH_ATTENTION=1
Environment=OLLAMA_KV_CACHE_TYPE=q8_0
```

Es a propósito: `nomic-embed-text` (memoria) solo se usa unos segundos por conversación,
y con el global en `-1` se quedaba residente ocupando ~850MB que hacían falta para el
modelo de chat. El de chat sigue fijado aparte, por petición, desde `ollama_client.py`.

> Cuidado con los drop-ins: systemd **solo lee `*.conf`**, ignora en silencio cualquier
> otra extensión, y aplica los archivos en orden alfabético (el último gana). Si una
> variable no se aplica, `systemctl show ollama -p Environment` dice la verdad;
> `ls` del directorio dice por qué.

Si ves un OOM en un buffer **pequeño** (ej. `kv cache`, ~100-150MB) en vez de en los pesos (~1.9GB),
es que intentos fallidos previos **fragmentaron la memoria de la GPU**. Solución:
```bash
sudo systemctl restart ollama    # libera lo que dejaron los intentos fallidos
sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'
```

### Conclusión práctica

Con el **escritorio encendido** (GNOME + Chrome + anydesk) en 8GB, cargar un 3B es una lucha
constante contra la fragmentación. **La solución real es correr headless** (abajo): arranque limpio,
~6GB para el modelo, y el 3B carga siempre sin trucos. Se administra por SSH sobre Tailscale.

## Diagnóstico útil

```bash
free -h                              # RAM y buff/cache
nvidia-smi                           # GPU / CUDA
journalctl -u ollama -n 30 --no-pager   # errores de carga de modelo
curl -s localhost:8000/health        # estado del backend + ollama_ready
```

## Acceso desde el teléfono

Ver `infrastructure/` (Tailscale). El backend debe escuchar en `0.0.0.0`.

## Búsqueda web

Shana puede buscar en internet con la herramienta `buscar_web` (tool calling de Ollama).
Está **encendida por defecto**; apagarla la devuelve al modo estrictamente local:

```bash
SHANA_WEB_SEARCH=0 .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Probar la búsqueda aislada, sin pasar por el modelo:

```bash
cd backend && .venv/bin/python -c "
import asyncio, sys; sys.path.insert(0,'.')
from app import websearch
print(asyncio.run(websearch.run('quien gano el mundial 2026')))"
```

**Si Shana dice que buscó pero da datos viejos:** casi siempre es que la herramienta no
se está ofreciendo (`SHANA_WEB_SEARCH=0`, o el backend no se reinició tras un cambio).
El modelo **alucina haber buscado** cuando no tiene tools — no sabe que no las tiene.
Verifica que el stream incluya la línea `🔎 Buscando: …`: si no aparece, no hubo búsqueda.

**Si no devuelve resultados:** DuckDuckGo responde vacío sin User-Agent de navegador
(ya va uno en `websearch.py`) y puede limitar por ráfagas de consultas. Reintenta.
Al ser scraping, un cambio de HTML en DDG rompe el parser — ahí toca migrar a SearXNG.

## Memoria (Fase 2): Qdrant + Mem0

```bash
sg docker -c "docker compose up -d qdrant"     # levantar (~120 MB de RAM)
curl -s localhost:6333/collections             # ver colecciones
# ver los recuerdos guardados
curl -s -X POST localhost:6333/collections/shana_memoria/points/scroll \
  -H 'Content-Type: application/json' -d '{"limit":50,"with_payload":true}'
```

Apagar la memoria: `SHANA_MEMORY=0`. Si Qdrant no responde, se desactiva sola y el
chat sigue funcionando (verás `Memoria desactivada` en el log del backend).

**Empezar de cero** (borra todos los recuerdos, no el perfil):

```bash
curl -s -X DELETE localhost:6333/collections/shana_memoria
```

**Los dos modelos sí caben a la vez en la GPU** (medido el 21/07/2026; antes
aquí ponía lo contrario). `ollama ps` los enseña juntos: `qwen2.5:3b` 2.1 GB +
`nomic-embed-text` 323 MB. Esa convivencia es justo el criterio por el que se
eligió este modelo, así que conviene comprobarla al tocar nada:

```bash
# Cargar el modelo, pedir un embedding y ver si sobrevive.
ollama run qwen2.5:3b "hola" >/dev/null
curl -s localhost:11434/api/embed -d '{"model":"nomic-embed-text","input":"x"}' >/dev/null
ollama ps    # tienen que salir LOS DOS
```

Si sale uno solo, el modelo que estés probando no sirve para esta máquina por
mucho que acierte: la extracción de memoria pide un embedding tras **cada**
respuesta, y cada desalojo son gigas recargándose. Cuidado con confundir la
causa: `cudaMalloc failed` con memoria de sobra libre suele ser un modelo
**multimodal** reservando su proyector de imágenes, no falta de sitio.

## ⚠️ Docker no arranca en la Jetson (iptables)

Síntoma: `dockerd` muere con
`iptables v1.8.7 (nf_tables): Couldn't load match 'addrtype'`.

Causa: `iptables` apuntaba al backend **nft**, y este kernel L4T **no trae
`nft_compat`**, que es lo que permite a nft usar extensiones clásicas como
`addrtype`. Cargar módulos del kernel NO lo arregla: `xt_addrtype` ya está y aun
así falla. Hay que cambiar de backend.

```bash
sudo update-alternatives --set iptables /usr/sbin/iptables-legacy
sudo systemctl reset-failed docker.socket docker.service   # systemd bloquea tras varios fallos
sudo systemctl start docker
```

Es persistente entre reinicios. Comprobar con `readlink -f /usr/sbin/iptables`
(debe decir `xtables-legacy-multi`). `ip6tables` ya venía en legacy — estaban
inconsistentes entre sí, que era la pista.

Para usar docker sin cerrar sesión tras `usermod -aG docker $USER`:
`sg docker -c "docker ps"`.

## Recordatorios y notificaciones push

Shana programa recordatorios con la herramienta `crear_recordatorio` y avisa por
Web Push, autohospedado (claves VAPID generadas en la Jetson, sin terceros).

```bash
curl -s localhost:8000/api/recordatorios          # pendientes
sqlite3 backend/data/shana.db 'SELECT * FROM recordatorios'   # todos
```

Se apaga con `SHANA_RECORDATORIOS=0`. El planificador vive dentro del backend
(revisa cada 30s), no hay cron: el backend ya es un servicio permanente y un
proceso aparte sería otra ruta de fallo.

### Requisito: HTTPS

La Push API **solo existe en contexto seguro**. Por Tailscale hay que entrar por
`https://<nodo>.ts.net`, no por `http://100.x.x.x:8000`, o `PushManager` ni
aparece en el navegador.

```bash
sudo tailscale serve --bg --https=443 http://localhost:8000   # activar
tailscale serve status                                        # comprobar
```

**En iPhone**: hay que añadir la PWA a la pantalla de inicio y abrirla desde ahí.
En una pestaña de Safari las notificaciones push no funcionan, es política de
Apple. Requiere iOS 16.4+.

Las claves VAPID viven en `backend/data/vapid.json` (ignorado por git).
**Borrarlas invalida todas las suscripciones** y hay que volver a activar las
notificaciones en cada dispositivo.

### Si un recordatorio no suena

1. `journalctl -u shanalotte-backend | grep shana.` — los logs de la app salen a
   INFO y dicen si disparó y cuántas entregas push hubo.
2. `0 entregas push` = no hay suscripciones: nadie ha pulsado la campana, o se
   activó desde `http://` en vez de `https://`.
3. Aunque el push falle, el recordatorio vencido se le inyecta a Shana en la
   siguiente conversación como red de seguridad.

### Límites conocidos (son del modelo de 3b)

- **Se salta la herramienta**: 1 de cada 3 veces llamaba sin el campo `cuando`.
  Mitigado interpretando el mensaje original del usuario.
- **Llama de más**: llegó a crear un recordatorio en un turno de "hola, ¿qué
  tal?". Mitigado con deduplicación (mismo texto y menos de 1h de diferencia).
- **No calcula fechas**: pidió `2026-07-29` para "el viernes" (era miércoles).
  Por eso las fechas las resuelve `backend/app/fechas.py`, no el modelo.
