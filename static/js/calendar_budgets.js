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
  grid.innerHTML = items.map((b) => {
    const hasLimit = b.monthly_limit > 0;
    const pct = Math.min(100, Math.max(0, Number(b.pct || 0)));
    const barColor = b.status === 'exceeded' ? '#C23B2B' : (b.status === 'warning' ? '#D05D0A' : '#3E5247');
    const ratioHtml = hasLimit
      ? `<span class="text-[#352116] font-bold">${fmtNum(b.spent)}</span><span class="text-[#9BA59D]"> / ${fmtNum(b.monthly_limit)} ₫</span>`
      : `<span class="text-[#352116] font-bold">${fmtNum(b.spent)}</span><span class="text-[#9BA59D]"> / Set limit</span>`;
    return `
      <div role="button" tabindex="0" data-budget-cat="${_calEsc(b.category)}" data-budget-limit="${Number(b.monthly_limit) || 0}" class="flex items-center gap-2.5 py-1.5 px-2 rounded-xl hover:bg-[#F2E4DC]/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3E5247] cursor-pointer transition">
        <span class="text-xs font-bold text-[#352116] w-[112px] sm:w-[130px] shrink-0 truncate" title="${_calEsc(b.category)}">${_calEsc(b.category)}</span>
        <div class="flex-1 h-1.5 rounded-full bg-[#E6DDD6] overflow-hidden min-w-[60px]">
          <div class="h-full rounded-full transition-all duration-500" style="width: ${hasLimit ? pct : 0}%; background-color: ${barColor}"></div>
        </div>
        <span class="text-[11px] tabular-nums whitespace-nowrap text-right shrink-0">${ratioHtml}</span>
      </div>
    `;
  }).join('');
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


// ================= UNIFIED LIFE CALENDAR =================
const _vnNowCal = new Date();
const calState = {
  month: `${_vnNowCal.getFullYear()}-${String(_vnNowCal.getMonth() + 1).padStart(2, '0')}`,
  selectedDate: `${_vnNowCal.getFullYear()}-${String(_vnNowCal.getMonth() + 1).padStart(2, '0')}-${String(_vnNowCal.getDate()).padStart(2, '0')}`,
  today: `${_vnNowCal.getFullYear()}-${String(_vnNowCal.getMonth() + 1).padStart(2, '0')}-${String(_vnNowCal.getDate()).padStart(2, '0')}`,
  filter: 'all',
  viewMode: 'month',
  highlightedDate: null,
  events: [],
  holidays: [],
  counts: {},
  googleConnected: false,
  googleError: '',
  lastSync: ''
};

function _calEsc(s) {
  return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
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

function closeCalPopovers() {
  document.getElementById('calFeedDropdown')?.classList.add('hidden');
  document.getElementById('calJumpDropdown')?.classList.add('hidden');
  document.getElementById('calViewDropdownMenu')?.classList.add('hidden');
  document.getElementById('calEventPopover')?.classList.add('hidden');
}

function toggleCalViewDropdown(force) {
  const menu = document.getElementById('calViewDropdownMenu');
  if (!menu) return;
  const open = typeof force === 'boolean' ? force : menu.classList.contains('hidden');
  closeCalPopovers();
  if (open) menu.classList.remove('hidden');
}

function toggleCalFeedMenu(force) {
  const menu = document.getElementById('calFeedDropdown');
  if (!menu) return;
  const open = typeof force === 'boolean' ? force : menu.classList.contains('hidden');
  closeCalPopovers();
  if (open) menu.classList.remove('hidden');
}

function toggleCalJumpMenu(force) {
  const menu = document.getElementById('calJumpDropdown');
  if (!menu) return;
  const open = typeof force === 'boolean' ? force : menu.classList.contains('hidden');
  closeCalPopovers();
  if (!open) return;

  const gridEl = document.getElementById('calJumpMiniGrid');
  if (gridEl) {
    const [y, m] = calState.month.split('-').map(Number);
    const firstDay = new Date(y, m - 1, 1);
    const startOffset = (firstDay.getDay() + 6) % 7;
    const daysInMonth = new Date(y, m, 0).getDate();
    const cells = [];
    for (let i = 0; i < startOffset; i++) {
      cells.push('<span class="h-7"></span>');
    }
    for (let d = 1; d <= daysInMonth; d++) {
      const iso = `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      const isToday = iso === calState.today;
      const isSel = iso === calState.selectedDate;
      const cls = isToday
        ? 'bg-[#2563EB] text-white font-bold'
        : (isSel ? 'bg-[#3E5247] text-white font-bold' : 'text-[#352116] hover:bg-[#EAE8E2] font-medium');
      cells.push(`<button type="button" onclick="jumpToCalendarDate('${iso}')" class="h-7 w-7 mx-auto rounded-lg text-xs transition cursor-pointer ${cls}">${d}</button>`);
    }
    gridEl.innerHTML = cells.join('');
  }
  menu.classList.remove('hidden');
}

function jumpToCalendarDate(dateIso) {
  closeCalPopovers();
  calState.selectedDate = dateIso;
  calState.highlightedDate = dateIso;
  renderUnifiedCalendar();
  setTimeout(() => {
    calState.highlightedDate = null;
  }, 1500);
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

  const rect = anchorEl ? anchorEl.getBoundingClientRect() : null;
  if (ev.date && ev.date !== calState.selectedDate) {
    calState.selectedDate = ev.date;
    renderUnifiedCalendar();
  }
  document.getElementById('calFeedDropdown')?.classList.add('hidden');
  document.getElementById('calJumpDropdown')?.classList.add('hidden');
  document.getElementById('calViewDropdownMenu')?.classList.add('hidden');

  const st = _calBadgeStyle(ev.source);
  const fullText = `${ev.location || ''} ${ev.subtitle || ''}`;
  const urlMatch = fullText.match(/https?:\/\/[^\s"'<>]+/i);
  const joinUrl = urlMatch ? urlMatch[0] : '';
  const isMeet = /meet\.google\.com/i.test(joinUrl);
  const meetCode = isMeet ? (joinUrl.split('/').pop() || '').split('?')[0] : '';

  const meetRow = joinUrl ? `
    <div class="bui-cal-subcard flex items-center justify-between gap-2">
      <div class="flex items-center gap-2 min-w-0">
        <span class="w-5 h-5 rounded-md bg-[#DBEAFE] text-[#1E40AF] inline-flex items-center justify-center text-[11px] font-bold shrink-0">▶</span>
        <span class="text-xs font-semibold text-[#352116] truncate">${isMeet ? 'Google Meet' : 'Meeting link'}</span>
      </div>
      <div class="flex items-center gap-1.5 shrink-0">
        ${meetCode ? `<span class="bui-cal-badge font-mono text-[10px]">${_calEsc(meetCode)}</span>` : ''}
        <a href="${_calEsc(joinUrl)}" target="_blank" rel="noopener noreferrer" class="px-2.5 py-1 rounded-md bg-[#2563EB] hover:bg-[#1D4ED8] text-white text-[11px] font-semibold shadow-2xs transition">Join</a>
      </div>
    </div>
  ` : '';

  const gcalActions = ev.source === 'gcal' ? `
    <div class="flex items-center justify-end gap-1.5 pt-0.5">
      <button type="button" onclick="closeCalEventPopover(); openEditCalendarEvent('${_calEsc(ev.id)}')" class="bui-cal-badge hover:brightness-95 cursor-pointer px-2.5 py-1">Edit</button>
      <button type="button" onclick="closeCalEventPopover(); deleteCalendarEvent('${_calEsc(ev.id)}')" class="bui-cal-badge text-[#C25E3A] hover:brightness-95 cursor-pointer px-2.5 py-1">Delete</button>
    </div>
  ` : '';

  pop.innerHTML = `
    <div class="flex flex-col gap-2">
      <div class="bui-cal-subcard">
        <div class="text-sm font-bold text-[#352116] leading-snug break-words">${_calEsc(ev.title)}</div>
        <div class="text-xs text-[#6F7C6B] mt-0.5">${_calEsc(_calFormatPrettyDate(ev.date))}</div>
      </div>
      ${meetRow}
      <div class="bui-cal-subcard flex items-center justify-between gap-2">
        <div class="flex items-center gap-2 min-w-0 text-xs font-medium text-[#352116]">
          <span class="opacity-65">🕒</span>
          <span class="truncate">${_calEsc(ev.time || 'All day')}</span>
        </div>
        <span class="bui-cal-badge ${st.buiChip}">${_calEsc(st.tag)}</span>
      </div>
      ${ev.location ? `
        <div class="bui-cal-subcard flex items-center gap-2 text-xs text-[#352116]">
          <span class="opacity-70 shrink-0">📍</span>
          <span class="truncate font-medium">${_calEsc(ev.location)}</span>
        </div>` : ''}
      ${ev.subtitle ? `
        <div class="bui-cal-subcard text-xs text-[#6F7C6B] leading-relaxed break-words max-h-28 overflow-y-auto">${_calEsc(ev.subtitle)}</div>` : ''}
      ${gcalActions}
    </div>
  `;

  pop.classList.remove('hidden');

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
  if (pop && !pop.classList.contains('hidden') && !pop.contains(t) && !t.closest('.bui-cal-chip') && !t.closest('[data-cal-more]')) {
    pop.classList.add('hidden');
  }
  const feedWrap = document.getElementById('calFeedMenuWrap');
  if (feedWrap && !feedWrap.contains(t)) {
    document.getElementById('calFeedDropdown')?.classList.add('hidden');
  }
  const jumpWrap = document.getElementById('calMonthSwitcherWrap');
  if (jumpWrap && !jumpWrap.contains(t)) {
    document.getElementById('calJumpDropdown')?.classList.add('hidden');
  }
  const viewWrap = document.getElementById('calViewDropdownWrap');
  if (viewWrap && !viewWrap.contains(t)) {
    document.getElementById('calViewDropdownMenu')?.classList.add('hidden');
  }
});

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') closeCalPopovers();
  const calSec = document.getElementById('section-calendar');
  if (calSec && !calSec.classList.contains('hidden')) {
    const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : '';
    if (tag !== 'input' && tag !== 'textarea' && tag !== 'select' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const k = e.key.toLowerCase();
      if (k === 'd') setCalendarViewMode('day');
      else if (k === 'w') setCalendarViewMode('week');
      else if (k === 'm') setCalendarViewMode('month');
      else if (k === 'y') setCalendarViewMode('year');
    }
  }
});

async function loadCalendarMonth(monthOverride) {
  closeCalPopovers();
  if (monthOverride) calState.month = monthOverride;
  const grid = document.getElementById('unifiedCalendarGrid');
  if (grid && !calState.events.length) {
    grid.innerHTML = Array.from({ length: 14 }).map(() => '<div class="h-14 rounded-xl skeleton"></div>').join('');
  }
  try {
    const res = await fetch(`/api/calendar/month?month=${encodeURIComponent(calState.month)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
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
  if (calState.viewMode === 'year') {
    const [y, m] = calState.month.split('-').map(Number);
    const nextMonth = `${y + delta}-${String(m).padStart(2, '0')}`;
    calState.selectedDate = `${nextMonth}-01`;
    loadCalendarMonth(nextMonth);
    return;
  }
  changeCalendarMonth(delta);
}

function openCalendarDayView(dateIso, ev) {
  if (ev && typeof ev.stopPropagation === 'function') ev.stopPropagation();
  closeCalPopovers();
  calState.selectedDate = dateIso;
  calState.viewMode = 'day';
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

  const filtered = calState.filter === 'all'
    ? calState.events
    : calState.events.filter(e => e.source === calState.filter);
  const dayEvents = filtered.filter(ev => ev.date === dateIso);
  const dayHolidays = (calState.holidays || []).filter(h => h.date === dateIso);

  const holHtml = dayHolidays.map(h => `
    <div class="px-2.5 py-1.5 rounded-lg bg-[#C84B09] text-white text-xs font-bold">${_calEsc(h.name)}</div>
  `).join('');

  const evsHtml = dayEvents.map(ev => {
    const st = _calBadgeStyle(ev.source);
    const shortT = _calShortTime(ev.time);
    return `
      <button type="button" onclick="openCalEventPopover('${_calEsc(ev.id)}', this, event)" class="w-full text-left bui-cal-chip ${st.buiChip} py-1.5 px-2.5 cursor-pointer" title="${_calEsc(ev.title)}">
        <span class="truncate font-semibold">${_calEsc(ev.title)}</span>
        ${shortT ? `<span class="bui-cal-chip-time">${_calEsc(shortT)}</span>` : ''}
      </button>
    `;
  }).join('');

  pop.innerHTML = `
    <div class="flex flex-col gap-2">
      <div class="flex items-center justify-between gap-2 pb-1 border-b border-[#BABDB2]/50">
        <button type="button" onclick="openCalendarDayView('${dateIso}', event)" class="text-xs font-extrabold text-[#352116] hover:text-[#2563EB] cursor-pointer">${_calEsc(_calFormatPrettyDate(dateIso))}</button>
        <button type="button" onclick="closeCalEventPopover()" class="text-xs text-[#6F7C6B] hover:text-[#352116] px-1 cursor-pointer">✕</button>
      </div>
      <div class="flex flex-col gap-1.5 max-h-64 overflow-y-auto pr-0.5">
        ${holHtml}
        ${evsHtml || '<div class="text-xs text-[#6F7C6B] py-2 text-center">No events</div>'}
      </div>
    </div>
  `;
  pop.classList.remove('hidden');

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
      btn.className = 'w-full flex items-center justify-between px-2 py-1.5 rounded-xl text-xs font-bold bg-[#EAE8E2] text-[#352116] transition cursor-pointer';
    } else {
      btn.className = 'w-full flex items-center justify-between px-2 py-1.5 rounded-xl text-xs font-semibold hover:bg-[#EAE8E2] text-[#352116] transition cursor-pointer';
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
  if (source === 'gcal') return { chip: 'bg-[#DBEAFE] text-[#1E40AF] border-transparent', buiChip: 'bui-chip-blue', tag: 'Google' };
  if (source === 'subscription') return { chip: 'bg-[#FCE7F3] text-[#9D174D] border-transparent', buiChip: 'bui-chip-pink', tag: 'Sub' };
  if (source === 'birthday') return { chip: 'bg-[#ECFCCB] text-[#3F6212] border-transparent', buiChip: 'bui-chip-lime', tag: 'Birthday' };
  return { chip: 'bg-[#F3E8FF] text-[#6B21A8] border-transparent', buiChip: 'bui-chip-purple', tag: 'Task' };
}

function renderUnifiedCalendar() {
  const [year, month] = calState.month.split('-').map(Number);
  const dtMonth = new Date(year, month - 1, 1);
  let headerText = dtMonth.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
  if (calState.viewMode === 'day') {
    const [dy, dm, dd] = (calState.selectedDate || calState.today).split('-').map(Number);
    headerText = new Date(dy, (dm || 1) - 1, dd || 1).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' });
  } else if (calState.viewMode === 'year') {
    headerText = String(year);
  }
  const titleEl = document.getElementById('calMonthTitle');
  if (titleEl) titleEl.textContent = headerText;
  const swEl = document.getElementById('calSwitcherMonthText');
  if (swEl) swEl.textContent = headerText;
  _syncCalViewModeUI();

  const gBadge = document.getElementById('calGoogleStatusBadge');
  if (gBadge) {
    if (calState.googleConnected) {
      gBadge.textContent = calState.lastSync ? `Synced • ${calState.lastSync}` : 'Google Connected';
    } else {
      gBadge.textContent = calState.lastSync ? `Local (${calState.lastSync})` : 'Local Only';
    }
  }

  const c = calState.counts || {};
  const allCnt = (c.gcal || 0) + (c.task || 0) + (c.subscription || 0) + (c.birthday || 0);
  const countMap = { all: allCnt, gcal: c.gcal || 0, task: c.task || 0, subscription: c.subscription || 0, birthday: c.birthday || 0 };
  Object.entries(countMap).forEach(([k, val]) => {
    const el = document.querySelector(`[data-cal-count="${k}"]`);
    if (el) el.textContent = String(val);
  });

  const cSum = document.getElementById('calCountsSummary');
  if (cSum) {
    cSum.textContent = `${allCnt} items`;
  }

  const filtered = calState.filter === 'all'
    ? calState.events
    : calState.events.filter(e => e.source === calState.filter);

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

  const grid = document.getElementById('unifiedCalendarGrid');
  const monthHdr = document.getElementById('calMonthHeaderRow');
  const weekGrid = document.getElementById('unifiedCalendarWeekGrid');
  const dayGrid = document.getElementById('unifiedCalendarDayGrid');
  const yearGrid = document.getElementById('unifiedCalendarYearGrid');

  renderCalSidebarMiniCalendar(year, month, byDate, holidaysByDate);

  [grid, monthHdr, weekGrid, dayGrid, yearGrid].forEach((el) => el?.classList.add('hidden'));

  if (calState.viewMode === 'day') {
    if (dayGrid) {
      dayGrid.classList.remove('hidden');
      renderDayTimeGrid(dayGrid, filtered, holidaysByDate);
    }
  } else if (calState.viewMode === 'week') {
    if (weekGrid) {
      weekGrid.classList.remove('hidden');
      renderWeekTimeGrid(weekGrid, filtered, holidaysByDate);
    }
  } else if (calState.viewMode === 'year') {
    if (yearGrid) {
      yearGrid.classList.remove('hidden');
      renderYearCalendarGrid(yearGrid, year, byDate, holidaysByDate);
    }
  } else {
    if (monthHdr) monthHdr.classList.remove('hidden');
    if (grid) {
      grid.classList.remove('hidden');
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

      const renderDayCell = (dateIso, dayNum, inMonth) => {
        const isToday = dateIso === calState.today;
        const isSel = dateIso === calState.selectedDate;
        const isFlash = dateIso === calState.highlightedDate;
        const dayEvents = byDate[dateIso] || [];
        const dayHolidays = holidaysByDate[dateIso] || [];
        const isHoliday = dayHolidays.length > 0;
        const holidayTitle = isHoliday ? ` title="${_calEsc(dayHolidays.map(h => h.name).join(' • '))}"` : '';

        const cellCls = [
          'bui-cal-cell',
          inMonth ? '' : 'bui-cal-cell-muted',
          isHoliday ? 'is-holiday' : '',
          isSel ? 'is-selected' : '',
          isFlash ? 'bui-cal-ring-flash' : '',
        ].filter(Boolean).join(' ');

        const numCls = isToday
          ? 'inline-flex items-center justify-center w-6 h-6 rounded-full bg-[#2563EB] text-white text-[11px] font-bold leading-none hover:brightness-110 cursor-pointer'
          : (inMonth
            ? (isHoliday ? 'inline-flex items-center justify-center w-6 h-6 rounded-full text-xs font-semibold text-[#065F46] hover:bg-[#EAE8E2] cursor-pointer' : 'inline-flex items-center justify-center w-6 h-6 rounded-full text-xs font-semibold text-[#352116] hover:bg-[#EAE8E2] cursor-pointer')
            : 'inline-flex items-center justify-center w-6 h-6 rounded-full text-xs font-medium text-[#9BA09B] hover:bg-[#EAE8E2] cursor-pointer');

        const MAX_VISIBLE = isHoliday ? 2 : 3;
        const visibleEvents = dayEvents.slice(0, MAX_VISIBLE);
        const hiddenCount = Math.max(0, dayEvents.length - visibleEvents.length);

        const holChip = isHoliday
          ? `<div class="truncate px-1.5 py-0.5 rounded bg-[#065F46] text-white text-[10px] font-bold">${_calEsc(dayHolidays[0].name)}</div>`
          : '';

        const chipsHtml = visibleEvents.map(ev => {
          const st = _calBadgeStyle(ev.source);
          const shortT = _calShortTime(ev.time);
          return `<button type="button" onclick="openCalEventPopover('${_calEsc(ev.id)}', this, event)" class="bui-cal-chip ${st.buiChip}" title="${_calEsc(ev.title)}"><span class="truncate">${shortT ? `<strong class="mr-1 font-semibold">${_calEsc(shortT)}</strong>` : ''}${_calEsc(ev.title)}</span></button>`;
        }).join('');

        const moreHtml = hiddenCount > 0
          ? `<button type="button" data-cal-more="1" onclick="openCalDayMorePopover('${dateIso}', this, event)" class="text-left px-1.5 py-0.5 rounded text-[10px] font-bold text-[#352116] hover:bg-[#EAE8E2] transition cursor-pointer">${hiddenCount} more</button>`
          : '';

        return `
          <div onclick="selectCalendarDay('${dateIso}')"${holidayTitle} class="${cellCls}">
            <div class="pt-1.5 px-1.5 flex items-center justify-between shrink-0">
              <button type="button" onclick="openCalendarDayView('${dateIso}', event)" class="${numCls}" title="Open Day view">${dayNum}</button>
            </div>
            <div class="flex-1 min-h-0 flex flex-col gap-[3px] px-1.5 pb-1.5 pt-1 overflow-hidden">
              ${holChip}
              ${chipsHtml}
              ${moreHtml}
            </div>
          </div>
        `;
      };

      for (let i = 0; i < totalCells; i++) {
        if (i < startOffset) {
          const pd = prevDays - (startOffset - 1 - i);
          const pIso = `${prevY}-${String(prevM).padStart(2, '0')}-${String(pd).padStart(2, '0')}`;
          cells.push(renderDayCell(pIso, pd, false));
        } else if (i < startOffset + daysInMonth) {
          const d = i - startOffset + 1;
          const dateIso = `${year}-${String(month).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
          cells.push(renderDayCell(dateIso, d, true));
        } else {
          const nd = i - (startOffset + daysInMonth) + 1;
          const nIso = `${nextY}-${String(nextM).padStart(2, '0')}-${String(nd).padStart(2, '0')}`;
          cells.push(renderDayCell(nIso, nd, false));
        }
      }
      grid.innerHTML = cells.join('');
    }
  }

  // Selected Day list
  const selLabel = document.getElementById('calSelectedDateLabel');
  if (selLabel) selLabel.textContent = calState.selectedDate + (calState.selectedDate === calState.today ? ' (Today)' : '');

  const selList = document.getElementById('calSelectedDayList');
  if (selList) {
    const dayItems = byDate[calState.selectedDate] || [];
    const selHolidays = holidaysByDate[calState.selectedDate] || [];
    const holidayCards = selHolidays.map(h => `
      <div class="p-3 rounded-xl bg-[#C84B09] text-[#FFF9F6] border border-[#963604] shadow-xs space-y-1">
        <div class="text-[10px] font-extrabold uppercase tracking-wider text-[#FFE2D1]">Ngày lễ / Ngày đặc biệt</div>
        <div class="text-sm font-extrabold">${_calEsc(h.name)}</div>
        ${h.subtitle ? `<div class="text-[11px] text-[#FFE8DA]">${_calEsc(h.subtitle)}</div>` : ''}
      </div>
    `).join('');

    if (!selHolidays.length && !dayItems.length) {
      selList.innerHTML = '<p class="text-xs text-[#6F7C6B] py-4 text-center">No events on this day.</p>';
    } else {
      const eventCards = dayItems.map(ev => {
        const st = _calBadgeStyle(ev.source);
        const delBtn = ev.source === 'gcal'
          ? `<button type="button" onclick="openEditCalendarEvent('${_calEsc(ev.id)}')" class="text-[10px] text-[#6F7C6B] hover:text-[#3E5247] px-1 cursor-pointer" title="Edit">✎</button><button type="button" onclick="deleteCalendarEvent('${_calEsc(ev.id)}')" class="text-[10px] text-[#9BA59D] hover:text-[#D05D0A] px-1 cursor-pointer" title="Remove">✕</button>`
          : '';
        return `
          <div class="p-3 rounded-xl border bg-[#FFF0E9]/60 border-[#BABDB2]/80 space-y-1.5">
            <div class="flex items-center justify-between gap-2">
              <span class="px-2 py-0.5 rounded-md border text-[11px] font-bold ${st.chip}">${st.tag}</span>
              <div class="flex items-center gap-1">
                <span class="text-xs font-semibold text-[#6F7C6B]">${_calEsc(ev.time)}</span>
                ${delBtn}
              </div>
            </div>
            <div class="text-[13px] sm:text-sm font-extrabold text-[#352116] leading-snug">${_calEsc(ev.title)}</div>
            ${ev.subtitle ? `<div class="text-xs text-[#6F7C6B]">${_calEsc(ev.subtitle)}</div>` : ''}
            ${ev.location ? `<div class="text-xs text-[#3E5247]">📍 ${_calEsc(ev.location)}</div>` : ''}
          </div>
        `;
      }).join('');
      selList.innerHTML = holidayCards + eventCards;
    }
  }

  // Upcoming list (>= today in current filtered set)
  const upList = document.getElementById('calUpcomingList');
  if (upList) {
    const upcoming = filtered.filter(ev => ev.date >= calState.today).slice(0, 6);
    if (!upcoming.length) {
      upList.innerHTML = '<p class="text-xs text-[#6F7C6B] py-3 text-center">No upcoming events this month.</p>';
    } else {
      upList.innerHTML = upcoming.map(ev => {
        const st = _calBadgeStyle(ev.source);
        return `
          <div onclick="selectCalendarDay('${ev.date}')" class="flex items-center justify-between gap-2 p-2 rounded-xl bg-[#FFF0E9]/50 hover:bg-[#F2E4DC]/60 border border-[#BABDB2]/60 cursor-pointer transition">
            <div class="min-w-0">
              <div class="text-xs font-bold text-[#352116] truncate">${_calEsc(ev.title)}</div>
              <div class="text-[10px] text-[#6F7C6B]">${ev.date} • ${_calEsc(ev.time)}</div>
            </div>
            <span class="px-2 py-0.5 rounded-md border text-[10px] font-bold shrink-0 ${st.chip}">${st.tag}</span>
          </div>
        `;
      }).join('');
    }
  }

  const calSec = document.getElementById('section-calendar');
  if (window.lucide) window.lucide.createIcons({ root: calSec || document.body });
}

function openCalendarEventModal(dateOverride) {
  const modal = document.getElementById('calendarEventModal');
  if (!modal) return;
  const idEl = document.getElementById('calEvId');
  if (idEl) idEl.value = '';
  const tEl = document.getElementById('calEvModalTitle');
  if (tEl) tEl.textContent = 'Add Google Calendar Event';
  document.getElementById('calEvTitle').value = '';
  document.getElementById('calEvDate').value = dateOverride || calState.selectedDate || calState.today;
  document.getElementById('calEvStart').value = '09:00';
  document.getElementById('calEvEnd').value = '10:00';
  document.getElementById('calEvLocation').value = '';
  document.getElementById('calEvDesc').value = '';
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
  if (tEl) tEl.textContent = 'Edit Calendar Event';
  document.getElementById('calEvTitle').value = ev.title || '';
  document.getElementById('calEvDate').value = ev.date || calState.selectedDate;
  const parts = String(ev.time || '').split(' - ');
  document.getElementById('calEvStart').value = (parts[0] && parts[0].includes(':')) ? parts[0].slice(0, 5) : '09:00';
  document.getElementById('calEvEnd').value = (parts[1] && parts[1].includes(':')) ? parts[1].slice(0, 5) : '10:00';
  document.getElementById('calEvLocation').value = ev.location || '';
  document.getElementById('calEvDesc').value = ev.subtitle || '';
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
  const payload = {
    title: document.getElementById('calEvTitle').value.trim(),
    date: document.getElementById('calEvDate').value,
    start_time: document.getElementById('calEvStart').value,
    end_time: document.getElementById('calEvEnd').value,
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
    if (typeof showToast === 'function') showToast(editId ? 'Event updated!' : 'Event added to Google Calendar!', 'success');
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
    const res = await fetch('/api/calendar/sync', { method: 'POST' });
    const data = await res.json();
    await loadCalendarMonth();
    if (typeof showToast === 'function') {
      if (data.ok) {
        showToast(`Synced ${data.synced_count || 0} Google events to Turso!`, 'success');
      } else {
        showToast(data.error || 'Google Calendar sync skipped', 'info');
      }
    }
  } catch (err) {
    if (typeof showToast === 'function') showToast(err.message, 'error');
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


// ================= GOOGLE CALENDAR VIEW MODES (DAY / WEEK / MONTH / YEAR) =================
function _syncCalViewModeUI() {
  const labels = { day: 'Day', week: 'Week', month: 'Month', year: 'Year' };
  const lblEl = document.getElementById('calViewModeLabel');
  if (lblEl) lblEl.textContent = labels[calState.viewMode] || 'Month';
  document.querySelectorAll('#calViewDropdownMenu [data-cal-view]').forEach((btn) => {
    const active = btn.getAttribute('data-cal-view') === calState.viewMode;
    btn.className = active
      ? 'w-full flex items-center justify-between px-3 py-1.5 rounded-lg text-xs font-bold bg-[#EAE8E2] text-[#352116] cursor-pointer'
      : 'w-full flex items-center justify-between px-3 py-1.5 rounded-lg text-xs font-semibold text-[#352116] hover:bg-[#EAE8E2] cursor-pointer';
  });
}

function setCalendarViewMode(mode) {
  const valid = ['day', 'week', 'month', 'year'];
  calState.viewMode = valid.includes(mode) ? mode : 'month';
  closeCalPopovers();
  _syncCalViewModeUI();
  renderUnifiedCalendar();
}

function renderCalSidebarMiniCalendar(year, month, byDate, holidaysByDate) {
  const titleEl = document.getElementById('calSidebarMiniTitle');
  const gridEl = document.getElementById('calSidebarMiniGrid');
  if (!gridEl) return;
  if (titleEl) {
    titleEl.textContent = new Date(year, month - 1, 1).toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
  }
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
    const hasEv = (byDate[iso] || []).length > 0 || (holidaysByDate[iso] || []).length > 0;
    const cls = isToday
      ? 'bg-[#2563EB] text-white font-bold'
      : (isSel ? 'bg-[#3E5247] text-white font-bold' : 'text-[#352116] hover:bg-[#EAE8E2] font-medium');
    cells.push(`
      <button type="button" onclick="openCalendarDayView('${iso}', event)" class="relative h-7 w-7 mx-auto rounded-full text-[11px] flex items-center justify-center transition cursor-pointer ${cls}">
        <span>${d}</span>
        ${hasEv && !isToday && !isSel ? '<span class="absolute bottom-0.5 w-1 h-1 rounded-full bg-[#526F5D]"></span>' : ''}
      </button>
    `);
  }
  gridEl.innerHTML = cells.join('');
}

function renderDayTimeGrid(container, filteredEvents, holidaysByDate) {
  const dateIso = calState.selectedDate || calState.today;
  const [y, m, d] = dateIso.split('-').map(Number);
  const dt = new Date(y, (m || 1) - 1, d || 1);
  const wdLabel = dt.toLocaleDateString('en-US', { weekday: 'short' }).toUpperCase();
  const dayEvents = filteredEvents.filter(ev => ev.date === dateIso);
  const dayHolidays = holidaysByDate[dateIso] || [];
  const allDayEvents = dayEvents.filter(ev => !String(ev.time || '').includes(':'));

  const allDayHtml = [
    ...dayHolidays.map(h => `<div class="px-2.5 py-1 rounded-lg bg-[#065F46] text-white text-xs font-bold">${_calEsc(h.name)}</div>`),
    ...allDayEvents.map(ev => {
      const st = _calBadgeStyle(ev.source);
      return `<button type="button" onclick="openCalEventPopover('${_calEsc(ev.id)}', this, event)" class="bui-cal-chip ${st.buiChip} px-2.5 py-1 text-xs font-semibold">${_calEsc(ev.title)}</button>`;
    })
  ].join('');

  const hours = [];
  for (let h = 0; h <= 23; h++) hours.push(h);

  let html = '<div class="border border-[#BABDB2] rounded-2xl overflow-hidden bg-[#FFF9F6]">';
  html += `
    <div class="flex items-center justify-between px-4 py-3 bg-[#F2E4DC]/60 border-b border-[#BABDB2]">
      <div class="flex items-center gap-3">
        <div class="flex flex-col items-center">
          <span class="text-[10px] font-bold text-[#6F7C6B]">${wdLabel}</span>
          <span class="w-9 h-9 rounded-full ${dateIso === calState.today ? 'bg-[#2563EB] text-white' : 'bg-[#352116] text-white'} flex items-center justify-center text-base font-extrabold">${d}</span>
        </div>
        <div class="flex flex-wrap gap-1.5">${allDayHtml || '<span class="text-xs text-[#6F7C6B]">All-day clear</span>'}</div>
      </div>
      <button type="button" onclick="openCalendarEventModal('${dateIso}')" class="soft-cta-btn px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer">+ Add</button>
    </div>
  `;

  hours.forEach(h => {
    const hLabel = h === 0 ? '12 AM' : (h < 12 ? `${h} AM` : (h === 12 ? '12 PM' : `${h - 12} PM`));
    const slotItems = dayEvents.filter(ev => {
      const t = String(ev.time || '');
      return t.includes(':') && parseInt(t.slice(0, 2), 10) === h;
    });
    const evBlocks = slotItems.map(ev => {
      const st = _calBadgeStyle(ev.source);
      return `
        <button type="button" onclick="openCalEventPopover('${_calEsc(ev.id)}', this, event)" class="w-full text-left px-3 py-2 rounded-xl border ${st.buiChip} flex items-center justify-between gap-3 cursor-pointer hover:brightness-95 transition">
          <div class="min-w-0">
            <div class="text-xs font-bold truncate">${_calEsc(ev.title)}</div>
            <div class="text-[11px] opacity-80 truncate">${_calEsc(ev.time)}${ev.location ? ' • ' + _calEsc(ev.location) : ''}</div>
          </div>
          <span class="text-[10px] font-bold uppercase shrink-0">${_calEsc(st.tag)}</span>
        </button>
      `;
    }).join('');
    html += `
      <div data-cal-hour="${h}" class="grid grid-cols-12 border-b border-[#BABDB2]/40 min-h-[44px]">
        <div class="col-span-2 sm:col-span-1 px-2 py-2 text-right text-[10px] font-semibold text-[#6F7C6B] border-r border-[#BABDB2]/50 tabular-nums">${hLabel}</div>
        <div class="col-span-10 sm:col-span-11 p-1.5 space-y-1 hover:bg-[#F2E4DC]/20">${evBlocks}</div>
      </div>
    `;
  });
  html += '</div>';
  container.innerHTML = html;
  const sixAm = container.querySelector('[data-cal-hour="6"]');
  if (sixAm) sixAm.scrollIntoView({ block: 'start' });
}

function renderYearCalendarGrid(container, year, byDate, holidaysByDate) {
  const mNames = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const monthsHtml = mNames.map((name, mIdx) => {
    const m = mIdx + 1;
    const firstDay = new Date(year, mIdx, 1);
    const startOffset = (firstDay.getDay() + 6) % 7;
    const daysInMonth = new Date(year, m, 0).getDate();
    const cells = [];
    for (let i = 0; i < startOffset; i++) cells.push('<span class="h-6"></span>');
    for (let d = 1; d <= daysInMonth; d++) {
      const iso = `${year}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      const isToday = iso === calState.today;
      const hasEv = (byDate[iso] || []).length > 0 || (holidaysByDate[iso] || []).length > 0;
      const cls = isToday
        ? 'bg-[#2563EB] text-white font-bold'
        : (hasEv ? 'bg-[#D8EBE4] text-[#203329] font-bold hover:bg-[#C2DFD4]' : 'text-[#352116] hover:bg-[#EAE8E2]');
      cells.push(`<button type="button" onclick="openCalendarDayView('${iso}', event)" class="h-6 w-6 mx-auto rounded-full text-[11px] flex items-center justify-center cursor-pointer transition ${cls}">${d}</button>`);
    }
    return `
      <div class="bg-[#FFF9F6] border border-[#BABDB2]/80 rounded-2xl p-3 space-y-2">
        <button type="button" onclick="calState.viewMode='month'; loadCalendarMonth('${year}-${String(m).padStart(2, '0')}')" class="text-xs font-extrabold text-[#352116] hover:text-[#2563EB] cursor-pointer">${name}</button>
        <div class="grid grid-cols-7 gap-0.5 text-center text-[9px] font-bold text-[#6F7C6B]">
          <span>M</span><span>T</span><span>W</span><span>T</span><span>F</span><span>S</span><span>S</span>
        </div>
        <div class="grid grid-cols-7 gap-0.5 text-center">${cells.join('')}</div>
      </div>
    `;
  }).join('');
  container.innerHTML = `<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3 pb-2">${monthsHtml}</div>`;
}

function renderWeekTimeGrid(container, filteredEvents, holidaysByDate) {
  const anchorStr = calState.selectedDate || calState.today;
  const [ay, am, ad] = anchorStr.split('-').map(Number);
  const anchor = new Date(ay, am - 1, ad);
  const mondayOffset = (anchor.getDay() + 6) % 7;
  const monday = new Date(anchor);
  monday.setDate(anchor.getDate() - mondayOffset);

  const weekDays = [];
  for (let i = 0; i < 7; i++) {
    const d = new Date(monday);
    d.setDate(monday.getDate() + i);
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    weekDays.push({ iso, label: d.toLocaleDateString('en-US', { weekday: 'short', day: 'numeric' }) });
  }

  const byDate = {};
  filteredEvents.forEach(ev => {
    if (!byDate[ev.date]) byDate[ev.date] = [];
    byDate[ev.date].push(ev);
  });

  const hours = [];
  for (let h = 6; h <= 23; h++) hours.push(h);

  let html = '<div class="min-w-[680px] border border-[#BABDB2] rounded-xl overflow-hidden">';
  // Header row
  html += '<div class="grid grid-cols-8 bg-[#F2E4DC] border-b border-[#BABDB2] text-[11px] font-bold text-[#352116]">';
  html += '<div class="p-2 text-center text-[#6F7C6B]">Time</div>';
  weekDays.forEach(wd => {
    const isH = (holidaysByDate[wd.iso] || []).length > 0;
    const isT = wd.iso === calState.today;
    const isS = wd.iso === calState.selectedDate;
    const cls = isH ? 'bg-[#C9DACF] text-[#203329]' : (isT ? 'bg-[#FCF0E3] text-[#2563EB]' : (isS ? 'bg-white' : ''));
    html += `<button type="button" onclick="openCalendarDayView('${wd.iso}', event)" class="p-2 text-center border-l border-[#BABDB2]/70 cursor-pointer hover:brightness-95 ${cls}">${wd.label}</button>`;
  });
  html += '</div>';

  // All-day / tasks / subs / holidays strip
  html += '<div class="grid grid-cols-8 border-b border-[#BABDB2] bg-[#FFF0E9]/40 text-[10px]">';
  html += '<div class="p-1.5 text-center font-bold text-[#6F7C6B]">All day</div>';
  weekDays.forEach(wd => {
    const items = (byDate[wd.iso] || []).filter(e => !String(e.time || '').includes(':'));
    const hols = holidaysByDate[wd.iso] || [];
    const holBadges = hols.map(h => `<div class="truncate px-1 py-0.5 rounded bg-[#065F46] text-white font-bold">${_calEsc(h.name)}</div>`).join('');
    const evBadges = items.slice(0, 3).map(ev => {
      const st = _calBadgeStyle(ev.source);
      return `<button type="button" onclick="openCalEventPopover('${_calEsc(ev.id)}', this, event)" class="w-full text-left truncate px-1 py-0.5 rounded border font-semibold bui-cal-chip ${st.buiChip}">${_calEsc(ev.title)}</button>`;
    }).join('');
    html += `<div onclick="selectCalendarDay('${wd.iso}')" class="p-1 border-l border-[#BABDB2]/60 space-y-0.5 cursor-pointer">${holBadges}${evBadges}</div>`;
  });
  html += '</div>';

  // Hourly rows 06:00 -> 23:00
  hours.forEach(h => {
    const hStr = String(h).padStart(2, '0');
    html += '<div class="grid grid-cols-8 border-b border-[#BABDB2]/40 text-[10px] min-h-[38px]">';
    html += `<div class="px-1.5 py-1 text-right text-[#6F7C6B] font-semibold tabular-nums">${hStr}:00</div>`;
    weekDays.forEach(wd => {
      const slotItems = (byDate[wd.iso] || []).filter(ev => {
        const t = String(ev.time || '');
        return t.includes(':') && parseInt(t.slice(0, 2), 10) === h;
      });
      const chips = slotItems.map(ev => {
        const st = _calBadgeStyle(ev.source);
        return `<button type="button" onclick="openCalEventPopover('${_calEsc(ev.id)}', this, event)" class="w-full text-left truncate px-1.5 py-0.5 rounded bui-cal-chip ${st.buiChip} font-bold cursor-pointer" title="${_calEsc(ev.time + ' ' + ev.title)}">${_calEsc(ev.time.slice(0, 5))} ${_calEsc(ev.title)}</button>`;
      }).join('');
      html += `<div onclick="selectCalendarDay('${wd.iso}')" class="p-0.5 border-l border-[#BABDB2]/40 space-y-0.5 cursor-pointer hover:bg-[#F2E4DC]/30">${chips}</div>`;
    });
    html += '</div>';
  });
  html += '</div>';
  container.innerHTML = html;
}

// ================= DEBTS & SPLIT =================
async function loadDebts() {
  const listEl = document.getElementById('debtsList');
  const sumEl = document.getElementById('debtsSummaryRow') || document.getElementById('debtsSummaryText');
  if (!listEl) return;
  try {
    const res = await fetch('/api/debts', { credentials: 'same-origin' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const s = data.summary || {};
    const fmt = (n) => `${Math.round(Number(n || 0)).toLocaleString('vi-VN')} ₫`;
    if (sumEl) {
      sumEl.textContent = `Owed to you: ${fmt(s.owed_to_me)} • You owe: ${fmt(s.i_owe)} • Open: ${s.open_count || 0}`;
    }
    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = '<div class="text-xs text-[#6F7C6B] py-1 sm:col-span-2">No debts recorded yet.</div>';
      return;
    }
    listEl.innerHTML = items.map(d => {
      const isOwedToMe = d.direction === 'owed_to_me';
      const settled = d.status === 'settled';
      const badgeCls = settled ? 'bg-[#F2E4DC] text-[#6F7C6B]' : (isOwedToMe ? 'bg-[#EEF1ED] text-[#3E5247]' : 'bg-[#FCEEED] text-[#D05D0A]');
      const dirTxt = isOwedToMe ? 'Owes you' : 'You owe';
      return `
        <div class="p-3 rounded-xl border border-[#BABDB2]/80 bg-[#FFF0E9]/60 space-y-1.5 ${settled ? 'opacity-60' : ''}">
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-extrabold text-[#352116] truncate">${_calEsc(d.person)}</span>
            <span class="px-2 py-0.5 rounded-md text-[10px] font-bold ${badgeCls}">${settled ? 'Settled' : dirTxt}</span>
          </div>
          <div class="text-sm font-black tabular-nums ${isOwedToMe ? 'text-[#3E5247]' : 'text-[#D05D0A]'}">${fmt(d.amount)}</div>
          ${d.note || d.due_date ? `<div class="text-[11px] text-[#6F7C6B] truncate">${_calEsc(d.note)}${d.due_date ? ' • Due ' + d.due_date : ''}</div>` : ''}
          <div class="flex items-center justify-end gap-1.5 pt-1">
            <button type="button" onclick="toggleSettleDebt(${d.id})" class="px-2 py-0.5 rounded-lg bg-[#FFF9F6] border border-[#BABDB2] text-[10px] font-bold text-[#3E5247] cursor-pointer">${settled ? 'Reopen' : '✓ Settled'}</button>
            <button type="button" onclick="deleteDebt(${d.id})" class="px-2 py-0.5 rounded-lg bg-[#FFF9F6] border border-[#BABDB2] text-[10px] font-bold text-[#D05D0A] cursor-pointer">✕</button>
          </div>
        </div>
      `;
    }).join('');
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
            <span class="px-2 py-0.5 rounded-md bg-[#EEF1ED] text-[#3E5247] text-[10px] font-bold">${_calEsc(n.category || 'Personal')}</span>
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

// ================= STUDIO DARK MODE WITH RADIAL REVEAL =================
function _syncThemeColorMeta(isDark) {
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', isDark ? '#0F1110' : '#ECEAE4');
}

function _syncSettingsThemeButton(isDark) {
  const icon = document.getElementById('settingsThemeIcon');
  const label = document.getElementById('settingsThemeLabel');
  if (icon) icon.textContent = isDark ? '☀️' : '🌙';
  if (label) label.textContent = isDark ? 'Light Mode' : 'Dark Mode';
}

function _applyThemeToggleDom() {
  const isDark = document.documentElement.classList.toggle('warm-dark');
  localStorage.setItem('lh_theme', isDark ? 'warm-dark' : 'light');
  _syncThemeColorMeta(isDark);
  const btn = document.getElementById('themeToggleBtn');
  if (btn) btn.textContent = isDark ? '☀️' : '🌙';
  _syncSettingsThemeButton(isDark);
  window.dispatchEvent(new CustomEvent('lh:themechange', { detail: { isDark } }));
}

function toggleWarmDarkMode(ev) {
  let x = window.innerWidth - 36;
  let y = 28;
  const btn = document.getElementById('themeToggleBtn');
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
    document.startViewTransition(() => _applyThemeToggleDom());
  } else {
    _applyThemeToggleDom();
  }
}

document.addEventListener('DOMContentLoaded', () => {
  const isDark = document.documentElement.classList.contains('warm-dark');
  _syncThemeColorMeta(isDark);
  const btn = document.getElementById('themeToggleBtn');
  if (btn) btn.textContent = isDark ? '☀️' : '🌙';
  _syncSettingsThemeButton(isDark);
});
