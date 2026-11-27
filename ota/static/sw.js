// Minimal service worker: keeps the salesman order screen usable offline.
// Orders themselves are queued in localStorage by sales.js and re-sent when online.
const CACHE = 'krunchd-v3';
const SHELL = ['/sales/new', '/static/style.css', '/static/sales.js', '/static/app.js', '/static/favicon.svg', '/static/manifest.json'];
self.addEventListener('install', e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys()
  .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;            // POSTs go to the network (sales.js queues them on failure)
  const path = new URL(req.url).pathname;
  e.respondWith(fetch(req).then(res => {        // network first, cache as fallback
    if (SHELL.includes(path) && res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(path, copy)); }
    return res;
  }).catch(() => caches.match(path, {ignoreSearch: true})));
});
