// Shana — frontend del MVP (Fase 1). Sin dependencias ni build.

const chatEl = document.getElementById("chat");
const form = document.getElementById("composer");
const input = document.getElementById("input");

// Historial de la conversación (se envía al backend en cada turno).
const history = [];

// ---- Chat ----

function addMessage(role, text) {
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  el.textContent = text;
  chatEl.appendChild(el);
  chatEl.scrollTop = chatEl.scrollHeight;
  return el;
}

async function sendMessage(text) {
  history.push({ role: "user", content: text });
  addMessage("user", text);

  const shanaEl = addMessage("shana", "");
  let full = "";

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: history }),
    });

    if (!res.ok || !res.body) {
      shanaEl.textContent = "⚠️ Error al contactar el modelo. ¿Está Ollama levantado?";
      return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      full += decoder.decode(value, { stream: true });
      shanaEl.textContent = full;
      chatEl.scrollTop = chatEl.scrollHeight;
    }
    history.push({ role: "assistant", content: full });
  } catch (err) {
    shanaEl.textContent = "⚠️ No se pudo conectar con el backend.";
  }
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  input.style.height = "auto";
  sendMessage(text);
});

// Enter envía, Shift+Enter hace salto de línea.
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    form.requestSubmit();
  }
});
input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = input.scrollHeight + "px";
});

// ---- Perfil ----

const panel = document.getElementById("profile-panel");
document.getElementById("profile-toggle").addEventListener("click", () => {
  panel.hidden = !panel.hidden;
  if (!panel.hidden) loadProfile();
});

const fields = {
  nombre: "p-nombre",
  profesion: "p-profesion",
  hobbies: "p-hobbies",
  intereses: "p-intereses",
  metas: "p-metas",
  cv: "p-cv",
};
const listFields = ["hobbies", "intereses", "metas"];

async function loadProfile() {
  try {
    const p = await (await fetch("/api/profile")).json();
    for (const [key, id] of Object.entries(fields)) {
      const val = p[key];
      document.getElementById(id).value = Array.isArray(val) ? val.join(", ") : (val || "");
    }
  } catch {}
}

document.getElementById("profile-save").addEventListener("click", async () => {
  const status = document.getElementById("profile-status");
  const update = {};
  for (const [key, id] of Object.entries(fields)) {
    const raw = document.getElementById(id).value.trim();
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
    status.textContent = "Guardado ✓";
    setTimeout(() => (status.textContent = ""), 2000);
  } catch {
    status.textContent = "Error al guardar";
  }
});

// ---- PWA (service worker) ----
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
