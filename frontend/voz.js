/**
 * Voz: hablarle a Shana y que te conteste hablando.
 *
 * Grabar → WAV 16 kHz → /api/voz/transcribir (Whisper local) → texto.
 * Respuesta → /api/voz/hablar (ElevenLabs) → audio.
 *
 * El WAV se arma aquí y no en el servidor a propósito: convertir el webm/opus
 * de MediaRecorder exigiría ffmpeg en la Jetson, que no está instalado. El
 * navegador ya trae el decodificador, así que sale gratis.
 */

export const VOZ = {
  estado: { escuchar: false, hablar: false, hayApiKey: false, voces: [], activa: "" },
  grabando: false,
  enLlamada: false,
  silenciado: false,
  _stream: null,
  _rec: null,
  _audio: null,
  _desbloqueado: false,
  ultimoError: "",
};

/** Desbloquea el audio del navegador. HAY QUE LLAMARLO DENTRO DE UN CLIC.
 *
 *  Chrome —sobre todo en Android— no deja sonar un <audio> creado por código
 *  si no hubo un gesto del usuario. En el modo llamada el audio se genera tras
 *  varios `await` (transcribir, responder, sintetizar), y para entonces el
 *  navegador ya no lo asocia al gesto y lo bloquea en silencio.
 *
 *  La forma fiable es reutilizar SIEMPRE el mismo elemento y "estrenarlo"
 *  durante un clic real: una vez desbloqueado, cambiarle el src más tarde ya
 *  no requiere gesto. */
export function vozDesbloquear() {
  if (VOZ._desbloqueado) return;
  try {
    const a = new Audio();
    // WAV mínimo silencioso: suficiente para que el navegador marque el
    // elemento como permitido, sin descargar nada ni oírse.
    a.src = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=";
    a.volume = 0;
    a.play().then(() => { a.pause(); }).catch(() => {});
    VOZ._reproductor = a;

    // iOS trata el AudioContext aparte del <audio>: hay que despertarlo también
    // dentro del gesto, o la conversión a WAV se cuelga en la primera nota.
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      VOZ._ctx = VOZ._ctx || new Ctx();
      if (VOZ._ctx.state === "suspended") VOZ._ctx.resume();
    } catch {
      /* opcional */
    }

    VOZ._desbloqueado = true;
  } catch {
    /* si no se puede, se intentará igual al reproducir */
  }
}

export async function vozCargarEstado() {
  try {
    const r = await fetch("/api/voz/estado");
    if (!r.ok) return VOZ.estado;
    const d = await r.json();
    VOZ.estado = {
      escuchar: d.escuchar, hablar: d.hablar, hayApiKey: d.hay_api_key,
      voces: d.voces || [], activa: d.activa || "",
    };
  } catch {
    /* sin backend de voz, la app sigue siendo un chat de texto normal */
  }
  return VOZ.estado;
}

// ── Grabar ──────────────────────────────────────────────────────────────────

export async function vozIniciarGrabacion() {
  if (VOZ.grabando) return false;
  // En iOS, getUserMedia sencillamente no existe fuera de HTTPS. Sin este
  // aviso el botón parece roto sin explicar por qué.
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
    VOZ.ultimoError = "El micrófono necesita HTTPS. Abre Shana por su dirección https del tailnet.";
    return false;
  }
  try {
    VOZ._stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
  } catch {
    return false;
  }
  const trozos = [];
  // Safari no soporta webm: graba en audio/mp4. Se deja que el navegador
  // elija en vez de imponer un formato, porque un mimeType no soportado hace
  // que el constructor lance y en iPhone no grabaría nada.
  const tipos = ["audio/mp4", "audio/webm"];
  const soportado = tipos.find((t) => MediaRecorder.isTypeSupported?.(t));
  VOZ._rec = new MediaRecorder(VOZ._stream,
                               soportado ? { mimeType: soportado } : undefined);
  VOZ._rec.ondataavailable = (e) => e.data.size && trozos.push(e.data);
  VOZ._rec._trozos = trozos;
  VOZ._rec.start();
  VOZ.grabando = true;
  return true;
}

/** Corta la grabación y devuelve el texto transcrito ("" si no se entendió). */
export function vozDetenerGrabacion() {
  return new Promise((resolve) => {
    const rec = VOZ._rec;
    if (!rec || !VOZ.grabando) return resolve("");
    VOZ.grabando = false;

    rec.onstop = async () => {
      VOZ._stream?.getTracks().forEach((t) => t.stop());
      VOZ._stream = null;
      try {
        const blob = new Blob(rec._trozos, { type: rec.mimeType });
        const wav = await blobAWav16k(blob);
        const r = await fetch("/api/voz/transcribir", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ audio: wav }),
        });
        resolve(r.ok ? (await r.json()).texto || "" : "");
      } catch {
        resolve("");
      }
    };
    rec.stop();
  });
}

/** webm/opus del navegador → WAV PCM 16 bit mono 16 kHz, en base64. */
async function blobAWav16k(blob) {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  try {
    // En iOS el contexto nace suspendido y decodeAudioData se queda colgado.
    if (ctx.state === "suspended") await ctx.resume();
    const buf = await ctx.decodeAudioData(await blob.arrayBuffer());
    const sr = 16000; // lo que espera Whisper; más sería tirar bytes
    const origen = buf.getChannelData(0);
    const largo = Math.round((origen.length * sr) / buf.sampleRate);
    const razon = origen.length / largo;
    const m = new Float32Array(largo);
    for (let i = 0; i < largo; i++) {
      const pos = i * razon;
      const a = Math.floor(pos);
      const b = Math.min(a + 1, origen.length - 1);
      const f = pos - a;
      let v = origen[a] * (1 - f) + origen[b] * f;
      for (let c = 1; c < buf.numberOfChannels; c++) {
        const otro = buf.getChannelData(c);
        v += otro[a] * (1 - f) + otro[b] * f;
      }
      m[i] = v / buf.numberOfChannels;
    }
    return wavBase64(m, sr);
  } finally {
    ctx.close();
  }
}

function wavBase64(muestras, sr) {
  const ab = new ArrayBuffer(44 + muestras.length * 2);
  const v = new DataView(ab);
  const txt = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  txt(0, "RIFF"); v.setUint32(4, 36 + muestras.length * 2, true); txt(8, "WAVE");
  txt(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true);
  v.setUint16(22, 1, true); v.setUint32(24, sr, true); v.setUint32(28, sr * 2, true);
  v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  txt(36, "data"); v.setUint32(40, muestras.length * 2, true);
  let o = 44;
  for (let i = 0; i < muestras.length; i++) {
    const s = Math.max(-1, Math.min(1, muestras[i]));
    v.setInt16(o, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    o += 2;
  }
  const bytes = new Uint8Array(ab);
  let bin = "";
  // Por trozos: fromCharCode con cientos de miles de argumentos revienta la pila.
  for (let i = 0; i < bytes.length; i += 0x8000) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

// ── Hablar ──────────────────────────────────────────────────────────────────

/** Reproduce el texto con la voz activa.
 *
 *  Devuelve "" si todo fue bien, o el motivo del fallo. Antes se tragaba los
 *  errores y el modo llamada saltaba de "Pensando…" a "Escuchando…" sin decir
 *  nada: la causa real era que ElevenLabs rechazaba la voz por el plan, y no
 *  había forma de enterarse sin mirar los logs del servidor. */
export async function vozDecir(texto) {
  if (VOZ.silenciado) return "";
  if (!VOZ.estado.hablar) return "No hay voz configurada (mira Ajustes).";
  if (!texto?.trim()) return "";
  try {
    const r = await fetch("/api/voz/hablar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ texto }),
    });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      return d.detail || `El servidor respondió ${r.status}.`;
    }
    const url = URL.createObjectURL(await r.blob());
    // Reutilizar el elemento ya desbloqueado en vez de crear uno nuevo: uno
    // nuevo vuelve a estar sujeto a la política de autoplay.
    const a = VOZ._reproductor || new Audio();
    VOZ._reproductor = a;
    VOZ._audio = a;

    const fallo = await new Promise((resolve) => {
      vozCallar();
      a.volume = 1;
      a.src = url;
      // resolve pase lo que pase: si el audio falla, la llamada debe seguir su
      // curso en vez de quedarse esperando para siempre.
      a.onended = () => { URL.revokeObjectURL(url); resolve(""); };
      a.onerror = () => { URL.revokeObjectURL(url); resolve("el navegador no pudo reproducir el audio"); };
      a.play().catch((e) => {
        URL.revokeObjectURL(url);
        // NotAllowedError = autoplay bloqueado. Antes se tragaba y la llamada
        // seguía como si hubiera sonado.
        resolve(e?.name === "NotAllowedError"
          ? "el navegador bloqueó el audio; toca la pantalla y reintenta"
          : String(e?.message || e));
      });
    });
    return fallo;
  } catch (e) {
    // Que Shana no pueda hablar nunca debe romper el chat: se informa y ya.
    return String(e.message || e);
  }
}

export function vozCallar() {
  if (VOZ._audio) {
    VOZ._audio.pause();
    VOZ._audio = null;
  }
}

// ── Señales: sonido y vibración ─────────────────────────────────────────────
//
// Un walkie-talkie necesita confirmar cada transición sin que mires la
// pantalla. Se hace con tonos cortos, al estilo de los asistentes de voz: dos
// notas ascendentes al empezar a escuchar, descendentes al soltar.
//
// AVISO SOBRE LA VIBRACIÓN: iOS Safari **no implementa navigator.vibrate**. No
// hay API de háptica en la web para iPhone, así que en tu dispositivo estas
// llamadas no hacen nada y el sonido es quien lleva el peso. En Android sí
// vibra. Se deja implementado en vez de quitarlo porque no cuesta nada y la
// misma app se abre desde el PC y desde móviles Android.

const TONOS = {
  abrir:  [[440, 0.07], [660, 0.09]],
  inicio: [[520, 0.06], [780, 0.08]],
  fin:    [[780, 0.06], [520, 0.08]],
  colgar: [[440, 0.08], [300, 0.12]],
  error:  [[240, 0.16]],
};

/** Tono corto y suave. Sin muestras ni archivos: se sintetiza al vuelo. */
export function sonar(nombre) {
  const notas = TONOS[nombre];
  if (!notas) return;
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    VOZ._ctx = VOZ._ctx || new Ctx();
    const ctx = VOZ._ctx;
    if (ctx.state === "suspended") ctx.resume();

    let t = ctx.currentTime;
    for (const [hz, dur] of notas) {
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = hz;
      // Ataque y caída suaves: un corte seco produce un chasquido audible.
      g.gain.setValueAtTime(0, t);
      g.gain.linearRampToValueAtTime(0.075, t + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
      osc.connect(g).connect(ctx.destination);
      osc.start(t);
      osc.stop(t + dur + 0.02);
      t += dur * 0.82;
    }
  } catch {
    /* sin audio, la interfaz sigue funcionando igual */
  }
}

// ── Háptica ─────────────────────────────────────────────────────────────────
//
// En Android basta navigator.vibrate. iOS Safari NO lo implementa, pero desde
// Safari 17.4 existe una rendija: `<input type="checkbox" switch>` dibuja el
// interruptor nativo de iOS, y ese control dispara la háptica del sistema al
// cambiar de estado. Es el único componente web que la expone en iPhone.
//
// Condiciones que hay que respetar para que funcione, y que son fáciles de
// romper sin darse cuenta:
//
//   · El input tiene que estar RENDERIZADO. Con display:none o
//     visibility:hidden no hay control nativo y no hay háptica. Se esconde
//     con opacity 0 y tamaño mínimo, que sí cuenta como renderizado.
//   · La háptica salta con el CAMBIO de estado, así que hay que alternarlo:
//     ponerlo siempre en `true` solo vibra la primera vez.
//   · Necesita activación del usuario. En la app todas las llamadas cuelgan de
//     un toque previo, así que se cumple.
//
// Es un efecto secundario no documentado como API, no una garantía: si Apple
// lo cierra, se pierde la vibración pero nada más deja de funcionar.

let _switchHaptico = null;

function _soportaSwitch() {
  // Safari 17.4+ expone la propiedad `switch` en HTMLInputElement.
  return "switch" in document.createElement("input");
}

function _prepararSwitch() {
  if (_switchHaptico || !_soportaSwitch()) return _switchHaptico;
  const i = document.createElement("input");
  i.type = "checkbox";
  i.setAttribute("switch", "");
  i.setAttribute("aria-hidden", "true");
  i.tabIndex = -1;
  // Renderizado pero invisible e intocable. NO usar display:none.
  i.style.cssText =
    "position:fixed;bottom:0;left:0;width:1px;height:1px;opacity:0;" +
    "pointer-events:none;margin:0;padding:0;border:0;appearance:auto;";
  document.body.appendChild(i);
  _switchHaptico = i;
  return i;
}

/** Vibración corta.
 *
 *  Android: navigator.vibrate con un patrón por intensidad.
 *  iPhone:  se alterna un `<input switch>` oculto, que dispara la háptica del
 *           sistema (Safari 17.4+). Ahí la intensidad no se puede elegir: iOS
 *           da siempre el mismo toque ligero, así que para "medio" y "fuerte"
 *           se repite espaciado, que es lo más cerca que se puede estar. */
export function tocar(intensidad = "leve") {
  const patrones = { leve: 12, medio: [18, 26, 18], fuerte: [30, 40, 30] };

  if (typeof navigator.vibrate === "function") {
    try {
      navigator.vibrate(patrones[intensidad] ?? 12);
      return;
    } catch {
      /* sigue al plan B */
    }
  }

  const sw = _prepararSwitch();
  if (!sw) return;

  const golpes = intensidad === "leve" ? 1 : intensidad === "medio" ? 2 : 3;
  for (let n = 0; n < golpes; n++) {
    // 70 ms entre toques: menos se funde en uno solo, más se oye como dos
    // eventos separados en vez de una vibración con cuerpo.
    setTimeout(() => {
      try {
        sw.checked = !sw.checked;
        // Algunas versiones solo emiten la háptica si el cambio pasa por el
        // flujo de eventos del control, no por asignar la propiedad.
        sw.dispatchEvent(new Event("change", { bubbles: true }));
      } catch {
        /* ignorado a propósito */
      }
    }, n * 70);
  }
}

/** Para poder decir en Ajustes si este dispositivo vibrará o no. */
export function hapticaDisponible() {
  return typeof navigator.vibrate === "function" || _soportaSwitch();
}

export function esperar(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

// ── Nivel del micrófono ─────────────────────────────────────────────────────

/** AnalyserNode conectado al micrófono en curso, para animar el orbe con el
 *  volumen real de tu voz. Devuelve null si no hay grabación activa. */
export function vozAnalizador() {
  if (!VOZ._stream) return null;
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    VOZ._ctx = VOZ._ctx || new Ctx();
    if (VOZ._ctx.state === "suspended") VOZ._ctx.resume();
    // Se rehace en cada grabación: el stream anterior ya está cerrado y su
    // nodo fuente no sirve.
    const fuente = VOZ._ctx.createMediaStreamSource(VOZ._stream);
    const an = VOZ._ctx.createAnalyser();
    an.fftSize = 512;
    an.smoothingTimeConstant = 0.75;
    fuente.connect(an);   // sin conectar a destination: no se oye a sí mismo
    return an;
  } catch {
    return null;
  }
}
