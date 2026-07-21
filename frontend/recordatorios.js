// Vista de recordatorios: lista de eventos con su escalera de avisos,
// interruptor para silenciarlos y botón para borrarlos.
//
// Un evento son varias filas en el backend (ver reminders.ESCALERA), pero aquí
// se enseña como UNA cosa: repetir "Reunión Santander" cinco veces sería
// enseñar la implementación en vez de lo que el usuario tiene que recordar.

import { escapeHtml } from "./markdown.js";

const $ = (id) => document.getElementById(id);
const lista = $("rec-lista");

let eventos = [];

export function iniciar() {
  // Ver la nota en notas.js: con un index.html cacheado de una versión previa
  // esto no existe, y sin la guarda se caía la aplicación entera.
  if (!lista) return;
  lista.addEventListener("click", async (e) => {
    const fila = e.target.closest("[data-grupo]");
    if (!fila) return;
    const grupo = fila.dataset.grupo;

    if (e.target.closest("[data-accion='borrar']")) {
      const ev = eventos.find((x) => x.grupo === grupo);
      if (!confirm(`¿Borrar «${ev ? ev.texto : "este recordatorio"}» y todos sus avisos?`)) return;
      await fetch(`/api/recordatorios/${grupo}`, { method: "DELETE" });
      cargar();
      return;
    }
    if (e.target.closest("[data-accion='activar']")) {
      const ev = eventos.find((x) => x.grupo === grupo);
      await fetch(`/api/recordatorios/${grupo}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ activo: !(ev && ev.activo) }),
      });
      cargar();
    }
  });
}

export async function cargar() {
  try {
    const r = await fetch("/api/recordatorios");
    eventos = await r.json();
  } catch {
    lista.innerHTML = `<p class="vacio">No se pudo conectar con el backend.</p>`;
    return;
  }
  pintar();
}

function pintar() {
  if (!eventos.length) {
    lista.innerHTML =
      `<p class="vacio">No tienes recordatorios. Dile a Shana «recuérdame…».</p>`;
    return;
  }
  lista.innerHTML = eventos.map(fila).join("");
}

function fila(ev) {
  const previos = Math.max(0, (ev.avisos_pendientes || 1) - 1);
  const avisos = previos
    ? `${previos} aviso${previos > 1 ? "s" : ""} antes`
    : "un solo aviso";
  // Sin grupo son los recordatorios creados antes de existir la escalera: no se
  // pueden silenciar ni borrar por grupo, así que se marcan como tales.
  const antiguo = !ev.grupo;
  return `<article class="fila-rec${ev.activo ? "" : " silenciado"}" data-grupo="${escapeHtml(ev.grupo || "")}">
    <div class="rec-info">
      <h3>${escapeHtml(ev.texto)}</h3>
      <span class="meta">${cuando(ev.vence_en)} · ${avisos}</span>
    </div>
    ${antiguo ? "" : `
    <button class="switch${ev.activo ? " on" : ""}" data-accion="activar"
            role="switch" aria-checked="${ev.activo}"
            aria-label="${ev.activo ? "Silenciar" : "Activar"} ${escapeHtml(ev.texto)}">
      <span class="bola"></span>
    </button>
    <button class="icon-btn borrar" data-accion="borrar" aria-label="Borrar ${escapeHtml(ev.texto)}">
      <svg class="icon" viewBox="0 0 24 24"><use href="#i-trash" /></svg>
    </button>`}
  </article>`;
}

function cuando(iso) {
  try {
    const d = new Date(iso);
    const fecha = d.toLocaleDateString("es", {
      weekday: "short", day: "numeric", month: "short",
    });
    const hora = d.toLocaleTimeString("es", { hour: "2-digit", minute: "2-digit" });
    const faltan = d - new Date();
    if (faltan < 0) return `${fecha} ${hora} · ya pasó`;
    return `${fecha} · ${hora}`;
  } catch {
    return iso;
  }
}
