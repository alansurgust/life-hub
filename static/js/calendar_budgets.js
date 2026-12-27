// ================= MONTHLY BUDGETS =================
async function loadMonthlyBudgets() {
  const grid = document.getElementById('monthlyBudgetsGrid');
  if (!grid) return;
  const monthVal = (typeof state !== 'undefined' && state.selectedMonth && state.selectedMonth !== 'all')
    ? state.selectedMonth
    : '';
  const q = monthVal ? `?month=${encodeURIComponent(monthVal)}` : '';
  try {
    const res = await fetch(`/api/budgets${q}`, { credentials: 'same-origin' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const badge = document.getElementById('budgetsMonthBadge');
    if (badge && data.month) badge.textContent = data.month;
    renderMonthlyBudgets(data.items || []);
  } catch (e) {
    console.warn('[Budgets] Load error:', e);
    if (typeof window.renderErrorRetry === 'function') {
      window.renderErrorRetry(grid, 'Could not load budgets.', loadMonthlyBudgets);
    } else {
      grid.innerHTML = '<div class="text-xs text-[#D05D0A] py-2">Could not load budgets.</div>';
    }
  }
}

function renderMonthlyBudgets(items) {
  const grid = document.getElementById('monthlyBudgetsGrid');
  if (!grid) return;
  if (!items.length) {
    grid.innerHTML = '<div class="text-xs text-[#6F7C6B]">No expense categories available.</div>';
    return;
  }
  const fmtNum = (n) => Math.round(Number(n || 0)).toLocaleString('vi-VN');
  const activeItems = items.filter((b) => Number(b.monthly_limit || 0) > 0);
  const unconfiguredItems = items.filter((b) => !(Number(b.monthly_limit || 0) > 0));

  const renderRow = (b) => {
    const hasLimit = b.monthly_limit > 0;
    const pct = Math.min(100, Math.max(0, Number(b.pct || 0)));
    const barColor = b.status === 'exceeded'
      ? 'var(--cat-coral, #C25E3A)'
      : (b.status === 'warning' ? 'var(--cat-amber, #B07D35)' : 'var(--cat-mint, #526F5D)');
    const ratioHtml = hasLimit
      ? `<span class="text-[#352116] font-semibold">${fmtNum(b.spent)}</span><span class="text-[#9BA59D]"> / ${fmtNum(b.monthly_limit)} ₫</span>`
      : `<span class="text-[#352116] font-semibold">${fmtNum(b.spent)}</span><span class="text-[#9BA59D]"> · Set limit</span>`;
    return `
      <div role="button" tabindex="0" data-budget-cat="${_calEsc(b.category)}" data-budget-limit="${Number(b.monthly_limit) || 0}" class="apple-inset-row items-center !py-2 !px-2 rounded-xl hover:bg-[#F2E4DC]/50 dark:hover:bg-white/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3E5247] cursor-pointer transition" style="grid-column: 1 / -1; display: grid; grid-template-columns: subgrid; column-gap: inherit;">
        <span class="text-xs font-semibold text-[#352116] truncate" title="${_calEsc(b.category)}">${_calEsc(b.category)}</span>
        <div class="w-full h-2 rounded-full overflow-hidden border border-[#BABDB2]/35 bg-[#EFECE6] dark:bg-white/15">
          <div class="h-full rounded-full transition-all duration-500" style="width: ${hasLimit ? pct : 0}%; background-color: ${barColor}"></div>
        </div>
        <span class="text-[11px] tabular-nums whitespace-nowrap text-right">${ratioHtml}</span>
      </div>
    `;
  };

  const colsTpl = 'minmax(100px, 140px) minmax(56px, 1fr) minmax(88px, max-content)';
  grid.style.gridTemplateColumns = colsTpl;

  let html = '';
  if (activeItems.length) {
    html += activeItems.map(renderRow).join('');
  } else {
    html += '<div class="text-xs text-[#6F7C6B] py-1.5" style="grid-column: 1 / -1;">No monthly limits configured yet.</div>';
  }
  if (unconfiguredItems.length) {
    html += `
      <details class="pt-1.5 mt-1 border-t border-[#BABDB2]/40 group" style="grid-column: 1 / -1;">
        <summary class="text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] cursor-pointer select-none flex items-center justify-between py-1">
          <span>Unbudgeted categories</span>
          <span class="tabular-nums opacity-75">${unconfiguredItems.length} ›</span>
        </summary>
        <div class="grid gap-y-0.5 gap-x-3 pt-1" style="grid-template-columns: ${colsTpl};">
          ${unconfiguredItems.map(renderRow).join('')}
        </div>
      </details>
    `;
  }
  grid.innerHTML = html;
  if (!grid.dataset.budgetCardBound) {
    grid.dataset.budgetCardBound = '1';
    const activate = (ev) => {
      const card = ev.target.closest('[data-budget-cat]');
      if (!card || !grid.contains(card)) return;
      editCategoryBudget(card.dataset.budgetCat, Number(card.dataset.budgetLimit || 0));
    };
    grid.addEventListener('click', activate);
    grid.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' || ev.key === ' ') {
        ev.preventDefault();
        activate(ev);
      }
    });
  }
}

async function editCategoryBudget(category, currentLimit) {
  const formRes = await window.openFormModal({
    title: `Monthly Budget — ${category}`,
    subtitle: 'Set monthly limit in VND (enter 0 to remove limit).',
    submitText: 'Save Budget',
    fields: [
      { name: 'limit', label: 'Monthly Limit (VND)', type: 'number', inputmode: 'numeric', min: 0, step: 1000, value: currentLimit > 0 ? String(currentLimit) : '' }
    ]
  });
  if (!formRes) return;
  const num = Number(String(formRes.limit).replace(/[^\d.]/g, '')) || 0;
  try {
    const res = await fetch(`/api/budgets/${encodeURIComponent(category)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ monthly_limit: num })
    });
    if (res.ok) {
      await loadMonthlyBudgets();
      if (typeof showToast === 'function') showToast(`Updated budget for ${category}`, 'success');
    } else if (typeof showToast === 'function') {
      showToast('Failed to update budget', 'error');
    }
  } catch (e) {
    console.warn('[Budgets] Update error:', e);
    if (typeof showToast === 'function') showToast('Failed to update budget', 'error');
  }
}


// ================= UNIFIED LIFE CALENDAR (XCALENDAR M3 EXPRESSIVE) =================
const _vnNowCal = new Date();
function _normalizeXCalView(mode) {
  if (mode === 'three_day' || mode === '4day' || mode === '4_day') return 'week';
  return ['day', 'week', 'month', 'year', 'schedule'].includes(mode) ? mode : 'month';
}

const _savedXCalView = (() => {
  try {
    return _normalizeXCalView(localStorage.getItem('lh_xcal_view_mode'));
  } catch (_) {
    return 'month';
  }
})();

const calState = {
  month: `${_vnNowCal.getFullYear()}-${String(_vnNowCal.getMonth() + 1).padStart(2, '0')}`,
  selectedDate: `${_vnNowCal.getFullYear()}-${String(_vnNowCal.getMonth() + 1).padStart(2, '0')}-${String(_vnNowCal.getDate()).padStart(2, '0')}`,
  today: `${_vnNowCal.getFullYear()}-${String(_vnNowCal.getMonth() + 1).padStart(2, '0')}-${String(_vnNowCal.getDate()).padStart(2, '0')}`,
  filter: 'all',
  viewMode: _savedXCalView,
  searchQuery: '',
  monthDrawerOpen: false,
  highlightedDate: null,
  events: [],
  holidays: [],
  counts: {},
  googleConnected: false,
  googleError: '',
  lastSync: ''
};

function _calEsc(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
    .replace(/\\/g, '&#92;');
}

function _calShortTime(timeStr) {
  const s = String(timeStr || '').trim();
  if (!s || /^all day$/i.test(s)) return '';
  const m = s.match(/^(\d{1,2}:\d{2})/);
  return m ? m[1] : '';
}

function _calFormatPrettyDate(iso) {
  if (!iso || iso.length < 10) return String(iso || '');
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  const dt = new Date(y, (m || 1) - 1, d || 1);
  return dt.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
}

function _calEventLookup(evId) {
  return (calState.events || []).find(ev => String(ev.id) === String(evId)) || null;
}

const _XCAL_COOKIE_PATH = (() => {
  const cx = 18;
  const cy = 18;
  const lobes = 9;
  const rInner = 14.1;
  const rOuter = 17.5;
  let d = '';
  for (let i = 0; i < lobes; i++) {
    const a1 = (i / lobes) * Math.PI * 2 - Math.PI / 2;
    const aMid = ((i + 0.5) / lobes) * Math.PI * 2 - Math.PI / 2;
    const a2 = ((i + 1) / lobes) * Math.PI * 2 - Math.PI / 2;
    const x1 = (cx + rInner * Math.cos(a1)).toFixed(2);
    const y1 = (cy + rInner * Math.sin(a1)).toFixed(2);
    const xc = (cx + rOuter * Math.cos(aMid)).toFixed(2);
    const yc = (cy + rOuter * Math.sin(aMid)).toFixed(2);
    const x2 = (cx + rInner * Math.cos(a2)).toFixed(2);
    const y2 = (cy + rInner * Math.sin(a2)).toFixed(2);
    d += (i === 0 ? `M ${x1} ${y1} ` : '') + `Q ${xc} ${yc} ${x2} ${y2} `;
  }
  return `${d}Z`;
})();

function _xcalCookieSvg(labelText) {
  return `<span class="xcal-today-pill inline-flex items-center justify-center w-6 h-6 rounded-lg bg-[#3E5247] text-[#FFF9F6] text-xs font-bold tabular-nums">${_calEsc(labelText)}</span>`;
}

function _initXCalAppleChrome() {
  const shell = document.getElementById('xcalShell');
  if (!shell) return;

  // Permanently remove item count badge (e.g. "113 items")
  document.getElementById('calCountsSummary')?.remove();

  // Ensure Year view grid container exists inside .xcal-grid-surface
  const gridSurface = shell.querySelector('.xcal-grid-surface');
  if (gridSurface && !document.getElementById('unifiedCalendarYearGrid')) {
    const yg = document.createElement('div');
    yg.id = 'unifiedCalendarYearGrid';
    yg.className = 'calendar-locked-scroll hidden flex-1 min-h-0 overflow-y-auto xcal-scroll-pad';
    const monthGrid = document.getElementById('unifiedCalendarGrid');
    if (monthGrid && monthGrid.parentElement === gridSurface) {
      monthGrid.insertAdjacentElement('afterend', yg);
    } else {
      gridSurface.appendChild(yg);
    }
  }

  if (shell.dataset.xcalAppleInit === '1') return;
  shell.dataset.xcalAppleInit = '1';

  const topbar = shell.querySelector('.xcal-topbar');
  const rightSlot = topbar ? topbar.lastElementChild : null;
  if (topbar) {
    topbar.classList.add('flex-wrap', 'gap-y-2');
    const leftGroup = topbar.firstElementChild;
    if (leftGroup) leftGroup.classList.add('shrink-0');
  }
  const views5 = [
    { id: 'day', label: 'Day' },
    { id: 'week', label: 'Week' },
    { id: 'month', label: 'Month' },
    { id: 'year', label: 'Year' },
    { id: 'schedule', label: 'Schedule' },
  ];
  let seg = document.getElementById('xcalTopSegmentedNav');
  if (seg) {
    seg.innerHTML = views5.map((v) => `<button type="button" data-xcal-view="${v.id}" onclick="setCalendarViewMode('${v.id}')" class="apple-seg-btn px-2.5 py-1 rounded-lg text-[11px] font-semibold whitespace-nowrap shrink-0 cursor-pointer">${v.label}</button>`).join('');
  } else if (topbar && rightSlot) {
    rightSlot.classList.add('flex-wrap', 'justify-end', 'max-w-full');
    rightSlot.classList.remove('shrink-0');
    const searchWrapEl = document.getElementById('xcalSearchWrap');
    const searchFieldEl = document.getElementById('xcalSearchFieldWrap');
    if (searchWrapEl) searchWrapEl.classList.add('max-w-full');
    if (searchFieldEl) {
      searchFieldEl.classList.remove('w-[180px]');
      searchFieldEl.classList.add('w-[140px]', 'sm:w-[240px]', 'max-w-[52vw]');
    }
    seg = document.createElement('div');
    seg.id = 'xcalTopSegmentedNav';
    seg.className = 'apple-segmented hidden md:inline-flex items-center gap-0.5 p-1 rounded-xl bg-[#F2E4DC] dark:bg-white/[0.06] border border-[#BABDB2]/70 dark:border-white/[0.1] max-w-full overflow-x-auto shrink-0';
    seg.setAttribute('role', 'tablist');
    seg.innerHTML = views5.map((v) => `<button type="button" data-xcal-view="${v.id}" onclick="setCalendarViewMode('${v.id}')" class="apple-seg-btn px-2.5 py-1 rounded-lg text-[11px] font-semibold whitespace-nowrap shrink-0 cursor-pointer">${v.label}</button>`).join('');
    topbar.insertBefore(seg, rightSlot);

    // Compact mobile view switcher inside topbar so bottom dock is retired everywhere
    if (!document.getElementById('xcalMobileViewSelect')) {
      const mSel = document.createElement('select');
      mSel.id = 'xcalMobileViewSelect';
      mSel.setAttribute('aria-label', 'Calendar view mode');
      mSel.className = 'md:hidden h-8 px-2.5 rounded-full bg-[#F2E4DC]/80 dark:bg-white/[0.08] border border-[#BABDB2]/60 dark:border-white/[0.12] text-[11px] font-semibold text-[#352116] dark:text-[#F4F5F3] outline-none cursor-pointer shrink-0';
      mSel.innerHTML = views5.map((v) => `<option value="${v.id}">${v.label}</option>`).join('');
      mSel.value = _normalizeXCalView(calState.viewMode);
      mSel.onchange = (ev) => setCalendarViewMode(ev.target.value);
      rightSlot.insertBefore(mSel, rightSlot.firstChild);
    }

    if (!topbar.querySelector('button[onclick*="openCalendarEventModal"]')) {
      const addBtn = document.createElement('button');
      addBtn.type = 'button';
      addBtn.setAttribute('onclick', 'openCalendarEventModal(calState.selectedDate)');
      addBtn.className = 'w-8 h-8 rounded-full inline-flex items-center justify-center bg-[#3E5247] text-[#FFF9F6] hover:bg-[#2F4037] transition cursor-pointer shrink-0';
      addBtn.title = 'Create event (+)';
      addBtn.innerHTML = '<i data-lucide="plus" class="w-4 h-4"></i>';
      rightSlot.appendChild(addBtn);
    }
  }
  const existingMobileSel = document.getElementById('xcalMobileViewSelect');
  if (existingMobileSel) {
    existingMobileSel.innerHTML = views5.map((v) => `<option value="${v.id}">${v.label}</option>`).join('');
    existingMobileSel.value = _normalizeXCalView(calState.viewMode);
  }

  // Upgrade Today cookie button to clear "Today" pill
  const todayBtn = document.getElementById('xcalTodayCookieBtn');
  const todayBadge = document.getElementById('xcalTodayCookieBadge');
  if (todayBtn) {
    todayBtn.className = 'h-8 px-2.5 rounded-full bg-[#F2E4DC]/80 dark:bg-white/[0.08] hover:bg-[#F2E4DC] dark:hover:bg-white/[0.14] text-xs font-semibold text-[#352116] dark:text-[#F4F5F3] inline-flex items-center justify-center cursor-pointer transition shrink-0';
  }
  if (todayBadge) {
    todayBadge.className = 'leading-none';
    todayBadge.textContent = 'Today';
  }

  // Polish search clear button & results chrome
  const searchClear = document.getElementById('xcalSearchClearBtn');
  if (searchClear && searchClear.textContent.trim() === '✕') {
    searchClear.innerHTML = '<i data-lucide="x" class="w-3.5 h-3.5"></i>';
  }
  const searchRes = document.getElementById('xcalSearchResults');
  if (searchRes) {
    searchRes.classList.add('material-chrome');
  }

  // Re-sync concise vs full month title when shell width changes (e.g. AI drawer open/close)
  if (typeof ResizeObserver !== 'undefined' && !shell._xcalResizeObs) {
    let rafId = 0;
    let lastNarrow = null;
    shell._xcalResizeObs = new ResizeObserver((entries) => {
      const w = entries && entries[0] ? entries[0].contentRect.width : shell.clientWidth;
      const isNarrow = w > 0 && w < 880;
      if (lastNarrow === isNarrow) return;
      lastNarrow = isNarrow;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => _syncXCalHeaderTitle());
    });
    shell._xcalResizeObs.observe(shell);
  }

  // Retire floating bottom dock across all viewports (no mobile overlap)
  const dock = shell.querySelector('.xcal-bottom-dock');
  if (dock) dock.classList.add('hidden');
  const grid = document.getElementById('unifiedCalendarGrid');
  if (grid) grid.style.marginBottom = '8px';
}

function _syncXCalHeaderTitle() {
  const titleEl = document.getElementById('calMonthTitle');
  if (!titleEl || !calState.month) return;
  const [year, month] = calState.month.split('-').map(Number);
  const dtMonth = new Date(year, month - 1, 1);
  const shell = document.getElementById('xcalShell');
  const shellW = shell ? shell.clientWidth : window.innerWidth;
  const drawerOpen = !document.getElementById('aiChatDrawer')?.classList.contains('hidden');
  const concise = window.innerWidth < 640 || drawerOpen || (shellW > 0 && shellW < 880);
  const monthFmt = concise ? 'short' : 'long';

  let headerText = dtMonth.toLocaleDateString('en-US', { month: monthFmt, year: 'numeric' });
  if (calState.viewMode === 'year') {
    headerText = String(year);
  } else if (calState.viewMode === 'day') {
    const [dy, dm, dd] = (calState.selectedDate || calState.today).split('-').map(Number);
    headerText = new Date(dy, (dm || 1) - 1, dd || 1).toLocaleDateString('en-US', { month: monthFmt, day: 'numeric', year: 'numeric' });
  }
  titleEl.textContent = headerText;
  titleEl.className = 'text-base sm:text-xl font-bold text-[#352116] dark:text-[#F4F5F3] tracking-tight whitespace-nowrap';
}

function _xcalMonthBannerSvg(year, month) {
  const palettes = [
    { sky1: '#B8DED7', sky2: '#88C5BD', hill1: '#3F7D74', hill2: '#235952', text: '#163832', win: '#FFF3B0' },
    { sky1: '#D5E7DC', sky2: '#A3CAB5', hill1: '#4D7D63', hill2: '#2E5942', text: '#1A3628', win: '#FFE8A3' },
    { sky1: '#CFE6C9', sky2: '#9EC899', hill1: '#4B7D48', hill2: '#2F5B2D', text: '#1A3519', win: '#FFF5BA' },
    { sky1: '#FCE2CF', sky2: '#F3BFA0', hill1: '#B06A4A', hill2: '#7D422B', text: '#422014', win: '#FFF4CC' },
    { sky1: '#D4EAE1', sky2: '#98CEB8', hill1: '#3E7A62', hill2: '#255240', text: '#153226', win: '#FFF2B2' },
    { sky1: '#CBE3F4', sky2: '#8EC1E6', hill1: '#366E98', hill2: '#1F4B6E', text: '#102C42', win: '#FFEFA8' },
    { sky1: '#FBE6C2', sky2: '#F1C27D', hill1: '#AD7234', hill2: '#784A1A', text: '#3E2308', win: '#FFF8D6' },
    { sky1: '#F5DFC6', sky2: '#E4B382', hill1: '#9C5E31', hill2: '#6B3B19', text: '#381B08', win: '#FFF3BA' },
    { sky1: '#E6DEC8', sky2: '#C7B88E', hill1: '#726A45', hill2: '#4B452A', text: '#282414', win: '#FFF1AA' },
    { sky1: '#F4D4C3', sky2: '#DF9B7B', hill1: '#9E4D31', hill2: '#6B2E1A', text: '#3B160B', win: '#FFEAB0' },
    { sky1: '#DCE1E6', sky2: '#B1BCC7', hill1: '#536270', hill2: '#35424F', text: '#1A232B', win: '#FFE59E' },
    { sky1: '#BDDCD7', sky2: '#86BCB4', hill1: '#346962', hill2: '#1E4641', text: '#122C29', win: '#FFEFA8' }
  ];
  const p = palettes[((Number(month) || 1) - 1) % 12];
  return `
    <svg viewBox="0 0 900 180" preserveAspectRatio="xMidYMid slice" class="absolute inset-0 w-full h-full" aria-hidden="true">
      <defs>
        <linearGradient id="xcalSky_${month}" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${p.sky1}" />
          <stop offset="100%" stop-color="${p.sky2}" />
        </linearGradient>
      </defs>
      <rect width="900" height="180" fill="url(#xcalSky_${month})" />
      <circle cx="760" cy="48" r="22" fill="#FFFDF5" opacity="0.72" />
      <circle cx="640" cy="36" r="2" fill="#FFFFFF" opacity="0.8" />
      <circle cx="690" cy="24" r="1.5" fill="#FFFFFF" opacity="0.7" />
      <circle cx="520" cy="30" r="1.8" fill="#FFFFFF" opacity="0.65" />
      <path d="M0 132 Q150 96 310 124 T620 118 T900 130 L900 180 L0 180 Z" fill="${p.hill1}" opacity="0.85" />
      <rect x="40" y="106" width="44" height="74" rx="2" fill="${p.hill2}" />
      <rect x="92" y="92" width="54" height="88" rx="2" fill="${p.hill1}" />
      <rect x="165" y="114" width="48" height="66" rx="2" fill="${p.hill2}" />
      <rect x="255" y="98" width="60" height="82" rx="2" fill="${p.hill2}" />
      <rect x="348" y="108" width="52" height="72" rx="2" fill="${p.hill1}" />
      <rect x="468" y="88" width="66" height="92" rx="2" fill="${p.hill2}" />
      <rect x="570" y="106" width="58" height="74" rx="2" fill="${p.hill1}" />
      <rect x="665" y="94" width="64" height="86" rx="2" fill="${p.hill2}" />
      <rect x="772" y="110" width="76" height="70" rx="2" fill="${p.hill2}" />
      <rect x="106" y="106" width="8" height="12" rx="1" fill="${p.win}" opacity="0.9" />
      <rect x="122" y="106" width="8" height="12" rx="1" fill="${p.win}" opacity="0.7" />
      <rect x="272" y="112" width="9" height="13" rx="1" fill="${p.win}" opacity="0.85" />
      <rect x="290" y="112" width="9" height="13" rx="1" fill="${p.win}" opacity="0.9" />
      <rect x="484" y="104" width="9" height="14" rx="1" fill="${p.win}" opacity="0.9" />
      <rect x="504" y="104" width="9" height="14" rx="1" fill="${p.win}" opacity="0.75" />
      <rect x="684" y="110" width="10" height="14" rx="1" fill="${p.win}" opacity="0.88" />
      <rect x="794" y="124" width="10" height="12" rx="1" fill="${p.win}" opacity="0.85" />
    </svg>
  `;
}

function closeCalPopovers() {
  document.getElementById('calFeedDropdown')?.classList.add('hidden');
  document.getElementById('calEventPopover')?.classList.add('hidden');
  document.getElementById('xcalSearchResults')?.classList.add('hidden');
}

function toggleCalFeedMenu(force) {
  const menu = document.getElementById('calFeedDropdown');
  if (!menu) return;
  const open = typeof force === 'boolean' ? force : menu.classList.contains('hidden');
  closeCalPopovers();
  if (open) menu.classList.remove('hidden');
}

function toggleXCalMonthDrawer(force) {
  const drawer = document.getElementById('xcalMonthDrawer');
  const chev = document.getElementById('xcalMonthDrawerChevron');
  if (!drawer) return;
  const open = typeof force === 'boolean' ? force : drawer.classList.contains('hidden');
  calState.monthDrawerOpen = open;
  drawer.classList.toggle('hidden', !open);
  if (chev) chev.style.transform = open ? 'rotate(180deg)' : 'rotate(0deg)';
}

function toggleXCalSearch(force) {
  const wrap = document.getElementById('xcalSearchFieldWrap');
  const btn = document.getElementById('xcalSearchToggleBtn');
  const input = document.getElementById('xcalSearchInput');
  const clearBtn = document.getElementById('xcalSearchClearBtn');
  if (!wrap || !btn) return;
  const open = typeof force === 'boolean' ? force : wrap.classList.contains('hidden');
  wrap.classList.toggle('hidden', !open);
  btn.classList.toggle('hidden', open);
  if (clearBtn) clearBtn.classList.toggle('hidden', !open);
  if (open && input) {
    input.focus();
    _renderXCalSearchResults();
  } else {
    clearXCalSearch();
  }
}

function clearXCalSearch() {
  const input = document.getElementById('xcalSearchInput');
  const clearBtn = document.getElementById('xcalSearchClearBtn');
  const results = document.getElementById('xcalSearchResults');
  if (input) input.value = '';
  if (clearBtn) clearBtn.classList.add('hidden');
  if (results) results.classList.add('hidden');
  calState.searchQuery = '';
  if (!document.getElementById('xcalSearchFieldWrap')?.classList.contains('hidden')) {
    document.getElementById('xcalSearchFieldWrap')?.classList.add('hidden');
    document.getElementById('xcalSearchToggleBtn')?.classList.remove('hidden');
  }
  renderUnifiedCalendar();
}

function setXCalSearchQuery(q) {
  calState.searchQuery = String(q || '');
  _renderXCalSearchResults();
  renderUnifiedCalendar();
}

function _renderXCalSearchResults() {
  const box = document.getElementById('xcalSearchResults');
  if (!box) return;
  const q = calState.searchQuery.trim().toLowerCase();
  if (!q) {
    box.classList.add('hidden');
    return;
  }
  const matches = (calState.events || []).filter((ev) => {
    const hay = `${ev.title || ''} ${ev.location || ''} ${ev.subtitle || ''}`.toLowerCase();
    return hay.includes(q);
  }).slice(0, 12);

  if (!matches.length) {
    box.innerHTML = `<div class="text-xs text-[#6F7C6B] py-3 text-center">No events match "${_calEsc(q)}"</div>`;
  } else {
    box.innerHTML = matches.map((ev) => {
      const st = _calBadgeStyle(ev.source);
      return `
        <button type="button" data-xcal-ev-id="${_calEsc(ev.id)}" data-xcal-ev-date="${_calEsc(ev.date)}" onclick="jumpToSearchResult(this.dataset.xcalEvId, this.dataset.xcalEvDate, event)" class="w-full text-left px-2.5 py-2 rounded-xl hover:bg-[#F2E4DC]/70 flex items-center justify-between gap-2 cursor-pointer transition">
          <div class="min-w-0">
            <div class="text-xs font-semibold text-[#352116] truncate">${_calEsc(ev.title)}</div>
            <div class="text-[11px] text-[#6F7C6B] truncate tabular-nums">${_calEsc(_calFormatPrettyDate(ev.date))}${ev.time ? ' · ' + _calEsc(ev.time) : ''}</div>
          </div>
          <span class="apple-badge-calm ${st.buiChip} shrink-0">${_calEsc(st.tag)}</span>
        </button>
      `;
    }).join('');
  }
  box.classList.remove('hidden');
}

function _calCssEsc(val) {
  const s = String(val ?? '');
  if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') return CSS.escape(s);
  return s.replace(/["\\]/g, '\\$&');
}

function jumpToSearchResult(evId, dateIso, mouseEvent) {
  if (mouseEvent && typeof mouseEvent.stopPropagation === 'function') mouseEvent.stopPropagation();
  document.getElementById('xcalSearchResults')?.classList.add('hidden');
  const safeSel = `[data-xcal-ev-id="${_calCssEsc(evId)}"]`;
  if (dateIso) {
    calState.selectedDate = dateIso;
    calState.highlightedDate = dateIso;
    const targetMonth = dateIso.slice(0, 7);
    if (targetMonth !== calState.month) {
      loadCalendarMonth(targetMonth).then(() => {
        const el = document.querySelector(safeSel) || document.getElementById('xcalTodayCookieBtn');
        openCalEventPopover(evId, el);
      });
      return;
    }
    renderUnifiedCalendar();
    setTimeout(() => { calState.highlightedDate = null; }, 1400);
  }
  const el = document.querySelector(safeSel) || document.getElementById('xcalTodayCookieBtn');
  openCalEventPopover(evId, el);
}

function closeCalEventPopover() {
  document.getElementById('calEventPopover')?.classList.add('hidden');
}

function openCalEventPopover(evId, anchorEl, mouseEvent) {
  if (mouseEvent && typeof mouseEvent.stopPropagation === 'function') {
    mouseEvent.stopPropagation();
  }
  const ev = _calEventLookup(evId);
  const pop = document.getElementById('calEventPopover');
  if (!ev || !pop) return;

  // Measure rect BEFORE mutating selection classes so DOM is never torn down mid-click
  const rect = anchorEl ? anchorEl.getBoundingClientRect() : null;
  if (ev.date && ev.date !== calState.selectedDate) {
    calState.selectedDate = ev.date;
    document.querySelectorAll('.xcal-month-cell.is-selected').forEach((c) => c.classList.remove('is-selected'));
    document.querySelectorAll(`.xcal-month-cell[data-date-iso="${ev.date}"]`).forEach((c) => c.classList.add('is-selected'));
  }
  document.getElementById('calFeedDropdown')?.classList.add('hidden');
  document.getElementById('xcalSearchResults')?.classList.add('hidden');

  const st = _calBadgeStyle(ev.source);
  const fullText = `${ev.location || ''} ${ev.subtitle || ''}`;
  const urlMatch = fullText.match(/https?:\/\/[^\s"'<>]+/i);
  const joinUrl = urlMatch ? urlMatch[0] : '';
  const isMeet = /meet\.google\.com/i.test(joinUrl);
  const meetCode = isMeet ? (joinUrl.split('/').pop() || '').split('?')[0] : '';

  const meetRow = joinUrl ? `
    <div class="py-2 flex items-center justify-between gap-2">
      <div class="flex items-center gap-2 min-w-0">
        <i data-lucide="video" class="w-3.5 h-3.5 text-[#3E5247] shrink-0"></i>
        <span class="text-xs font-semibold text-[#352116] truncate">${isMeet ? 'Google Meet' : 'Meeting link'}</span>
        ${meetCode ? `<span class="text-[11px] font-mono text-[#6F7C6B] truncate">${_calEsc(meetCode)}</span>` : ''}
      </div>
      <a href="${_calEsc(joinUrl)}" target="_blank" rel="noopener noreferrer" class="px-2.5 py-1 rounded-lg bg-[#3E5247] hover:bg-[#2F4037] text-[#FFF9F6] text-[11px] font-semibold transition shrink-0">Join</a>
    </div>
  ` : '';

  const gcalActions = ev.source === 'gcal' ? `
    <div class="flex items-center justify-end gap-2 pt-2">
      <button type="button" data-xcal-ev-id="${_calEsc(ev.id)}" onclick="closeCalEventPopover(); openEditCalendarEvent(this.dataset.xcalEvId)" class="px-2.5 py-1 rounded-lg bg-[#F2E4DC]/70 hover:bg-[#F2E4DC] text-[11px] font-semibold text-[#352116] cursor-pointer">Edit</button>
      <button type="button" data-xcal-ev-id="${_calEsc(ev.id)}" onclick="closeCalEventPopover(); deleteCalendarEvent(this.dataset.xcalEvId)" class="px-2.5 py-1 rounded-lg bg-[#FCEEED] hover:opacity-90 text-[11px] font-semibold text-[#C25E3A] cursor-pointer">Delete</button>
    </div>
  ` : '';

  pop.classList.add('material-chrome');
  pop.innerHTML = `
    <div class="divide-y divide-[#BABDB2]/35 text-xs">
      <div class="pb-2.5 flex items-start justify-between gap-2">
        <div class="min-w-0">
          <div class="text-sm font-bold text-[#352116] leading-snug break-words">${_calEsc(ev.title)}</div>
          <div class="text-[11px] text-[#6F7C6B] mt-0.5 tabular-nums">${_calEsc(_calFormatPrettyDate(ev.date))}</div>
        </div>
        <button type="button" onclick="closeCalEventPopover()" aria-label="Close" class="w-6 h-6 rounded-full flex items-center justify-center text-[#6F7C6B] hover:text-[#352116] hover:bg-[#F2E4DC]/70 cursor-pointer shrink-0">
          <i data-lucide="x" class="w-3.5 h-3.5"></i>
        </button>
      </div>
      ${meetRow}
      <div class="py-2 flex items-center justify-between gap-2">
        <div class="flex items-center gap-2 min-w-0 text-[#352116]">
          <i data-lucide="clock" class="w-3.5 h-3.5 text-[#6F7C6B] shrink-0"></i>
          <span class="truncate tabular-nums font-medium">${_calEsc(ev.time || 'All day')}</span>
        </div>
        <span class="apple-badge-calm ${st.buiChip} shrink-0">${_calEsc(st.tag)}</span>
      </div>
      ${ev.location ? `
        <div class="py-2 flex items-center gap-2 text-[#352116]">
          <i data-lucide="map-pin" class="w-3.5 h-3.5 text-[#6F7C6B] shrink-0"></i>
          <span class="truncate font-medium">${_calEsc(ev.location)}</span>
        </div>` : ''}
      ${ev.subtitle ? `
        <div class="py-2 text-[#6F7C6B] leading-relaxed break-words max-h-28 overflow-y-auto">${_calEsc(ev.subtitle)}</div>` : ''}
      ${gcalActions}
    </div>
  `;

  pop.classList.remove('hidden');
  if (window.lucide) window.lucide.createIcons({ root: pop });

  if (window.innerWidth >= 640 && rect) {
    const popRect = pop.getBoundingClientRect();
    const popW = popRect.width || 302;
    const popH = popRect.height || 260;
    let left = rect.right + 10;
    if (left + popW > window.innerWidth - 12) {
      left = Math.max(12, rect.left - popW - 10);
    }
    let top = rect.top - 16;
    if (top + popH > window.innerHeight - 12) {
      top = Math.max(12, window.innerHeight - popH - 12);
    }
    if (top < 12) top = 12;
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  } else {
    pop.style.left = '';
    pop.style.top = '';
  }
}

document.addEventListener('pointerdown', (e) => {
  const t = e.target;
  const pop = document.getElementById('calEventPopover');
  if (pop && !pop.classList.contains('hidden') && !pop.contains(t) && !t.closest('.bui-cal-chip') && !t.closest('.xcal-timed-event') && !t.closest('.xcal-schedule-card') && !t.closest('[data-cal-more]')) {
    pop.classList.add('hidden');
  }
  const feedWrap = document.getElementById('calFeedMenuWrap');
  if (feedWrap && !feedWrap.contains(t)) {
    document.getElementById('calFeedDropdown')?.classList.add('hidden');
  }
  const searchWrap = document.getElementById('xcalSearchWrap');
  if (searchWrap && !searchWrap.contains(t)) {
    document.getElementById('xcalSearchResults')?.classList.add('hidden');
  }
});

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') closeCalPopovers();
  const calSec = document.getElementById('section-calendar');
  const isCalMode = typeof lifeState === 'undefined' || !lifeState.unifiedCalSection || lifeState.unifiedCalSection === 'calendar';
  if (calSec && !calSec.classList.contains('hidden') && isCalMode) {
    const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : '';
    if (tag !== 'input' && tag !== 'textarea' && tag !== 'select' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const k = e.key.toLowerCase();
      if (k === 's') setCalendarViewMode('schedule');
      else if (k === 'd') setCalendarViewMode('day');
      else if (k === 'w') setCalendarViewMode('week');
      else if (k === 'm') setCalendarViewMode('month');
      else if (k === 'y') setCalendarViewMode('year');
      else if (k === 't') goCalendarToday();
      else if (k === '/') {
        e.preventDefault();
        toggleXCalSearch(true);
      }
    }
  }
});

let _calLoadSeq = 0;

async function loadCalendarMonth(monthOverride) {
  closeCalPopovers();
  if (monthOverride) calState.month = monthOverride;
  const reqSeq = ++_calLoadSeq;
  const grid = document.getElementById('unifiedCalendarGrid');
  if (grid && !calState.events.length) {
    grid.innerHTML = Array.from({ length: 14 }).map(() => '<div class="h-14 rounded-xl skeleton"></div>').join('');
  }
  try {
    const res = await fetch(`/api/calendar/month?month=${encodeURIComponent(calState.month)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (reqSeq !== _calLoadSeq) return;
    calState.month = data.month || calState.month;
    calState.today = data.today || calState.today;
    calState.events = data.events || [];
    calState.holidays = data.holidays || [];
    calState.counts = data.counts || {};
    calState.googleConnected = Boolean(data.google_connected);
    calState.googleError = data.google_error || '';
    calState.lastSync = data.last_sync || '';
    if (!calState.selectedDate.startsWith(calState.month)) {
      calState.selectedDate = calState.today.startsWith(calState.month) ? calState.today : `${calState.month}-01`;
    }
    renderUnifiedCalendar();
  } catch (e) {
    console.warn('[Calendar] Load error:', e);
    if (grid && typeof window.renderErrorRetry === 'function') {
      grid.innerHTML = '<div class="col-span-7" id="calRetrySlot"></div>';
      window.renderErrorRetry('calRetrySlot', 'Failed to load calendar events.', () => loadCalendarMonth(monthOverride));
    }
  }
}

function changeCalendarMonth(delta) {
  const [y, m] = calState.month.split('-').map(Number);
  const dt = new Date(y, (m - 1) + delta, 1);
  const nextMonth = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}`;
  loadCalendarMonth(nextMonth);
}

function changeCalendarStep(delta) {
  if (calState.viewMode === 'year') {
    changeCalendarMonth(delta * 12);
    return;
  }
  if (calState.viewMode === 'day' || calState.viewMode === 'week') {
    const stepDays = calState.viewMode === 'day' ? delta : delta * 7;
    const anchor = calState.selectedDate || calState.today;
    const [y, m, d] = anchor.split('-').map(Number);
    const dt = new Date(y, (m || 1) - 1, (d || 1) + stepDays);
    const nextIso = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
    calState.selectedDate = nextIso;
    const nextMonth = nextIso.slice(0, 7);
    if (nextMonth !== calState.month) {
      loadCalendarMonth(nextMonth);
    } else {
      renderUnifiedCalendar();
    }
    return;
  }
  changeCalendarMonth(delta);
}

function openCalendarDayView(dateIso, ev) {
  if (ev && typeof ev.stopPropagation === 'function') ev.stopPropagation();
  closeCalPopovers();
  calState.selectedDate = dateIso;
  calState.viewMode = 'day';
  try { localStorage.setItem('lh_xcal_view_mode', 'day'); } catch (_) {}
  _syncCalViewModeUI();
  const targetMonth = String(dateIso || '').slice(0, 7);
  if (targetMonth && targetMonth !== calState.month) {
    loadCalendarMonth(targetMonth);
  } else {
    renderUnifiedCalendar();
  }
}

function openCalDayMorePopover(dateIso, anchorEl, mouseEvent) {
  if (mouseEvent && typeof mouseEvent.stopPropagation === 'function') {
    mouseEvent.stopPropagation();
  }
  const pop = document.getElementById('calEventPopover');
  if (!pop) return;
  closeCalPopovers();

  const filtered = _getXCalFilteredEvents();
  const dayEvents = filtered.filter(ev => ev.date === dateIso);
  const dayHolidays = (calState.holidays || []).filter(h => h.date === dateIso);

  const holHtml = dayHolidays.map(h => `
    <div class="px-2.5 py-1.5 rounded-lg bg-[#007F73]/12 text-[#00574F] dark:bg-[#639278]/20 dark:text-[#A7D7B8] text-xs font-semibold">${_calEsc(h.name)}</div>
  `).join('');

  const evsHtml = dayEvents.map(ev => {
    const st = _calBadgeStyle(ev.source);
    const rawShortT = _calShortTime(ev.time);
    const shortT = rawShortT === '00:00' ? '' : rawShortT;
    return `
      <button type="button" data-xcal-ev-id="${_calEsc(ev.id)}" onclick="openCalEventPopover(this.dataset.xcalEvId, this, event)" class="w-full text-left bui-cal-chip ${st.buiChip} py-1.5 px-2.5 cursor-pointer" title="${_calEsc(ev.title)}">
        <span class="truncate font-semibold">${_calEsc(ev.title)}</span>
        ${shortT ? `<span class="bui-cal-chip-time tabular-nums">${_calEsc(shortT)}</span>` : ''}
      </button>
    `;
  }).join('');

  pop.classList.add('material-chrome');
  pop.innerHTML = `
    <div class="flex flex-col gap-2">
      <div class="flex items-center justify-between gap-2 pb-1.5 border-b border-[#BABDB2]/40">
        <button type="button" onclick="openCalendarDayView('${dateIso}', event)" class="text-xs font-bold text-[#352116] hover:text-[#3E5247] cursor-pointer tabular-nums">${_calEsc(_calFormatPrettyDate(dateIso))}</button>
        <div class="flex items-center gap-1.5">
          <button type="button" onclick="closeCalEventPopover(); openCalendarEventModal('${dateIso}')" class="text-[11px] font-semibold text-[#3E5247] hover:underline px-1.5 cursor-pointer">+ Add</button>
          <button type="button" onclick="closeCalEventPopover()" aria-label="Close" class="w-6 h-6 rounded-full flex items-center justify-center text-[#6F7C6B] hover:text-[#352116] hover:bg-[#F2E4DC]/70 cursor-pointer"><i data-lucide="x" class="w-3.5 h-3.5"></i></button>
        </div>
      </div>
      <div class="flex flex-col gap-1.5 max-h-64 overflow-y-auto pr-0.5">
        ${holHtml}
        ${evsHtml || '<div class="text-xs text-[#6F7C6B] py-2 text-center">No events</div>'}
      </div>
    </div>
  `;
  pop.classList.remove('hidden');
  if (window.lucide) window.lucide.createIcons({ root: pop });

  const rect = anchorEl ? anchorEl.getBoundingClientRect() : null;
  if (window.innerWidth >= 640 && rect) {
    const popW = pop.getBoundingClientRect().width || 302;
    const popH = pop.getBoundingClientRect().height || 260;
    let left = rect.left;
    if (left + popW > window.innerWidth - 12) left = Math.max(12, window.innerWidth - popW - 12);
    let top = rect.bottom + 6;
    if (top + popH > window.innerHeight - 12) top = Math.max(12, rect.top - popH - 6);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }
}

function goCalendarToday() {
  const m = calState.today.slice(0, 7);
  calState.selectedDate = calState.today;
  calState.highlightedDate = calState.today;
  loadCalendarMonth(m);
  setTimeout(() => { calState.highlightedDate = null; }, 1500);
}

function setCalendarFilter(f) {
  calState.filter = f;
  ['all', 'gcal', 'task', 'subscription', 'birthday'].forEach(key => {
    const btn = document.getElementById(`calFilter_${key}`);
    if (!btn) return;
    if (key === f) {
      btn.className = 'w-full flex items-center justify-between px-2 py-1.5 rounded-xl text-xs font-bold bg-[#EAE8E2] dark:bg-white/[0.12] text-[#352116] dark:text-[#F4F5F3] transition cursor-pointer';
    } else {
      btn.className = 'w-full flex items-center justify-between px-2 py-1.5 rounded-xl text-xs font-semibold hover:bg-[#EAE8E2] dark:hover:bg-white/[0.08] text-[#352116] dark:text-[#F4F5F3] transition cursor-pointer';
    }
  });
  const dot = document.getElementById('calFeedActiveDot');
  if (dot) dot.classList.toggle('hidden', f === 'all');
  toggleCalFeedMenu(false);
  renderUnifiedCalendar();
}

function selectCalendarDay(dateIso) {
  closeCalPopovers();
  calState.selectedDate = dateIso;
  const targetMonth = String(dateIso || '').slice(0, 7);
  if (targetMonth && targetMonth !== calState.month) {
    loadCalendarMonth(targetMonth);
    return;
  }
  renderUnifiedCalendar();
}

function _calBadgeStyle(source) {
  if (source === 'gcal') return { chip: 'bg-[#DBEAFE] text-[#1E40AF] border-transparent', buiChip: 'bui-chip-blue', accent: '#2563EB', tag: 'Google' };
  if (source === 'subscription') return { chip: 'bg-[#FCE7F3] text-[#9D174D] border-transparent', buiChip: 'bui-chip-pink', accent: '#DB2777', tag: 'Sub' };
  if (source === 'birthday') return { chip: 'bg-[#ECFCCB] text-[#3F6212] border-transparent', buiChip: 'bui-chip-lime', accent: '#65A30D', tag: 'Birthday' };
  return { chip: 'bg-[#F3E8FF] text-[#6B21A8] border-transparent', buiChip: 'bui-chip-purple', accent: '#7C3AED', tag: 'Task' };
}

function _getXCalFilteredEvents() {
  let list = calState.filter === 'all'
    ? (calState.events || [])
    : (calState.events || []).filter(e => e.source === calState.filter);
  const q = (calState.searchQuery || '').trim().toLowerCase();
  if (q) {
    list = list.filter((ev) => `${ev.title || ''} ${ev.location || ''} ${ev.subtitle || ''}`.toLowerCase().includes(q));
  }
  return list;
}

function _xcalParseTimeMinutes(timeStr) {
  const s = String(timeStr || '').trim();
  if (!s || /^all day$/i.test(s)) return null;
  const rangeMatch = s.match(/(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})/);
  if (rangeMatch) {
    const sm = Number(rangeMatch[1]) * 60 + Number(rangeMatch[2]);
    let em = Number(rangeMatch[3]) * 60 + Number(rangeMatch[4]);
    if (em <= sm) em = Math.min(1440, sm + 45);
    // Treat full-day spans (e.g. 00:00 - 23:59 or >=23h) as all-day banner events
    if (em - sm >= 23 * 60 || (sm === 0 && em >= 1438)) return null;
    return { startMin: Math.max(0, Math.min(1439, sm)), endMin: Math.max(15, Math.min(1440, em)) };
  }
  const singleMatch = s.match(/^(\d{1,2}):(\d{2})/);
  if (singleMatch) {
    const sm = Number(singleMatch[1]) * 60 + Number(singleMatch[2]);
    return { startMin: Math.max(0, Math.min(1439, sm)), endMin: Math.min(1440, sm + 60) };
  }
  return null;
}

/**
 * Port of XCalendar EventLayout.kt greedy interval column packing.
 */
function _xcalLayoutDayEvents(dayEvents, startHour = 0, endHour = 23) {
  const lower = startHour * 60;
  const upper = (endHour + 1) * 60;
  const intervals = [];
  (dayEvents || []).forEach((ev) => {
    const parsed = _xcalParseTimeMinutes(ev.time);
    if (!parsed) return;
    const clippedStart = Math.max(lower, parsed.startMin);
    const clippedEnd = Math.min(upper, 1440, Math.max(parsed.endMin, clippedStart + 25));
    if (clippedEnd > clippedStart) {
      intervals.push({ event: ev, startMinute: clippedStart, endMinute: clippedEnd, column: 0, columnCount: 1 });
    }
  });
  intervals.sort((a, b) => (a.startMinute - b.startMinute) || (b.endMinute - a.endMinute));

  const result = [];
  let cluster = [];
  let columnEnds = [];
  let clusterEnd = -Infinity;

  const flush = () => {
    if (!cluster.length) return;
    const colCount = Math.max(1, columnEnds.length);
    cluster.forEach((item) => result.push({ ...item, columnCount: colCount }));
    cluster = [];
    columnEnds = [];
  };

  for (const interval of intervals) {
    if (interval.startMinute >= clusterEnd) flush();
    const freeCol = columnEnds.findIndex((endMin) => endMin <= interval.startMinute);
    const col = freeCol < 0 ? columnEnds.length : freeCol;
    if (freeCol < 0) columnEnds.push(interval.endMinute);
    else columnEnds[col] = interval.endMinute;
    cluster.push({ ...interval, column: col });
    clusterEnd = Math.max(clusterEnd, interval.endMinute);
  }
  flush();
  return result;
}

function renderUnifiedCalendar() {
  _initXCalAppleChrome();
  const [year, month] = calState.month.split('-').map(Number);
  _syncXCalHeaderTitle();

  const todayCookieEl = document.getElementById('xcalTodayCookieBadge');
  if (todayCookieEl) {
    todayCookieEl.className = 'leading-none';
    todayCookieEl.textContent = 'Today';
  }
  _syncCalViewModeUI();

  const gBadge = document.getElementById('calGoogleStatusBadge');
  if (gBadge) {
    if (calState.googleConnected) {
      gBadge.textContent = calState.lastSync ? `Synced • ${calState.lastSync}` : 'Google Synced';
    } else {
      gBadge.textContent = calState.lastSync ? `Local (${calState.lastSync})` : 'Sync Google';
    }
  }

  const c = calState.counts || {};
  const allCnt = (c.gcal || 0) + (c.task || 0) + (c.subscription || 0) + (c.birthday || 0);
  const countMap = { all: allCnt, gcal: c.gcal || 0, task: c.task || 0, subscription: c.subscription || 0, birthday: c.birthday || 0 };
  Object.entries(countMap).forEach(([k, val]) => {
    const el = document.querySelector(`[data-cal-count="${k}"]`);
    if (el) el.textContent = String(val);
  });

  const filtered = _getXCalFilteredEvents();
  document.getElementById('calCountsSummary')?.remove();
  const byDate = {};
  filtered.forEach(ev => {
    if (!byDate[ev.date]) byDate[ev.date] = [];
    byDate[ev.date].push(ev);
  });

  const holidaysByDate = {};
  (calState.holidays || []).forEach(h => {
    if (!holidaysByDate[h.date]) holidaysByDate[h.date] = [];
    holidaysByDate[h.date].push(h);
  });

  renderCalSidebarMiniCalendar(year, month, byDate, holidaysByDate);

  const grid = document.getElementById('unifiedCalendarGrid');
  const monthHdr = document.getElementById('calMonthHeaderRow');
  const schedGrid = document.getElementById('unifiedCalendarScheduleGrid');
  const dayGrid = document.getElementById('unifiedCalendarDayGrid');
  const weekGrid = document.getElementById('unifiedCalendarWeekGrid');
  const yearGrid = document.getElementById('unifiedCalendarYearGrid');

  [grid, monthHdr, schedGrid, dayGrid, weekGrid, yearGrid].forEach((el) => el?.classList.add('hidden'));

  const mode = _normalizeXCalView(calState.viewMode);
  if (mode !== calState.viewMode) calState.viewMode = mode;

  let activeViewEl = null;
  if (mode === 'schedule') {
    if (schedGrid) {
      schedGrid.classList.remove('hidden');
      renderXCalScheduleView(schedGrid, year, month, byDate, holidaysByDate);
      activeViewEl = schedGrid;
    }
  } else if (mode === 'day') {
    if (dayGrid) {
      dayGrid.classList.remove('hidden');
      renderXCalTimeColumnsView(dayGrid, 1, filtered, holidaysByDate);
      activeViewEl = dayGrid;
    }
  } else if (mode === 'week') {
    if (weekGrid) {
      weekGrid.classList.remove('hidden');
      renderXCalTimeColumnsView(weekGrid, 7, filtered, holidaysByDate);
      activeViewEl = weekGrid;
    }
  } else if (mode === 'year') {
    if (yearGrid) {
      yearGrid.classList.remove('hidden');
      renderXCalYearView(yearGrid, year, byDate, holidaysByDate);
      activeViewEl = yearGrid;
    }
  } else {
    if (monthHdr) monthHdr.classList.remove('hidden');
    if (grid) {
      grid.classList.remove('hidden');
      renderXCalMonthView(grid, year, month, byDate, holidaysByDate);
      activeViewEl = grid;
    }
  }

  if (activeViewEl && activeViewEl.dataset.xcalLastMode !== mode) {
    activeViewEl.dataset.xcalLastMode = mode;
    activeViewEl.classList.remove('xcal-view-enter');
    void activeViewEl.offsetWidth;
    activeViewEl.classList.add('xcal-view-enter');
  }

  const calSec = document.getElementById('section-calendar');
  if (window.lucide) window.lucide.createIcons({ root: calSec || document.body });
  _scheduleCalSegmentedSync();
}

function renderXCalMonthView(grid, year, month, byDate, holidaysByDate) {
  const firstDay = new Date(year, month - 1, 1);
  const startOffset = (firstDay.getDay() + 6) % 7; // Monday = 0
  const daysInMonth = new Date(year, month, 0).getDate();
  const totalCells = Math.ceil((startOffset + daysInMonth) / 7) * 7;
  const prevMonthLast = new Date(year, month - 1, 0);
  const prevY = prevMonthLast.getFullYear();
  const prevM = prevMonthLast.getMonth() + 1;
  const prevDays = prevMonthLast.getDate();
  const nextDateObj = new Date(year, month, 1);
  const nextY = nextDateObj.getFullYear();
  const nextM = nextDateObj.getMonth() + 1;
  const cells = [];

  for (let i = 0; i < totalCells; i++) {
    let dateIso;
    let dayNum;
    let inMonth;
    if (i < startOffset) {
      dayNum = prevDays - (startOffset - 1 - i);
      dateIso = `${prevY}-${String(prevM).padStart(2, '0')}-${String(dayNum).padStart(2, '0')}`;
      inMonth = false;
    } else if (i < startOffset + daysInMonth) {
      dayNum = i - startOffset + 1;
      dateIso = `${year}-${String(month).padStart(2, '0')}-${String(dayNum).padStart(2, '0')}`;
      inMonth = true;
    } else {
      dayNum = i - (startOffset + daysInMonth) + 1;
      dateIso = `${nextY}-${String(nextM).padStart(2, '0')}-${String(dayNum).padStart(2, '0')}`;
      inMonth = false;
    }

    const isToday = dateIso === calState.today;
    const isSel = dateIso === calState.selectedDate;
    const isFlash = dateIso === calState.highlightedDate;
    const dayEvents = byDate[dateIso] || [];
    const dayHolidays = holidaysByDate[dateIso] || [];
    const isHoliday = dayHolidays.length > 0;
    const holidayTitle = isHoliday ? ` title="${_calEsc(dayHolidays.map(h => h.name).join(' • '))}"` : '';

    const cornerCls = [
      i === 0 ? 'xcal-tl' : '',
      i === 6 ? 'xcal-tr' : '',
      i === totalCells - 7 ? 'xcal-bl' : '',
      i === totalCells - 1 ? 'xcal-br' : ''
    ].filter(Boolean).join(' ');

    const cellCls = [
      'xcal-month-cell',
      cornerCls,
      inMonth ? '' : 'is-muted',
      isHoliday ? 'is-holiday' : '',
      isSel ? 'is-selected' : '',
      isFlash ? 'bui-cal-ring-flash' : '',
    ].filter(Boolean).join(' ');

    const dayBadgeHtml = isToday
      ? `<button type="button" onclick="openCalendarDayView('${dateIso}', event)" class="cursor-pointer hover:scale-105 transition" title="Open Day view">${_xcalCookieSvg(dayNum)}</button>`
      : `<button type="button" onclick="openCalendarDayView('${dateIso}', event)" class="inline-flex items-center justify-center w-6 h-6 rounded-full text-xs font-semibold tabular-nums ${inMonth ? (isHoliday ? 'text-[#007F73] dark:text-[#639278]' : 'text-[#352116] dark:text-[#F4F5F3]') : 'text-[#9BA09B] dark:text-[#6E7470]'} hover:bg-[#EAE8E2] dark:hover:bg-white/[0.08] cursor-pointer transition" title="Open Day view">${dayNum}</button>`;

    const MAX_VISIBLE = isHoliday
      ? (dayEvents.length > 1 ? 1 : dayEvents.length)
      : (dayEvents.length > 3 ? 2 : dayEvents.length);
    const visibleEvents = dayEvents.slice(0, MAX_VISIBLE);
    const hiddenCount = Math.max(0, dayEvents.length - visibleEvents.length);

    const holChip = isHoliday
      ? `<div class="shrink-0 truncate px-1.5 py-[1.5px] rounded-[5px] bg-[#007F73]/12 text-[#00574F] dark:bg-[#639278]/20 dark:text-[#A7D7B8] text-[11px] font-semibold leading-[14px]">${_calEsc(dayHolidays[0].name)}</div>`
      : '';

    const chipsHtml = visibleEvents.map(ev => {
      const st = _calBadgeStyle(ev.source);
      const rawShortT = _calShortTime(ev.time);
      const shortT = rawShortT === '00:00' ? '' : rawShortT;
      return `<button type="button" data-no-ripple="true" data-xcal-ev-id="${_calEsc(ev.id)}" onclick="openCalEventPopover(this.dataset.xcalEvId, this, event)" class="bui-cal-chip shrink-0 px-1 sm:px-1.5 text-[11px] ${st.buiChip}" title="${_calEsc(ev.title)}"><span class="truncate block">${shortT ? `<strong class="hidden sm:inline mr-1 font-semibold tabular-nums">${_calEsc(shortT)}</strong>` : ''}${_calEsc(ev.title)}</span></button>`;
    }).join('');

    const moreHtml = hiddenCount > 0
      ? `<button type="button" data-no-ripple="true" data-cal-more="1" onclick="openCalDayMorePopover('${dateIso}', this, event)" class="shrink-0 text-left px-1.5 py-0 rounded text-[11px] leading-[15px] font-bold text-[#3E5247] dark:text-[#A7D7B8] hover:bg-[#EAE8E2] dark:hover:bg-white/[0.08] transition cursor-pointer">+${hiddenCount} more</button>`
      : '';

    cells.push(`
      <div data-date-iso="${dateIso}" onclick="selectCalendarDay('${dateIso}')"${holidayTitle} class="${cellCls}">
        <div class="flex items-center justify-center shrink-0 mb-0.5">
          ${dayBadgeHtml}
        </div>
        <div class="flex-1 min-h-0 flex flex-col gap-[2px] overflow-hidden">
          ${holChip}
          ${chipsHtml}
          ${moreHtml}
        </div>
      </div>
    `);
  }

  grid.innerHTML = cells.join('');
}

function renderXCalYearView(container, year, byDate, holidaysByDate) {
  const mNames = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const cards = [];

  for (let m = 1; m <= 12; m++) {
    const firstDay = new Date(year, m - 1, 1);
    const startOffset = (firstDay.getDay() + 6) % 7;
    const daysInMonth = new Date(year, m, 0).getDate();
    const ym = `${year}-${String(m).padStart(2, '0')}`;
    const isCurMonth = ym === calState.month;
    let cellsHtml = '';
    for (let i = 0; i < startOffset; i++) {
      cellsHtml += '<span class="h-6"></span>';
    }
    for (let d = 1; d <= daysInMonth; d++) {
      const iso = `${ym}-${String(d).padStart(2, '0')}`;
      const isToday = iso === calState.today;
      const isSel = iso === calState.selectedDate;
      const dayEvs = byDate[iso] || [];
      const dayHols = holidaysByDate[iso] || [];
      const hasEv = dayEvs.length > 0 || dayHols.length > 0;
      const dotColor = dayHols.length > 0 ? '#007F73' : (dayEvs[0] ? _calBadgeStyle(dayEvs[0].source).accent : '#3E5247');
      const cls = isToday
        ? 'bg-[#3E5247] dark:bg-[#639278] text-white dark:text-[#0D1410] font-bold'
        : (isSel
          ? 'ring-1 ring-[#3E5247] dark:ring-[#639278] bg-[#3E5247]/12 dark:bg-[#639278]/20 text-[#352116] dark:text-[#F4F5F3] font-semibold'
          : 'text-[#352116] dark:text-[#F4F5F3] hover:bg-[#EAE8E2] dark:hover:bg-white/[0.08] font-medium');
      cellsHtml += `
        <button type="button" onclick="openCalendarDayView('${iso}', event)" class="relative h-6 w-full rounded-md text-[11px] tabular-nums inline-flex items-center justify-center transition cursor-pointer ${cls}" title="${_calEsc(_calFormatPrettyDate(iso))}">
          <span>${d}</span>
          ${hasEv && !isToday ? `<span class="absolute bottom-0.5 w-1 h-1 rounded-full" style="background-color: ${dotColor}"></span>` : ''}
        </button>
      `;
    }
    cards.push(`
      <div class="rounded-2xl border ${isCurMonth ? 'border-[#3E5247]/50 dark:border-[#639278]/50' : 'border-black/[0.06] dark:border-white/[0.08]'} bg-[#FFFDFB] dark:bg-[#1B1D20] p-3 space-y-2">
        <button type="button" onclick="calState.viewMode='month'; try{localStorage.setItem('lh_xcal_view_mode','month');}catch(_){} loadCalendarMonth('${ym}');" class="text-xs font-bold text-[#352116] dark:text-[#F4F5F3] hover:text-[#3E5247] dark:hover:text-[#A7D7B8] cursor-pointer transition">${mNames[m - 1]}</button>
        <div class="grid grid-cols-7 gap-0.5 text-center text-[11px] font-semibold text-[#6F7C6B] dark:text-[#9CA39E]">
          <span>M</span><span>T</span><span>W</span><span>T</span><span>F</span><span>S</span><span>S</span>
        </div>
        <div class="grid grid-cols-7 gap-0.5 text-center">${cellsHtml}</div>
      </div>
    `);
  }

  container.innerHTML = `
    <div class="max-w-6xl mx-auto p-1 pb-4">
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">${cards.join('')}</div>
    </div>
  `;
}

function renderXCalScheduleView(container, year, month, byDate, holidaysByDate) {
  const dtMonth = new Date(year, month - 1, 1);
  const monthLabel = dtMonth.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
  const daysInMonth = new Date(year, month, 0).getDate();

  const daysList = [];
  for (let d = 1; d <= daysInMonth; d++) {
    const iso = `${year}-${String(month).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    const dayEvs = byDate[iso] || [];
    const dayHols = holidaysByDate[iso] || [];
    if (!dayEvs.length && !dayHols.length) continue;
    const dt = new Date(year, month - 1, d);
    daysList.push({
      iso,
      dayNum: d,
      wdShort: dt.toLocaleDateString('en-US', { weekday: 'short' }).toUpperCase(),
      monShort: dt.toLocaleDateString('en-US', { month: 'short' }).toUpperCase(),
      events: dayEvs,
      holidays: dayHols,
    });
  }

  let bodyHtml = '';
  if (!daysList.length) {
    bodyHtml = `
      <div class="text-center py-14 space-y-2.5">
        <div class="text-sm font-semibold text-[#352116] dark:text-[#F4F5F3]">No events scheduled for ${_calEsc(monthLabel)}</div>
        <button type="button" onclick="openCalendarEventModal('${calState.selectedDate}')" class="soft-cta-btn px-4 py-2 rounded-full text-xs font-semibold cursor-pointer">+ Add event</button>
      </div>
    `;
  } else {
    bodyHtml = daysList.map((day) => {
      const isToday = day.iso === calState.today;
      const isSel = day.iso === calState.selectedDate;
      const datePillCls = isToday
        ? 'bg-[#3E5247] dark:bg-[#639278] text-white dark:text-[#0D1410] font-bold'
        : (isSel
          ? 'bg-[#3E5247]/15 dark:bg-[#639278]/20 text-[#3E5247] dark:text-[#A7D7B8] font-bold'
          : 'text-[#352116] dark:text-[#F4F5F3] hover:bg-[#EAE8E2] dark:hover:bg-white/[0.08] font-semibold');

      const holRows = day.holidays.map((h) => `
        <div class="flex items-center gap-3 py-2 px-2.5 rounded-xl bg-[#007F73]/10 dark:bg-[#639278]/15 text-xs">
          <span class="w-2.5 h-2.5 rounded-full bg-[#007F73] dark:bg-[#639278] shrink-0"></span>
          <span class="w-24 shrink-0 text-[11px] font-semibold text-[#00574F] dark:text-[#A7D7B8]">All day</span>
          <span class="font-semibold text-[#00574F] dark:text-[#A7D7B8] truncate">${_calEsc(h.name)}</span>
        </div>
      `).join('');

      const evRows = day.events.map((ev) => {
        const st = _calBadgeStyle(ev.source);
        const timeTxt = ev.time && !/^all day$/i.test(String(ev.time).trim()) ? ev.time : 'All day';
        return `
          <button type="button" data-xcal-ev-id="${_calEsc(ev.id)}" onclick="openCalEventPopover(this.dataset.xcalEvId, this, event)" class="w-full text-left flex items-center gap-3 py-2 px-2.5 rounded-xl hover:bg-[#F2E4DC]/55 dark:hover:bg-white/[0.06] transition cursor-pointer">
            <span class="w-2.5 h-2.5 rounded-full shrink-0" style="background-color: ${st.accent}"></span>
            <span class="w-24 shrink-0 text-[11px] font-medium text-[#6F7C6B] dark:text-[#9CA39E] tabular-nums truncate">${_calEsc(timeTxt)}</span>
            <span class="flex-1 min-w-0 text-xs font-semibold text-[#352116] dark:text-[#F4F5F3] truncate">${_calEsc(ev.title)}${ev.location ? `<span class="font-normal text-[#6F7C6B] dark:text-[#9CA39E]"> · ${_calEsc(ev.location)}</span>` : ''}</span>
          </button>
        `;
      }).join('');

      return `
        <div class="flex items-start gap-3 sm:gap-4 py-2.5 border-b border-black/[0.06] dark:border-white/[0.07] last:border-b-0">
          <button type="button" onclick="openCalendarDayView('${day.iso}', event)" class="w-20 shrink-0 flex items-center gap-2 pt-1 cursor-pointer group">
            <span class="w-8 h-8 rounded-lg inline-flex items-center justify-center text-sm tabular-nums transition ${datePillCls}">${day.dayNum}</span>
            <span class="text-[11px] font-semibold uppercase tracking-wide ${isToday ? 'text-[#3E5247] dark:text-[#A7D7B8]' : 'text-[#6F7C6B] dark:text-[#9CA39E]'}">${day.monShort}, ${day.wdShort}</span>
          </button>
          <div class="flex-1 min-w-0 space-y-1">
            ${holRows}
            ${evRows}
          </div>
        </div>
      `;
    }).join('');
  }

  container.innerHTML = `
    <div class="max-w-4xl mx-auto px-2 pb-4">
      <div class="divide-y divide-black/[0.06] dark:divide-white/[0.07]">
        ${bodyHtml}
      </div>
    </div>
  `;
}

function renderXCalTimeColumnsView(container, numDays, filteredEvents, holidaysByDate) {
  const anchorStr = calState.selectedDate || calState.today;
  const [ay, am, ad] = anchorStr.split('-').map(Number);
  const anchor = new Date(ay, (am || 1) - 1, ad || 1);
  let startDate = new Date(anchor);
  if (numDays === 7) {
    const monOffset = (anchor.getDay() + 6) % 7;
    startDate.setDate(anchor.getDate() - monOffset);
  }

  const days = [];
  for (let i = 0; i < numDays; i++) {
    const d = new Date(startDate);
    d.setDate(startDate.getDate() + i);
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    days.push({
      iso,
      dayNum: d.getDate(),
      wdShort: d.toLocaleDateString('en-US', { weekday: 'short' }).toUpperCase(),
      isToday: iso === calState.today
    });
  }

  const byDate = {};
  filteredEvents.forEach((ev) => {
    if (!byDate[ev.date]) byDate[ev.date] = [];
    byDate[ev.date].push(ev);
  });

  const HOUR_HEIGHT = 56;
  const colTemplate = `58px repeat(${numDays}, minmax(0, 1fr))`;

  // Header row (XCalendar DaysHeaderRow style)
  let headerCols = '<div></div>';
  days.forEach((day) => {
    const badgeHtml = day.isToday
      ? `<span class="mt-1">${_xcalCookieSvg(day.dayNum)}</span>`
      : `<span class="w-7 h-7 mt-1 inline-flex items-center justify-center rounded-full text-sm font-semibold tabular-nums ${day.iso === calState.selectedDate ? 'bg-[#3E5247]/15 text-[#3E5247]' : 'text-[#352116]'}">${day.dayNum}</span>`;
    headerCols += `
      <button type="button" onclick="openCalendarDayView('${day.iso}', event)" class="flex flex-col items-center py-1.5 rounded-xl hover:bg-[#F2E4DC]/50 transition cursor-pointer">
        <span class="text-[11px] font-bold tracking-wider ${day.isToday ? 'text-[#3E5247]' : 'text-[#6F7C6B]'}">${day.wdShort}</span>
        ${badgeHtml}
      </button>
    `;
  });

  // Compact All-Day / Holiday row (only visible if any column has all-day or holiday items)
  const hasAnyAllDay = days.some((day) => {
    const hols = holidaysByDate[day.iso] || [];
    const allDay = (byDate[day.iso] || []).filter(e => !_xcalParseTimeMinutes(e.time));
    return hols.length > 0 || allDay.length > 0;
  });

  let allDayRowHtml = '';
  if (hasAnyAllDay) {
    let allDayCols = '<div class="text-[11px] font-bold text-[#6F7C6B] text-right pr-2 pt-1.5">All day</div>';
    days.forEach((day) => {
      const hols = holidaysByDate[day.iso] || [];
      const allDay = (byDate[day.iso] || []).filter(e => !_xcalParseTimeMinutes(e.time));
      const holBadges = hols.map(h => `<div class="truncate px-1.5 py-0.5 rounded-[5px] bg-[#007F73]/12 text-[#00574F] dark:bg-[#639278]/20 dark:text-[#A7D7B8] text-[11px] font-semibold">${_calEsc(h.name)}</div>`).join('');
      const evBadges = allDay.slice(0, 3).map((ev) => {
        const st = _calBadgeStyle(ev.source);
        return `<button type="button" data-xcal-ev-id="${_calEsc(ev.id)}" onclick="openCalEventPopover(this.dataset.xcalEvId, this, event)" class="w-full text-left truncate px-1.5 py-0.5 rounded-[5px] bui-cal-chip ${st.buiChip}">${_calEsc(ev.title)}</button>`;
      }).join('');
      const extra = allDay.length > 3
        ? `<button type="button" data-cal-more="1" onclick="openCalDayMorePopover('${day.iso}', this, event)" class="text-[11px] font-bold text-[#3E5247] dark:text-[#A7D7B8] px-1 cursor-pointer">+${allDay.length - 3} more</button>`
        : '';
      allDayCols += `<div class="p-1 space-y-0.5 min-w-0">${holBadges}${evBadges}${extra}</div>`;
    });
    allDayRowHtml = `<div class="shrink-0 grid gap-1 border-b border-[#BABDB2]/40 pb-1.5" style="grid-template-columns: ${colTemplate}">${allDayCols}</div>`;
  }

  // Time labels column (0..23)
  let timeLabelsHtml = '';
  for (let h = 0; h <= 23; h++) {
    const label = h === 0 ? '12 am' : (h < 12 ? `${h} am` : (h === 12 ? '12 pm' : `${h - 12} pm`));
    timeLabelsHtml += `
      <div data-xcal-hour="${h}" class="pr-2 text-right text-[11px] font-semibold text-[#6F7C6B] tabular-nums select-none" style="height: ${HOUR_HEIGHT}px;">
        <span class="-translate-y-2 inline-block">${label}</span>
      </div>
    `;
  }

  const nowDt = new Date();
  const nowMinutes = nowDt.getHours() * 60 + nowDt.getMinutes();
  const nowTop = (nowMinutes / 60) * HOUR_HEIGHT;

  // Day Columns (rounded individual hour slot tiles + packed timed event blocks)
  const dayColumnsHtml = days.map((day) => {
    let slotTiles = '';
    for (let h = 0; h <= 23; h++) {
      slotTiles += `<div onclick="openCalendarEventModal('${day.iso}', ${h})" class="xcal-hour-cell cursor-pointer" style="height: ${HOUR_HEIGHT - 3}px; margin-bottom: 3px;" title="Add event at ${String(h).padStart(2, '0')}:00"></div>`;
    }

    const placements = _xcalLayoutDayEvents(byDate[day.iso] || [], 0, 23);
    const eventsHtml = placements.map((p) => {
      const ev = p.event;
      const st = _calBadgeStyle(ev.source);
      const topPx = (p.startMinute / 60) * HOUR_HEIGHT;
      const heightPx = Math.max(24, ((p.endMinute - p.startMinute) / 60) * HOUR_HEIGHT - 3);
      const leftPct = (p.column / p.columnCount) * 100;
      const widthPct = 100 / p.columnCount;
      const shortT = _calShortTime(ev.time);
      return `
        <button type="button" data-no-ripple="true" data-xcal-ev-id="${_calEsc(ev.id)}" onclick="openCalEventPopover(this.dataset.xcalEvId, this, event)" class="xcal-timed-event ${st.buiChip}" style="top: ${topPx}px; height: ${heightPx}px; left: calc(${leftPct}% + 2px); width: calc(${widthPct}% - 4px); border-left-color: ${st.accent}; z-index: 15;" title="${_calEsc(ev.title)}">
          <div class="text-[11px] font-semibold leading-tight truncate">${_calEsc(ev.title)}</div>
          ${heightPx >= 36 && shortT ? `<div class="text-[11px] opacity-80 truncate tabular-nums">${_calEsc(ev.time)}</div>` : ''}
        </button>
      `;
    }).join('');

    const nowLineHtml = day.isToday
      ? `<div class="xcal-now-line" style="top: ${nowTop}px;"><span class="w-2 h-2 rounded-full -ml-1" style="background-color: var(--cat-coral, #C25E3A);"></span><span class="flex-1 h-[2px]" style="background-color: var(--cat-coral, #C25E3A);"></span></div>`
      : '';

    return `
      <div class="relative min-w-0" style="height: ${24 * HOUR_HEIGHT}px;">
        ${slotTiles}
        ${eventsHtml}
        ${nowLineHtml}
      </div>
    `;
  }).join('');

  const minWidthClass = numDays === 7 ? 'min-w-[680px]' : (numDays === 3 ? 'min-w-[440px]' : 'min-w-0');
  container.innerHTML = `
    <div class="${minWidthClass} flex flex-col">
      <div class="xcal-time-sticky-hdr pb-1">
        <div class="grid gap-1" style="grid-template-columns: ${colTemplate}">${headerCols}</div>
        ${allDayRowHtml}
      </div>
      <div class="grid gap-1 pt-2" style="grid-template-columns: ${colTemplate}">
        <div>${timeLabelsHtml}</div>
        ${dayColumnsHtml}
      </div>
    </div>
  `;

  if (container.dataset.xcalScrolledMode !== String(numDays)) {
    container.dataset.xcalScrolledMode = String(numDays);
    requestAnimationFrame(() => {
      container.scrollTop = Math.max(0, 6 * HOUR_HEIGHT - 16);
    });
  }
}

function _ensureCalEventAllDayToggle() {
  const modal = document.getElementById('calendarEventModal');
  const startEl = document.getElementById('calEvStart');
  const endEl = document.getElementById('calEvEnd');
  const timeWrap = document.getElementById('calEvStartWrap') || (startEl ? startEl.parentElement : null);
  const endWrap = document.getElementById('calEvEndWrap') || (endEl ? endEl.parentElement : null);
  const gridRow = timeWrap ? timeWrap.parentElement : null;
  if (!modal) return null;

  let chk = document.getElementById('calEvAllDay');
  if (!chk && gridRow) {
    const row = document.createElement('label');
    row.className = 'flex items-center justify-between py-1 text-xs font-semibold text-[#352116] dark:text-[#F4F5F3] cursor-pointer select-none';
    row.innerHTML = '<span>All day</span><input type="checkbox" id="calEvAllDay" class="accent-[#3E5247] w-4 h-4 cursor-pointer">';
    gridRow.insertAdjacentElement('beforebegin', row);
    chk = document.getElementById('calEvAllDay');
  }

  const sync = () => {
    const isAll = Boolean(chk && chk.checked);
    if (timeWrap) timeWrap.classList.toggle('hidden', isAll);
    if (endWrap) endWrap.classList.toggle('hidden', isAll);
    if (gridRow && (gridRow.classList.contains('grid-cols-3') || gridRow.classList.contains('grid-cols-1'))) {
      gridRow.classList.toggle('grid-cols-3', !isAll);
      gridRow.classList.toggle('grid-cols-1', isAll);
    }
    if (startEl) startEl.required = !isAll;
    if (endEl) endEl.required = !isAll;
  };
  if (chk && !chk.dataset.allDayBound) {
    chk.dataset.allDayBound = '1';
    chk.addEventListener('change', sync);
  }
  sync();
  return chk;
}

function openCalendarEventModal(dateOverride, startHourOverride) {
  const modal = document.getElementById('calendarEventModal');
  if (!modal) return;
  const idEl = document.getElementById('calEvId');
  if (idEl) idEl.value = '';
  const tEl = document.getElementById('calEvModalTitle');
  if (tEl) tEl.textContent = calState.googleConnected ? 'Add Google Calendar Event' : 'New Event';
  const submitBtn = document.getElementById('calEvSubmitBtn');
  if (submitBtn) submitBtn.textContent = calState.googleConnected ? 'Save to Google Calendar' : 'Save Event';
  document.getElementById('calEvTitle').value = '';
  document.getElementById('calEvDate').value = dateOverride || calState.selectedDate || calState.today;
  const hasHour = typeof startHourOverride === 'number' && !Number.isNaN(startHourOverride);
  const sH = hasHour ? Math.max(0, Math.min(23, startHourOverride)) : 9;
  const eH = Math.min(23, sH + 1);
  document.getElementById('calEvStart').value = `${String(sH).padStart(2, '0')}:00`;
  document.getElementById('calEvEnd').value = `${String(eH).padStart(2, '0')}:00`;
  document.getElementById('calEvLocation').value = '';
  document.getElementById('calEvDesc').value = '';
  const chk = _ensureCalEventAllDayToggle();
  if (chk) {
    chk.checked = false;
    chk.dispatchEvent(new Event('change'));
  }
  if (typeof window.openAppModal === 'function') window.openAppModal('calendarEventModal');
  else modal.classList.remove('hidden');
}

function openEditCalendarEvent(eventId) {
  const ev = (calState.events || []).find(x => x.id === eventId);
  if (!ev) return;
  const modal = document.getElementById('calendarEventModal');
  if (!modal) return;
  const idEl = document.getElementById('calEvId');
  if (idEl) idEl.value = ev.id;
  const tEl = document.getElementById('calEvModalTitle');
  if (tEl) tEl.textContent = 'Edit Event';
  const submitBtn = document.getElementById('calEvSubmitBtn');
  if (submitBtn) submitBtn.textContent = 'Save Changes';
  document.getElementById('calEvTitle').value = ev.title || '';
  document.getElementById('calEvDate').value = ev.date || calState.selectedDate;
  const parts = String(ev.time || '').split(' - ');
  const isAllDay = !ev.time || /^all day$/i.test(String(ev.time).trim()) || (parts[0] === '00:00' && parts[1] === '23:59');
  document.getElementById('calEvStart').value = (parts[0] && parts[0].includes(':')) ? parts[0].slice(0, 5) : '09:00';
  document.getElementById('calEvEnd').value = (parts[1] && parts[1].includes(':')) ? parts[1].slice(0, 5) : '10:00';
  document.getElementById('calEvLocation').value = ev.location || '';
  document.getElementById('calEvDesc').value = ev.subtitle || '';
  const chk = _ensureCalEventAllDayToggle();
  if (chk) {
    chk.checked = isAllDay;
    chk.dispatchEvent(new Event('change'));
  }
  if (typeof window.openAppModal === 'function') window.openAppModal('calendarEventModal');
  else modal.classList.remove('hidden');
}

function closeCalendarEventModal() {
  if (typeof window.closeAppModal === 'function') window.closeAppModal('calendarEventModal');
  else document.getElementById('calendarEventModal')?.classList.add('hidden');
}

async function submitCalendarEvent(e) {
  e.preventDefault();
  const btn = document.getElementById('calEvSubmitBtn');
  if (btn) btn.disabled = true;
  const editId = document.getElementById('calEvId')?.value.trim() || '';
  const isAllDay = Boolean(document.getElementById('calEvAllDay')?.checked);
  const payload = {
    title: document.getElementById('calEvTitle').value.trim(),
    date: document.getElementById('calEvDate').value,
    start_time: isAllDay ? '00:00' : document.getElementById('calEvStart').value,
    end_time: isAllDay ? '23:59' : document.getElementById('calEvEnd').value,
    all_day: isAllDay,
    location: document.getElementById('calEvLocation').value.trim(),
    description: document.getElementById('calEvDesc').value.trim(),
  };
  try {
    const url = editId ? `/api/calendar/events/${encodeURIComponent(editId)}` : '/api/calendar/events';
    const method = editId ? 'PUT' : 'POST';
    const res = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Failed to save event');
    closeCalendarEventModal();
    calState.selectedDate = payload.date;
    await loadCalendarMonth(payload.date.slice(0, 7));
    if (typeof showToast === 'function') showToast(editId ? 'Event updated!' : 'Event saved!', 'success');
  } catch (err) {
    if (typeof showToast === 'function') showToast(err.message, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function syncCalendarNow() {
  const btn = document.getElementById('calSyncBtn');
  if (btn) btn.disabled = true;
  try {
    const res = await fetch('/api/calendar/sync', { method: 'POST', credentials: 'same-origin' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || data.error || `Sync failed (HTTP ${res.status})`);
    await loadCalendarMonth();
    if (typeof showToast === 'function') {
      if (data.ok) {
        showToast(`Synced ${data.synced_count || 0} Google events to Turso!`, 'success');
      } else {
        showToast(data.error || 'Google Calendar sync skipped', 'info');
      }
    }
  } catch (err) {
    if (typeof showToast === 'function') showToast(err.message || 'Calendar sync failed', 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function deleteCalendarEvent(eventId) {
  const ok = await window.openConfirmDialog({
    title: 'Remove Event',
    message: 'Remove this calendar event?',
    confirmText: 'Remove',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch(`/api/calendar/events/${encodeURIComponent(eventId)}`, { method: 'DELETE' });
    if (res.ok) await loadCalendarMonth();
  } catch (err) {
    console.warn('[Calendar] Delete error:', err);
  }
}

// ================= XCALENDAR VIEW MODES & DRAWER MINI CALENDAR =================
let _xcalSegSettleTimer = null;
function _scheduleCalSegmentedSync() {
  if (typeof window.syncAllSlidingSegmentedIndicators !== 'function') return;
  window.syncAllSlidingSegmentedIndicators();
  requestAnimationFrame(() => {
    if (typeof window.syncAllSlidingSegmentedIndicators === 'function') {
      window.syncAllSlidingSegmentedIndicators();
    }
  });
  if (_xcalSegSettleTimer) clearTimeout(_xcalSegSettleTimer);
  _xcalSegSettleTimer = setTimeout(() => {
    _xcalSegSettleTimer = null;
    if (typeof window.syncAllSlidingSegmentedIndicators === 'function') {
      window.syncAllSlidingSegmentedIndicators();
    }
  }, 60);
}

function _syncCalViewModeUI() {
  const mode = _normalizeXCalView(calState.viewMode);
  document.querySelectorAll('[data-xcal-view]').forEach((btn) => {
    const active = btn.getAttribute('data-xcal-view') === mode;
    btn.classList.toggle('is-active', active);
    btn.setAttribute('aria-selected', active ? 'true' : 'false');
    if (btn.classList.contains('apple-seg-btn')) {
      btn.classList.remove('bg-[#FFF9F6]', 'shadow-2xs', 'text-[#352116]', 'text-[#6F7C6B]');
    }
  });
  const mSel = document.getElementById('xcalMobileViewSelect');
  if (mSel && mSel.value !== mode) mSel.value = mode;
  _scheduleCalSegmentedSync();
}

function setCalendarViewMode(mode) {
  calState.viewMode = _normalizeXCalView(mode);
  try { localStorage.setItem('lh_xcal_view_mode', calState.viewMode); } catch (_) {}
  closeCalPopovers();
  _syncCalViewModeUI();
  renderUnifiedCalendar();
  _scheduleCalSegmentedSync();
}

function renderCalSidebarMiniCalendar(year, month, byDate, holidaysByDate) {
  const titleText = new Date(year, month - 1, 1).toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
  const firstDay = new Date(year, month - 1, 1);
  const startOffset = (firstDay.getDay() + 6) % 7;
  const daysInMonth = new Date(year, month, 0).getDate();
  const cells = [];
  for (let i = 0; i < startOffset; i++) {
    cells.push('<span class="h-7"></span>');
  }
  for (let d = 1; d <= daysInMonth; d++) {
    const iso = `${year}-${String(month).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    const isToday = iso === calState.today;
    const isSel = iso === calState.selectedDate;
    const dayEvs = byDate[iso] || [];
    const dayHols = holidaysByDate[iso] || [];
    const hasEv = dayEvs.length > 0 || dayHols.length > 0;
    const dotColor = dayHols.length > 0 ? '#007F73' : (dayEvs[0] ? _calBadgeStyle(dayEvs[0].source).accent : '#3E5247');
    const cls = isToday
      ? 'bg-[#3E5247] dark:bg-[#639278] text-white dark:text-[#0D1410] font-bold'
      : (isSel
        ? 'ring-1.5 ring-[#3E5247] dark:ring-[#639278] bg-[#3E5247]/12 dark:bg-[#639278]/20 text-[#352116] dark:text-[#F4F5F3] font-semibold'
        : 'text-[#352116] dark:text-[#F4F5F3] hover:bg-[#EAE8E2] dark:hover:bg-white/[0.08] font-medium');
    cells.push(`
      <button type="button" onclick="selectCalendarDay('${iso}'); toggleXCalMonthDrawer(false);" class="xcal-mini-day relative h-7 w-7 mx-auto rounded-lg text-[11px] tabular-nums flex items-center justify-center transition cursor-pointer ${cls}">
        <span>${d}</span>
        ${hasEv && !isToday ? `<span class="xcal-mini-dot absolute bottom-0.5 w-1 h-1 rounded-full" style="background-color: ${dotColor}"></span>` : ''}
      </button>
    `);
  }
  const gridHtml = cells.join('');

  const fixedTitle = document.getElementById('xcalFixedMiniTitle');
  const fixedGrid = document.getElementById('xcalFixedMiniGrid');
  if (fixedTitle) fixedTitle.textContent = titleText;
  if (fixedGrid) fixedGrid.innerHTML = gridHtml;

  const fixedFilters = document.getElementById('xcalFixedSourceFilters');
  if (fixedFilters) {
    const sources = [
      { id: 'all', label: 'All calendars', color: '#526F5D' },
      { id: 'gcal', label: 'Google Calendar', color: '#2563EB' },
      { id: 'task', label: 'Tasks', color: '#7C3AED' },
      { id: 'subscription', label: 'Subscriptions', color: '#DB2777' },
      { id: 'birthday', label: 'Birthdays', color: '#65A30D' },
    ];
    fixedFilters.innerHTML = sources.map((s) => {
      const active = calState.filter === s.id;
      return `
        <button type="button" onclick="setCalendarFilter('${s.id}')" class="w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-xs transition cursor-pointer ${active ? 'bg-[#EAE8E2] dark:bg-white/[0.12] font-semibold text-[#111312] dark:text-[#F4F5F3]' : 'text-[#6E726E] dark:text-[#9CA39E] hover:bg-black/[0.04] dark:hover:bg-white/[0.06] font-medium'}">
          <span class="w-2.5 h-2.5 rounded-full shrink-0" style="background-color: ${s.color}"></span>
          <span class="truncate">${s.label}</span>
        </button>
      `;
    }).join('');
  }
}

// ================= DEBTS & SPLIT =================
async function loadDebts() {
  const listEl = document.getElementById('debtsList');
  const sumEl = document.getElementById('debtsSummaryRow');
  if (!listEl) return;
  try {
    const res = await fetch('/api/debts', { credentials: 'same-origin' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const s = data.summary || {};
    const fmt = (n) => `${Math.round(Number(n || 0)).toLocaleString('vi-VN')} ₫`;
    const netDebt = Number(s.owed_to_me || 0) - Number(s.i_owe || 0);
    const netPrefix = netDebt >= 0 ? '+' : '-';
    if (sumEl) {
      sumEl.className = 'text-[11px] font-medium text-[#6F7C6B] tabular-nums';
      sumEl.textContent = `Net ${netPrefix}${fmt(Math.abs(netDebt))} · Owed ${fmt(s.owed_to_me)} · Owe ${fmt(s.i_owe)} · ${s.open_count || 0} open`;
    }
    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = '<div class="text-xs text-[#9BA59D] py-3 text-center sm:col-span-2">No debts recorded yet.</div>';
      return;
    }
    const renderDebtRow = (d) => {
      const isOwedToMe = d.direction === 'owed_to_me';
      const settled = d.status === 'settled';
      const badgeCls = settled ? 'bg-[#F2E4DC] text-[#6F7C6B]' : (isOwedToMe ? 'bg-[#EEF1ED] text-[#3E5247]' : 'bg-[#FCEEED] text-[#C25E3A]');
      const dirTxt = isOwedToMe ? 'Owes you' : 'You owe';
      return `
        <details class="apple-inset-row !block group !px-3 !py-2.5 ${settled ? 'opacity-65' : ''}">
          <summary class="flex items-center justify-between gap-2 cursor-pointer list-none select-none">
            <div class="flex items-center gap-2 min-w-0">
              <span class="text-xs font-semibold text-[#352116] dark:text-[#F4F5F3] truncate">${_calEsc(d.person)}</span>
              <span class="apple-badge-calm px-2 py-0.5 rounded-full text-[11px] font-semibold shrink-0 ${badgeCls}">${settled ? 'Settled' : dirTxt}</span>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <span class="text-xs font-bold tabular-nums ${isOwedToMe ? 'text-[#3E5247] dark:text-[#86B89A]' : 'text-[#C25E3A] dark:text-[#E07D5A]'}">${fmt(d.amount)}</span>
              <span class="text-[11px] text-[#6F7C6B] group-open:rotate-90 transition-transform">›</span>
            </div>
          </summary>
          <div class="apple-inset-detail mt-2 !px-0 !pb-0 !pt-2 !bg-transparent border-t border-[#BABDB2]/35 dark:border-white/[0.08] flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#6F7C6B]">
            <span class="truncate tabular-nums">${_calEsc(d.note || 'No note')}${d.due_date ? ' · Due ' + d.due_date : ''}</span>
            <div class="flex items-center gap-1.5 shrink-0">
              <button type="button" onclick="toggleSettleDebt(${d.id})" class="px-2.5 py-1 rounded-lg bg-[#FFF9F6] dark:bg-white/[0.08] border border-[#BABDB2] dark:border-white/[0.12] text-[11px] font-semibold text-[#3E5247] dark:text-[#D8EBE4] hover:bg-[#EEF1ED] dark:hover:bg-white/[0.14] cursor-pointer">${settled ? 'Reopen' : 'Mark Settled'}</button>
              <button type="button" onclick="deleteDebt(${d.id})" class="px-2.5 py-1 rounded-lg bg-[#FFF9F6] dark:bg-white/[0.08] border border-[#BABDB2] dark:border-white/[0.12] text-[11px] font-semibold text-[#C25E3A] dark:text-[#E07D5A] hover:bg-[#FCEEED] dark:hover:bg-[#E07D5A]/20 cursor-pointer">Delete</button>
            </div>
          </div>
        </details>
      `;
    };

    const openItems = items.filter((d) => d.status !== 'settled');
    const settledItems = items.filter((d) => d.status === 'settled');
    listEl.className = 'apple-inset-group divide-y divide-[#BABDB2]/40 dark:divide-white/[0.08] rounded-2xl border border-[#BABDB2]/60 dark:border-white/[0.1] bg-[#FFF0E9]/30 overflow-hidden';
    listEl.innerHTML = [
      openItems.length
        ? openItems.map(renderDebtRow).join('')
        : '<div class="text-xs text-[#6F7C6B] py-3 px-3 text-center">No open debts.</div>',
      settledItems.length
        ? `<details class="group">
             <summary class="px-3 py-2 text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] dark:hover:text-[#F4F5F3] cursor-pointer list-none select-none flex items-center justify-between bg-[#F2E4DC]/30 dark:bg-white/[0.04]">
               <span>Settled (${settledItems.length})</span>
               <span class="group-open:rotate-90 transition-transform">›</span>
             </summary>
             <div class="divide-y divide-[#BABDB2]/35 dark:divide-white/[0.08]">
               ${settledItems.map(renderDebtRow).join('')}
             </div>
           </details>`
        : '',
    ].join('');
  } catch (e) {
    console.warn('[Debts] Load error:', e);
    listEl.innerHTML = '<div class="text-xs text-[#D05D0A] py-2 sm:col-span-2 flex items-center justify-between gap-2"><span>Could not load debts.</span><button type="button" onclick="loadDebts()" class="px-2.5 py-1 rounded-lg bg-[#3E5247] text-[#FFF9F6] text-[11px] font-bold cursor-pointer">Retry</button></div>';
  }
}

async function openAddDebtPrompt() {
  const formRes = await window.openFormModal({
    title: 'Add Debt / Loan Entry',
    submitText: 'Save Entry',
    fields: [
      { name: 'person', label: 'Person Name', placeholder: 'e.g. Minh, Lan', required: true },
      { name: 'amount', label: 'Amount (VND)', type: 'number', inputmode: 'numeric', min: 1, step: 1000, placeholder: '500000', required: true },
      {
        name: 'direction',
        label: 'Direction',
        type: 'select',
        value: 'owed_to_me',
        options: [
          { value: 'owed_to_me', label: 'They owe me' },
          { value: 'i_owe', label: 'I owe them' }
        ]
      },
      { name: 'due_date', label: 'Due Date (optional)', type: 'date' },
      { name: 'note', label: 'Note (optional)', placeholder: 'e.g. Dinner split' }
    ]
  });
  if (!formRes) return;
  const person = (formRes.person || '').trim();
  const amount = Number(String(formRes.amount || '').replace(/[^\d.]/g, ''));
  if (!person || !amount || amount <= 0) return;
  const direction = formRes.direction === 'i_owe' ? 'i_owe' : 'owed_to_me';
  const note = (formRes.note || '').trim();
  const due_date = (formRes.due_date || '').trim();
  try {
    const res = await fetch('/api/debts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ person, amount, direction, note, due_date })
    });
    if (res.ok) await loadDebts();
  } catch (e) {
    console.warn('[Debts] Create error:', e);
  }
}

async function toggleSettleDebt(id) {
  try {
    const res = await fetch(`/api/debts/${id}/settle`, { method: 'POST' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await loadDebts();
  } catch (e) {
    if (typeof showToast === 'function') showToast('Failed to update debt status', 'error');
  }
}

async function deleteDebt(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Debt Entry',
    message: 'Delete this debt entry?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch(`/api/debts/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await loadDebts();
  } catch (e) {
    if (typeof showToast === 'function') showToast('Failed to delete debt entry', 'error');
  }
}

// ================= AI MEMORY MANAGER =================
function openAiMemoryModal() {
  const modal = document.getElementById('aiMemoryModal');
  if (modal) {
    if (typeof window.openAppModal === 'function') window.openAppModal('aiMemoryModal');
    else modal.classList.remove('hidden');
    loadAiMemories();
  }
}

function closeAiMemoryModal() {
  if (typeof window.closeAppModal === 'function') window.closeAppModal('aiMemoryModal');
  else document.getElementById('aiMemoryModal')?.classList.add('hidden');
}

async function loadAiMemories() {
  const listEl = document.getElementById('aiMemoryList');
  if (!listEl) return;
  listEl.innerHTML = '<div class="text-xs text-[#6F7C6B] py-4 text-center">Loading AI memories...</div>';
  try {
    const res = await fetch('/api/notes');
    const data = await res.json();
    const notes = Array.isArray(data) ? data : (data.items || data.notes || []);
    if (!notes.length) {
      listEl.innerHTML = '<div class="text-xs text-[#6F7C6B] py-4 text-center">No saved memories yet.</div>';
      return;
    }
    listEl.innerHTML = notes.map(n => `
      <div class="p-3 rounded-xl border border-[#BABDB2] bg-[#FFF0E9]/60 space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <span class="text-xs font-extrabold text-[#352116]">${_calEsc(n.title)}</span>
          <div class="flex items-center gap-1.5">
            <span class="px-2 py-0.5 rounded-md bg-[#EEF1ED] text-[#3E5247] text-[11px] font-bold">${_calEsc(n.category || 'Personal')}</span>
            <button type="button" onclick="deleteAiMemory(${n.id})" class="text-xs text-[#D05D0A] hover:underline px-1 cursor-pointer">Delete</button>
          </div>
        </div>
        <div class="text-xs text-[#352116] whitespace-pre-wrap leading-relaxed">${_calEsc(n.content)}</div>
      </div>
    `).join('');
  } catch (e) {
    listEl.innerHTML = '<div class="text-xs text-[#D05D0A] py-4 text-center">Failed to load memories.</div>';
  }
}

async function addAiMemoryPrompt() {
  const formRes = await window.openFormModal({
    title: 'Add AI Memory',
    submitText: 'Save Memory',
    fields: [
      { name: 'title', label: 'Memory Title', placeholder: 'e.g. Personal preferences', required: true },
      { name: 'content', label: 'Details to Remember', placeholder: 'What should the assistant remember?', required: true },
      {
        name: 'category',
        label: 'Category',
        type: 'select',
        value: 'Personal',
        options: [
          { value: 'Personal', label: 'Personal' },
          { value: 'Family', label: 'Family' },
          { value: 'Health', label: 'Health' },
          { value: 'Study', label: 'Study' }
        ]
      }
    ]
  });
  if (!formRes || !formRes.title.trim() || !formRes.content.trim()) return;
  try {
    const res = await fetch('/api/notes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: formRes.title.trim(), content: formRes.content.trim(), category: (formRes.category || 'Personal').trim(), is_pinned: 1 })
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await loadAiMemories();
  } catch (e) {
    if (typeof showToast === 'function') showToast('Failed to save memory', 'error');
  }
}

async function deleteAiMemory(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete AI Memory',
    message: 'Delete this AI memory note?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch(`/api/notes/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await loadAiMemories();
  } catch (e) {
    if (typeof showToast === 'function') showToast('Failed to delete memory', 'error');
  }
}

// ================= STUDIO DARK MODE WITH RADIAL REVEAL & OS AUTO =================
function _resolveEffectiveDark(mode) {
  if (mode === 'warm-dark' || mode === 'dark') return true;
  if (mode === 'light') return false;
  return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-color-scheme: dark)').matches;
}

function _getSavedThemeMode() {
  try {
    const v = localStorage.getItem('lh_theme');
    if (v === 'warm-dark' || v === 'dark') return 'dark';
    if (v === 'light') return 'light';
    return 'auto';
  } catch (_) {
    return 'light';
  }
}

function _syncThemeColorMeta(isDark) {
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', isDark ? '#0F1110' : '#ECEAE4');
}

function _syncSettingsThemeButton(isDark, modeOverride) {
  const mode = modeOverride || _getSavedThemeMode();
  const icon = document.getElementById('settingsThemeIcon');
  const label = document.getElementById('settingsThemeLabel');
  const lucideName = mode === 'auto' ? 'monitor' : (isDark ? 'moon' : 'sun');
  if (icon) {
    icon.innerHTML = `<i data-lucide="${lucideName}" class="w-3.5 h-3.5"></i>`;
    if (window.lucide && icon.parentElement) lucide.createIcons({ root: icon.parentElement });
  }
  if (label) {
    label.textContent = mode === 'auto' ? 'Auto (OS)' : (isDark ? 'Dark Mode' : 'Light Mode');
  }
  const legacyBtn = document.getElementById('themeToggleBtn');
  if (legacyBtn) {
    legacyBtn.innerHTML = `<i data-lucide="${lucideName}" class="w-4 h-4"></i>`;
    if (window.lucide) lucide.createIcons({ root: legacyBtn });
  }
  const headerBtn = document.getElementById('headerThemeToggleBtn');
  if (headerBtn) {
    headerBtn.innerHTML = `<i id="headerThemeToggleIcon" data-lucide="${lucideName === 'monitor' ? 'sun-moon' : lucideName}" class="w-4 h-4"></i>`;
    if (window.lucide) lucide.createIcons({ root: headerBtn });
  }
}

function _applyThemeMode(mode) {
  const isDark = _resolveEffectiveDark(mode);
  document.documentElement.classList.toggle('warm-dark', isDark);
  document.documentElement.classList.toggle('dark', isDark);
  document.documentElement.classList.toggle('light', !isDark);
  document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
  try {
    localStorage.setItem('lh_theme', mode === 'dark' ? 'warm-dark' : mode);
  } catch (_) {}
  _syncThemeColorMeta(isDark);
  _syncSettingsThemeButton(isDark, mode);
  window.dispatchEvent(new CustomEvent('lh:themechange', { detail: { isDark, mode } }));
}

function toggleWarmDarkMode(ev) {
  const curMode = _getSavedThemeMode();
  const nextMode = curMode === 'light' ? 'dark' : (curMode === 'dark' ? 'auto' : 'light');

  let x = window.innerWidth - 36;
  let y = 28;
  const btn = document.getElementById('settingsThemeToggleBtn') || document.getElementById('themeToggleBtn');
  if (ev && typeof ev.clientX === 'number' && ev.clientX > 0) {
    x = ev.clientX;
    y = ev.clientY;
  } else if (btn) {
    const r = btn.getBoundingClientRect();
    if (r.width > 0) {
      x = r.left + r.width / 2;
      y = r.top + r.height / 2;
    }
  }
  document.documentElement.style.setProperty('--theme-wave-x', `${Math.round(x)}px`);
  document.documentElement.style.setProperty('--theme-wave-y', `${Math.round(y)}px`);

  const reduced = typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (!reduced && typeof document.startViewTransition === 'function') {
    document.startViewTransition(() => _applyThemeMode(nextMode));
  } else {
    _applyThemeMode(nextMode);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  const mode = _getSavedThemeMode();
  const isDark = _resolveEffectiveDark(mode);
  document.documentElement.classList.toggle('warm-dark', isDark);
  document.documentElement.classList.toggle('dark', isDark);
  _syncThemeColorMeta(isDark);
  _syncSettingsThemeButton(isDark, mode);
  if (typeof window.matchMedia === 'function') {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onOsChange = () => {
      if (_getSavedThemeMode() === 'auto') _applyThemeMode('auto');
    };
    if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onOsChange);
  }
});
