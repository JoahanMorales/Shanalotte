// Shana — interfaz. Sin dependencias ni build.
import { renderMarkdown, hostOf } from "./markdown.js";
import * as notas from "./notas.js";
import * as recordatorios from "./recordatorios.js";
import * as grafo from "./grafo.js";
import {
  VOZ, vozCargarEstado, vozIniciarGrabacion, vozDetenerGrabacion,
  vozDecir, vozCallar, vozDesbloquear, vozAnalizador, sonar, tocar, esperar,
  hapticaDisponible,
} from "./voz.js";

const $ = (id) => document.getElementById(id);

const chatEl = $("chat");
const emptyEl = $("empty");
const form = $("composer");

// ── Imágenes adjuntas ───────────────────────────────────────────────────────
//
// Se suben al elegirlas, no al enviar: cuando escribes el mensaje ya están
// arriba y el envío es instantáneo. Además el historial guarda una URL corta
// en vez de la foto en base64, que antes llenaba el localStorage en pocas
// fotos y no sobrevivía a recargar.

let adjuntas = [];   // [{ url, id, estado: "subiendo"|"listo"|"error", previa }]

/** Reduce la imagen antes de subirla.
 *
 *  Una foto de iPhone son varios MB. 896px es la resolución a la que trabaja
 *  el proyector de visión de Gemma: mandar más solo cuesta memoria en una
 *  Jetson que va justa, y tiempo de subida por Tailscale. */
function encoger(file, lado = 896) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const escala = Math.min(1, lado / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.round(img.width * escala);
      c.height = Math.round(img.height * escala);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(img.src);
      // JPEG y no PNG: una foto en PNG pesa varias veces más sin ganar nada.
      resolve(c.toDataURL("image/jpeg", 0.85).split(",")[1]);
    };
    img.onerror = () => { URL.revokeObjectURL(img.src); reject(new Error("imagen ilegible")); };
    img.src = URL.createObjectURL(file);
  });
}

function pintarAdjuntos() {
  const caja = $("adjuntos");
  caja.hidden = adjuntas.length === 0;
  caja.innerHTML = "";
  adjuntas.forEach((a, i) => {
    const fig = document.createElement("figure");
    fig.className = "adjunto";
    fig.dataset.estado = a.estado;

    const img = document.createElement("img");
    img.src = a.previa;
    img.alt = `Imagen adjunta ${i + 1}`;

    const quitar = document.createElement("button");
    quitar.type = "button";
    quitar.className = "adjunto-quitar";
    quitar.innerHTML = "&times;";
    quitar.setAttribute("aria-label", `Quitar imagen ${i + 1}`);
    quitar.addEventListener("click", () => {
      adjuntas.splice(i, 1);
      pintarAdjuntos();
    });

    fig.append(img, quitar);
    caja.append(fig);
  });
}

async function agregarImagenes(files) {
  for (const f of files) {
    if (!f.type.startsWith("image/")) continue;

    // La miniatura aparece al instante con el archivo local; la subida va
    // detrás. Esperar al servidor para enseñar algo se siente lento.
    const entrada = { previa: URL.createObjectURL(f), estado: "subiendo", url: "", id: "" };
    adjuntas.push(entrada);
    pintarAdjuntos();

    try {
      const datos = await encoger(f);
      const r = await fetch("/api/imagenes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ datos, mime: "image/jpeg" }),
      });
      if (!r.ok) throw new Error(String(r.status));
      const d = await r.json();
      entrada.id = d.id;
      entrada.url = d.url;
      entrada.estado = "listo";
    } catch {
      entrada.estado = "error";
    }
    pintarAdjuntos();
  }
}
const input = $("input");
const sendBtn = $("send");
const stopBtn = $("stop");
const scrollBtn = $("scroll-down");

// Historial que se envía al backend en cada turno. Se guarda en el navegador
// para que recargar la PWA (o que el móvil la descarte en segundo plano) no
// borre la conversación.
const STORE_KEY = "shana.chat.v1";
let history = [];
let controller = null; // AbortController de la petición en curso

// Cada cuánto se repinta la respuesta mientras llega (ms).
const RENDER_MS = 90;

// Cómo se pinta cada herramienta mientras corre. Una tabla y no condicionales:
// al añadir la tercera y la cuarta, el `es X ? A : B` ya mentía.
const TOOL_UI = {
  buscar_web: { icon: "search", label: "buscando" },
  crear_recordatorio: { icon: "bell", label: "programando" },
  crear_nota: { icon: "note", label: "anotando" },
  buscar_notas: { icon: "note", label: "leyendo notas" },
};

// ---------- Utilidades ----------

function icon(name, cls = "icon") {
  return `<svg class="${cls}" viewBox="0 0 24 24"><use href="#i-${name}" /></svg>`;
}

function save() {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(history));
  } catch {
    // Cuota llena o modo privado: la conversación sigue viva en memoria.
  }
}

// ---------- Scroll ----------

// Si el usuario sube a releer, no se le arrastra hacia abajo con cada token.
let stickToBottom = true;

function atBottom() {
  return chatEl.scrollHeight - chatEl.scrollTop - chatEl.clientHeight < 80;
}

function scrollToBottom(force = false) {
  if (force || stickToBottom) chatEl.scrollTop = chatEl.scrollHeight;
}

chatEl.addEventListener("scroll", () => {
  stickToBottom = atBottom();
  scrollBtn.hidden = stickToBottom;
});

scrollBtn.addEventListener("click", () => {
  stickToBottom = true;
  scrollBtn.hidden = true;
  scrollToBottom(true);
});

// ---------- Construcción de mensajes ----------

function copyButton(getText, label = "Copiar") {
  const btn = document.createElement("button");
  btn.className = "msg-action";
  btn.innerHTML = `${icon("copy")}<span>${label}</span>`;
  btn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(getText());
      btn.innerHTML = `${icon("check")}<span>Copiado</span>`;
      setTimeout(() => (btn.innerHTML = `${icon("copy")}<span>${label}</span>`), 1600);
    } catch {
      btn.innerHTML = `<span>No se pudo copiar</span>`;
    }
  });
  return btn;
}

function addUserMessage(text, imagenes = []) {
  const el = document.createElement("div");
  el.className = "msg user";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (imagenes.length) {
    const tira = document.createElement("div");
    tira.className = "burbuja-imagenes";
    imagenes.forEach((url) => {
      const img = document.createElement("img");
      img.src = url;
      img.alt = "Imagen que enviaste";
      img.loading = "lazy";
      img.addEventListener("click", () => abrirVisor(url));
      tira.append(img);
    });
    bubble.append(tira);
  }
  if (text) {
    const t = document.createElement("span");
    t.textContent = text; // texto plano: nunca se interpreta markdown del usuario
    bubble.append(t);
  }
  el.append(bubble);
  chatEl.append(el);
  scrollToBottom(true);
  return el;
}

// Un mensaje de Shana es un objeto con métodos para irlo llenando en streaming.
function addShanaMessage() {
  const el = document.createElement("div");
  el.className = "msg shana";

  const bubble = document.createElement("div");
  bubble.className = "bubble";

  const tools = document.createElement("div");
  const body = document.createElement("div");
  body.className = "md";
  const sources = document.createElement("div");
  sources.className = "sources";

  const typing = document.createElement("div");
  typing.className = "typing";
  typing.innerHTML = "<i></i><i></i><i></i>";

  bubble.append(tools, typing, body, sources);
  el.append(bubble);
  chatEl.append(el);
  scrollToBottom(true);

  let text = "";
  let pendingRender = false;

  return {
    el,
    get text() {
      return text;
    },
    toolStart(tool, detalle) {
      typing.remove();
      const chip = document.createElement("div");
      chip.className = "tool-chip running";
      chip.dataset.tool = tool;
      const info = TOOL_UI[tool] || TOOL_UI.buscar_web;
      chip.innerHTML =
        `${icon(info.icon)}` +
        `<span class="label">${info.label}</span>` +
        `<span class="q"></span>`;
      chip.querySelector(".q").textContent = detalle || "";
      tools.append(chip);
      scrollToBottom();
    },
    toolDone(event) {
      const chip = tools.querySelector(".tool-chip.running");
      if (chip) {
        chip.classList.remove("running");
        if (event.tool === "crear_recordatorio") {
          chip.classList.add(event.ok ? "ok" : "fail");
          const q = chip.querySelector(".q");
          // Se muestra la fecha que entendió el modelo: es lo que hay que poder
          // corregir de un vistazo, porque calcula fechas mal.
          if (event.ok && event.cuando) {
            // Los avisos previos se enseñan aquí: es la única forma de saber
            // que va a sonar varias veces y no solo a la hora exacta.
            const previos = (event.avisos || 1) - 1;
            const extra = previos > 0 ? ` · ${previos} aviso${previos > 1 ? "s" : ""} antes` : "";
            q.textContent = `${event.detalle} — ${fechaLegible(event.cuando)}${extra}`;
          } else if (!event.ok) {
            chip.querySelector(".label").textContent = "no se programó";
          }
        } else if (event.tool === "crear_nota") {
          chip.classList.add(event.ok ? "ok" : "fail");
          chip.querySelector(".label").textContent = event.ok ? "anotado" : "no se guardó";
        } else if (event.tool === "buscar_notas") {
          chip.classList.add("ok");
          // Cuántas notas se usaron para responder: si dice 0, la respuesta no
          // sale de tus notas y conviene desconfiar de ella.
          const n = event.encontradas || 0;
          chip.querySelector(".label").textContent =
            n === 0 ? "sin notas" : n === 1 ? "1 nota" : `${n} notas`;
        }
      }
      addSources(sources, event.sources);
      scrollToBottom();
    },
    append(chunk) {
      typing.remove();
      text += chunk;
      // Se repinta como mucho cada RENDER_MS. Re-parsear el markdown y rehacer
      // el DOM en cada token hace que el texto parpadee y rompe la selección:
      // se veía como una máquina de escribir rota, no como una respuesta.
      if (pendingRender) return;
      pendingRender = true;
      setTimeout(() => {
        pendingRender = false;
        body.innerHTML = renderMarkdown(text);
        body.classList.add("cursor");
        scrollToBottom();
      }, RENDER_MS);
    },
    finish() {
      typing.remove();
      body.innerHTML = renderMarkdown(text);
      body.classList.remove("cursor");
      enhanceCode(body);
      if (text.trim()) el.append(actionsFor(() => text));
      scrollToBottom();
    },
    error(message) {
      typing.remove();
      const box = document.createElement("div");
      box.className = "notice";
      box.innerHTML = icon("alert");
      box.append(Object.assign(document.createElement("span"), { textContent: message }));
      bubble.append(box);
      scrollToBottom();
    },
  };
}

function actionsFor(getText) {
  const row = document.createElement("div");
  row.className = "msg-actions";
  row.append(copyButton(getText));
  return row;
}

function addSources(container, list) {
  if (!list || !list.length) return;
  for (const r of list) {
    const a = document.createElement("a");
    a.className = "source";
    a.href = r.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer nofollow";
    a.innerHTML = icon("external");
    a.append(Object.assign(document.createElement("span"), { textContent: hostOf(r.url) }));
    a.title = r.titulo || r.url;
    container.append(a);
  }
}

// Añade el botón de copiar a cada bloque de código ya renderizado.
function enhanceCode(root) {
  for (const pre of root.querySelectorAll("pre")) {
    if (pre.querySelector(".copy-code")) continue;
    const btn = document.createElement("button");
    btn.className = "copy-code";
    btn.type = "button";
    btn.title = "Copiar código";
    btn.innerHTML = icon("copy");
    btn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(pre.querySelector("code").textContent);
        btn.innerHTML = icon("check");
        setTimeout(() => (btn.innerHTML = icon("copy")), 1600);
      } catch {}
    });
    pre.append(btn);
  }
}

function addNotice(message) {
  const box = document.createElement("div");
  box.className = "notice";
  box.innerHTML = icon("alert");
  box.append(Object.assign(document.createElement("span"), { textContent: message }));
  chatEl.append(box);
  scrollToBottom(true);
}

// ---------- Envío y streaming ----------

function setBusy(busy) {
  sendBtn.hidden = busy;
  stopBtn.hidden = !busy;
  input.disabled = false; // se puede seguir escribiendo mientras responde
}

let textoRespuesta = "";

async function sendMessage(text, imagenes = []) {
  emptyEl?.remove();
  textoRespuesta = "";

  // En el historial van las URLs, no las fotos: son cadenas cortas, sobreviven
  // a recargar y no llenan el localStorage. Al modelo se le mandan solo en
  // este turno (reenviarlas en cada mensaje gastaría el contexto entero).
  const urls = imagenes.map((i) => i.url).filter(Boolean);
  history.push({ role: "user", content: text, imagenes: urls });
  addUserMessage(text, urls);
  save();

  const msg = addShanaMessage();
  setBusy(true);
  controller = new AbortController();

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: history.map(({ role, content }, i) =>
          i === history.length - 1 && imagenes.length
            ? { role, content, imagen_ids: imagenes.map((x) => x.id).filter(Boolean) }
            : { role, content }
        ),
      }),
      signal: controller.signal,
    });

    if (!res.ok || !res.body) {
      msg.error(`El backend respondió ${res.status}. Revisa que esté levantado.`);
      return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    const sources = [];

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      // NDJSON: un evento por línea; la última puede venir partida.
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";

      for (const line of lines) {
        if (!line.trim()) continue;
        let event;
        try {
          event = JSON.parse(line);
        } catch {
          continue;
        }

        if (event.type === "token") { msg.append(event.text); textoRespuesta += event.text; }
        else if (event.type === "tool_start") msg.toolStart(event.tool, event.detalle);
        else if (event.type === "tool_result") {
          sources.push(...(event.sources || []));
          msg.toolDone(event);
        } else if (event.type === "error") msg.error(event.message);
        // El backend ha detectado que la respuesta afirma haber guardado algo
        // sin que se guardara nada. Se pinta como aviso, no como texto de
        // Shana: es una corrección, y tiene que verse que lo dice el sistema.
        else if (event.type === "aviso") msg.error(event.message);
      }
    }

    msg.finish();
    if (msg.text.trim()) {
      history.push({ role: "assistant", content: msg.text, sources });
      save();
    }
  } catch (err) {
    if (err.name === "AbortError") {
      msg.finish();
      // Lo generado hasta el corte se conserva: es contexto válido para el turno siguiente.
      if (msg.text.trim()) {
        history.push({ role: "assistant", content: msg.text });
        save();
      }
    } else {
      msg.error("No se pudo conectar con el backend.");
    }
  } finally {
    setBusy(false);
    controller = null;
  }
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = input.value.trim();
  // Con imagen adjunta se puede enviar sin texto: "¿qué es esto?" implícito.
  if ((!text && !adjuntas.length) || controller) return;
  // Si alguna sigue subiendo, se espera: mandar el mensaje sin su id haría
  // que Shana respondiera sin ver la foto.
  if (adjuntas.some((a) => a.estado === "subiendo")) {
    msgFugaz("Espera, la imagen aún se está subiendo…");
    return;
  }
  const imagenes = adjuntas.filter((a) => a.estado === "listo");
  adjuntas = [];
  pintarAdjuntos();
  input.value = "";
  autosize();
  sendMessage(text || "¿Qué ves en esta imagen?", imagenes);
});

stopBtn.addEventListener("click", () => controller?.abort());

// ── Adjuntar imágenes ───────────────────────────────────────────────────────
$("adjuntar").addEventListener("click", () => $("archivo").click());

$("archivo").addEventListener("change", async (e) => {
  await agregarImagenes(e.target.files);
  e.target.value = ""; // permite volver a elegir el mismo archivo
});

// Pegar una captura directamente en el cuadro de texto.
input.addEventListener("paste", (e) => {
  const files = [...(e.clipboardData?.files || [])];
  if (files.length) {
    e.preventDefault();
    agregarImagenes(files);
  }
});

// Arrastrar y soltar sobre el compositor.
form.addEventListener("dragover", (e) => {
  e.preventDefault();
  form.classList.add("arrastrando");
});
form.addEventListener("dragleave", () => form.classList.remove("arrastrando"));
form.addEventListener("drop", (e) => {
  e.preventDefault();
  form.classList.remove("arrastrando");
  agregarImagenes(e.dataTransfer?.files || []);
});

// Enter envía, Shift+Enter salta línea. En móvil, el teclado muestra "enviar".
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    form.requestSubmit();
  }
});

function autosize() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, window.innerHeight * 0.3) + "px";
}
input.addEventListener("input", autosize);

// Sugerencias del estado vacío
$("suggestions")?.addEventListener("click", (e) => {
  const btn = e.target.closest(".suggestion");
  if (btn) sendMessage(btn.dataset.prompt);
});

// ---------- Nueva conversación ----------

$("new-chat").addEventListener("click", () => {
  if (history.length && !confirm("¿Empezar una conversación nueva?")) return;
  controller?.abort();
  history = [];
  save();
  chatEl.replaceChildren();
  location.reload();
});

// ---------- Restaurar conversación ----------

function restore() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY) || "[]");
    if (!Array.isArray(saved) || !saved.length) return;
    history = saved;
    emptyEl?.remove();
    for (const m of history) {
      if (m.role === "user") {
        addUserMessage(m.content, m.imagenes || []);
      } else {
        const msg = addShanaMessage();
        msg.append(m.content);
        msg.finish();
        if (m.sources?.length) msg.toolDone(m.sources);
      }
    }
    scrollToBottom(true);
  } catch {
    history = [];
  }
}

// ---------- Notificaciones push ----------

function fechaLegible(iso) {
  try {
    return new Date(iso).toLocaleString("es", {
      weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

// La clave pública VAPID viaja en base64url y PushManager la quiere en bytes.
function claveABytes(base64url) {
  const relleno = "=".repeat((4 - (base64url.length % 4)) % 4);
  const b64 = (base64url + relleno).replace(/-/g, "+").replace(/_/g, "/");
  const bin = atob(b64);
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

const btnNotif = $("notif-toggle");

function estadoNotificaciones() {
  // La Push API sólo existe en contexto seguro (HTTPS o localhost). Por
  // Tailscale hay que entrar por https://<nodo>.ts.net, no por http://100.x.
  if (!("Notification" in window) || !("PushManager" in window)) {
    return window.isSecureContext ? "no-soportado" : "sin-https";
  }
  return Notification.permission; // "granted" | "denied" | "default"
}

function pintarBotonNotif() {
  const estado = estadoNotificaciones();
  const activo = estado === "granted";
  btnNotif.innerHTML = icon(activo ? "bell" : "bell-off");
  btnNotif.classList.toggle("on", activo);
  btnNotif.title = {
    granted: "Notificaciones activadas",
    denied: "Notificaciones bloqueadas en los ajustes del navegador",
    default: "Activar notificaciones",
    "sin-https": "Requiere HTTPS: entra por la dirección .ts.net",
    "no-soportado": "Este navegador no soporta notificaciones push",
  }[estado];
}

/* Identificador de este aparato, estable entre aperturas de la app.
 *
 * Existe porque el endpoint de la suscripción NO identifica al teléfono: al
 * reinstalar la PWA el navegador emite uno nuevo, y el servidor no tenía forma
 * de saber que la suscripción vieja y la nueva eran el mismo aparato, así que
 * guardaba las dos y el mismo recordatorio sonaba dos veces. Pasó de verdad:
 * cuatro suscripciones del mismo iPhone, tres avisos de una sola reunión.
 *
 * Reinstalar borra el localStorage y con él este identificador; ese caso lo
 * recoge la poda por antigüedad del servidor (push.podar()). */
function idDispositivo() {
  let id = localStorage.getItem("shana_dispositivo");
  if (!id) {
    id = (crypto.randomUUID && crypto.randomUUID()) ||
      String(Date.now()) + Math.random().toString(36).slice(2);
    localStorage.setItem("shana_dispositivo", id);
  }
  return id;
}

async function enviarSuscripcion(sub) {
  await fetch("/api/push/suscribir", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...sub.toJSON(), dispositivo: idDispositivo() }),
  });
}

/* Da señales de vida al abrir la app, sin pedir permisos ni molestar.
 *
 * Es lo que hace que la poda del servidor pueda distinguir la suscripción viva
 * de los fantasmas de instalaciones anteriores: esta se refresca cada vez que
 * abres Shana, y las otras no se refrescan nunca. Silencioso a propósito — si
 * algo falla no hay nada que contarle al usuario. */
async function refrescarSuscripcion() {
  try {
    if (estadoNotificaciones() !== "granted") return;
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    if (sub) await enviarSuscripcion(sub);
  } catch (err) {
    console.debug("No se pudo refrescar la suscripción push:", err);
  }
}

async function activarNotificaciones() {
  const estado = estadoNotificaciones();

  if (estado === "sin-https") {
    addNotice(
      "Las notificaciones necesitan HTTPS. Entra por la dirección https://…ts.net " +
      "en vez de la IP, y vuelve a instalar la app desde ahí."
    );
    return;
  }
  if (estado === "no-soportado") {
    addNotice(
      "Este navegador no soporta notificaciones push. En iPhone tienes que añadir " +
      "la app a la pantalla de inicio y abrirla desde ahí: en una pestaña de Safari no funcionan."
    );
    return;
  }
  if (estado === "denied") {
    addNotice(
      "Bloqueaste las notificaciones. Hay que reactivarlas en los ajustes del " +
      "navegador o del sistema; desde aquí no se puede volver a preguntar."
    );
    return;
  }

  try {
    // El permiso debe pedirse dentro de un gesto del usuario (este clic).
    const permiso = await Notification.requestPermission();
    pintarBotonNotif();
    if (permiso !== "granted") return;

    const reg = await navigator.serviceWorker.ready;
    const { clave } = await (await fetch("/api/push/clave")).json();
    const sub = await reg.pushManager.subscribe({
      userVisibleOnly: true, // obligatorio: no se permite push silencioso
      applicationServerKey: claveABytes(clave),
    });
    await enviarSuscripcion(sub);
    addNotice("Notificaciones activadas. Shana ya puede avisarte de tus recordatorios.");
  } catch (err) {
    addNotice("No se pudieron activar las notificaciones: " + err.message);
  }
}

btnNotif.addEventListener("click", activarNotificaciones);

// ---------- Tema ----------

const themeIcon = $("theme-icon");

function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;

  const dark =
    theme === "dark" ||
    (!theme && window.matchMedia("(prefers-color-scheme: dark)").matches);
  themeIcon.setAttribute("href", dark ? "#i-sun" : "#i-moon");
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute("content", dark ? "#0f1020" : "#faf9fd");
}

applyTheme(localStorage.getItem("shana.theme"));

$("theme-toggle").addEventListener("click", () => {
  const dark =
    document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme &&
      window.matchMedia("(prefers-color-scheme: dark)").matches);
  const next = dark ? "light" : "dark";
  localStorage.setItem("shana.theme", next);
  applyTheme(next);
});

// ---------- Estado del backend ----------

// Se reintenta rápido mientras algo va mal y despacio cuando todo está bien:
// con un intervalo fijo largo, un fallo puntual (o recargar la página justo
// mientras el backend reinicia) dejaba el indicador mintiendo medio minuto.
const HEALTH_OK_MS = 30000;
const HEALTH_RETRY_MS = 4000;
let healthTimer = null;

async function checkHealth() {
  const dot = $("status-dot");
  const label = $("status-text");
  let ok = false;
  try {
    const h = await (await fetch("/health", { cache: "no-store" })).json();
    ok = Boolean(h.ollama_ready);
    dot.className = "dot " + (ok ? "ok" : "bad");
    label.textContent = ok ? h.model : "modelo no disponible";
  } catch {
    dot.className = "dot bad";
    label.textContent = "sin conexión";
  }
  clearTimeout(healthTimer);
  healthTimer = setTimeout(checkHealth, ok ? HEALTH_OK_MS : HEALTH_RETRY_MS);
}

// ---------- Perfil ----------

const panel = $("profile-panel");
const fields = {
  nombre: "p-nombre",
  profesion: "p-profesion",
  hobbies: "p-hobbies",
  intereses: "p-intereses",
  metas: "p-metas",
  cv: "p-cv",
};
const listFields = ["hobbies", "intereses", "metas"];

$("profile-toggle").addEventListener("click", async () => {
  await loadProfile();
  panel.showModal();
});

async function loadProfile() {
  try {
    const p = await (await fetch("/api/profile")).json();
    for (const [key, id] of Object.entries(fields)) {
      const val = p[key];
      $(id).value = Array.isArray(val) ? val.join(", ") : val || "";
    }
  } catch {
    $("profile-status").textContent = "No se pudo cargar";
  }
}

$("profile-save").addEventListener("click", async () => {
  const status = $("profile-status");
  const update = {};
  for (const [key, id] of Object.entries(fields)) {
    const raw = $(id).value.trim();
    update[key] = listFields.includes(key)
      ? raw.split(",").map((s) => s.trim()).filter(Boolean)
      : raw;
  }
  status.textContent = "Guardando…";
  try {
    await fetch("/api/profile", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(update),
    });
    status.textContent = "Guardado";
    setTimeout(() => (status.textContent = ""), 1800);
  } catch {
    status.textContent = "Error al guardar";
  }
});

// ---------- Arranque ----------

// El saludo sale del perfil, no está escrito a mano en el HTML.
async function personalizeGreeting() {
  const heading = emptyEl?.querySelector("h2");
  if (!heading) return;
  try {
    const p = await (await fetch("/api/profile")).json();
    heading.textContent = p.nombre ? `Buenas, ${p.nombre}.` : "Buenas.";
  } catch {
    heading.textContent = "Buenas.";
  }
}

// ---------- Pestañas ----------

// Elementos que solo tienen sentido en el chat. Se ocultan al cambiar de vista
// en vez de dejarlos flotando sobre la lista de notas.
//
// El botón de bajar NO va aquí: su visibilidad depende de si estás al final de
// la conversación, no de la pestaña. Al meterlo en esta lista se forzaba a
// visible cada vez que entrabas al chat y aparecía flotando sobre las
// sugerencias sin haber nada que desplazar.
const soloChat = [$("chat"), $("composer")];
const vistas = {
  chat: null,
  notas: $("vista-notas"),
  recordatorios: $("vista-recordatorios"),
  grafo: $("vista-grafo"),
  ajustes: $("ajustes"),
};

// Cada vista recarga sus datos al entrar. Son consultas locales a SQLite:
// cuestan microsegundos y evitan enseñar algo que ya cambió desde otra pestaña.
const alEntrar = {
  notas: () => notas.cargar($("notas-q").value),
  recordatorios: () => recordatorios.cargar(),
  grafo: () => grafo.cargar(),
  ajustes: () => pintarAjustes(),
};

let vistaActual = "chat";

function cambiarVista(nombre) {
  if (!(nombre in vistas)) return;
  vistaActual = nombre;

  for (const [clave, el] of Object.entries(vistas)) {
    if (el) el.hidden = clave !== nombre;
  }
  for (const el of soloChat) {
    if (el) el.hidden = nombre !== "chat";
  }
  // Fuera del chat se esconde siempre; dentro, lo decide el propio scroll
  // (ver el listener de `scrollBtn`), no el cambio de pestaña.
  if (scrollBtn && nombre !== "chat") scrollBtn.hidden = true;

  for (const tab of document.querySelectorAll(".tab")) {
    const activa = tab.dataset.vista === nombre;
    tab.classList.toggle("is-active", activa);
    tab.setAttribute("aria-selected", String(activa));
  }

  if (alEntrar[nombre]) alEntrar[nombre]();
  // La vista queda en la URL para poder recargar sin volver al chat.
  // `window.history` explícito: en este módulo `history` es el array de la
  // conversación, y sin el prefijo esto sería un TypeError.
  window.history.replaceState(null, "", `#${nombre}`);
}

// Guarda por si el navegador sirve un index.html viejo desde su caché: sin
// ella, este `addEventListener` sobre null lanzaba y, al ser un módulo, se
// quedaba sin arrancar TODO lo de abajo (incluido el chat). Se vio como
// «no funciona nada».
document.getElementById("tabs")?.addEventListener("click", (e) => {
  const tab = e.target.closest(".tab");
  if (tab) cambiarVista(tab.dataset.vista);
});

notas.iniciar(() => {
  // Al tocar una nota cambian los enlaces, así que el grafo deja de ser válido.
  if (vistaActual === "grafo") grafo.cargar();
});
recordatorios.iniciar((notaId) => {
  cambiarVista("notas");
  notas.abrirPorId(notaId);
});
grafo.iniciar((notaId) => {
  cambiarVista("notas");
  notas.abrirPorId(notaId);
});

// ---------- Entradas desde fuera: compartir y atajos ----------

// Lo que llega del menú «Compartir» del sistema (ver share_target en el
// manifest) y de los atajos del icono. Se procesa una vez y se limpia la URL,
// para que recargar no vuelva a crear la misma nota.
function procesarEntrada() {
  const p = new URLSearchParams(window.location.search);
  const compartido = ["titulo", "texto", "enlace"].some((k) => p.get(k));

  if (compartido) {
    const titulo = (p.get("titulo") || "").trim();
    const texto = (p.get("texto") || "").trim();
    const enlace = (p.get("enlace") || "").trim();
    // Muchas apps mandan la URL dentro de `text` en vez de en `url`, y otras
    // mandan las dos; se junta lo que haya sin repetir el enlace.
    const cuerpo = [texto, enlace && !texto.includes(enlace) ? enlace : ""]
      .filter(Boolean)
      .join("\n\n");
    limpiarUrl();
    cambiarVista("notas");
    notas.abrirNueva(titulo, cuerpo || titulo);
    return;
  }

  // Permite abrir un recordatorio concreto desde una notificación o un enlace.
  const rec = p.get("recordatorio");
  if (rec) {
    limpiarUrl();
    cambiarVista("recordatorios");
    recordatorios.abrirPorGrupo(rec);
    return;
  }

  if (p.get("accion") === "nota") {
    limpiarUrl();
    cambiarVista("notas");
    notas.abrirNueva("", "");
  }
}

function limpiarUrl() {
  window.history.replaceState(null, "", window.location.pathname);
}

// ---------- Contador en el icono ----------

// El número de recordatorios ya vencidos, sobre el icono de la app. Soporte
// irregular fuera de escritorio, así que es best-effort: si no existe, no pasa
// nada. Nunca debe romper el arranque.
async function actualizarInsignia() {
  if (!("setAppBadge" in navigator)) return;
  try {
    const r = await fetch("/api/recordatorios");
    const eventos = await r.json();
    const ahora = Date.now();
    const vencidos = eventos.filter(
      (e) => e.activo !== false && new Date(e.vence_en).getTime() <= ahora
    ).length;
    if (vencidos > 0) await navigator.setAppBadge(vencidos);
    else await navigator.clearAppBadge();
  } catch {
    /* sin insignia; no es crítico */
  }
}

restore();
personalizeGreeting();
autosize();
pintarBotonNotif();
checkHealth(); // se reprograma sola según el resultado
actualizarInsignia();
refrescarSuscripcion(); // marca esta suscripción como viva; ver push.podar()

// Al volver a la app puede haber vencido algo mientras estaba en segundo plano.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) actualizarInsignia();
});

const vistaInicial = window.location.hash.replace("#", "");
if (vistaInicial && vistaInicial in vistas) cambiarVista(vistaInicial);
procesarEntrada();

if ("serviceWorker" in navigator) {
  // ¿Había ya un service worker al cargar esta página? Se mira ANTES de
  // registrar. Si no lo había, esta es la primera instalación y no hay ninguna
  // versión vieja de la que huir: recargar ahí sobra, y es lo que provocaba un
  // bucle de recargas (cada carga instalaba, tomaba el control y recargaba).
  const habiaControlador = !!navigator.serviceWorker.controller;

  navigator.serviceWorker.register("sw.js").catch(() => {});

  // En una actualización sí hace falta: la pestaña abierta sigue con el JS
  // viejo, y mezclar HTML y JS de versiones distintas es exactamente lo que
  // tumbó la app antes.
  let recargando = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (!habiaControlador || recargando) return;
    recargando = true;
    window.location.reload();
  });
}


// ── Voz: micrófono, modo llamada y ajustes ──────────────────────────────────

const micBtn = $("mic");
const llamadaEl = $("llamada");

/** Graba mientras se mantiene pulsado; al soltar, transcribe y envía. */
function conectarMicrofono() {
  const empezar = async (e) => {
    e.preventDefault();
    if (controller) return; // ya hay una respuesta en curso
    vozDesbloquear();
    if (await vozIniciarGrabacion()) micBtn.classList.add("grabando");
    else if (VOZ.ultimoError) msgFugaz(VOZ.ultimoError);
  };
  const terminar = async (e) => {
    e.preventDefault();
    if (!VOZ.grabando) return;
    micBtn.classList.remove("grabando");
    micBtn.classList.add("pensando");
    const texto = await vozDetenerGrabacion();
    micBtn.classList.remove("pensando");
    if (!texto) {
      msgFugaz("No se entendió el audio.");
      return;
    }
    // Se deja en el cuadro de texto en vez de enviarlo directo: Whisper se
    // equivoca a veces y es mejor poder corregir antes de mandar.
    input.value = texto;
    autosize();
    input.focus();
  };

  micBtn.addEventListener("pointerdown", empezar);
  micBtn.addEventListener("pointerup", terminar);
  micBtn.addEventListener("pointerleave", terminar);
}

function msgFugaz(texto) {
  const nota = $("voces-aviso");
  if (nota) {
    nota.textContent = texto;
    setTimeout(() => { if (nota.textContent === texto) nota.textContent = ""; }, 4000);
  }
}

/** Envía un mensaje y resuelve con el texto completo de la respuesta.
 *  Lo usa el modo llamada, que necesita la respuesta entera para leerla. */
async function enviarYObtenerTexto(texto) {
  await sendMessage(texto);
  return textoRespuesta;
}

// ── Visor de imagen ─────────────────────────────────────────────────────────

function abrirVisor(url) {
  const v = $("visor");
  $("visor-img").src = url;
  v.hidden = false;
  document.body.style.overflow = "hidden";
  tocar("leve");
}

function cerrarVisor() {
  $("visor").hidden = true;
  $("visor-img").src = "";
  document.body.style.overflow = "";
}

$("visor")?.addEventListener("click", cerrarVisor);
$("visor-cerrar")?.addEventListener("click", cerrarVisor);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("visor").hidden) cerrarVisor();
});

// ── Modo llamada ────────────────────────────────────────────────────────────
//
// Es un walkie-talkie: grabar → transcribir → responder → hablar, por turnos.
// La cadena completa son unos segundos en esta máquina, así que el estado se
// comunica por tres vías a la vez —color y forma del orbe, texto, y sonido—
// para que se entienda sin mirar fijo.

let llamadaActiva = false;
let medidorNivel = null;

const PISTAS = {
  listo:       "Mantén pulsado el círculo para hablar",
  escuchando:  "Suelta cuando termines",
  transcribiendo: "Pasando tu voz a texto…",
  pensando:    "Shana está pensando",
  hablando:    "Toca el círculo para interrumpir",
};

const TITULOS = {
  listo: "Listo", escuchando: "Te escucho", transcribiendo: "Un momento",
  pensando: "Pensando…", hablando: "Shana habla", error: "Algo falló",
};

function estadoLlamada(clave, textoExtra) {
  const el = $("llamada");
  el.dataset.estado = clave === "transcribiendo" ? "pensando" : clave;

  const titulo = $("llamada-estado");
  titulo.textContent = textoExtra || TITULOS[clave] || clave;
  // Reiniciar la animación de entrada del texto en cada cambio.
  titulo.classList.remove("cambia");
  void titulo.offsetWidth;
  titulo.classList.add("cambia");

  $("llamada-pista").textContent = PISTAS[clave] || "";
}

/** Alimenta --nivel con el volumen real del micrófono para que el orbe siga
 *  tu voz. Sin esto el orbe late con un temporizador y se nota falso. */
function seguirNivel() {
  const analizador = vozAnalizador();
  if (!analizador) return;
  const datos = new Uint8Array(analizador.frequencyBinCount);
  const orbe = $("llamada-orbe");

  const tick = () => {
    if (!medidorNivel) return;
    analizador.getByteTimeDomainData(datos);
    let suma = 0;
    for (const v of datos) suma += (v - 128) ** 2;
    const rms = Math.sqrt(suma / datos.length) / 128;
    // Techo en 1 y una curva suave: hablar normal ya mueve el orbe, gritar no
    // lo revienta.
    orbe.style.setProperty("--nivel", Math.min(1, rms * 4).toFixed(3));
    medidorNivel = requestAnimationFrame(tick);
  };
  medidorNivel = requestAnimationFrame(tick);
}

function pararNivel() {
  if (medidorNivel) cancelAnimationFrame(medidorNivel);
  medidorNivel = null;
  $("llamada-orbe")?.style.setProperty("--nivel", 0);
}

async function turnoDeLlamada() {
  while (llamadaActiva) {
    estadoLlamada("listo");

    // Esperar a que mantenga pulsado el orbe.
    await new Promise((r) => {
      const orbe = $("llamada-orbe");
      const pulsar = (e) => {
        e.preventDefault();
        orbe.removeEventListener("pointerdown", pulsar);
        r();
      };
      orbe.addEventListener("pointerdown", pulsar);
    });
    if (!llamadaActiva) break;

    sonar("inicio");
    tocar("medio");
    if (!(await vozIniciarGrabacion())) {
      estadoLlamada("error", VOZ.ultimoError || "No pude abrir el micrófono");
      sonar("error");
      await esperar(3500);
      continue;
    }
    estadoLlamada("escuchando");
    seguirNivel();

    // Esperar a que suelte.
    await new Promise((r) => {
      const orbe = $("llamada-orbe");
      const soltar = () => {
        orbe.removeEventListener("pointerup", soltar);
        orbe.removeEventListener("pointercancel", soltar);
        r();
      };
      orbe.addEventListener("pointerup", soltar);
      orbe.addEventListener("pointercancel", soltar);
    });
    pararNivel();
    sonar("fin");
    tocar("leve");
    if (!llamadaActiva) break;

    estadoLlamada("transcribiendo");
    const texto = await vozDetenerGrabacion();
    if (!llamadaActiva) break;
    if (!texto) {
      estadoLlamada("error", "No te entendí");
      sonar("error");
      await esperar(2200);
      continue;
    }

    estadoLlamada("pensando");
    const respuesta = await enviarYObtenerTexto(texto);
    if (!llamadaActiva) break;

    estadoLlamada("hablando");
    tocar("leve");
    const fallo = await vozDecir(respuesta);
    if (fallo) {
      estadoLlamada("error", fallo);
      sonar("error");
      await esperar(4000);
    }
  }
}

function abrirLlamada() {
  llamadaActiva = true;
  $("llamada").hidden = false;
  document.body.style.overflow = "hidden";
  estadoLlamada("listo");
  sonar("abrir");
  tocar("medio");
  turnoDeLlamada();
}

function colgar() {
  llamadaActiva = false;
  pararNivel();
  vozCallar();
  if (VOZ.grabando) vozDetenerGrabacion();
  $("llamada").hidden = true;
  document.body.style.overflow = "";
  sonar("colgar");
  tocar("medio");
}

$("llamada-colgar").addEventListener("click", colgar);

// Tocar el orbe mientras habla la interrumpe: es lo que uno espera.
$("llamada-orbe").addEventListener("click", () => {
  if ($("llamada").dataset.estado === "hablando") {
    vozCallar();
    tocar("leve");
  }
});

$("llamada-mute").addEventListener("click", (e) => {
  VOZ.silenciado = !VOZ.silenciado;
  if (VOZ.silenciado) vozCallar();
  const btn = e.currentTarget;
  btn.setAttribute("aria-pressed", String(VOZ.silenciado));
  btn.querySelector("use").setAttribute(
    "href", VOZ.silenciado ? "#i-altavoz-off" : "#i-altavoz");
  $("llamada-mute-txt").textContent = VOZ.silenciado ? "Sin voz" : "Voz";
  tocar("leve");
});

// ── Ajustes ─────────────────────────────────────────────────────────────────

async function pintarAjustes() {
  await vozCargarEstado();
  const e = VOZ.estado;

  const hay = hapticaDisponible();
  const esApple = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
                  (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  $("estado-haptica").textContent = !hay
    ? "Este dispositivo no puede vibrar desde el navegador."
    : esApple
      ? "Disponible por el interruptor nativo de iOS (Safari 17.4+). Pruébala: si no la notas, tu versión de iOS no lo permite."
      : "Disponible.";

  $("estado-escuchar").textContent = e.escuchar
    ? "Whisper está listo. Corre en el dispositivo: tu voz no sale de aquí."
    : "No disponible: falta compilar whisper.cpp o descargar el modelo.";

  $("estado-hablar").textContent = !e.hayApiKey
    ? "Falta ELEVENLABS_API_KEY en el .env del servidor."
    : e.hablar
      ? "Lista. Ojo: el texto de las respuestas se manda a ElevenLabs."
      : "Hay API key pero no has elegido una voz.";

  const lista = $("voces");
  lista.innerHTML = "";
  if (!e.voces.length) {
    lista.innerHTML = '<li class="ajuste-nota">Sin voces guardadas todavía.</li>';
  }
  for (const v of e.voces) {
    const li = document.createElement("li");
    li.className = "voz" + (v.voice_id === e.activa ? " activa" : "");
    const nombre = document.createElement("button");
    nombre.type = "button";
    nombre.className = "voz-nombre";
    nombre.textContent = v.nombre;
    nombre.title = v.voice_id;
    nombre.addEventListener("click", async () => {
      await fetch(`/api/voz/catalogo/${v.voice_id}/activar`, { method: "POST" });
      vozDesbloquear();
      await pintarAjustes();
      // Se prueba al momento: ElevenLabs rechaza las voces clonadas si el plan
      // no las incluye, y sin esto no te enteras hasta estar en mitad de una
      // llamada viendo cómo no dice nada.
      const fallo = await vozDecir("Voz activada.");
      if (fallo) msgFugaz(`Esta voz no funciona: ${fallo}`);
    });
    const quitar = document.createElement("button");
    quitar.type = "button";
    quitar.className = "voz-quitar";
    quitar.textContent = "Quitar";
    quitar.addEventListener("click", async () => {
      await fetch(`/api/voz/catalogo/${v.voice_id}`, { method: "DELETE" });
      pintarAjustes();
    });
    li.append(nombre, quitar);
    lista.append(li);
  }
  micBtn.hidden = !e.escuchar;
}

$("voz-nueva").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const nombre = $("voz-nombre").value.trim();
  const voice_id = $("voz-id").value.trim();
  if (!nombre || !voice_id) return;
  const r = await fetch("/api/voz/catalogo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ nombre, voice_id }),
  });
  if (r.ok) {
    $("voz-nombre").value = "";
    $("voz-id").value = "";
    pintarAjustes();
  } else {
    msgFugaz("No se pudo guardar esa voz.");
  }
});

// Prueba directa. Al ser un clic real, si aquí no suena el problema no es la
// política de autoplay del navegador y hay que mirar a ElevenLabs o al plan.
$("probar-voz")?.addEventListener("click", async () => {
  vozDesbloquear();
  msgFugaz("Generando audio…");
  const fallo = await vozDecir("Hola, soy Shana. Si me oyes, la voz funciona.");
  msgFugaz(fallo ? `No sonó: ${fallo}` : "Sonó correctamente.");
});

$("probar-vibrar")?.addEventListener("click", () => {
  // El toque real importa: la háptica de iOS solo salta con activación del
  // usuario, así que probarla desde un botón es la comprobación honesta.
  tocar("medio");
  msgFugaz("Si no la notaste, tu iOS no expone la háptica al navegador.");
});

$("importar-voces").addEventListener("click", async () => {
  msgFugaz("Consultando ElevenLabs…");
  const r = await fetch("/api/voz/elevenlabs");
  if (!r.ok) return msgFugaz("No se pudo: revisa la API key.");
  const { voces } = await r.json();
  for (const v of voces) {
    await fetch("/api/voz/catalogo", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ nombre: v.nombre, voice_id: v.voice_id }),
    });
  }
  msgFugaz(`Importadas ${voces.length} voces.`);
  pintarAjustes();
});

$("llamar")?.addEventListener("click", () => {
  // Dentro del clic: es la única ventana en la que el navegador permite
  // estrenar el reproductor de audio (ver vozDesbloquear).
  vozDesbloquear();
  abrirLlamada();
});

conectarMicrofono();
vozCargarEstado().then(() => {
  micBtn.hidden = !VOZ.estado.escuchar;
  // El modo llamada necesita las dos mitades: escuchar y hablar.
  const btnLlamar = $("llamar");
  if (btnLlamar) btnLlamar.hidden = !(VOZ.estado.escuchar && VOZ.estado.hablar);
});
