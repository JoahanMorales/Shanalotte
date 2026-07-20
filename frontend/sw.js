// Service worker — instala la PWA y recibe las notificaciones push.
// No cachea nada todavía: siempre red (el backend está a un salto por Tailscale).

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

// Un handler de fetch vacío hace que el navegador avise de "no-op fetch handler";
// se omite a propósito hasta que haya estrategia de caché real.

self.addEventListener("push", (event) => {
  let datos = { titulo: "Shana", cuerpo: "Tienes un recordatorio.", url: "/" };
  try {
    if (event.data) datos = { ...datos, ...event.data.json() };
  } catch {
    // Carga no-JSON: se muestra el texto tal cual.
    if (event.data) datos.cuerpo = event.data.text();
  }

  event.waitUntil(
    self.registration.showNotification(datos.titulo, {
      body: datos.cuerpo,
      icon: "icon.svg",
      badge: "icon.svg",
      // Reagrupa por recordatorio para que no se apilen duplicados si el
      // servicio push reintenta la entrega.
      tag: datos.tag || "shana-recordatorio",
      renotify: true,
      data: { url: datos.url || "/" },
    })
  );
});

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
