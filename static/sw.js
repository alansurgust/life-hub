const SW_VERSION = 'lifehub-v2.104.0';
const VENDOR_CACHE = `lifehub-vendor-${SW_VERSION}`;
const VENDOR_PREFIX = '/static/vendor/';

self.addEventListener('install', (event) => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((k) => k.startsWith('lifehub-') && k !== VENDOR_CACHE)
            .map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

// Cache-First for /static/vendor/ assets; direct network pass-through for APIs & WebSockets.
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
          new Response(
            '<!doctype html><html><body style="font-family:-apple-system,sans-serif;padding:32px;text-align:center;"><h3>Offline</h3><p>Cannot reach Life Hub OS right now. Please reconnect and reload.</p></body></html>',
            { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
          )
      )
    );
  }
});
