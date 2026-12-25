/* ITL Bio — service worker.
   Shell em cache (abre rápido no campo). API NUNCA é servida do cache: dado de
   negócio envelhecido é pior que uma tela de "sem conexão". */
const VER = 'itl-v9-never-cache-code';
const SHELL = [
  '/', '/static/css/app.css', '/static/js/core.js', '/static/js/screens-1.js',
  '/static/js/screens-2.js', '/static/js/screens-3.js', '/manifest.webmanifest',
  '/static/icons/icon-192.png', '/static/icons/icon-512.png',
];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(VER).then(c => c.addAll(SHELL).catch(() => {}))
    .then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys =>
    Promise.all(keys.filter(k => k !== VER).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  if (url.pathname.startsWith('/api/')) return;          // nunca cacheia API
  if (url.pathname === '/health') return;
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).catch(() =>
      caches.match('/').then(r => r || new Response('Sem conexão.', { status: 503 }))));
    return;
  }
  // JS e CSS: sempre da rede (o HTML carrega com ?v=<conteudo>, então não há
  // ganho em cachear e há risco grave de misturar versões)
  if (url.pathname.startsWith('/static/js/') || url.pathname.startsWith('/static/css/')) {
    e.respondWith(fetch(e.request));
    return;
  }
  if (url.pathname.startsWith('/static/')) {
    e.respondWith(caches.match(e.request).then(hit => hit || fetch(e.request).then(res => {
      const copy = res.clone();
      caches.open(VER).then(c => c.put(e.request, copy)).catch(() => {});
      return res;
    }).catch(() => hit)));
  }
});
