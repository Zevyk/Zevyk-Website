// Service worker : garde uniquement la page « serveur hors ligne » (aucune donnée personnelle).
const CACHE = "app-v1";
const PAGE = "/offline?app=1";
const FILES = [PAGE, "/static/hub.css", "/static/favicon.svg", "/static/app.js"];
const fill = () => caches.open(CACHE).then(c => c.addAll(FILES.map(u => new Request(u, {cache: "reload"}))));

self.addEventListener("install", e => e.waitUntil(fill().then(() => self.skipWaiting())));
self.addEventListener("activate", e => e.waitUntil(caches.keys()
  .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
  .then(() => self.clients.claim())));
self.addEventListener("message", e => { if (e.data === "refresh") e.waitUntil(fill().catch(() => {})); });

self.addEventListener("fetch", e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;   // iframe du serveur maison : pas touchée
  if (req.mode === "navigate") {
    e.respondWith(fetch(req).then(r => r.status >= 502 ? caches.match(PAGE).then(p => p || r) : r)
      .catch(() => caches.match(PAGE)));
  } else if (FILES.includes(url.pathname)) {
    e.respondWith(fetch(req).catch(() => caches.match(url.pathname)));
  }
});
