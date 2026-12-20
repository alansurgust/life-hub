const SW_VERSION = 'lifehub-v3.1.0';
const VENDOR_CACHE = `lifehub-vendor-${SW_VERSION}`;
const SHELL_CACHE = `lifehub-shell-${SW_VERSION}`;
const VENDOR_PREFIX = '/static/vendor/';
const SHELL_ASSETS = [
  '/',
  '/static/css/style.css?v=3.1.0',
  '/static/js/offline_sync.js?v=3.1.0',
  '/static/manifest.json',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL_ASSETS).catch(() => {})).then(() => self.skipWaiting())
  );
});

self.addEventListener('message', (event) => {
  if (event && event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((k) => k.startsWith('lifehub-') && k !== VENDOR_CACHE && k !== SHELL_CACHE)
            .map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
      .then(() =>
        self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
          clients.forEach((c) => {
            try {
              c.postMessage({ type: 'SW_UPDATED', version: SW_VERSION });
            } catch (_) {}
          });
        })
      )
  );
});

// Cache-First for /static/vendor/ assets; Stale-While-Revalidate for shell; direct network pass-through for APIs & WebSockets.
self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;

  const url = new URL(event.request.url);
  if (url.origin === self.location.origin && (url.pathname.startsWith('/api/') || url.pathname.startsWith('/ws/'))) {
    return;
  }

  if (url.origin === self.location.origin && url.pathname.startsWith(VENDOR_PREFIX)) {
    event.respondWith(
      caches.open(VENDOR_CACHE).then((cache) =>
        cache.match(event.request).then((cached) => {
          if (cached) return cached;
          return fetch(event.request).then((response) => {
            if (response && response.ok) {
              cache.put(event.request, response.clone());
            }
            return response;
          });
        })
      )
    );
    return;
  }

  if (event.request.mode === 'navigate') {
    event.respondWith(
      fetch(event.request).catch(
        () =>
          caches.match('/').then(
            (cached) =>
              cached ||
              new Response(
                '<!doctype html><html><body style="font-family:-apple-system,sans-serif;padding:32px;text-align:center;"><h3>Offline</h3><p>Cannot reach Life Hub OS right now. Queued edits will sync automatically when back online.</p></body></html>',
                { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
              )
          )
      )
    );
  }
});
