<#
.SYNOPSIS
    Vigilante de sonido: avisa a Shana (y de ahí al teléfono) cuando una app de
    escritorio hace sonar su notificación.

.DESCRIPTION
    Hay programas de escritorio —mensajería interna, sistemas de tickets,
    monitorización— que solo avisan en local: un sonido y un icono en la
    bandeja. Si esa máquina se opera en remoto y no tiene altavoces, el aviso
    sencillamente no existe, y no hay forma de enterarse sin mirar la pantalla.

    Este vigilante mide el pico de la sesión de audio del proceso y, cuando
    suena, llama a `POST /api/notificar` de Shana, que lo reenvía por Web Push.

    **Corre en la máquina donde vive la app, no en la que se usa para verla en
    remoto.** Escuchar el audio que reenvía el escritorio remoto es más cómodo y
    no obliga a instalar nada allí, pero esa conexión se cae — y al caerse se
    lleva el canal del aviso, fallando justo cuando hace falta. Se vigila la
    fuente.

    En PowerShell y solo con lo que trae Windows: en una máquina ajena no se
    puede dar por hecho que haya Python, ni que `pip install` pase el proxy.

    Trae tres detectores porque cada app avisa a su manera. **Hay que medir cuál
    funciona con la tuya y apagar los otros** — ver `-Diagnostico` y `-Audio`.

.EXAMPLE
    .\vigilante_sonido.ps1 -Pruebas      # comprueba la lógica, sin red ni Windows
    .\vigilante_sonido.ps1 -Probar       # ¿llega el aviso al teléfono?
    .\vigilante_sonido.ps1 -Listar       # ¿cómo se llama el proceso a vigilar?
    .\vigilante_sonido.ps1 -Audio        # ¿qué proceso suena, y con qué pico?
    .\vigilante_sonido.ps1 -Diagnostico  # ¿qué hace la app al llegar un aviso?
    .\vigilante_sonido.ps1 -SinSondeo -SinParpadeo   # vigilar solo por sonido
#>
[CmdletBinding()]
param(
    [string]$Url,
    [string]$Token,
    [string]$Proceso,
    [double]$Enfriamiento = 0,
    [double]$Intervalo = 2,
    [switch]$Listar,
    [switch]$Probar,
    [switch]$Diagnostico,
    [switch]$Pruebas,
    [switch]$Audio,
    [double]$UmbralAudio = 0,
    [switch]$SinParpadeo,
    [switch]$SinSondeo,
    [switch]$SinAudio
)

$ErrorActionPreference = 'Stop'
$RaizScript = Split-Path -Parent $MyInvocation.MyCommand.Path
$FicheroLog = Join-Path $RaizScript 'vigilante.log'

# Windows PowerShell 5.1 todavía negocia TLS 1.0 por defecto y el .ts.net lo
# rechaza. Sin esto, el POST falla con un error de "conexión cerrada" que no
# dice nada de TLS y se pierde una tarde buscándolo.
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12


# ---------------------------------------------------------------------------
# Lógica pura: sin Win32 y sin red, para que -Pruebas la verifique de verdad
# ---------------------------------------------------------------------------

function Test-Antirrebote {
    <#  ¿Toca dejar pasar este aviso?

        Un aviso de la app no produce un evento, produce una ráfaga: parpadeo,
        redibujado, ventana emergente. Sin freno serían cinco notificaciones por
        mensaje, que es la forma más rápida de que las empieces a ignorar. #>
    param(
        [datetime]$Ultimo,
        [double]$Enfriamiento,
        [datetime]$Ahora
    )
    return (($Ahora - $Ultimo).TotalSeconds -ge $Enfriamiento)
}

function Get-Novedades {
    <#  Ventanas que aparecieron o cuyo título cambió, entre dos fotos.

        Se compara por handle y no por título: dos conversaciones abiertas
        pueden llamarse igual, y contar títulos haría desaparecer una. #>
    param(
        [hashtable]$Antes,
        [hashtable]$Ahora
    )
    $salida = @()
    foreach ($clave in $Ahora.Keys) {
        $titulo = $Ahora[$clave]
        # Windows tiene muchas ventanas visibles sin título; avisar de ellas
        # llenaría el teléfono de notificaciones en blanco.
        if ([string]::IsNullOrWhiteSpace($titulo)) { continue }
        if (-not $Antes.ContainsKey($clave)) { $salida += $titulo }
        elseif ($Antes[$clave] -ne $titulo) { $salida += $titulo }
    }
    return , $salida
}

function Get-NombreEventoShell {
    <#  Nombre legible del código que manda el shell. Solo para diagnóstico:
        ver "REDRAW" o "WINDOWCREATED" pasando por otras apps demuestra que el
        enganche está vivo, que es lo que distingue "esta app no parpadea" de
        "esto no funciona". #>
    param([long]$Codigo)
    switch ($Codigo) {
        1       { 'WINDOWCREATED' }
        2       { 'WINDOWDESTROYED' }
        3       { 'ACTIVATESHELLWINDOW' }
        4       { 'WINDOWACTIVATED' }
        5       { 'GETMINRECT' }
        6       { 'REDRAW' }
        7       { 'TASKMAN' }
        8       { 'LANGUAGE' }
        13      { 'WINDOWREPLACED' }
        0x8004  { 'RUDEAPPACTIVATED' }
        0x8006  { 'FLASH' }
        default { "CODIGO_$Codigo" }
    }
}

function Get-NombreBase {
    <#  "AntMsg.exe" y "antmsg" tienen que casar: Get-Process da el nombre sin
        extensión, pero en -Listar y en la cabeza del usuario lleva .exe. #>
    param([string]$Nombre)
    if ([string]::IsNullOrWhiteSpace($Nombre)) { return '' }
    return ($Nombre -replace '\.exe$', '').ToLowerInvariant()
}


# ---------------------------------------------------------------------------
# Registro
# ---------------------------------------------------------------------------

function Write-Registro {
    param([string]$Mensaje, [string]$Nivel = 'INFO')
    $linea = '{0} {1} {2}' -f (Get-Date -Format 'HH:mm:ss'), $Nivel, $Mensaje
    switch ($Nivel) {
        'ERROR' { Write-Host $linea -ForegroundColor Red }
        'AVISO' { Write-Host $linea -ForegroundColor Yellow }
        default { Write-Host $linea }
    }
    # A fichero también: cuando arranque solo al iniciar sesión no habrá consola
    # donde mirar por qué dejó de avisar.
    try { Add-Content -Path $FicheroLog -Value $linea -Encoding UTF8 } catch { }
}


# ---------------------------------------------------------------------------
# Configuración y envío
# ---------------------------------------------------------------------------

function Import-Configuracion {
    param([string]$Ruta)
    if (-not (Test-Path $Ruta)) { return @{} }
    try {
        $json = Get-Content -Path $Ruta -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        # Morir al arrancar por una coma de más sería una caída silenciosa:
        # esto corre sin consola a la vista.
        Write-Registro "config.json ilegible: $($_.Exception.Message)" 'ERROR'
        return @{}
    }
    $tabla = @{}
    foreach ($p in $json.PSObject.Properties) { $tabla[$p.Name] = $p.Value }
    return $tabla
}

function Send-Aviso {
    param(
        [string]$Url,
        [string]$Token,
        [string]$Cuerpo,
        [string]$Titulo = 'Aviso'
    )
    $cuerpoJson = @{ titulo = $Titulo; cuerpo = $Cuerpo; url = '/' } | ConvertTo-Json -Compress
    # UTF-8 explícito: sin esto los acentos llegan rotos al teléfono («Ramón»
    # se convierte en «RamÃ³n»), porque 5.1 codifica el cuerpo en Latin-1.
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($cuerpoJson)
    try {
        $r = Invoke-RestMethod -Uri $Url -Method Post -Body $bytes `
            -ContentType 'application/json; charset=utf-8' `
            -Headers @{ 'X-Shana-Token' = $Token } -TimeoutSec 15
    } catch {
        $codigo = $null
        if ($_.Exception.Response) { $codigo = [int]$_.Exception.Response.StatusCode }
        if ($codigo -eq 401) {
            Write-Registro 'Token rechazado: revisa "token" en config.json' 'ERROR'
        } elseif ($codigo) {
            Write-Registro "Shana respondió $codigo" 'ERROR'
        } else {
            # Lo normal aquí es Tailscale caído o el PC fuera del tailnet.
            Write-Registro "No se pudo hablar con Shana ($Url): $($_.Exception.Message)" 'ERROR'
        }
        return $false
    }
    if (-not $r.entregadas) {
        Write-Registro ('Shana aceptó el aviso pero no hay dispositivos suscritos: ' +
            'abre la PWA en el iPhone y activa las notificaciones') 'AVISO'
        return $false
    }
    Write-Registro "Aviso entregado a $($r.entregadas) dispositivo(s)"
    return $true
}


# ---------------------------------------------------------------------------
# Win32: enumerar ventanas y escuchar el parpadeo de la barra de tareas
# ---------------------------------------------------------------------------

function Initialize-Win32 {
    if ('ShanaVigilante' -as [type]) { return }
    # Se compila aquí y no al cargar el script para que -Pruebas funcione sin
    # tocar Win32 ni tardar en compilar.
    $codigo = @'
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

public class ShanaVigilante {
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc cb, IntPtr l);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern int GetWindowTextLength(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern bool RegisterShellHookWindow(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern uint RegisterWindowMessage(string s);

    // HSHELL_FLASH es exactamente la señal que el usuario ya ve: el shell la
    // manda cuando una ventana llama a FlashWindowEx, que es el botón amarillo
    // parpadeando. No hay API para preguntar "¿esta ventana parpadea?", pero sí
    // para que nos lo cuenten — mejor, porque no hay que sondear.
    const long HSHELL_FLASH = 0x8006;

    public static ConcurrentQueue<string> Eventos = new ConcurrentQueue<string>();
    public static string ErrorEnganche = "";
    static uint msgShell = 0;
    // Escapado, no el byte crudo: un 0x1F literal en el fuente no sobrevive
    // a editores ni a copiar-pegar, y al romperse el error es incomprensible.
    const char SEP = '\u001F';

    static string TituloDe(IntPtr h) {
        int len = GetWindowTextLength(h);
        if (len <= 0) return "";
        StringBuilder sb = new StringBuilder(len + 1);
        GetWindowText(h, sb, len + 1);
        return sb.ToString();
    }

    public static List<string> Ventanas() {
        List<string> res = new List<string>();
        EnumWindows(delegate(IntPtr h, IntPtr l) {
            if (!IsWindowVisible(h)) return true;
            string t = TituloDe(h);
            if (t.Length == 0) return true;
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            res.Add(h.ToInt64() + SEP.ToString() + pid + SEP.ToString() + t);
            return true;
        }, IntPtr.Zero);
        return res;
    }

    // Como Ventanas(), pero SIN filtrar por visible ni por tener título, y
    // añadiendo la clase de ventana. Es para el diagnóstico profundo: si la app
    // avisa con una emergente sin título o con una ventana oculta, el sondeo
    // normal es ciego a ella y aquí sí se ve.
    public static List<string> TodasLasVentanas() {
        List<string> res = new List<string>();
        EnumWindows(delegate(IntPtr h, IntPtr l) {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            StringBuilder cls = new StringBuilder(256);
            GetClassName(h, cls, 256);
            res.Add(h.ToInt64() + SEP.ToString() + pid + SEP.ToString()
                    + (IsWindowVisible(h) ? "1" : "0") + SEP.ToString()
                    + cls.ToString() + SEP.ToString() + TituloDe(h));
            return true;
        }, IntPtr.Zero);
        return res;
    }

    class VentanaOculta : NativeWindow {
        public VentanaOculta() {
            CreateHandle(new CreateParams());
            RegisterShellHookWindow(this.Handle);
        }
        protected override void WndProc(ref Message m) {
            // Se encolan TODOS los eventos del shell, no solo el parpadeo. En
            // diagnóstico hace falta ver qué manda la app de verdad; y si no
            // manda nada, ver el tráfico de las demás apps demuestra que el
            // enganche está vivo — sin eso no se distingue "no parpadea" de
            // "el enganche no funciona".
            if (msgShell != 0 && (uint)m.Msg == msgShell) {
                IntPtr h = m.LParam;
                uint pid;
                GetWindowThreadProcessId(h, out pid);
                Eventos.Enqueue(m.WParam.ToInt64() + SEP.ToString() + pid
                                + SEP.ToString() + TituloDe(h));
            }
            base.WndProc(ref m);
        }
    }

    // El bucle de mensajes va en su propio hilo STA: RegisterShellHookWindow
    // entrega por la cola de una ventana, y si se bombeara en el hilo de
    // PowerShell bloquearía el sondeo.
    public static void Iniciar() {
        Thread th = new Thread(delegate() {
            try {
                msgShell = RegisterWindowMessage("SHELLHOOK");
                VentanaOculta v = new VentanaOculta();
                Application.Run();
            } catch (Exception e) {
                ErrorEnganche = e.Message;
            }
        });
        th.IsBackground = true;
        th.SetApartmentState(ApartmentState.STA);
        th.Start();
    }
}
'@
    Add-Type -TypeDefinition $codigo -ReferencedAssemblies 'System.Windows.Forms' | Out-Null
}

function Initialize-Audio {
    <#  Interoperación COM con WASAPI para preguntar, proceso por proceso, si
        está reproduciendo sonido ahora mismo.

        Es la señal que sabemos con certeza que existe: la app suena al llegar
        un aviso — es justo el sonido que no se oye por no haber bocinas. Las
        ventanas y el enganche del shell ya se descartaron midiendo.

        Va en su propio Add-Type para que, si esto no compila, el resto del
        vigilante siga funcionando. #>
    if ('ShanaAudio' -as [type]) { return }
    $codigo = @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
public class MMDeviceEnumeratorComObject { }

[ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMMDeviceEnumerator {
    int EnumAudioEndpoints(int dataFlow, int stateMask, out IntPtr devices);
    int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
}

[ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMMDevice {
    int Activate(ref Guid iid, int clsCtx, IntPtr activationParams,
                 [MarshalAs(UnmanagedType.IUnknown)] out object iface);
}

// El orden de los métodos ES la interfaz en COM: una firma de más o de menos
// desplaza la tabla y se llama a otra función. Por eso están todos, incluso
// los que no se usan.
[ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IAudioSessionManager2 {
    int GetAudioSessionControl(IntPtr id, int flags, out IntPtr ctl);
    int GetSimpleAudioVolume(IntPtr id, int flags, out IntPtr vol);
    int GetSessionEnumerator(out IAudioSessionEnumerator e);
}

[ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IAudioSessionEnumerator {
    int GetCount(out int cuantas);
    int GetSession(int indice, out IAudioSessionControl2 sesion);
}

[ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IAudioSessionControl2 {
    int GetState(out int estado);
    int GetDisplayName([MarshalAs(UnmanagedType.LPWStr)] out string n);
    int SetDisplayName([MarshalAs(UnmanagedType.LPWStr)] string n, ref Guid ev);
    int GetIconPath([MarshalAs(UnmanagedType.LPWStr)] out string p);
    int SetIconPath([MarshalAs(UnmanagedType.LPWStr)] string p, ref Guid ev);
    int GetGroupingParam(out Guid g);
    int SetGroupingParam(ref Guid g, ref Guid ev);
    int RegisterAudioSessionNotification(IntPtr n);
    int UnregisterAudioSessionNotification(IntPtr n);
    int GetSessionIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string id);
    int GetSessionInstanceIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string id);
    int GetProcessId(out uint pid);
    int IsSystemSoundsSession();
    int SetDuckingPreference(bool opt);
}

[ComImport, Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IAudioMeterInformation {
    int GetPeakValue(out float pico);
}

public class ShanaAudio {
    // eRender = 0 (salida), eConsole = 0. Se mira la salida por defecto: el
    // sonido de una notificación va donde vaya todo lo demás.
    public static List<string> Picos() {
        List<string> res = new List<string>();
        IMMDeviceEnumerator enumerador =
            (IMMDeviceEnumerator)(new MMDeviceEnumeratorComObject());
        IMMDevice dispositivo;
        if (enumerador.GetDefaultAudioEndpoint(0, 0, out dispositivo) != 0) return res;

        Guid iid = typeof(IAudioSessionManager2).GUID;
        object bruto;
        if (dispositivo.Activate(ref iid, 1, IntPtr.Zero, out bruto) != 0) return res;
        IAudioSessionManager2 gestor = (IAudioSessionManager2)bruto;

        IAudioSessionEnumerator sesiones;
        if (gestor.GetSessionEnumerator(out sesiones) != 0) return res;
        int cuantas;
        sesiones.GetCount(out cuantas);

        for (int i = 0; i < cuantas; i++) {
            IAudioSessionControl2 s;
            if (sesiones.GetSession(i, out s) != 0) continue;
            uint pid = 0;
            s.GetProcessId(out pid);
            float pico = 0;
            // El medidor sale del mismo objeto de sesión por QueryInterface.
            IAudioMeterInformation medidor = s as IAudioMeterInformation;
            if (medidor != null) medidor.GetPeakValue(out pico);
            int estado = 0;
            s.GetState(out estado);
            res.Add(pid + "|" + estado + "|" + pico.ToString(
                System.Globalization.CultureInfo.InvariantCulture));
        }
        return res;
    }
}
'@
    Add-Type -TypeDefinition $codigo | Out-Null
}

function Get-MapaProcesos {
    $mapa = @{}
    Get-Process -ErrorAction SilentlyContinue | ForEach-Object { $mapa[[uint32]$_.Id] = $_.ProcessName }
    return $mapa
}

function Get-VentanasActuales {
    param([string]$Proceso)
    $objetivo = Get-NombreBase $Proceso
    $mapa = Get-MapaProcesos
    $resultado = @{}
    foreach ($fila in [ShanaVigilante]::Ventanas()) {
        $partes = $fila.Split([char[]]@([char]0x1F), 3)
        if ($partes.Count -lt 3) { continue }
        $hwnd = $partes[0]
        $procId = [uint32]$partes[1]
        $titulo = $partes[2]
        if ($objetivo) {
            $nombre = Get-NombreBase $mapa[$procId]
            if ($nombre -notlike "*$objetivo*") { continue }
        }
        $resultado[$hwnd] = $titulo
    }
    return $resultado
}

function Get-VentanasProfundas {
    <#  Todas las ventanas de un proceso: visibles y ocultas, con título y sin
        él, más la clase. El sondeo normal descarta las invisibles y las sin
        título porque avisar de ellas llenaría el teléfono de ruido — pero para
        averiguar cómo avisa la app hay que verlas todas. #>
    param([string]$Proceso)
    $objetivo = Get-NombreBase $Proceso
    if (-not $objetivo) { return @{} }
    $mapa = Get-MapaProcesos
    $res = @{}
    foreach ($fila in [ShanaVigilante]::TodasLasVentanas()) {
        $p = $fila.Split([char[]]@([char]0x1F), 5)
        if ($p.Count -lt 5) { continue }
        if ((Get-NombreBase $mapa[[uint32]$p[1]]) -notlike "*$objetivo*") { continue }
        $res[$p[0]] = ("visible={0} clase='{1}' titulo='{2}'" -f $p[2], $p[3], $p[4])
    }
    return $res
}


# ---------------------------------------------------------------------------
# Modo -Pruebas: la lógica que puede romperse, verificada aquí mismo
# ---------------------------------------------------------------------------

function Invoke-Pruebas {
    $fallos = 0
    $base = Get-Date '2026-01-01 10:00:00'

    function Assert-Igual($esperado, $obtenido, $nombre) {
        if ($esperado -eq $obtenido) {
            Write-Host "  OK    $nombre" -ForegroundColor Green
        } else {
            Write-Host "  FALLA $nombre (esperaba '$esperado', obtuvo '$obtenido')" -ForegroundColor Red
            $script:fallosPrueba++
        }
    }
    $script:fallosPrueba = 0

    Write-Host 'Antirrebote (que un mensaje no sean cinco notificaciones):'
    Assert-Igual $true  (Test-Antirrebote ([datetime]::MinValue) 60 $base) 'el primero pasa'
    Assert-Igual $false (Test-Antirrebote $base 60 $base.AddSeconds(0.2)) 'la ráfaga se calla'
    Assert-Igual $false (Test-Antirrebote $base 60 $base.AddSeconds(59.9)) 'sigue callada al filo'
    Assert-Igual $true  (Test-Antirrebote $base 60 $base.AddSeconds(60)) 'pasado el enfriamiento vuelve'

    Write-Host 'Comparación de ventanas:'
    Assert-Igual 'Mensaje de Ramón' ((Get-Novedades @{} @{ '1' = 'Mensaje de Ramón' })[0]) 'ventana nueva'
    Assert-Igual '(1) Chat' ((Get-Novedades @{ '1' = 'Chat' } @{ '1' = '(1) Chat' })[0]) 'título cambiado'
    Assert-Igual 0 ((Get-Novedades @{ '1' = 'Chat' } @{ '1' = 'Chat' }).Count) 'sin cambios no avisa'
    Assert-Igual 0 ((Get-Novedades @{ '1' = 'A'; '2' = 'B' } @{ '1' = 'A' }).Count) 'cerrar no avisa'
    Assert-Igual 0 ((Get-Novedades @{} @{ '1' = '' }).Count) 'ignora títulos vacíos'
    Assert-Igual 1 ((Get-Novedades @{ '1' = 'Igual' } @{ '1' = 'Igual'; '2' = 'Igual' }).Count) 'dos ventanas mismo título'

    Write-Host 'Nombres de proceso:'
    Assert-Igual 'antmsg' (Get-NombreBase 'AntMsg.exe') 'quita .exe y baja a minúsculas'
    Assert-Igual 'antmsg' (Get-NombreBase 'AntMsg') 'sin extensión igual'
    Assert-Igual '' (Get-NombreBase '') 'vacío no revienta'

    Write-Host ''
    if ($script:fallosPrueba -eq 0) {
        Write-Host 'TODO OK' -ForegroundColor Green
        return 0
    }
    Write-Host "$($script:fallosPrueba) FALLOS" -ForegroundColor Red
    return 1
}


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------

if ($Pruebas) { exit (Invoke-Pruebas) }

$cfg = Import-Configuracion (Join-Path $RaizScript 'config.json')
if (-not $Url) { $Url = [string]$cfg['url'] }
if (-not $Token) { $Token = [string]$cfg['token'] }
if (-not $Proceso) { $Proceso = [string]$cfg['proceso'] }
if ($Enfriamiento -le 0) {
    $Enfriamiento = if ($cfg['enfriamiento']) { [double]$cfg['enfriamiento'] } else { 60 }
}
if ($UmbralAudio -le 0) {
    # 0,02 medido contra el sonido real de una app: arranca en 0,30 y decae a
    # 0,01 en unos dos segundos, con el suelo de ruido en 0,0005. Si cambias el
    # sonido de aviso de la app, vuelve a medirlo con -Audio.
    $UmbralAudio = if ($cfg['umbralAudio']) { [double]$cfg['umbralAudio'] } else { 0.02 }
}

if ($Listar) {
    Initialize-Win32
    $mapa = Get-MapaProcesos
    $filas = foreach ($fila in [ShanaVigilante]::Ventanas()) {
        $p = $fila.Split([char[]]@([char]0x1F), 3)
        if ($p.Count -lt 3) { continue }
        [pscustomobject]@{ Proceso = $mapa[[uint32]$p[1]]; Titulo = $p[2] }
    }
    $filas | Sort-Object Proceso, Titulo -Unique | Format-Table -AutoSize
    exit 0
}

if ($Audio) {
    # Diagnóstico de sonido: enseña qué proceso está sonando y con qué fuerza.
    # No envía nada — primero hay que ver que la app aparece aquí al llegar un
    # mensaje, igual que se hizo con las ventanas y el shell.
    try {
        Initialize-Audio
    } catch {
        Write-Registro "No se pudo preparar el audio: $($_.Exception.Message)" 'ERROR'
        exit 1
    }
    Write-Registro 'MODO AUDIO: solo se muestra lo que suena. Ctrl+C para salir.' 'AVISO'
    Write-Registro 'Provoca un aviso en la app y mira si aparece una línea suya.'
    $mapaAudio = Get-MapaProcesos
    # Solo se anota cuando algo EMPIEZA a sonar, no cada muestra: a 150 ms, un
    # video de Edge escupe siete líneas por segundo y ahoga el pitido de dos
    # segundos que estamos buscando.
    $sonando = @{}
    $silencios = @{}
    # Un pico fluctúa y cruza el umbral hacia abajo constantemente dentro de un
    # mismo sonido. Sin esta histéresis, un solo video daría cien "EMPIEZA".
    $MUESTRAS_SILENCIO = 10   # ~1,5 s por debajo del umbral para darlo por callado
    while ($true) {
        try {
            $ahoraSuena = @{}
            foreach ($fila in [ShanaAudio]::Picos()) {
                $p = $fila.Split('|')
                if ($p.Count -lt 3) { continue }
                $procAudio = [uint32]$p[0]
                $pico = [double]::Parse($p[2], [Globalization.CultureInfo]::InvariantCulture)
                # El medidor devuelve valores minúsculos de ruido de fondo
                # aunque no suene nada.
                if ($pico -le 0.0005) { continue }
                if (-not $mapaAudio.ContainsKey($procAudio)) { $mapaAudio = Get-MapaProcesos }
                $nombre = if ($mapaAudio[$procAudio]) { $mapaAudio[$procAudio] } else { "pid$procAudio" }
                if (-not $ahoraSuena.ContainsKey($nombre) -or $ahoraSuena[$nombre] -lt $pico) {
                    $ahoraSuena[$nombre] = $pico
                }
            }

            foreach ($n in $ahoraSuena.Keys) {
                $silencios[$n] = 0
                if (-not $sonando.ContainsKey($n)) {
                    $sonando[$n] = $true
                    Write-Registro ("EMPIEZA A SONAR  {0,-22} pico={1:N4}" -f $n, $ahoraSuena[$n]) 'AVISO'
                }
            }
            foreach ($n in @($sonando.Keys)) {
                if ($ahoraSuena.ContainsKey($n)) { continue }
                $silencios[$n] = [int]$silencios[$n] + 1
                if ($silencios[$n] -ge $MUESTRAS_SILENCIO) {
                    $sonando.Remove($n)
                    Write-Registro ("   (calla {0})" -f $n)
                }
            }
        } catch {
            Write-Registro "Fallo al leer el audio: $($_.Exception.Message)" 'ERROR'
            Start-Sleep -Seconds 2
        }
        # 150 ms: un pitido de notificación dura cerca de un segundo, así que
        # muestrear más lento se lo perdería entero.
        Start-Sleep -Milliseconds 150
    }
}

if (-not $Url -or -not $Token) {
    Write-Registro 'Faltan "url" y "token": revisa config.json (mira README.md)' 'ERROR'
    exit 2
}

if ($Probar) {
    $ok = Send-Aviso -Url $Url -Token $Token -Cuerpo 'Prueba del vigilante de sonido' -Titulo 'Shana'
    exit ([int](-not $ok))
}

Initialize-Win32

if ($Diagnostico) {
    Write-Registro 'MODO DIAGNÓSTICO: no se envía nada al teléfono.' 'AVISO'
    Write-Registro 'Provoca un aviso en la app y mira qué aparece abajo. Ctrl+C para salir.'
}

if (-not $SinParpadeo) {
    [ShanaVigilante]::Iniciar()
    Start-Sleep -Milliseconds 400
    if ([ShanaVigilante]::ErrorEnganche) {
        # Si el enganche no se registra, el sondeo sigue sirviendo: se avisa
        # pero no se muere.
        Write-Registro "No se pudo escuchar el parpadeo: $([ShanaVigilante]::ErrorEnganche)" 'AVISO'
    } else {
        Write-Registro 'Escuchando el parpadeo de la barra de tareas (HSHELL_FLASH)'
    }
}
if (-not $SinSondeo) {
    Write-Registro ("Sondeo de ventanas cada {0}s (proceso='{1}')" -f $Intervalo, $(if ($Proceso) { $Proceso } else { 'todos' }))
}

# El detector que suele funcionar. Con la app de referencia los otros dos se
# midieron y no ven nada: no manda HSHELL_FLASH y no cambia ninguna de sus
# ventanas al recibir un aviso. Lo único observable es que suena.
$audioListo = $false
if (-not $SinAudio) {
    if (-not $Proceso) {
        # Sin proceso habría que avisar de cualquier sonido de la máquina, y un
        # video en el navegador dispararía el aviso.
        Write-Registro 'Detector de sonido apagado: necesita -Proceso para saber a quién escuchar' 'AVISO'
    } else {
        try {
            Initialize-Audio
            $audioListo = $true
            Write-Registro ("Escuchando el sonido de '{0}' (umbral {1})" -f $Proceso, $UmbralAudio)
        } catch {
            Write-Registro "No se pudo preparar el audio: $($_.Exception.Message)" 'AVISO'
        }
    }
}

$ultimoAviso = [datetime]::MinValue
$previas = @{}
$primeraVuelta = $true
$mapaProc = Get-MapaProcesos

# Diagnóstico profundo: inventario inicial de TODAS las ventanas del proceso, y
# después cualquier cambio. Es el plan B cuando el proceso no manda nada al
# shell — que es el caso de la app de referencia.
$profPrevias = @{}
if ($Diagnostico -and $Proceso) {
    $profPrevias = Get-VentanasProfundas $Proceso
    Write-Registro "--- ventanas de '$Proceso' al arrancar ($($profPrevias.Count)) ---"
    foreach ($k in ($profPrevias.Keys | Sort-Object)) {
        Write-Registro ("    hwnd={0} {1}" -f $k, $profPrevias[$k])
    }
    Write-Registro '--- a partir de aquí solo se anotan los cambios ---'
}

function Invoke-Deteccion {
    param([string]$Origen, [string]$Titulo)
    Write-Registro "evento[$Origen] '$Titulo'" 'AVISO'
    if ($Diagnostico) { return }
    if (-not (Test-Antirrebote $script:ultimoAviso $Enfriamiento (Get-Date))) {
        Write-Verbose "silenciado por enfriamiento ($Origen)"
        return
    }
    $script:ultimoAviso = Get-Date
    $texto = if ([string]::IsNullOrWhiteSpace($Titulo)) { 'Tienes un mensaje' } else { $Titulo }
    Send-Aviso -Url $Url -Token $Token -Cuerpo $texto | Out-Null
}

# El sonido de aviso dura ~2 s y hay que muestrearlo rápido para no perderlo,
# pero enumerar ventanas cada 250 ms sería un desperdicio. Así que el bucle late
# rápido y el sondeo de ventanas se hace cada N latidos.
$LATIDO_MS = 250
$latidosPorSondeo = [Math]::Max(1, [int]($Intervalo * 1000 / $LATIDO_MS))
$latido = 0
$sonandoAntes = $false
$silencioSeguido = 0
$mapaAudio = Get-MapaProcesos
$objetivoAudio = Get-NombreBase $Proceso

while ($true) {
    if ($audioListo) {
        try {
            $picoMax = 0.0
            foreach ($fila in [ShanaAudio]::Picos()) {
                $p = $fila.Split('|')
                if ($p.Count -lt 3) { continue }
                $procAudio = [uint32]$p[0]
                if (-not $mapaAudio.ContainsKey($procAudio)) { $mapaAudio = Get-MapaProcesos }
                if ((Get-NombreBase $mapaAudio[$procAudio]) -notlike "*$objetivoAudio*") { continue }
                $v = [double]::Parse($p[2], [Globalization.CultureInfo]::InvariantCulture)
                if ($v -gt $picoMax) { $picoMax = $v }
            }

            if ($picoMax -ge $UmbralAudio) {
                $silencioSeguido = 0
                if (-not $sonandoAntes) {
                    $sonandoAntes = $true
                    Invoke-Deteccion 'sonido' ("Aviso de {0} (pico {1:N3})" -f $Proceso, $picoMax)
                }
            } else {
                # Histéresis: el pico cruza el umbral hacia abajo varias veces
                # dentro de un mismo pitido. Sin esto, un sonido serían varios
                # avisos (los frenaría el antirrebote, pero ensucia el registro).
                $silencioSeguido++
                if ($silencioSeguido -ge 8) { $sonandoAntes = $false }
            }
        } catch {
            Write-Registro "Fallo al leer el audio: $($_.Exception.Message)" 'ERROR'
            $audioListo = $false
        }
    }

    if (-not $SinParpadeo) {
        $evento = $null
        while ([ShanaVigilante]::Eventos.TryDequeue([ref]$evento)) {
            $p = $evento.Split([char[]]@([char]0x1F), 3)
            if ($p.Count -lt 3) { continue }
            $codigo = [long]$p[0]
            $procEvento = [uint32]$p[1]
            $titulo = $p[2]

            if (-not $mapaProc.ContainsKey($procEvento)) { $mapaProc = Get-MapaProcesos }
            $nombre = Get-NombreBase $mapaProc[$procEvento]

            if ($Diagnostico) {
                # En diagnóstico se enseña todo el tráfico del shell: es la
                # única forma de ver qué hace la app (o de comprobar que no
                # hace nada, que también es una respuesta).
                Write-Registro ("shell[{0}] {1} '{2}'" -f (Get-NombreEventoShell $codigo), `
                        $(if ($nombre) { $nombre } else { "pid$procEvento" }), $titulo)
                continue
            }

            if ($codigo -ne 0x8006) { continue }  # solo el parpadeo dispara aviso
            if ($Proceso -and $nombre -notlike "*$(Get-NombreBase $Proceso)*") { continue }
            Invoke-Deteccion 'parpadeo' $titulo
        }
    }

    if (($latido % $latidosPorSondeo) -eq 0 -and $Diagnostico -and $Proceso) {
        try {
            $prof = Get-VentanasProfundas $Proceso
            foreach ($k in $prof.Keys) {
                if (-not $profPrevias.ContainsKey($k)) {
                    Write-Registro ("ventana NUEVA    hwnd={0} {1}" -f $k, $prof[$k]) 'AVISO'
                } elseif ($profPrevias[$k] -ne $prof[$k]) {
                    Write-Registro ("ventana CAMBIA   hwnd={0} {1}" -f $k, $prof[$k]) 'AVISO'
                }
            }
            foreach ($k in $profPrevias.Keys) {
                if (-not $prof.ContainsKey($k)) {
                    Write-Registro ("ventana SE CIERRA hwnd={0} {1}" -f $k, $profPrevias[$k])
                }
            }
            $profPrevias = $prof
        } catch {
            Write-Registro "Fallo en el sondeo profundo: $($_.Exception.Message)" 'ERROR'
        }
    }

    if (($latido % $latidosPorSondeo) -eq 0 -and -not $SinSondeo) {
        try {
            $actuales = Get-VentanasActuales -Proceso $Proceso
            # La primera vuelta solo toma la foto: si no, avisaría de cada
            # ventana que ya estuviera abierta al arrancar.
            if (-not $primeraVuelta) {
                foreach ($t in (Get-Novedades $previas $actuales)) { Invoke-Deteccion 'ventana' $t }
            }
            $previas = $actuales
            $primeraVuelta = $false
        } catch {
            Write-Registro "Fallo al enumerar ventanas: $($_.Exception.Message)" 'ERROR'
        }
    }

    $latido++
    Start-Sleep -Milliseconds $LATIDO_MS
}
