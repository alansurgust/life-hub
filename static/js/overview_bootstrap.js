// Overview Bootstrap Client Cache (15s TTL)
(function () {
  const BOOTSTRAP_TTL_MS = 15000;
  let _cachedData = null;
  let _cachedAt = 0;
  let _inflightPromise = null;

  window.invalidateBootstrapCache = function () {
    _cachedData = null;
    _cachedAt = 0;
  };

  window.fetchBootstrapData = async function (forceRefresh = false) {
    const now = Date.now();
    if (!forceRefresh && _cachedData && (now - _cachedAt) < BOOTSTRAP_TTL_MS) {
      return _cachedData;
    }
    if (!forceRefresh && _inflightPromise) {
      return _inflightPromise;
    }

    _inflightPromise = (async () => {
      try {
        const res = await fetch('/api/bootstrap', { credentials: 'same-origin' });
        if (!res.ok) return null;
        const data = await res.json();
        _cachedData = data;
        _cachedAt = Date.now();
        return data;
      } catch (_) {
        return null;
      } finally {
        _inflightPromise = null;
      }
    })();

    return _inflightPromise;
  };
})();
