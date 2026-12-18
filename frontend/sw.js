// SafeSigri service worker: makes the app installable. Always uses the network (safety data must be live).
self.addEventListener("install", e => self.skipWaiting());
self.addEventListener("activate", e => self.clients.claim());
self.addEventListener("fetch", e => e.respondWith(fetch(e.request)));
