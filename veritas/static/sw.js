// Installable app shell. Pages are never cached: they are composed per viewer and may contain restricted material.
const SHELL = "veritas-shell-v1";
const ASSETS = ["/static/veritas.css?v=1", "/static/veritas.js?v=1", "/static/icon.svg",
  "/static/fonts/source-serif-4-latin-opsz-normal.woff2", "/static/fonts/ibm-plex-sans-latin-400-normal.woff2"];
self.addEventListener("install", (e) => e.waitUntil(caches.open(SHELL).then((c) => c.addAll(ASSETS)).then(() => self.skipWaiting())));
self.addEventListener("activate", (e) => e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== SHELL).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || !url.pathname.startsWith("/static/")) return;
  e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request)));
});
