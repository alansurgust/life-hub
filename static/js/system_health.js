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
      ? 'apple-badge-calm bg-[#EEF1ED] text-[#3E5247] border-[#CFD5CE]'
      : 'apple-badge-calm bg-[#FCEEED] text-[#C25E3A] border-[#F2C6C2]';
    return `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold border ${cls}">${escapeHtml(label)}</span>`;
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
    if (m < 60) return `${m}m ago`;
    const h = Math.floor(m / 60);
    const rem = m % 60;
    if (h < 24) return rem ? `${h}h ${rem}m ago` : `${h}h ago`;
    return `${Math.floor(h / 24)}d ago`;
  }

  window.loadSystemHealthStatus = async function () {
    const panel = document.getElementById('systemHealthPanel');
    if (!panel) return;

    panel.innerHTML = '<div class="space-y-1.5"><div class="h-7 rounded-xl skeleton skeleton-shimmer"></div><div class="h-7 rounded-xl skeleton skeleton-shimmer"></div></div>';

    try {
      const res = await fetch('/api/system/health');
      if (!res.ok) {
        panel.innerHTML = `<div class="text-[11px] text-[#C25E3A]">Unable to load system health (HTTP ${res.status}).</div>`;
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
      const gpsText = gpsAgeMin !== null ? formatAge(gpsAgeMin) : (gpsTime ? String(gpsTime) : 'No GPS');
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
        .slice(0, 8);

      const countsHtml = countEntries.length
        ? `<details class="pt-2 mt-2 border-t border-[#BABDB2]/40 group">
             <summary class="text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] cursor-pointer select-none flex items-center justify-between">
               <span>Database row counts</span>
               <span class="text-[10px] tabular-nums opacity-75">${countEntries.length} tables</span>
             </summary>
             <div class="pt-2 flex flex-wrap gap-1.5 text-[10px] text-[#6F7C6B] tabular-nums">${countEntries
               .map(([k, v]) => `<span class="px-2 py-0.5 rounded-lg bg-[#FFF9F6] border border-[#BABDB2]/50 font-mono">${escapeHtml(k)}: <b class="text-[#352116]">${Number(v).toLocaleString('en-US')}</b></span>`)
               .join('')}</div>
           </details>`
        : '';

      const aiUsage = (typeof data.ai_usage === 'object' && data.ai_usage) ? data.ai_usage : null;
      const aiTokens = aiUsage ? Number(aiUsage.today_tokens || 0) : 0;
      const aiBudget = aiUsage ? Number(aiUsage.budget_tokens || 0) : 0;
      const aiCalls = aiUsage ? Number(aiUsage.calls_today || 0) : 0;
      const aiLat = aiUsage ? Math.round(Number(aiUsage.avg_latency_ms || 0)) : 0;
      const aiFallbackPct = aiUsage ? Math.round(Number(aiUsage.fallback_rate || 0) * 100) : 0;
      const aiUsageHtml = aiUsage
        ? `<div class="pt-2 mt-2 border-t border-[#BABDB2]/40 flex flex-wrap items-center justify-between gap-1.5 text-[10px] text-[#6F7C6B] tabular-nums">
             <span>AI today: <b class="text-[#352116]">${aiTokens.toLocaleString('en-US')}${aiBudget > 0 ? ` / ${aiBudget.toLocaleString('en-US')}` : ''}</b> tok (${aiCalls} calls)</span>
             <span>Avg ${aiLat}ms · Fallback ${aiFallbackPct}%</span>
           </div>`
        : '';

      const alerts = Array.isArray(data.alerts) ? data.alerts : [];
      const alertsHtml = alerts.length
        ? `<div class="space-y-1.5 pt-2">${alerts
            .map((a) => {
              const lvl = String((a && a.level) || 'warning').toLowerCase();
              const isErr = lvl === 'error' || lvl === 'critical';
              const tone = isErr
                ? 'bg-[#FCEEED] text-[#C25E3A] border-[#F2C6C2]'
                : 'bg-[#FCF5E6] text-[#9E5B13] border-[#E7C68E]';
              const msg = typeof a === 'string' ? a : (a.message || a.title || JSON.stringify(a));
              return `<div class="px-2.5 py-1.5 rounded-xl border text-[11px] font-medium ${tone}">${escapeHtml(msg)}</div>`;
            })
            .join('')}</div>`
        : '';

      const previewDiffHtml = `
        <div class="pt-2 mt-2 border-t border-[#BABDB2]/40 space-y-2">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] font-semibold text-[#6F7C6B]">Cloud Backup Diff</span>
            <button type="button" id="sysPreviewDiffBtn" onclick="window.previewBackupDiff && window.previewBackupDiff()" class="px-2.5 py-1 rounded-lg bg-[#F4F3EF] hover:bg-[#EAE8E2] text-[#352116] text-[10px] font-semibold cursor-pointer">Preview Diff</button>
          </div>
          <div id="sysBackupDiffBox" class="hidden text-[10px] text-[#6F7C6B] bg-[#FFF9F6] border border-[#BABDB2]/50 rounded-xl p-2 space-y-1 tabular-nums"></div>
        </div>
      `;

      panel.innerHTML = `
        <div class="apple-inset-group grid grid-cols-2 gap-1.5 text-[11px]">
          <div class="apple-inset-row flex items-center justify-between gap-1 px-2.5 py-1.5 rounded-xl bg-[#FFF9F6] border border-[#BABDB2]/50">
            <span class="text-[#6F7C6B]">Database</span>
            ${badgeHtml(String(dbLabel), tursoOn || dbLabel === 'sqlite' || dbLabel === 'SQLite Local')}
          </div>
          <div class="apple-inset-row flex items-center justify-between gap-1 px-2.5 py-1.5 rounded-xl bg-[#FFF9F6] border border-[#BABDB2]/50">
            <span class="text-[#6F7C6B]">OwnTracks</span>
            ${badgeHtml(gpsText, gpsOk)}
          </div>
          <div class="apple-inset-row flex items-center justify-between gap-1 px-2.5 py-1.5 rounded-xl bg-[#FFF9F6] border border-[#BABDB2]/50">
            <span class="text-[#6F7C6B]">Apple Health</span>
            <span class="font-semibold text-[#352116] truncate tabular-nums">${escapeHtml(healthDate || 'Not synced')}</span>
          </div>
          <div class="apple-inset-row flex items-center justify-between gap-1 px-2.5 py-1.5 rounded-xl bg-[#FFF9F6] border border-[#BABDB2]/50">
            <span class="text-[#6F7C6B]">SePay</span>
            <span class="font-semibold text-[#352116] truncate tabular-nums">${escapeHtml(sepaySync || 'Not synced')}</span>
          </div>
          <div class="apple-inset-row flex items-center justify-between gap-1 px-2.5 py-1.5 rounded-xl bg-[#FFF9F6] border border-[#BABDB2]/50">
            <span class="text-[#6F7C6B]">TomTom</span>
            ${badgeHtml(tomtomOn ? 'Configured' : 'Fallback', tomtomOn)}
          </div>
          <div class="apple-inset-row flex items-center justify-between gap-1 px-2.5 py-1.5 rounded-xl bg-[#FFF9F6] border border-[#BABDB2]/50">
            <span class="text-[#6F7C6B]">TG Secret</span>
            ${badgeHtml(tgSecOn ? 'Protected' : 'Open', tgSecOn)}
          </div>
        </div>
        ${alertsHtml}
        ${aiUsageHtml}
        ${countsHtml}
        ${previewDiffHtml}
      `;
    } catch (err) {
      panel.innerHTML = '<div class="text-[11px] text-[#C25E3A]">Connection error while checking system health.</div>';
    }
  };

  window.previewBackupDiff = async function () {
    const box = document.getElementById('sysBackupDiffBox');
    if (!box) return;
    box.classList.remove('hidden');
    box.textContent = 'Checking local vs cloud backup...';
    try {
      const res = await fetch('/api/backup/preview-diff');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const d = await res.json();
      const diffs = d.diffs || d.local_counts || d.tables || d.diff || d.changes || {};
      const entries = Object.entries(diffs);
      if (!entries.length) {
        box.textContent = d.summary || 'In sync — no pending differences.';
        return;
      }
      box.innerHTML = entries
        .map(([k, v]) => {
          const desc = typeof v === 'object'
            ? `local ${v.local ?? '?'} / cloud ${v.remote !== undefined && v.remote >= 0 ? v.remote : 'offline'} (Δ ${v.delta ?? 0})`
            : String(v);
          return `<div class="flex items-center justify-between gap-2"><span class="font-mono font-semibold text-[#352116]">${escapeHtml(k)}</span><span>${escapeHtml(desc)}</span></div>`;
        })
        .join('');
    } catch (e) {
      box.textContent = `Diff unavailable: ${e.message}`;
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
