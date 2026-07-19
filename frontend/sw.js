// Service worker mínimo — habilita instalar la PWA en el teléfono.
// En el MVP no cachea nada (siempre red); se ampliará más adelante.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
