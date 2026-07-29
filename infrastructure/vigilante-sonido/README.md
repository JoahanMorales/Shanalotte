# Vigilante de sonido → Shana

Avisa al teléfono cuando una app de escritorio hace sonar su notificación.

Hay programas que solo avisan en local: un sonido y un icono en la bandeja, sin
API, sin webhook, sin nada consultable desde fuera. Mensajería interna, sistemas
de tickets, monitorización antigua. Si esa máquina se opera en remoto y no tiene
altavoces, el aviso **no existe** — no hay forma de enterarse sin mirar la
pantalla.

Este vigilante mide el pico de la sesión de audio del proceso y, cuando suena,
llama a `POST /api/notificar` de Shana, que lo reenvía por Web Push al teléfono.

## Dos decisiones que conviene no deshacer

**Corre en la máquina donde vive la app, no en la que la ves en remoto.**
Escuchar el audio que reenvía el escritorio remoto es más cómodo y no obliga a
instalar nada en la otra punta. Se descartó por lo que lo invalida: esa conexión
se cae, y al caerse se lleva el único canal por el que llegaría el aviso.
Fallaría justo cuando más falta hace. Se vigila la fuente.

**Está en PowerShell, no en Python.** En una máquina que no es tuya no puedes
dar por hecho que haya Python — ni que `pip install` pase el proxy corporativo.
PowerShell viene con Windows y no pide instalador ni permisos de administrador.

## Elegir detector: hay que medirlo, no suponerlo

El script trae **tres** detectores porque cada app avisa a su manera. Lo normal
es que solo uno sirva, y averiguar cuál toca es parte de montarlo:

| Detector | Qué mira | Cuándo sirve |
|---|---|---|
| **Sonido** (WASAPI) | El pico de la sesión de audio del proceso, cada 250 ms | Casi siempre: si la app hace ruido, esto lo ve |
| **Parpadeo** (`HSHELL_FLASH`) | Que la app llame a `FlashWindowEx` | Solo si de verdad parpadea en la barra de tareas |
| **Sondeo de ventanas** | Ventanas nuevas y cambios de título, cada 2 s | Si abre una emergente por cada aviso |

Con la app que motivó esto **solo el sonido funcionó**, y los otros dos se
descartaron midiendo:

- El parpadeo **no valía**: el enganche del shell funcionaba —se veían los
  eventos de otras aplicaciones— pero esa app no emitía ninguno.
- El sondeo de ventanas era **contraproducente**: de sus *35* ventanas (casi
  todas `tooltips_class32` invisibles) ninguna cambiaba al llegar un aviso, y en
  cambio saltaba cada vez que se abría un diálogo de configuración.
- En disco tampoco había pista: solo binarios, ningún dato.

Quedaba el sonido — que es lo único observable **y** justamente lo que no se
puede oír. Medido: pico `0,30` al empezar, decayendo a `0,01` en unos 2 s, con
el ruido de fondo en `0,0005`. De ahí `umbralAudio: 0.02`.

**Requisito:** el sonido de aviso tiene que estar activado en las opciones de la
app. Si se apaga, el vigilante se queda ciego sin protestar.

Todos los detectores pasan por un **antirrebote** (60 s por defecto): un aviso
puede disparar varios eventos, y sin freno serían varias notificaciones — la
forma más rápida de que las empieces a ignorar.

## Puesta en marcha

En la máquina a vigilar, en PowerShell, **un comando por vez**.

### 1. Red

Tiene que alcanzar a Shana. Con Tailscale en ambas máquinas:

```powershell
curl https://TU-NODO.tu-tailnet.ts.net/health
```

Debe responder `{"status":"ok",...}`. El certificado de `.ts.net` es real, así
que no hay que tocar nada de SSL.

### 2. Configura

```powershell
copy config.json.ejemplo config.json
notepad config.json
```

El token sale de la máquina donde corre Shana:

```bash
sudo systemctl restart shanalotte-backend    # el endpoint es nuevo
cat backend/data/aviso_token.txt
```

### 3. Comprueba la lógica (sin red, sin la app)

```powershell
powershell -ExecutionPolicy Bypass -File .\vigilante_sonido.ps1 -Pruebas
```

Debe salir `TODO OK`. Si falla aquí es el script — no tu red ni el token.

### 4. Comprueba que el aviso llega

```powershell
powershell -ExecutionPolicy Bypass -File .\vigilante_sonido.ps1 -Probar
```

Debe vibrar el teléfono. Si dice *no hay dispositivos suscritos*, abre la PWA de
Shana en el móvil (instalada en la pantalla de inicio) y activa las
notificaciones.

### 5. Identifica el proceso

```powershell
powershell -ExecutionPolicy Bypass -File .\vigilante_sonido.ps1 -Listar
```

Pon su nombre en `config.json` → `"proceso"`. Con `"proceso": ""` vigila todo,
lo que sirve para explorar pero da falsos avisos.

### 6. Mide el sonido

```powershell
powershell -ExecutionPolicy Bypass -File .\vigilante_sonido.ps1 -Audio
```

Anota solo cuando algo **empieza** a sonar. Provoca un aviso en la app y mira si
aparece con su nombre y qué pico alcanza; pon `umbralAudio` sobre la mitad de
ese pico.

Si la app **no** aparece, prueba `-Diagnostico`, que enseña los eventos del
shell y los cambios de ventana — quizá avise por ahí.

### 7. Déjalo corriendo

```powershell
powershell -ExecutionPolicy Bypass -File .\vigilante_sonido.ps1 -SinSondeo -SinParpadeo
```

Esos dos interruptores apagan los detectores que no sirvan **en tu caso**;
ajústalos a lo que hayas medido en el paso 6.

### 8. Que arranque solo al iniciar sesión

Programador de tareas → Crear tarea:

- **General:** «Ejecutar solo cuando el usuario haya iniciado sesión».
  Obligatorio — necesita el escritorio interactivo, así que **no** funciona como
  servicio ni con la sesión cerrada.
- **Desencadenador:** Al iniciar sesión.
- **Acción:** programa `powershell.exe`, argumentos:

  ```
  -ExecutionPolicy Bypass -WindowStyle Hidden -File "C:\ruta\vigilante_sonido.ps1" -SinSondeo -SinParpadeo
  ```

## Si algo falla

Mira `vigilante.log`, al lado del script.

| Síntoma | Causa probable |
|---|---|
| `no se puede cargar porque la ejecución de scripts está deshabilitada` | Falta `-ExecutionPolicy Bypass` |
| `Token rechazado` | El token no coincide, o Shana no se reinició tras generarlo |
| `No se pudo hablar con Shana` | Tailscale caído en un extremo |
| `aceptó el aviso pero no hay dispositivos suscritos` | Falta instalar la PWA o dar permiso de notificaciones |
| `No se pudo escuchar el parpadeo` | El enganche del shell no se registró; los demás siguen |
| Avisos de más | Sube `enfriamiento`, o apaga el detector culpable |
| Ningún aviso | `-Audio` y `-Diagnostico`, y comprueba que la app tenga el sonido activado |

## Trampas de Windows PowerShell 5.1 ya pisadas

El 5.1 es el que trae Windows 10, y no es PowerShell 7. Cuatro cosas que
costaron y no hay que deshacer:

- `` `u{...} `` es sintaxis de PS 6+. Aquí hay que usar `[char]0x1F`.
- `$pid` es una **variable automática**; asignarla la pisa.
- 5.1 negocia TLS 1.0 y el `.ts.net` lo rechaza. Sin fijar `Tls12`, el POST
  falla con un error que ni menciona TLS.
- El `.ps1` **necesita BOM de UTF-8**. Sin él, 5.1 lo lee como ANSI y los
  acentos salen como `rÃ¡faga`. Si se reescribe desde Linux, hay que volver a
  ponérselo.

## Pruebas

`-Pruebas` corre en la máquina vigilada, no donde vive Shana: allí no hay
PowerShell para ejecutarlo. Cubre lo único que puede romperse sin Windows
delante — el antirrebote y la comparación de ventanas.
