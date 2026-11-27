// Minimal service worker: keeps the salesman order screen usable offline.
// Orders themselves are queued in localStorage by sales.js and re-sent when online.
const CACHE = 'ota-v1';
const SHELL = ['/sales/new', '/static/style.css', '/static/sales.js', '/static/manifest.json'];
self.addEventListener('install', e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;            // POSTs go to the network (sales.js queues them on failure)
  e.respondWith(fetch(req).then(res => {        // network first, cache as fallback
    if (SHELL.some(p => req.url.endsWith(p))) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
    return res;
  }).catch(() => caches.match(req)));
});
