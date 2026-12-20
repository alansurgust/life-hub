// =========================================================================
// AUTOMATIC 2-WAY SYNC ENGINE & REALTIME WEBSOCKET CLIENT (PC <-> Render Cloud)
// Extracted from life_hub.js with msg.tab filtering and 300ms reload debounce
// =========================================================================

function isLocalEnvironment() {
  const h = window.location.hostname;
  return h === '127.0.0.1' || h === 'localhost' || /^(192\.168\.|10\.|172\.(1[6-9]|2[0-9]|3[0-1])\.)/.test(h);
}

let autoSyncTimeout = null;
let lastAutoSyncTime = 0;
let isSyncing = false;

function _formatSyncTime() {
  try {
    return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch (_) {
    return 'now';
  }
}

function updateSyncStatusUI(status) {
  const dot = document.getElementById('syncPulseDot');
  const icon = document.getElementById('liveSyncCloudIcon');
  const container = document.getElementById('liveSyncStatus');
  if (!dot) return;

  if (status === 'syncing') {
    dot.className = 'w-2 h-2 rounded-full bg-amber-500/90 opacity-90 animate-pulse transition-opacity';
    if (icon) icon.className = 'w-3.5 h-3.5 text-amber-600/90 transition-colors';
    if (container) container.title = 'Syncing in background...';
  } else if (status === 'synced') {
    dot.className = 'w-2 h-2 rounded-full bg-[#526F5D] dark:bg-[#639278] transition-colors';
    if (icon) icon.className = 'w-3.5 h-3.5 text-[#526F5D] dark:text-[#639278] transition-colors';
    if (container) container.title = `Synced ${_formatSyncTime()}`;
  } else if (status === 'error') {
    dot.className = 'w-2 h-2 rounded-full bg-[#C25E3A] transition-colors';
    if (icon) icon.className = 'w-3.5 h-3.5 text-[#C25E3A] transition-colors';
    if (container) container.title = 'Sync paused — click to retry';
  }
}

async function autoCloudSync(silent = true, isBackgroundPoll = false) {
  const isLocal = isLocalEnvironment();
  if (isSyncing) return;
  if (!isLocal) {
    lastAutoSyncTime = Date.now();
    try {
      const res = await fetch('/api/sync/refresh-latest', { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        if (data.sepay_inserted > 0 && (!isBackgroundPoll || !silent)) {
          showToast(`Synced +${data.sepay_inserted} new SePay transactions`, 'success');
        } else if (!silent && !isBackgroundPoll) {
          showToast('Synced latest data!', 'success');
        }
        if (data.has_updates || !silent) {
          reloadActiveTabData(true);
        }
      }
    } catch (e) {}
    return;
  }

  isSyncing = true;
  updateSyncStatusUI('syncing');

  const badge = document.getElementById('syncLastTimeBadge');
  const icon = document.getElementById('syncSpinIcon');
  if (icon && !silent) icon.classList.add('animate-spin');

  try {
    const res = await fetch('/api/sync/trigger', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({})
    });
    if (res.ok) {
      const data = await res.json();
      lastAutoSyncTime = Date.now();
      if (data && data.status === 'skipped') {
        updateSyncStatusUI('synced');
        if (badge && data.reason) {
          badge.textContent = 'Local';
        }
        return;
      }
      updateSyncStatusUI('synced');
      if (badge && data.last_synced) {
        badge.textContent = `Synced: ${data.last_synced}`;
      }
      if (!silent && !isBackgroundPoll) {
        showToast(data.message || '2-way sync complete!', 'success');
      }
      if (isBackgroundPoll && data.pulled_changes) {
        reloadActiveTabData(true);
      }
    } else {
      updateSyncStatusUI('error');
    }
  } catch (err) {
    updateSyncStatusUI('error');
    if (!silent) {
      showToast(err.message, 'error');
    }
    console.warn('Auto sync skipped/failed:', err);
  } finally {
    isSyncing = false;
    if (icon && !silent) icon.classList.remove('animate-spin');
  }
}

// ================= REALTIME WEBSOCKET SYNC CLIENT =================
let realtimeWs = null;
let wsReconnectTimeout = null;
let wsReconnectDelay = 1500;
let _wsReloadDebounceTimer = null;
let _wsVisibilityBound = false;

function _scheduleWsReconnect() {
  if (wsReconnectTimeout) clearTimeout(wsReconnectTimeout);
  if (typeof document !== 'undefined' && document.hidden) return;
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return;
  wsReconnectTimeout = setTimeout(initRealtimeSync, wsReconnectDelay);
  wsReconnectDelay = Math.min(wsReconnectDelay * 1.5, 10000);
}

function _ensureWsVisibilityListener() {
  if (_wsVisibilityBound || typeof document === 'undefined') return;
  _wsVisibilityBound = true;
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && (!realtimeWs || realtimeWs.readyState === WebSocket.CLOSED)) {
      wsReconnectDelay = 1500;
      initRealtimeSync();
    }
  });
}

function _shouldReloadForSyncMsg(msg) {
  const activeTab = (typeof lifeState !== 'undefined' && lifeState.currentTab) ? lifeState.currentTab : 'dashboard';
  const msgTab = msg && msg.tab ? String(msg.tab).toLowerCase() : '';
  if (!msgTab || msgTab === 'all') return true;
  if (activeTab === 'dashboard') return true;
  if (msgTab === activeTab) return true;
  if (msgTab === 'habits' && activeTab === 'todos') return true;
  if (msgTab === 'notes' && activeTab === 'journal') return true;
  return false;
}

function _scheduleDebouncedTabReload() {
  if (_wsReloadDebounceTimer) clearTimeout(_wsReloadDebounceTimer);
  _wsReloadDebounceTimer = setTimeout(() => {
    _wsReloadDebounceTimer = null;
    if (typeof window.invalidateBootstrapCache === 'function') {
      window.invalidateBootstrapCache();
    }
    if (typeof reloadActiveTabData === 'function') {
      reloadActiveTabData(true);
    }
  }, 300);
}

function getRealtimeWsUrl() {
  const isLocal = isLocalEnvironment();
  if (isLocal) {
    const cloudSetting = ((typeof lifeState !== 'undefined' && lifeState.cloudRunUrl) || 'https://surgust.io.vn').trim().replace(/\/+$/, '');
    const wsProto = cloudSetting.startsWith('https:') ? 'wss://' : 'ws://';
    const hostPart = cloudSetting.replace(/^https?:\/\//, '');
    return `${wsProto}${hostPart}/ws/sync`;
  } else {
    const wsProto = location.protocol === 'https:' ? 'wss://' : 'ws://';
    return `${wsProto}${location.host}/ws/sync`;
  }
}

function initRealtimeSync() {
  _ensureWsVisibilityListener();
  if (typeof document !== 'undefined' && document.hidden) {
    return;
  }
  if (realtimeWs && (realtimeWs.readyState === WebSocket.OPEN || realtimeWs.readyState === WebSocket.CONNECTING)) {
    return;
  }

  const wsUrl = getRealtimeWsUrl();
  try {
    realtimeWs = new WebSocket(wsUrl);

    realtimeWs.onopen = () => {
      console.debug('[Realtime Sync] Connected to:', wsUrl);
      wsReconnectDelay = 1500;
      updateSyncStatusUI('synced');
    };

    realtimeWs.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.event === 'data_changed') {
          if (msg.changes_count !== undefined && msg.changes_count === 0) return;
          if (!_shouldReloadForSyncMsg(msg)) return;
          console.debug('[Realtime Sync] Event received:', msg);
          const isLocal = isLocalEnvironment();
          if (isLocal) {
            if (msg.source === 'import_sync' || msg.source === 'gist_restore') return;
            if (msg.source === 'cloud_sync' || msg.source === 'cloud_pull') {
              _scheduleDebouncedTabReload();
            } else {
              pullFromCloudSilently();
            }
          } else {
            _scheduleDebouncedTabReload();
          }
        }
      } catch (e) {
        console.debug('WS parse error:', e);
      }
    };

    realtimeWs.onclose = () => {
      _scheduleWsReconnect();
    };

    realtimeWs.onerror = () => {
      try { realtimeWs.close(); } catch (e) {}
    };
  } catch (err) {
    console.debug('WebSocket connection failed:', err);
    _scheduleWsReconnect();
  }
}

let isPullingFromCloud = false;
async function pullFromCloudSilently() {
  if (isPullingFromCloud) return;
  isPullingFromCloud = true;
  try {
    const res = await fetch('/api/sync/pull', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({})
    });
    if (res.ok) {
      const data = await res.json();
      const badge = document.getElementById('syncLastTimeBadge');
      if (badge && data.last_synced) badge.textContent = `Synced: ${data.last_synced}`;
      if (data.changes_count > 0) {
        _scheduleDebouncedTabReload();
        console.debug('[Realtime Sync] Desktop pulled new changes from cloud:', data.changes_count);
      }
    }
  } catch (err) {
    console.debug('Silent cloud pull error:', err);
  } finally {
    isPullingFromCloud = false;
  }
}

window.scheduleAutoSync = function (delayMs = 80) {
  const isLocal = isLocalEnvironment();
  if (!isLocal) {
    try {
      const activeTab = (typeof lifeState !== 'undefined' && lifeState.currentTab) ? lifeState.currentTab : 'dashboard';
      if (realtimeWs && realtimeWs.readyState === WebSocket.OPEN) {
        realtimeWs.send(JSON.stringify({ action: 'notify', event: 'data_changed', source: 'mobile', tab: activeTab }));
      } else {
        fetch('/api/sync/notify', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ event: 'data_changed', source: 'mobile', tab: activeTab })
        }).catch(() => {});
      }
    } catch (e) {}
    return;
  }
  updateSyncStatusUI('syncing');
  if (autoSyncTimeout) clearTimeout(autoSyncTimeout);
  autoSyncTimeout = setTimeout(() => {
    autoCloudSync(true, false);
  }, delayMs);
};

window.isLocalEnvironment = isLocalEnvironment;
window.updateSyncStatusUI = updateSyncStatusUI;
window.autoCloudSync = autoCloudSync;
window.initRealtimeSync = initRealtimeSync;
window.pullFromCloudSilently = pullFromCloudSilently;
