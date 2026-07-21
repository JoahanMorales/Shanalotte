// Vista de grafo: las notas como nodos y los enlaces [[ ]] como aristas.
//
// La simulación es un muelle-repulsión escrito a mano, no una librería: no se
// puede usar CDN (la app tiene que funcionar sin internet, ver CLAUDE.md) y
// meter D3 entero para dibujar círculos y líneas sería absurdo en una Jetson.
// Con las decenas de notas que maneja esto, el O(n²) de la repulsión no se nota.

import { escapeHtml } from "./markdown.js";

const $ = (id) => document.getElementById(id);
const svg = $("grafo");
const aviso = $("grafo-vacio");

// Parámetros de la simulación. Ajustados a ojo hasta que un grafo pequeño se ve
// repartido y uno grande no se amontona en el centro.
const REPULSION = 14000;
const LARGO_MUELLE = 105;
const FUERZA_MUELLE = 0.02;
const CENTRADO = 0.006;
const ROCE = 0.82;
const ALPHA_MIN = 0.02;

let nodos = [];
let aristas = [];
let alAbrirNota = () => {};
let animando = null;

export function iniciar(onAbrirNota) {
  if (!svg) return;
  alAbrirNota = onAbrirNota || (() => {});
  svg.addEventListener("click", (e) => {
    const g = e.target.closest("[data-nota]");
    if (g) alAbrirNota(Number(g.dataset.nota));
  });
  window.addEventListener("resize", () => {
    if (nodos.length) dibujar();
  });

  // Repasa todas las notas buscando menciones entre ellas. Hace falta para las
  // notas escritas antes de que Shana enlazara sola, y sirve de reparación si
  // el grafo se ve raro.
  $("grafo-reenlazar")?.addEventListener("click", async (e) => {
    const boton = e.currentTarget;
    boton.disabled = true;
    try {
      await fetch("/api/notas/reenlazar", { method: "POST" });
      await cargar();
    } finally {
      boton.disabled = false;
    }
  });
}

export async function cargar() {
  if (!svg) return;
  let datos;
  try {
    const r = await fetch("/api/notas/grafo");
    datos = await r.json();
  } catch {
    return;
  }

  aristas = datos.aristas || [];
  const ancho = svg.clientWidth || 600;
  const alto = svg.clientHeight || 400;

  // Se arranca en círculo y no al azar: desde posiciones aleatorias la
  // simulación converge a algo distinto cada vez, y el grafo "salta" de sitio
  // cada vez que abres la pestaña.
  nodos = (datos.nodos || []).map((n, i, todos) => {
    const angulo = (2 * Math.PI * i) / Math.max(1, todos.length);
    return {
      ...n,
      x: ancho / 2 + Math.cos(angulo) * Math.min(ancho, alto) * 0.3,
      y: alto / 2 + Math.sin(angulo) * Math.min(ancho, alto) * 0.3,
      vx: 0,
      vy: 0,
    };
  });

  // El aviso tiene dos formas, y confundirlas era el fallo: cuando hay notas
  // pero todavía no hay enlaces, un cartel centrado se dibuja ENCIMA de los
  // nodos y tapa justo lo que quieres ver. Centrado solo cuando el lienzo está
  // vacío de verdad; si hay nodos, va como tira abajo y no estorba.
  if (!nodos.length) {
    svg.innerHTML = "";
    aviso.hidden = false;
    aviso.classList.remove("pista");
    aviso.textContent =
      "Todavía no tienes notas. Cuando las tengas, aparecerán aquí conectadas entre sí.";
    return;
  }

  if (!aristas.length) {
    aviso.hidden = false;
    aviso.classList.add("pista");
    aviso.textContent =
      "Ninguna nota se menciona con otra todavía. Nombra una nota dentro de otra y Shana las conecta sola.";
  } else {
    aviso.hidden = true;
    aviso.classList.remove("pista");
  }

  simular();
}

function simular() {
  if (animando) cancelAnimationFrame(animando);
  let alpha = 1;

  const paso = () => {
    const ancho = svg.clientWidth || 600;
    const alto = svg.clientHeight || 400;
    const indice = new Map(nodos.map((n) => [n.id, n]));

    // Repulsión entre todos los pares.
    for (let i = 0; i < nodos.length; i++) {
      for (let j = i + 1; j < nodos.length; j++) {
        const a = nodos[i];
        const b = nodos[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) {
          // Dos nodos exactamente encima: se separan a un lado cualquiera, si
          // no la fuerza sale infinita y se van los dos a las quinientas.
          dx = Math.random() - 0.5;
          dy = Math.random() - 0.5;
          d2 = 1;
        }
        const d = Math.sqrt(d2);
        const f = (REPULSION / d2) * alpha;
        const fx = (dx / d) * f;
        const fy = (dy / d) * f;
        a.vx -= fx; a.vy -= fy;
        b.vx += fx; b.vy += fy;
      }
    }

    // Muelles a lo largo de las aristas.
    for (const e of aristas) {
      const a = indice.get(e.origen);
      const b = indice.get(e.destino);
      if (!a || !b) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const d = Math.hypot(dx, dy) || 1;
      const f = (d - LARGO_MUELLE) * FUERZA_MUELLE * alpha;
      const fx = (dx / d) * f;
      const fy = (dy / d) * f;
      a.vx += fx; a.vy += fy;
      b.vx -= fx; b.vy -= fy;
    }

    // Hacia el centro, para que los nodos sueltos no se escapen del lienzo.
    for (const n of nodos) {
      n.vx += (ancho / 2 - n.x) * CENTRADO * alpha;
      n.vy += (alto / 2 - n.y) * CENTRADO * alpha;
      n.vx *= ROCE;
      n.vy *= ROCE;
      n.x += n.vx;
      n.y += n.vy;
    }

    dibujar();
    alpha *= 0.94;
    if (alpha > ALPHA_MIN) animando = requestAnimationFrame(paso);
    else animando = null;
  };

  animando = requestAnimationFrame(paso);
}

function dibujar() {
  const ancho = svg.clientWidth || 600;
  const alto = svg.clientHeight || 400;

  // El viewBox son píxeles del contenedor y las posiciones se estiran hasta
  // llenarlo, con X e Y por separado.
  //
  // El intento anterior fue agrandar el viewBox hasta la proporción del
  // contenedor, y hacía justo lo contrario de lo que se quería: añadía hueco
  // alrededor en vez de repartir los nodos. Estirando las posiciones, en el
  // móvil (alto y estrecho) el grafo se despliega a lo largo en lugar de
  // quedarse en una banda en medio.
  //
  // Los radios y el tamaño de letra NO se escalan: si se escalaran, un estirado
  // desigual dejaría los círculos ovalados y la letra deformada.
  const margenX = Math.min(80, Math.max(44, ancho * 0.14));
  // Deja sitio al botón flotante «Reconectar» de la esquina: sin este hueco,
  // un nodo alto queda debajo del botón y no se lee su etiqueta.
  const margenSup = 62;
  const margenInf = 34; // más abajo: ahí va la etiqueta del nodo
  const xs = nodos.map((n) => n.x);
  const ys = nodos.map((n) => n.y);
  const minX = Math.min(...xs);
  const minY = Math.min(...ys);
  const anchoCont = Math.max(1, Math.max(...xs) - minX);
  const altoCont = Math.max(1, Math.max(...ys) - minY);

  // Con un solo nodo (o todos en línea) no hay nada que estirar: se centra.
  const unico = nodos.length < 2;
  const sx = unico ? 1 : (ancho - margenX * 2) / anchoCont;
  const sy = unico ? 1 : (alto - margenSup - margenInf) / altoCont;

  const px = (n) => (unico ? ancho / 2 : margenX + (n.x - minX) * sx);
  const py = (n) => (unico ? alto / 2 : margenSup + (n.y - minY) * sy);

  svg.setAttribute("viewBox", `0 0 ${ancho} ${alto}`);
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");

  const indice = new Map(nodos.map((n) => [n.id, n]));
  const partes = [];

  for (const e of aristas) {
    const a = indice.get(e.origen);
    const b = indice.get(e.destino);
    if (!a || !b) continue;
    // Punteada si el enlace lo dedujo Shana, continua si lo escribiste tú:
    // así se distingue de un vistazo qué parte del grafo has tejido a mano.
    partes.push(
      `<line class="arista${e.auto ? " auto" : ""}" ` +
        `x1="${px(a).toFixed(1)}" y1="${py(a).toFixed(1)}" ` +
        `x2="${px(b).toFixed(1)}" y2="${py(b).toFixed(1)}" />`
    );
  }

  for (const n of nodos) {
    // El radio crece con las conexiones: de un vistazo se ve cuál es el centro
    // de tu maraña de notas.
    const r = 7 + Math.min(10, n.grado * 1.6);
    const clase = n.existe ? "nodo" : "nodo fantasma";
    const attrNota = n.nota_id ? ` data-nota="${n.nota_id}"` : "";
    const x = px(n);
    const y = py(n);
    // Cerca de un borde la etiqueta se ancla a ese lado en vez de centrarse:
    // centrada, la mitad del texto se salía del lienzo y se leía «eunión
    // Santander». Un margen más grande no basta, porque un título largo puede
    // ser más ancho que cualquier margen razonable.
    const anclaje = x < ancho * 0.16 ? "start" : x > ancho * 0.84 ? "end" : "middle";
    const dx = anclaje === "start" ? -r - 2 : anclaje === "end" ? r + 2 : 0;
    partes.push(
      `<g class="${clase}"${attrNota} tabindex="0">` +
        `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r}" />` +
        `<text x="${(x + dx).toFixed(1)}" y="${(y + r + 13).toFixed(1)}" ` +
        `text-anchor="${anclaje}">${escapeHtml(recorta(n.titulo, ancho))}</text>` +
        `</g>`
    );
  }

  svg.innerHTML = partes.join("");
}

function recorta(t, ancho = 600) {
  const s = (t || "").trim();
  // En el móvil caben menos letras antes de invadir al nodo de al lado.
  const max = ancho < 520 ? 16 : 22;
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}
