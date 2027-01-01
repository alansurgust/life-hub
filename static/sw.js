const SW_VERSION = 'lifehub-v3.10.0';
const VENDOR_CACHE = `lifehub-vendor-${SW_VERSION}`;
const SHELL_CACHE = `lifehub-shell-${SW_VERSION}`;
const VENDOR_PREFIX = '/static/vendor/';
const VENDOR_ASSETS = [
  '/static/vendor/tailwind.min.js',
  '/static/vendor/chart.min.js',
  '/static/vendor/lucide.min.js',
];
const SHELL_ASSETS = [
  '/',
  '/static/manifest.json',
  '/static/css/style.css?v=3.10.0',
  '/static/js/offline_sync.js?v=3.10.0',
  '/static/js/context_meter.js?v=3.10.0',
  '/static/js/bencho_otp.js?v=3.10.0',
  '/static/js/app.js?v=3.10.0',
  '/static/js/shadcn_ui.js?v=3.10.0',
  '/static/js/life_hub.js?v=3.10.0',
  '/static/js/realtime_sync.js?v=3.10.0',
  '/static/js/calendar_budgets.js?v=3.10.0',
  '/static/js/hust_academic.js?v=3.10.0',
  '/static/js/location_tracker.js?v=3.10.0',
  '/static/js/exam_countdown.js?v=3.10.0',
  '/static/js/health_sync.js?v=3.10.0',
  '/static/js/english_tracker.js?v=3.10.0',
  '/static/js/system_health.js?v=3.10.0',
  '/static/js/overview_bootstrap.js?v=3.10.0',
  '/static/js/ai_chat_drawer.js?v=3.10.0',
];

self.addEventListener('install', (event) => {
  const precacheList = (cacheName, urls) =>
    caches.open(cacheName).then((cache) =>
      Promise.allSettled(urls.map((u) => cache.add(u).catch(() => {})))
    );
  event.waitUntil(
    Promise.all([
      precacheList(SHELL_CACHE, SHELL_ASSETS),
      precacheList(VENDOR_CACHE, VENDOR_ASSETS),
    ])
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

// Cache-First for /static/vendor/ assets; Stale-While-Revalidate for /static/js/ & /static/css/; network-first navigate fallback.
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

  if (
    url.origin === self.location.origin &&
    (url.pathname.startsWith('/static/js/') || url.pathname.startsWith('/static/css/'))
  ) {
    event.respondWith(
      caches.open(SHELL_CACHE).then((cache) =>
        cache.match(event.request).then((cached) => {
          const networkFetch = fetch(event.request)
            .then((response) => {
              if (response && response.ok) {
                cache.put(event.request, response.clone());
              }
              return response;
            })
            .catch(() => cached);
          if (cached) {
            event.waitUntil(networkFetch);
            return cached;
          }
          return networkFetch;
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
