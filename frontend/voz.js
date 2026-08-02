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
};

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
  try {
    VOZ._stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
  } catch {
    return false;
  }
  const trozos = [];
  VOZ._rec = new MediaRecorder(VOZ._stream);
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
    await new Promise((resolve) => {
      vozCallar();
      VOZ._audio = new Audio(url);
      // resolve pase lo que pase: si el audio falla, la llamada debe seguir
      // su curso en vez de quedarse esperando para siempre.
      VOZ._audio.onended = VOZ._audio.onerror = () => {
        URL.revokeObjectURL(url);
        resolve();
      };
      VOZ._audio.play().catch(() => resolve());
    });
    return "";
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
