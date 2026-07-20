// Shana — interfaz de chat. Sin dependencias ni build.
import { renderMarkdown, hostOf } from "./markdown.js";

const $ = (id) => document.getElementById(id);

const chatEl = $("chat");
const emptyEl = $("empty");
const form = $("composer");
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

function addUserMessage(text) {
  const el = document.createElement("div");
  el.className = "msg user";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text; // texto plano: nunca se interpreta markdown del usuario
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
    toolStart(query) {
      typing.remove();
      const chip = document.createElement("div");
      chip.className = "tool-chip running";
      chip.innerHTML = `${icon("search")}<span class="label">buscando</span><span class="q"></span>`;
      chip.querySelector(".q").textContent = query;
      tools.append(chip);
      scrollToBottom();
    },
    toolDone(list) {
      const chip = tools.querySelector(".tool-chip.running");
      if (chip) chip.classList.remove("running");
      addSources(sources, list);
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

async function sendMessage(text) {
  emptyEl?.remove();

  history.push({ role: "user", content: text });
  addUserMessage(text);
  save();

  const msg = addShanaMessage();
  setBusy(true);
  controller = new AbortController();

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: history.map(({ role, content }) => ({ role, content })),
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

        if (event.type === "token") msg.append(event.text);
        else if (event.type === "tool_start") msg.toolStart(event.query);
        else if (event.type === "tool_result") {
          sources.push(...(event.sources || []));
          msg.toolDone(event.sources);
        } else if (event.type === "error") msg.error(event.message);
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
  if (!text || controller) return;
  input.value = "";
  autosize();
  sendMessage(text);
});

stopBtn.addEventListener("click", () => controller?.abort());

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
        addUserMessage(m.content);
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

restore();
personalizeGreeting();
autosize();
checkHealth(); // se reprograma sola según el resultado

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
