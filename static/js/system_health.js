// System Health Status Panel (Settings Modal)
(function () {
  function escapeHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function statusRowHtml(label, valueHtml) {
    return `<div class="apple-inset-row flex items-center justify-between gap-2 px-3 py-2 text-[11px]">
      <span class="text-[#6F7C6B] dark:text-[#9CA39E]">${escapeHtml(label)}</span>
      <span class="min-w-0 truncate">${valueHtml}</span>
    </div>`;
  }

  function statusDotHtml(label, ok) {
    const dotCls = ok ? 'bg-[#3E5247] dark:bg-[#639278]' : 'bg-[#C25E3A] dark:bg-[#E07A57]';
    const textCls = ok ? 'text-[#352116] dark:text-[#F4F5F3]' : 'text-[#C25E3A] dark:text-[#E07A57]';
    return `<span class="inline-flex items-center gap-1.5 font-semibold ${textCls}"><span class="w-1.5 h-1.5 rounded-full shrink-0 ${dotCls}"></span><span>${escapeHtml(label)}</span></span>`;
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

  let _sysHealthLastLoadedAt = 0;
  let _sysHealthInflight = false;
  let _sysHealthSeq = 0;
  const SYS_HEALTH_TTL_MS = 30000;

  window.loadSystemHealthStatus = async function (force = false) {
    const panel = document.getElementById('systemHealthPanel');
    if (!panel) return;
    const now = Date.now();
    if (!force && _sysHealthInflight) return;
    if (!force && _sysHealthLastLoadedAt > 0 && (now - _sysHealthLastLoadedAt) < SYS_HEALTH_TTL_MS) return;

    _sysHealthInflight = true;
    const reqSeq = ++_sysHealthSeq;
    panel.innerHTML = '<div class="space-y-1.5"><div class="h-7 rounded-xl skeleton skeleton-shimmer"></div><div class="h-7 rounded-xl skeleton skeleton-shimmer"></div></div>';

    try {
      const res = await fetch('/api/system/health');
      if (reqSeq !== _sysHealthSeq) return;
      if (!res.ok) {
        panel.innerHTML = `<div class="text-[11px] text-[#C25E3A] dark:text-[#E07A57]">Unable to load system health (HTTP ${res.status}).</div>`;
        return;
      }
      const data = await res.json();
      if (reqSeq !== _sysHealthSeq) return;
      _sysHealthLastLoadedAt = Date.now();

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
        ? `<details class="pt-2.5 mt-2.5 border-t border-[#BABDB2]/35 dark:border-white/10 group">
             <summary class="text-[11px] font-semibold text-[#6F7C6B] dark:text-[#9CA39E] hover:text-[#352116] dark:hover:text-[#F4F5F3] cursor-pointer select-none flex items-center justify-between">
               <span>Database row counts</span>
               <span class="text-[11px] tabular-nums opacity-75">${countEntries.length} tables</span>
             </summary>
             <div class="pt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-[11px] text-[#6F7C6B] dark:text-[#9CA39E] tabular-nums">${countEntries
               .map(([k, v]) => `<div class="flex items-center justify-between gap-2 py-0.5 border-b border-[#BABDB2]/20 dark:border-white/10"><span class="truncate font-mono">${escapeHtml(k)}</span><b class="text-[#352116] dark:text-[#F4F5F3] shrink-0">${Number(v).toLocaleString('en-US')}</b></div>`)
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
        ? `<div class="pt-2 mt-2 border-t border-[#BABDB2]/40 dark:border-white/10 flex flex-wrap items-center justify-between gap-1.5 text-[11px] text-[#6F7C6B] dark:text-[#9CA39E] tabular-nums">
             <span>AI today: <b class="text-[#352116] dark:text-[#F4F5F3]">${aiTokens.toLocaleString('en-US')}${aiBudget > 0 ? ` / ${aiBudget.toLocaleString('en-US')}` : ''}</b> tok (${aiCalls} calls)</span>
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
                ? 'bg-[#FCEEED] dark:bg-[#3A1E1C] text-[#C25E3A] dark:text-[#F29A7D] border-[#F2C6C2] dark:border-[#6B332E]'
                : 'bg-[#FCF5E6] dark:bg-[#352915] text-[#9E5B13] dark:text-[#E7B56E] border-[#E7C68E] dark:border-[#5C4620]';
              const msg = typeof a === 'string' ? a : (a.message || a.title || JSON.stringify(a));
              return `<div class="px-2.5 py-1.5 rounded-xl border text-[11px] font-medium ${tone}">${escapeHtml(msg)}</div>`;
            })
            .join('')}</div>`
        : '';

      const previewDiffHtml = `
        <div class="pt-2 mt-2 border-t border-[#BABDB2]/40 dark:border-white/10 space-y-2">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] font-semibold text-[#6F7C6B] dark:text-[#9CA39E]">Cloud Backup Diff</span>
            <button type="button" id="sysPreviewDiffBtn" data-action="preview-backup-diff" class="px-2.5 py-1 rounded-lg bg-[#F4F3EF] dark:bg-[#232724] hover:bg-[#EAE8E2] dark:hover:bg-[#2C312D] text-[#352116] dark:text-[#F4F5F3] text-[11px] font-semibold cursor-pointer">Preview Diff</button>
          </div>
          <div id="sysBackupDiffBox" class="hidden text-[11px] text-[#6F7C6B] dark:text-[#9CA39E] bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2]/50 dark:border-white/10 rounded-xl p-2 space-y-1 tabular-nums"></div>
        </div>
      `;

      const dataIntegrityHtml = `
        <details class="pt-2 mt-2 border-t border-[#BABDB2]/40 dark:border-white/10 space-y-2">
          <summary class="text-[11px] font-semibold text-[#6F7C6B] dark:text-[#9CA39E] hover:text-[#352116] dark:hover:text-[#F4F5F3] cursor-pointer select-none flex items-center justify-between gap-2">
            <span>Data Integrity Audit</span>
            <span id="sysIntegrityBadge" class="text-[11px] font-semibold text-[#6F7C6B] dark:text-[#9CA39E] tabular-nums">Checking…</span>
          </summary>
          <div class="pt-1.5 flex items-center justify-between gap-2">
            <span class="text-[11px] text-[#6F7C6B] dark:text-[#9CA39E]">7 automated checks (read-only)</span>
            <button type="button" id="sysRunIntegrityBtn" data-action="run-integrity-audit" class="px-2.5 py-1 rounded-lg bg-[#F4F3EF] dark:bg-[#232724] hover:bg-[#EAE8E2] dark:hover:bg-[#2C312D] text-[#352116] dark:text-[#F4F5F3] text-[11px] font-semibold cursor-pointer">Run Audit</button>
          </div>
          <div id="sysIntegrityBox" class="text-[11px] text-[#6F7C6B] dark:text-[#9CA39E] bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2]/50 dark:border-white/10 rounded-xl p-2 space-y-1 tabular-nums">Click Run Audit to scan data quality.</div>
        </details>
      `;

      panel.innerHTML = `
        <div class="apple-inset-group divide-y divide-[#BABDB2]/35 dark:divide-white/10 rounded-xl border border-[#BABDB2]/45 dark:border-white/10 bg-[#FFF9F6]/60 dark:bg-[#1B1E1C]/80 overflow-hidden">
          ${statusRowHtml('Database', statusDotHtml(String(dbLabel), tursoOn || dbLabel === 'sqlite' || dbLabel === 'SQLite Local'))}
          ${statusRowHtml('OwnTracks', statusDotHtml(gpsText, gpsOk))}
          ${statusRowHtml('Apple Health', `<span class="font-semibold text-[#352116] dark:text-[#F4F5F3] tabular-nums">${escapeHtml(healthDate || 'Not synced')}</span>`)}
          ${statusRowHtml('SePay', `<span class="font-semibold text-[#352116] dark:text-[#F4F5F3] tabular-nums">${escapeHtml(sepaySync || 'Not synced')}</span>`)}
          ${statusRowHtml('TomTom', statusDotHtml(tomtomOn ? 'Configured' : 'Fallback', tomtomOn))}
          ${statusRowHtml('TG Secret', statusDotHtml(tgSecOn ? 'Protected' : 'Open', tgSecOn))}
        </div>
        ${alertsHtml}
        ${aiUsageHtml}
        ${countsHtml}
        ${previewDiffHtml}
        ${dataIntegrityHtml}
      `;
      const diffBtn = document.getElementById('sysPreviewDiffBtn');
      if (diffBtn) diffBtn.onclick = () => window.previewBackupDiff && window.previewBackupDiff();
      const auditBtn = document.getElementById('sysRunIntegrityBtn');
      if (auditBtn) auditBtn.onclick = () => window.loadDataIntegrityAudit && window.loadDataIntegrityAudit();
      if (typeof window.loadDataIntegrityAudit === 'function') {
        window.loadDataIntegrityAudit(true);
      }
    } catch (err) {
      if (reqSeq === _sysHealthSeq) {
        panel.innerHTML = '<div class="text-[11px] text-[#C25E3A] dark:text-[#E07A57]">Connection error while checking system health.</div>';
      }
    } finally {
      if (reqSeq === _sysHealthSeq) _sysHealthInflight = false;
    }
  };

  window.loadDataIntegrityAudit = async function (silent) {
    const badge = document.getElementById('sysIntegrityBadge');
    const box = document.getElementById('sysIntegrityBox');
    if (!silent && box) box.textContent = 'Running 7 data integrity checks...';
    try {
      const res = await fetch('/api/system/data-integrity');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const d = await res.json();
      const total = Number(d.total_issues || 0);
      if (badge) {
        badge.textContent = total === 0 ? '0 issues' : `${total} issues`;
        badge.className = total === 0
          ? 'text-[11px] font-semibold text-[#3E5247] dark:text-[#639278] tabular-nums'
          : 'text-[11px] font-semibold text-[#9E5B13] dark:text-[#E7B56E] tabular-nums';
      }
      if (!box) return;
      const items = Array.isArray(d.items) ? d.items : [];
      if (total === 0 || !items.length) {
        box.innerHTML = '<div class="font-semibold text-[#3E5247] dark:text-[#639278]">All 7 checks clean — no anomalies found.</div>';
        return;
      }
      box.innerHTML = items.slice(0, 12)
        .map((it) => `<div class="py-0.5 border-b border-[#BABDB2]/20 dark:border-white/10 last:border-b-0"><span class="text-[#352116] dark:text-[#F4F5F3]">${escapeHtml(it.summary || it.check || '')}</span></div>`)
        .join('') + (items.length > 12 ? `<div class="pt-1 opacity-75">+${items.length - 12} more</div>` : '');
    } catch (e) {
      if (badge) badge.textContent = 'Error';
      if (box && !silent) box.textContent = `Audit unavailable: ${e.message}`;
    }
  };

  window.previewBackupDiff = async function () {
    const box = document.getElementById('sysBackupDiffBox');
    if (!box) return;
    box.classList.remove('hidden');
    box.textContent = 'Checking local vs cloud backup...';
    try {
      const res = await fetch('/api/backup/preview-diff?include_remote=true');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const d = await res.json();
      const diffs = d.diffs || d.local_counts || d.tables || d.diff || d.changes || {};
      const entries = Object.entries(diffs);
      if (!entries.length) {
        box.textContent = d.summary || 'In sync — no pending differences.';
        return;
      }
      const changedCount = entries.filter(([, v]) => v && typeof v === 'object' && Number(v.delta ?? 0) !== 0).length;
      const summaryLine = changedCount > 0
        ? `<div class="pb-1 mb-1 border-b border-[#BABDB2]/35 dark:border-white/10 font-semibold text-[#C25E3A] dark:text-[#F29A7D]">${changedCount} table${changedCount === 1 ? '' : 's'} out of sync</div>`
        : `<div class="pb-1 mb-1 border-b border-[#BABDB2]/35 dark:border-white/10 font-semibold text-[#3E5247] dark:text-[#639278]">All ${entries.length} tables in sync</div>`;
      box.innerHTML = summaryLine + entries
        .map(([k, v]) => {
          const isObj = v && typeof v === 'object';
          const deltaNum = isObj ? Number(v.delta ?? 0) : 0;
          const isZero = isObj && deltaNum === 0 && (v.remote === undefined || v.remote >= 0);
          const desc = isObj
            ? `local ${v.local ?? '?'} / cloud ${v.remote !== undefined && v.remote >= 0 ? v.remote : 'offline'} (Δ ${deltaNum > 0 ? '+' + deltaNum : deltaNum})`
            : String(v);
          const rowCls = isZero ? 'opacity-50' : (isObj && deltaNum !== 0 ? 'text-[#C25E3A] dark:text-[#F29A7D] font-semibold' : '');
          return `<div class="flex items-center justify-between gap-2 py-0.5 ${rowCls}"><span class="font-mono font-semibold ${isZero ? 'text-[#6F7C6B] dark:text-[#9CA39E]' : 'text-[#352116] dark:text-[#F4F5F3]'}">${escapeHtml(k)}</span><span>${escapeHtml(desc)}</span></div>`;
        })
        .join('');
    } catch (e) {
      box.textContent = `Diff unavailable: ${e.message}`;
    }
  };

  // Auto-load when Settings modal becomes visible & ensure English placeholder
  document.addEventListener('DOMContentLoaded', () => {
    const panel = document.getElementById('systemHealthPanel');
    if (panel && /Nhấn Refresh/i.test(panel.textContent || '')) {
      panel.textContent = 'Click Refresh to check system status.';
    }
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
