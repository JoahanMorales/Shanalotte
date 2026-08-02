// Service worker — instala la PWA, recibe las notificaciones push y guarda una
// copia para poder consultar tus cosas sin conexión.
//
// ESTRATEGIA: **red primero, caché como red de seguridad.** Nunca al revés.
//
// El motivo no es teórico: esta app ya se rompió entera por una copia vieja.
// El navegador se quedó con un `index.html` de antes y se bajó el `app.js`
// nuevo; el JS buscó elementos que ese HTML no tenía, lanzó, y al ser módulos
// ES se cayó todo, incluido el chat. Sirviendo primero de caché ese fallo
// pasaría de ser un accidente a ser el comportamiento normal.
//
// Con red primero, estando conectado (que por Tailscale es la red local, rápida)
// siempre ves la versión correcta y coherente. La copia solo entra si la red
// falla de verdad.
//
// Al cambiar el frontend hay que subir VERSION: al activarse se borran todas las
// cachés que no sean la actual, así que la copia se renueva de golpe y no queda
// una mezcla de archivos de dos versiones.
const VERSION = "v10";
const CACHE = `shana-${VERSION}`;

// El armazón de la app. Se pide al instalar para que la primera vez sin
// conexión ya haya algo que enseñar.
const ARMAZON = [
  "/",
  "/index.html",
  "/app.js",
  "/markdown.js",
  "/notas.js",
  "/recordatorios.js",
  "/grafo.js",
  "/voz.js",
  "/styles.css",
  "/icon.svg",
  "/manifest.webmanifest",
];

// Lecturas que merece la pena guardar para verlas sin conexión. El chat no está
// (es POST y va en streaming) ni las de push (no tienen sentido sin red).
const API_CACHEABLE = ["/api/notas", "/api/recordatorios", "/api/profile"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      // `reload` evita que el propio armazón se guarde desde la caché HTTP del
      // navegador, que es justo la copia vieja de la que queremos huir.
      .then((c) => c.addAll(ARMAZON.map((u) => new Request(u, { cache: "reload" }))))
      // Si un archivo falla, la instalación no debe abortar entera: mejor una
      // copia incompleta que quedarse sin service worker.
      .catch(() => {})
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((claves) =>
        Promise.all(claves.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
      )
      .then(() => self.clients.claim())
  );
});

function esCacheableApi(url) {
  return API_CACHEABLE.some((p) => url.pathname === p || url.pathname.startsWith(`${p}/`));
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  // Solo GET: un POST o un DELETE nunca se responden de una copia.
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  const armazon = ARMAZON.includes(url.pathname) || req.mode === "navigate";
  const api = esCacheableApi(url);
  if (!armazon && !api) return;

  event.respondWith(
    fetch(req)
      .then((res) => {
        // Solo se guardan respuestas buenas: cachear un 500 sería servir el
        // error para siempre.
        if (res && res.ok) {
          const copia = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copia)).catch(() => {});
        }
        return res;
      })
      .catch(async () => {
        const guardada = await caches.match(req);
        if (guardada) return guardada;
        // Una navegación sin copia exacta cae al armazón: así al abrir la app
        // sin conexión se ve la interfaz en vez del dinosaurio.
        if (req.mode === "navigate") {
          const inicio = await caches.match("/index.html");
          if (inicio) return inicio;
        }
        return new Response(
          JSON.stringify({ error: "sin conexión con el backend" }),
          { status: 503, headers: { "Content-Type": "application/json" } }
        );
      })
  );
});

self.addEventListener("push", (event) => {
  let datos = { titulo: "Shana", cuerpo: "Tienes un recordatorio.", url: "/" };
  try {
    if (event.data) datos = { ...datos, ...event.data.json() };
  } catch {
    // Carga no-JSON: se muestra el texto tal cual.
    if (event.data) datos.cuerpo = event.data.text();
  }

  event.waitUntil(
    Promise.all([
      self.registration.showNotification(datos.titulo, {
        body: datos.cuerpo,
        icon: "icon.svg",
        badge: "icon.svg",
        // Reagrupa por recordatorio para que no se apilen duplicados si el
        // servicio push reintenta la entrega.
        tag: datos.tag || "shana-recordatorio",
        renotify: true,
        data: { url: datos.url || "/" },
      }),
      // Contador en el icono. Best-effort: el soporte es irregular y nunca debe
      // impedir que se muestre la notificación.
      marcarIcono(),
    ])
  );
});

async function marcarIcono() {
  if (!("setAppBadge" in self.navigator)) return;
  try {
    const r = await fetch("/api/recordatorios");
    const eventos = await r.json();
    const ahora = Date.now();
    const n = eventos.filter(
      (e) => e.activo !== false && new Date(e.vence_en).getTime() <= ahora
    ).length;
    if (n > 0) await self.navigator.setAppBadge(n);
    else await self.navigator.clearAppBadge();
  } catch {
    /* sin insignia */
  }
}

// Al tocar la notificación: enfocar la PWA si ya está abierta, o abrirla.
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const destino = event.notification.data?.url || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((lista) => {
      for (const cliente of lista) {
        if ("focus" in cliente) {
          cliente.navigate(destino).catch(() => {});
          return cliente.focus();
        }
      }
      return self.clients.openWindow(destino);
    })
  );
});
