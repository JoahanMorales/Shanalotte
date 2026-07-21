// Vista de notas: lista, búsqueda, editor y enlaces [[ ]] estilo Obsidian.
//
// SEGURIDAD: aunque las notas las escribe el usuario, se escapan igual antes de
// pintarlas. Muchas llegan dictadas por chat y las redacta el modelo, que no es
// confiable (ver SECURITY.md). Se usa el mismo `escapeHtml` que markdown.js.

import { escapeHtml } from "./markdown.js";

const $ = (id) => document.getElementById(id);

const lista = $("notas-lista");
const buscador = $("notas-q");
const panel = $("nota-panel");
const campoTitulo = $("nota-titulo");
const campoTexto = $("nota-texto");
const estado = $("nota-estado");

let notas = [];
let abierta = null; // nota en edición, o null si es nueva
let alCambiar = () => {};

// [[Título]] o [[Título|texto visible]]
const ENLACE = /\[\[([^\[\]|]+?)(?:\|([^\[\]]*))?\]\]/g;

export function iniciar(onCambio) {
  // Si el HTML es de una versión anterior (navegador con el index.html en
  // caché), estos elementos no existen. Antes eso lanzaba y, por ser módulos,
  // se llevaba por delante el chat entero. Mejor que falte la pestaña de notas
  // a que no funcione nada.
  if (!lista || !buscador || !panel) return;
  alCambiar = onCambio || (() => {});

  buscador.addEventListener("input", debounce(() => cargar(buscador.value), 200));
  $("nota-nueva").addEventListener("click", () => abrir(null));
  $("nota-guardar").addEventListener("click", guardar);
  $("nota-borrar").addEventListener("click", borrar);

  // Ctrl/Cmd+Enter guarda sin levantar las manos del teclado.
  campoTexto.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      guardar();
    }
  });

  lista.addEventListener("click", (e) => {
    const enlace = e.target.closest("[data-enlace]");
    if (enlace) {
      e.stopPropagation();
      abrirPorTitulo(enlace.dataset.enlace);
      return;
    }
    const tarjeta = e.target.closest("[data-id]");
    if (tarjeta) abrir(Number(tarjeta.dataset.id));
  });

  panel.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-enlace]");
    if (chip) abrirPorTitulo(chip.dataset.enlace);
  });

  $("nota-recordar").addEventListener("click", programarAviso);
  $("nota-cuando").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); programarAviso(); }
  });
}

// Programa un recordatorio atado a esta nota. La fecha la interpreta el
// servidor (`fechas.py`), igual que cuando se lo pides a Shana hablando: aquí
// tampoco hay que calcular nada en el navegador.
async function programarAviso() {
  if (!abierta) {
    estado.textContent = "Guarda la nota antes de ponerle un aviso.";
    return;
  }
  const campo = $("nota-cuando");
  const cuando = campo.value.trim();
  if (!cuando) return;
  estado.textContent = "Programando…";
  try {
    const r = await fetch(`/api/notas/${abierta.id}/recordatorio`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cuando, texto: abierta.titulo }),
    });
    const datos = await r.json();
    if (!r.ok) { estado.textContent = datos.detail || "No se pudo programar."; return; }
    campo.value = "";
    estado.textContent = datos.mensaje || "Aviso programado.";
    await recargarAbierta();
  } catch {
    estado.textContent = "No se pudo programar.";
  }
}

async function recargarAbierta() {
  if (!abierta) return;
  const r = await fetch(`/api/notas/${abierta.id}`);
  if (!r.ok) return;
  abierta = await r.json();
  pintarEnlaces(abierta);
}

function debounce(fn, ms) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

export async function cargar(consulta = "") {
  if (!lista) return;
  const url = consulta.trim()
    ? `/api/notas?q=${encodeURIComponent(consulta.trim())}`
    : "/api/notas";
  try {
    const r = await fetch(url);
    notas = await r.json();
  } catch {
    lista.innerHTML = `<p class="vacio">No se pudo conectar con el backend.</p>`;
    return;
  }
  pintar();
}

function pintar() {
  if (!notas.length) {
    lista.innerHTML = buscador.value.trim()
      ? `<p class="vacio">Ninguna nota coincide con «${escapeHtml(buscador.value.trim())}».</p>`
      : `<p class="vacio">Todavía no tienes notas. Dile a Shana «anota que…» o pulsa Nueva.</p>`;
    return;
  }
  lista.innerHTML = notas.map(tarjeta).join("");
}

function tarjeta(n) {
  return `<article class="tarjeta" data-id="${n.id}" tabindex="0">
    <h3>${escapeHtml(n.titulo)}</h3>
    <p class="cuerpo">${conEnlaces(recortar(n.texto, 220))}</p>
    <span class="meta">${fecha(n.actualizada_en || n.creada_en)}</span>
  </article>`;
}

function recortar(texto, max) {
  const limpio = (texto || "").trim();
  return limpio.length > max ? `${limpio.slice(0, max)}…` : limpio;
}

// Escapar PRIMERO y sustituir los [[ ]] después: así el título enlazado ya está
// escapado cuando se mete en el atributo, y no puede cerrar la etiqueta.
function conEnlaces(texto) {
  return escapeHtml(texto).replace(ENLACE, (_, destino, alias) => {
    const visible = (alias || destino).trim();
    return `<a class="wikilink" data-enlace="${destino.trim()}" role="button" tabindex="0">${visible}</a>`;
  });
}

function fecha(iso) {
  try {
    const d = new Date(iso);
    const hoy = new Date();
    const mismoDia = d.toDateString() === hoy.toDateString();
    return mismoDia
      ? d.toLocaleTimeString("es", { hour: "2-digit", minute: "2-digit" })
      : d.toLocaleDateString("es", { day: "2-digit", month: "short" });
  } catch {
    return "";
  }
}

// Abrir una nota concreta desde fuera (lo usa el grafo al pinchar un nodo).
export async function abrirPorId(id) {
  if (!notas.length) await cargar(buscador.value);
  abrir(id);
}

// Editor en blanco, con contenido ya puesto. Lo usan el menú «Compartir» del
// sistema y el atajo «Nueva nota» del icono. No guarda solo a propósito: lo
// compartido casi siempre necesita un título mejor que el de la página.
export function abrirNueva(titulo = "", texto = "") {
  if (!panel) return;
  abrir(null);
  campoTitulo.value = titulo;
  campoTexto.value = texto;
  if (titulo && texto) campoTexto.focus();
  else campoTitulo.focus();
}

async function abrir(id) {
  estado.textContent = "";
  $("nota-borrar").hidden = id === null;
  if (id === null) {
    abierta = null;
    campoTitulo.value = "";
    campoTexto.value = "";
    pintarEnlaces({ enlaces: [], retroenlaces: [] });
    panel.showModal();
    campoTitulo.focus();
    return;
  }
  const r = await fetch(`/api/notas/${id}`);
  if (!r.ok) return;
  abierta = await r.json();
  campoTitulo.value = abierta.titulo;
  campoTexto.value = abierta.texto;
  pintarEnlaces(abierta);
  panel.showModal();
}

function abrirPorTitulo(titulo) {
  const norm = normalizar(titulo);
  const encontrada = notas.find((n) => normalizar(n.titulo) === norm);
  if (encontrada) {
    if (panel.open) panel.close();
    abrir(encontrada.id);
    return;
  }
  // No existe: se abre una nota nueva con ese título ya puesto, que es lo que
  // hace Obsidian al pinchar un enlace roto.
  if (panel.open) panel.close();
  abrir(null);
  campoTitulo.value = titulo;
  campoTexto.focus();
}

function normalizar(t) {
  return (t || "")
    .normalize("NFD")
    // \u0300-\u036f = marcas combinantes (las tildes ya separadas por NFD).
    // Con el código escapado y no el carácter literal, que es invisible en el
    // editor y se corrompe al copiar y pegar.
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/\s+/g, " ")
    .trim();
}

function pintarEnlaces(nota) {
  const salientes = nota.enlaces || [];
  const entrantes = nota.retroenlaces || [];
  $("nota-enlaces").hidden = !salientes.length;
  $("nota-retro").hidden = !entrantes.length;
  $("nota-salientes").innerHTML = salientes
    .map(
      (e) =>
        `<button class="chip${e.existe ? "" : " fantasma"}" data-enlace="${escapeHtml(e.titulo)}">
           ${escapeHtml(e.titulo)}${e.existe ? "" : " <em>sin crear</em>"}
         </button>`
    )
    .join("");
  $("nota-entrantes").innerHTML = entrantes
    .map(
      (e) => `<button class="chip" data-enlace="${escapeHtml(e.titulo)}">${escapeHtml(e.titulo)}</button>`
    )
    .join("");

  // Recordatorios que nacieron de esta nota. Solo tienen sentido en una nota ya
  // guardada, así que en una nueva el bloque se esconde entero.
  const recordatorios = nota.recordatorios || [];
  const bloque = $("nota-recordatorios-bloque");
  bloque.hidden = !nota.id;
  $("nota-recordatorios").innerHTML = recordatorios.length
    ? recordatorios
        .map((r) => `<span class="chip aviso-chip">${cuandoCorto(r.vence_en)}</span>`)
        .join("")
    : `<span class="sin-avisos">Ninguno todavía.</span>`;
}

function cuandoCorto(iso) {
  try {
    return new Date(iso).toLocaleString("es", {
      day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

async function guardar() {
  const titulo = campoTitulo.value.trim();
  const texto = campoTexto.value.trim();
  if (!texto) {
    estado.textContent = "La nota está vacía.";
    return;
  }
  estado.textContent = "Guardando…";
  const url = abierta ? `/api/notas/${abierta.id}` : "/api/notas";
  const metodo = abierta ? "PUT" : "POST";
  try {
    const r = await fetch(url, {
      method: metodo,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ titulo, texto }),
    });
    if (!r.ok) throw new Error();
    abierta = await r.json();
    pintarEnlaces(abierta);
    campoTitulo.value = abierta.titulo;
    estado.textContent = "Guardada.";
    await cargar(buscador.value);
    alCambiar();
  } catch {
    estado.textContent = "No se pudo guardar.";
  }
}

async function borrar() {
  if (!abierta) return;
  if (!confirm(`¿Borrar «${abierta.titulo}»?`)) return;
  await fetch(`/api/notas/${abierta.id}`, { method: "DELETE" });
  panel.close();
  await cargar(buscador.value);
  alCambiar();
}
