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

**Los dos modelos no caben a la vez en la GPU.** `qwen2.5:3b` (2.2 GB) y
`nomic-embed-text` (323 MB) se desalojan mutuamente, así que cada turno con
memoria paga alguna recarga. Si ves lentitud o `cudaMalloc failed`, es esto.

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
