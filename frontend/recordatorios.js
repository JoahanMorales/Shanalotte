// Vista de recordatorios: lista de eventos con su escalera de avisos,
// interruptor para silenciarlos y botón para borrarlos.
//
// Un evento son varias filas en el backend (ver reminders.ESCALERA), pero aquí
// se enseña como UNA cosa: repetir "Reunión Santander" cinco veces sería
// enseñar la implementación en vez de lo que el usuario tiene que recordar.

import { escapeHtml } from "./markdown.js";

const $ = (id) => document.getElementById(id);
const lista = $("rec-lista");
const panel = $("rec-panel");

let eventos = [];
let abierto = null; // evento en edición, con todos sus avisos
let alAbrirNota = () => {};

export function iniciar(onAbrirNota) {
  // Ver la nota en notas.js: con un index.html cacheado de una versión previa
  // esto no existe, y sin la guarda se caía la aplicación entera.
  if (!lista) return;
  alAbrirNota = onAbrirNota || (() => {});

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
      return;
    }
    if (grupo) abrir(grupo);
  });

  if (!panel) return;
  $("rec-guardar").addEventListener("click", guardar);
  $("rec-borrar").addEventListener("click", borrarEvento);
  $("rec-anadir").addEventListener("click", anadirAviso);
  $("rec-nuevo-aviso").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); anadirAviso(); }
  });
  $("rec-avisos").addEventListener("click", quitarAviso);
  $("rec-nota").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-nota]");
    if (chip) { panel.close(); alAbrirNota(Number(chip.dataset.nota)); }
  });
}

// Abrir un recordatorio concreto desde fuera (enlace directo o notificación).
export async function abrirPorGrupo(grupo) {
  await cargar();
  abrir(grupo);
}

async function abrir(grupo) {
  const r = await fetch(`/api/recordatorios/${grupo}`);
  if (!r.ok) return;
  abierto = await r.json();
  $("rec-texto").value = abierto.texto;
  $("rec-cuando").value = "";
  $("rec-estado").textContent = "";
  $("rec-actual").textContent = `Ahora: ${fechaLarga(abierto.vence_en)}`;
  pintarAvisos();
  await pintarNota();
  panel.showModal();
}

function pintarAvisos() {
  const avisos = abierto.avisos || [];
  $("rec-avisos").innerHTML = avisos
    .map((a) => {
      // El aviso de la hora exacta no lleva botón de quitar: es el evento, y
      // borrarlo dejaría un recordatorio que nunca suena a su hora.
      const quitar = a.es_evento || a.notificado
        ? ""
        : `<button class="icon-btn quitar" data-aviso="${a.id}" aria-label="Quitar aviso">
             <svg class="icon" viewBox="0 0 24 24"><use href="#i-close" /></svg></button>`;
      const etiqueta = a.es_evento ? "a la hora" : escapeHtml(a.aviso || "");
      const estado = a.notificado ? " ya sonó" : "";
      return `<div class="aviso${a.es_evento ? " principal" : ""}${a.notificado ? " sonado" : ""}">
        <span class="cuando">${fechaLarga(a.vence_en)}</span>
        <span class="etiqueta">${etiqueta}${estado}</span>
        ${quitar}
      </div>`;
    })
    .join("");
}

async function pintarNota() {
  const bloque = $("rec-nota-bloque");
  if (!abierto.nota_id) { bloque.hidden = true; return; }
  try {
    const r = await fetch(`/api/notas/${abierto.nota_id}`);
    if (!r.ok) { bloque.hidden = true; return; }
    const nota = await r.json();
    bloque.hidden = false;
    $("rec-nota").innerHTML =
      `<button class="chip" data-nota="${nota.id}">${escapeHtml(nota.titulo)}</button>`;
  } catch {
    bloque.hidden = true;
  }
}

async function guardar() {
  const texto = $("rec-texto").value.trim();
  const cuando = $("rec-cuando").value.trim();
  if (!texto) { $("rec-estado").textContent = "Falta el texto."; return; }
  $("rec-estado").textContent = "Guardando…";
  try {
    const r = await fetch(`/api/recordatorios/${abierto.grupo}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ texto, cuando: cuando || null }),
    });
    const datos = await r.json();
    if (!r.ok) { $("rec-estado").textContent = datos.detail || "No se pudo guardar."; return; }
    abierto = datos;
    $("rec-cuando").value = "";
    $("rec-actual").textContent = `Ahora: ${fechaLarga(abierto.vence_en)}`;
    $("rec-estado").textContent = "Guardado.";
    pintarAvisos();
    await cargar();
  } catch {
    $("rec-estado").textContent = "No se pudo guardar.";
  }
}

async function anadirAviso() {
  const campo = $("rec-nuevo-aviso");
  const cuando = campo.value.trim();
  if (!cuando) return;
  $("rec-estado").textContent = "Añadiendo…";
  const r = await fetch(`/api/recordatorios/${abierto.grupo}/avisos`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cuando }),
  });
  const datos = await r.json();
  if (!r.ok) { $("rec-estado").textContent = datos.detail || "No se pudo añadir."; return; }
  abierto = datos;
  campo.value = "";
  $("rec-estado").textContent = "";
  pintarAvisos();
  await cargar();
}

async function quitarAviso(e) {
  const boton = e.target.closest("[data-aviso]");
  if (!boton) return;
  const r = await fetch(`/api/avisos/${boton.dataset.aviso}`, { method: "DELETE" });
  const datos = await r.json();
  if (!r.ok) { $("rec-estado").textContent = datos.detail || "No se pudo quitar."; return; }
  abierto = datos;
  pintarAvisos();
  await cargar();
}

async function borrarEvento() {
  if (!abierto) return;
  if (!confirm(`¿Borrar «${abierto.texto}» y todos sus avisos?`)) return;
  await fetch(`/api/recordatorios/${abierto.grupo}`, { method: "DELETE" });
  panel.close();
  await cargar();
}

function fechaLarga(iso) {
  try {
    const d = new Date(iso);
    return d.toLocaleString("es", {
      weekday: "short", day: "numeric", month: "short",
      hour: "2-digit", minute: "2-digit",
    });
  } catch {
    return iso;
  }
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
