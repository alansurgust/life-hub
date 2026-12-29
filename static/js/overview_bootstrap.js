// Overview Bootstrap Client Cache (15s TTL) + Calm Shimmer Skeletons
(function () {
  const BOOTSTRAP_TTL_MS = 15000;
  let _cachedData = null;
  let _cachedAt = 0;
  let _inflightPromise = null;
  let _skeletonActive = false;

  const SKELETON_TARGETS = [
    { id: 'dashPulseBalance', w: 'w-24' },
    { id: 'dashPulseTodos', w: 'w-20' },
    { id: 'dashPulseHabits', w: 'w-16' },
    { id: 'dashPulseMood', w: 'w-14' },
    { id: 'dashPulseSpeaking', w: 'w-20' },
    { id: 'ovHealthSteps', w: 'w-14' },
    { id: 'ovHealthSleep', w: 'w-16' },
    { id: 'ovHealthHr', w: 'w-14' },
    { id: 'ovHealthCal', w: 'w-14' },
    { id: 'ovHealthScore', w: 'w-12' },
    { id: 'dashExamNextBadge', w: 'w-20' },
  ];

  function applyOverviewSkeletons() {
    if (_cachedData || _skeletonActive || typeof document === 'undefined') return;
    _skeletonActive = true;
    SKELETON_TARGETS.forEach(({ id, w }) => {
      const el = document.getElementById(id);
      if (!el || el.dataset.lhHydrated === '1') return;
      if (!el.dataset.lhOrigText) el.dataset.lhOrigText = el.textContent || '';
      el.innerHTML = `<span class="inline-block h-3.5 ${w} rounded-full skeleton-shimmer align-middle" aria-hidden="true"></span>`;
    });
  }

  function clearOverviewSkeletons(succeeded = false) {
    if (!_skeletonActive || typeof document === 'undefined') return;
    _skeletonActive = false;
    SKELETON_TARGETS.forEach(({ id }) => {
      const el = document.getElementById(id);
      if (!el) return;
      const shim = el.querySelector('.skeleton-shimmer');
      if (shim) {
        const orig = String(el.dataset.lhOrigText || '').trim();
        const isLoadingText = /đang tải|loading/i.test(orig);
        el.textContent = (succeeded && orig && !isLoadingText) ? orig : '—';
      }
      if (succeeded) {
        el.dataset.lhHydrated = '1';
      }
    });
  }

  window.applyOverviewSkeletons = applyOverviewSkeletons;
  window.clearOverviewSkeletons = clearOverviewSkeletons;

  window.getBootstrapMeta = function () {
    const now = Date.now();
    return {
      cached: Boolean(_cachedData),
      fetchedAt: _cachedAt,
      stale: !_cachedData || (now - _cachedAt) >= BOOTSTRAP_TTL_MS,
    };
  };

  window.invalidateBootstrapCache = function () {
    _cachedData = null;
    _cachedAt = 0;
  };

  window.fetchBootstrapData = async function (forceRefresh = false) {
    const now = Date.now();
    if (!forceRefresh && _cachedData && (now - _cachedAt) < BOOTSTRAP_TTL_MS) {
      clearOverviewSkeletons(true);
      return _cachedData;
    }
    if (!forceRefresh && _inflightPromise) {
      return _inflightPromise;
    }

    if (!_cachedData) applyOverviewSkeletons();

    _inflightPromise = (async () => {
      let succeeded = false;
      try {
        const res = await fetch('/api/bootstrap', { credentials: 'same-origin' });
        if (!res.ok) return null;
        const data = await res.json();
        _cachedData = data;
        _cachedAt = Date.now();
        succeeded = Boolean(data);
        return data;
      } catch (_) {
        return null;
      } finally {
        clearOverviewSkeletons(succeeded);
        _inflightPromise = null;
      }
    })();

    return _inflightPromise;
  };

  if (typeof document !== 'undefined') {
    document.addEventListener('DOMContentLoaded', () => {
      if (!_cachedData) applyOverviewSkeletons();
    });
  }
})();
