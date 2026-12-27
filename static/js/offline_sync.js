// Life Hub OS v3.0 — Offline-First Mutation Queue (IndexedDB) + SW Update Banner
(function () {
  const DB_NAME = 'lifehub_offline_v3';
  const DB_VER = 1;
  const STORE = 'mutations';
  let _flushing = false;

  function _openDb() {
    return new Promise((resolve, reject) => {
      if (typeof indexedDB === 'undefined') {
        reject(new Error('IndexedDB unavailable'));
        return;
      }
      const req = indexedDB.open(DB_NAME, DB_VER);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE)) {
          db.createObjectStore(STORE, { keyPath: 'id', autoIncrement: true });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('IndexedDB error'));
    });
  }

  async function getOfflineQueueCount() {
    try {
      const db = await _openDb();
      return await new Promise((resolve) => {
        const tx = db.transaction(STORE, 'readonly');
        const req = tx.objectStore(STORE).count();
        req.onsuccess = () => resolve(Number(req.result || 0));
        req.onerror = () => resolve(0);
      });
    } catch (_) {
      return 0;
    }
  }

  async function _syncOfflineBadge() {
    const cnt = await getOfflineQueueCount();
    const badge = document.getElementById('offlineQueueBadge');
    if (badge) {
      if (cnt > 0) {
        badge.textContent = _flushing ? 'Syncing…' : `${cnt} pending`;
        badge.disabled = _flushing;
        badge.classList.remove('hidden');
      } else {
        badge.disabled = false;
        badge.classList.add('hidden');
      }
    }
    return cnt;
  }

  async function enqueueOfflineRequest(url, method = 'POST', headers = {}, body = null) {
    try {
      const db = await _openDb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE, 'readwrite');
        tx.objectStore(STORE).add({
          url: String(url || ''),
          method: String(method || 'POST').toUpperCase(),
          headers: headers && typeof headers === 'object' ? headers : {},
          body: body !== undefined ? body : null,
          queuedAt: Date.now(),
        });
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
      await _syncOfflineBadge();
      return true;
    } catch (_) {
      return false;
    }
  }

  async function flushOfflineQueue() {
    if (_flushing || (typeof navigator !== 'undefined' && navigator.onLine === false)) return 0;
    _flushing = true;
    await _syncOfflineBadge();
    let flushed = 0;
    try {
      const db = await _openDb();
      const items = await new Promise((resolve) => {
        const tx = db.transaction(STORE, 'readonly');
        const req = tx.objectStore(STORE).getAll();
        req.onsuccess = () => resolve(Array.isArray(req.result) ? req.result : []);
        req.onerror = () => resolve([]);
      });
      for (const item of items) {
        try {
          const res = await fetch(item.url, {
            method: item.method || 'POST',
            headers: item.headers || { 'Content-Type': 'application/json' },
            body: item.body,
            credentials: 'same-origin',
          });
          if (res.status === 401) {
            if (typeof window.checkPinAuth === 'function') window.checkPinAuth();
            break;
          }
          if (res.status === 408 || res.status === 429 || res.status >= 500) {
            break;
          }
          if (res.ok || res.status < 500) {
            await new Promise((resolve) => {
              const delTx = db.transaction(STORE, 'readwrite');
              delTx.objectStore(STORE).delete(item.id);
              delTx.oncomplete = () => resolve();
              delTx.onerror = () => resolve();
            });
            if (res.ok) flushed += 1;
          }
        } catch (_) {
          break;
        }
      }
      await _syncOfflineBadge();
      if (flushed > 0) {
        if (typeof showToast === 'function') {
          showToast(`Synced ${flushed} queued offline change(s)`, 'success');
        }
        if (typeof reloadActiveTabData === 'function') {
          reloadActiveTabData(true);
        }
      }
    } catch (_) {
      // Ignore IndexedDB unavailable
    } finally {
      _flushing = false;
      await _syncOfflineBadge();
    }
    return flushed;
  }

  async function offlineAwareFetch(url, options = {}) {
    const method = String((options && options.method) || 'GET').toUpperCase();
    try {
      const res = await fetch(url, options);
      if (res && res.status === 401 && !window.__lhFetch401Wrapped && typeof window.checkPinAuth === 'function') {
        window.checkPinAuth();
      }
      return res;
    } catch (err) {
      if (method !== 'GET' && method !== 'HEAD') {
        await enqueueOfflineRequest(
          url,
          method,
          options.headers || {},
          typeof options.body === 'string' ? options.body : null
        );
        if (typeof showToast === 'function') {
          showToast('Saved offline — will sync automatically when online.', 'info');
        }
        return new Response(JSON.stringify({ ok: true, queued_offline: true }), {
          status: 202,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      throw err;
    }
  }

  function _showSwUpdateBanner() {
    const banner = document.getElementById('swUpdateBanner');
    if (!banner) return;
    banner.classList.remove('hidden');
    requestAnimationFrame(() => {
      banner.classList.remove('opacity-0', 'translate-y-2');
      banner.classList.add('opacity-100', 'translate-y-0');
    });
  }

  function _hideSwUpdateBanner() {
    const banner = document.getElementById('swUpdateBanner');
    if (!banner) return;
    banner.classList.add('opacity-0', 'translate-y-2');
    banner.classList.remove('opacity-100', 'translate-y-0');
    setTimeout(() => {
      if (banner.classList.contains('opacity-0')) banner.classList.add('hidden');
    }, 200);
  }

  async function applySwUpdate() {
    let reloaded = false;
    const doReload = () => {
      if (reloaded) return;
      reloaded = true;
      window.location.reload();
    };
    try {
      if (typeof navigator !== 'undefined' && 'serviceWorker' in navigator) {
        const reg = await navigator.serviceWorker.getRegistration();
        if (reg && reg.waiting) {
          navigator.serviceWorker.addEventListener('controllerchange', doReload, { once: true });
          reg.waiting.postMessage({ type: 'SKIP_WAITING' });
          setTimeout(doReload, 600);
          return;
        }
      }
    } catch (_) {}
    doReload();
  }

  let _lastSwCheckAt = 0;

  function _initSwLifecycle() {
    if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return;
    navigator.serviceWorker.addEventListener('message', (event) => {
      if (event && event.data && event.data.type === 'SW_UPDATED') {
        _showSwUpdateBanner();
      }
    });
    let _boundReg = null;
    const _bindReg = (reg) => {
      if (!reg || _boundReg === reg) return;
      _boundReg = reg;
      if (reg.waiting && navigator.serviceWorker.controller) {
        _showSwUpdateBanner();
      }
      reg.addEventListener('updatefound', () => {
        const worker = reg.installing;
        if (!worker) return;
        worker.addEventListener('statechange', () => {
          if (worker.state === 'installed' && navigator.serviceWorker.controller) {
            _showSwUpdateBanner();
          }
        });
      });
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState !== 'visible') return;
        const now = Date.now();
        if (now - _lastSwCheckAt < 5 * 60 * 1000) return;
        _lastSwCheckAt = now;
        reg.update().catch(() => {});
      });
    };
    navigator.serviceWorker.getRegistration().then((reg) => {
      if (reg) _bindReg(reg);
    }).catch(() => {});
    if (navigator.serviceWorker.ready && typeof navigator.serviceWorker.ready.then === 'function') {
      navigator.serviceWorker.ready.then(_bindReg).catch(() => {});
    }
  }

  window.enqueueOfflineRequest = enqueueOfflineRequest;
  window.flushOfflineQueue = flushOfflineQueue;
  window.getOfflineQueueCount = getOfflineQueueCount;
  window.offlineAwareFetch = offlineAwareFetch;
  window.showSwUpdateBanner = _showSwUpdateBanner;
  window.hideSwUpdateBanner = _hideSwUpdateBanner;
  window.applySwUpdate = applySwUpdate;

  if (typeof window !== 'undefined') {
    window.addEventListener('online', () => {
      flushOfflineQueue();
    });
    document.addEventListener('DOMContentLoaded', () => {
      _initSwLifecycle();
      _syncOfflineBadge();
      if (typeof navigator === 'undefined' || navigator.onLine !== false) {
        setTimeout(() => flushOfflineQueue(), 1200);
      }
    });
  }
})();
