// PeriodClips service worker: keeps the app shell available so the installed
// window opens (and can explain that the local engine is closed) even when the
// server is not running. Live data, media and API calls are never cached.
const SHELL = 'periodclips-shell-v2';
const ASSETS = ['/', '/static/app.css', '/static/app.js', '/static/hls.min.js', '/static/icons/icon-192.png', '/static/icons/favicon-32.png',
  '/static/brand/periodclips-mark.svg', '/static/fonts/manrope-latin.woff2', '/static/fonts/jetbrains-mono-latin.woff2'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(SHELL).then(cache => cache.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(key => key !== SHELL).map(key => caches.delete(key))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (/^\/(api|live|media)\//.test(url.pathname)) return;
  // Network first: the engine is local and fast, and code must never go stale.
  event.respondWith(fetch(request).then(response => {
    if (response.ok && (request.mode === 'navigate' || ASSETS.includes(url.pathname) || url.pathname.startsWith('/static/'))) {
      const copy = response.clone();
      caches.open(SHELL).then(cache => cache.put(request.mode === 'navigate' ? '/' : request, copy));
    }
    return response;
  }).catch(async () => (await caches.match(request.mode === 'navigate' ? '/' : request, {ignoreSearch: true}))
    || new Response('', {status: 503, statusText: 'Motor local cerrado'})));
});
