// System Health Status Panel (Settings Modal)
(function () {
  function escapeHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function badgeHtml(label, ok) {
    const cls = ok
      ? 'bg-[#E6F4EA] text-[#1E6B3A] border-[#B7DFC5]'
      : 'bg-[#FCEEED] text-[#A04030] border-[#F2C6C2]';
    return `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold border ${cls}">${escapeHtml(label)}</span>`;
  }

  function pickFirst() {
    for (let i = 0; i < arguments.length; i += 1) {
      const v = arguments[i];
      if (v !== undefined && v !== null && v !== '') return v;
    }
    return null;
  }

  function formatAge(ageMin) {
    if (ageMin === null || ageMin === undefined || !Number.isFinite(Number(ageMin))) return '--';
    const m = Math.max(0, Math.round(Number(ageMin)));
    if (m < 60) return `${m}p trước`;
    const h = Math.floor(m / 60);
    const rem = m % 60;
    if (h < 24) return rem ? `${h}g ${rem}p trước` : `${h}g trước`;
    return `${Math.floor(h / 24)} ngày trước`;
  }

  window.loadSystemHealthStatus = async function () {
    const panel = document.getElementById('systemHealthPanel');
    if (!panel) return;

    panel.innerHTML = '<div class="text-[11px] text-[#6F7C6B]">Đang kiểm tra trạng thái hệ thống...</div>';

    try {
      const res = await fetch('/api/system/health');
      if (!res.ok) {
        panel.innerHTML = `<div class="text-[11px] text-[#A04030]">Không tải được trạng thái hệ thống (HTTP ${res.status}).</div>`;
        return;
      }
      const data = await res.json();

      const dbObj = typeof data.database === 'object' && data.database ? data.database : {};
      const tursoOn = Boolean(
        pickFirst(data.turso_enabled, dbObj.turso_enabled, data.db_backend === 'turso', dbObj.backend === 'turso')
      );
      const dbLabel = pickFirst(data.db_backend, dbObj.backend, tursoOn ? 'Turso Cloud' : 'SQLite Local');

      const gpsObj = typeof data.owntracks === 'object' && data.owntracks ? data.owntracks : {};
      const gpsAgeMin = pickFirst(gpsObj.age_min, gpsObj.age_minutes, data.owntracks_age_min, data.gps_age_min);
      const gpsTime = pickFirst(gpsObj.latest_time, gpsObj.last_seen, gpsObj.latest_at, data.owntracks_latest);
      const gpsText = gpsAgeMin !== null ? formatAge(gpsAgeMin) : (gpsTime ? String(gpsTime) : 'Chưa có GPS');
      const gpsOk = gpsAgeMin !== null ? Number(gpsAgeMin) <= 180 : Boolean(gpsTime);

      const healthObj = typeof data.apple_health === 'object' && data.apple_health ? data.apple_health : {};
      const healthDate = pickFirst(healthObj.latest_date, data.apple_health_latest_date, data.health_latest_date);

      const sepayObj = typeof data.sepay === 'object' && data.sepay ? data.sepay : {};
      const sepaySync = pickFirst(sepayObj.last_sync, data.sepay_last_sync);

      const tomtomOn = Boolean(
        pickFirst(data.tomtom_configured, typeof data.tomtom === 'object' && data.tomtom ? data.tomtom.configured : data.tomtom)
      );
      const tgSecOn = Boolean(
        pickFirst(
          data.telegram_webhook_secret_configured,
          data.telegram_secret_configured,
          typeof data.telegram === 'object' && data.telegram ? data.telegram.webhook_secret_configured : null
        )
      );

      const counts = data.row_counts || data.counts || data.tables || {};
      const countEntries = Object.entries(counts)
        .filter(([, v]) => v !== null && v !== undefined && Number.isFinite(Number(v)))
        .slice(0, 6);

      const countsHtml = countEntries.length
        ? `<div class="pt-1.5 mt-1.5 border-t border-[#CFD5CE]/70 flex flex-wrap gap-1.5 text-[10px] text-[#6F7C6B]">${countEntries
            .map(([k, v]) => `<span class="px-1.5 py-0.5 rounded-md bg-[#FFF9F6] border border-[#BABDB2]/60 font-mono">${escapeHtml(k)}: <b class="text-[#352116]">${Number(v)}</b></span>`)
            .join('')}</div>`
        : '';

      const aiUsage = (typeof data.ai_usage === 'object' && data.ai_usage) ? data.ai_usage : null;
      const aiTokens = aiUsage ? Number(aiUsage.today_tokens || 0) : 0;
      const aiBudget = aiUsage ? Number(aiUsage.budget_tokens || 0) : 0;
      const aiCalls = aiUsage ? Number(aiUsage.calls_today || 0) : 0;
      const aiLat = aiUsage ? Math.round(Number(aiUsage.avg_latency_ms || 0)) : 0;
      const aiFallbackPct = aiUsage ? Math.round(Number(aiUsage.fallback_rate || 0) * 100) : 0;
      const aiUsageHtml = aiUsage
        ? `<div class="pt-1.5 mt-1.5 border-t border-[#CFD5CE]/70 flex flex-wrap items-center justify-between gap-1.5 text-[10px] text-[#6F7C6B]">
             <span>AI hôm nay: <b class="text-[#352116] tabular-nums">${aiTokens.toLocaleString('en-US')}${aiBudget > 0 ? ` / ${aiBudget.toLocaleString('en-US')}` : ''}</b> tok (${aiCalls} calls)</span>
             <span class="tabular-nums">TB ${aiLat}ms · Fallback ${aiFallbackPct}%</span>
           </div>`
        : '';

      panel.innerHTML = `
        <div class="grid grid-cols-2 gap-1.5 text-[11px]">
          <div class="flex items-center justify-between gap-1 px-2 py-1 rounded-lg bg-[#FFF9F6] border border-[#BABDB2]/60">
            <span class="text-[#6F7C6B]">DB</span>
            ${badgeHtml(String(dbLabel), tursoOn || dbLabel === 'sqlite' || dbLabel === 'SQLite Local')}
          </div>
          <div class="flex items-center justify-between gap-1 px-2 py-1 rounded-lg bg-[#FFF9F6] border border-[#BABDB2]/60">
            <span class="text-[#6F7C6B]">OwnTracks</span>
            ${badgeHtml(gpsText, gpsOk)}
          </div>
          <div class="flex items-center justify-between gap-1 px-2 py-1 rounded-lg bg-[#FFF9F6] border border-[#BABDB2]/60">
            <span class="text-[#6F7C6B]">Apple Health</span>
            <span class="font-semibold text-[#352116] truncate">${escapeHtml(healthDate || 'Chưa đồng bộ')}</span>
          </div>
          <div class="flex items-center justify-between gap-1 px-2 py-1 rounded-lg bg-[#FFF9F6] border border-[#BABDB2]/60">
            <span class="text-[#6F7C6B]">SePay</span>
            <span class="font-semibold text-[#352116] truncate">${escapeHtml(sepaySync || 'Chưa đồng bộ')}</span>
          </div>
          <div class="flex items-center justify-between gap-1 px-2 py-1 rounded-lg bg-[#FFF9F6] border border-[#BABDB2]/60">
            <span class="text-[#6F7C6B]">TomTom</span>
            ${badgeHtml(tomtomOn ? 'Configured' : 'Fallback', tomtomOn)}
          </div>
          <div class="flex items-center justify-between gap-1 px-2 py-1 rounded-lg bg-[#FFF9F6] border border-[#BABDB2]/60">
            <span class="text-[#6F7C6B]">TG Secret</span>
            ${badgeHtml(tgSecOn ? 'Protected' : 'Open', tgSecOn)}
          </div>
        </div>
        ${aiUsageHtml}
        ${countsHtml}
      `;
    } catch (err) {
      panel.innerHTML = '<div class="text-[11px] text-[#A04030]">Lỗi kết nối khi kiểm tra sức khỏe hệ thống.</div>';
    }
  };

  // Auto-load when Settings modal becomes visible
  document.addEventListener('DOMContentLoaded', () => {
    const modal = document.getElementById('settingsModal');
    if (!modal || typeof MutationObserver === 'undefined') return;
    let wasHidden = modal.classList.contains('hidden');
    const obs = new MutationObserver(() => {
      const isHidden = modal.classList.contains('hidden');
      if (wasHidden && !isHidden) {
        window.loadSystemHealthStatus();
      }
      wasHidden = isHidden;
    });
    obs.observe(modal, { attributes: true, attributeFilter: ['class'] });
  });
})();
