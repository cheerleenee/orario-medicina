// Service worker dell'orario: rete prima, copia salvata se offline.
const CACHE = 'orario-v1';
const BASE = ['./', 'index.html', 'manifest.webmanifest', 'icona-192.png', 'favicon.png'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(BASE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== CACHE).map(x => caches.delete(x))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.pathname.endsWith('.ics')) return;                      // feed per i calendari: sempre dalla rete
  const stessoSito = url.origin === self.location.origin;
  if (!stessoSito && url.hostname !== 'cdn.jsdelivr.net') return;
  if (!stessoSito) {                                               // librerie dal CDN: copia salvata, aggiornata in background
    e.respondWith(caches.open(CACHE).then(async c => {
      const salvata = await c.match(req);
      const rete = fetch(req).then(r => { if (r.ok) c.put(req, r.clone()); return r; }).catch(() => salvata);
      return salvata || rete;
    }));
    return;
  }
  // pagina e dati: sempre aggiornati se c'è rete, altrimenti l'ultima copia
  e.respondWith(fetch(req).then(r => {
    if (r.ok) { const copia = r.clone(); caches.open(CACHE).then(c => c.put(req, copia)); }
    return r;
  }).catch(() => caches.match(req, { ignoreSearch: true })
     .then(r => r || (req.mode === 'navigate' ? caches.match('index.html') : Response.error()))));
});
