// ================= MONTHLY BUDGETS =================
async function loadMonthlyBudgets() {
  const grid = document.getElementById('monthlyBudgetsGrid');
  if (!grid) return;
  const monthVal = (typeof state !== 'undefined' && state.selectedMonth && state.selectedMonth !== 'all')
    ? state.selectedMonth
    : '';
  const q = monthVal ? `?month=${encodeURIComponent(monthVal)}` : '';
  try {
    const res = await fetch(`/api/budgets${q}`);
    if (!res.ok) return;
    const data = await res.json();
    const badge = document.getElementById('budgetsMonthBadge');
    if (badge && data.month) badge.textContent = data.month;
    renderMonthlyBudgets(data.items || []);
  } catch (e) {
    console.warn('[Budgets] Load error:', e);
  }
}

function renderMonthlyBudgets(items) {
  const grid = document.getElementById('monthlyBudgetsGrid');
  if (!grid) return;
  if (!items.length) {
    grid.innerHTML = '<div class="text-xs text-[#6F7C6B]">No expense categories available.</div>';
    return;
  }
  const fmt = (n) => `${Math.round(Number(n || 0)).toLocaleString('vi-VN')} ₫`;
  grid.innerHTML = items.map((b) => {
    const hasLimit = b.monthly_limit > 0;
    const pct = Math.min(100, Math.max(0, Number(b.pct || 0)));
    const barColor = b.status === 'exceeded' ? 'var(--soft-negative)' : (b.status === 'warning' ? 'var(--soft-warn)' : 'var(--soft-accent)');
    const badgeHtml = !hasLimit
      ? '<span class="text-[10px] font-semibold text-[#9BA59D]">No limit</span>'
      : (b.status === 'exceeded'
        ? `<span class="text-[10px] font-extrabold text-[#D05D0A]">${b.pct}% (Over)</span>`
        : (b.status === 'warning'
          ? `<span class="text-[10px] font-extrabold text-[#6F7C6B]">${b.pct}%</span>`
          : `<span class="text-[10px] font-bold text-[#3E5247]">${b.pct}%</span>`));
    const safeCat = String(b.category || '').replace(/'/g, "\\'");
    return `
      <div onclick="editCategoryBudget('${safeCat}', ${b.monthly_limit})" class="bg-[#FFF0E9]/70 hover:bg-[#F2E4DC]/70 rounded-xl border border-[#BABDB2]/80 p-3 cursor-pointer transition space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <span class="text-xs font-bold text-[#352116] truncate">${b.category}</span>
          ${badgeHtml}
        </div>
        <div class="flex items-center justify-between text-[11px] tabular-nums text-[#6F7C6B]">
          <span>Spent: <strong class="text-[#352116]">${fmt(b.spent)}</strong></span>
          <span>${hasLimit ? '/ ' + fmt(b.monthly_limit) : 'Click to set'}</span>
        </div>
        <div class="w-full h-1.5 rounded-full bg-[#E6DDD6] overflow-hidden">
          <div class="h-full rounded-full transition-all duration-500" style="width: ${hasLimit ? pct : 0}%; background-color: ${barColor}"></div>
        </div>
      </div>
    `;
  }).join('');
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
    }
  } catch (e) {
    console.warn('[Budgets] Update error:', e);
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

async function loadCalendarMonth(monthOverride) {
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

function goCalendarToday() {
  const m = calState.today.slice(0, 7);
  calState.selectedDate = calState.today;
  loadCalendarMonth(m);
}

function setCalendarFilter(f) {
  calState.filter = f;
  ['all', 'gcal', 'task', 'subscription', 'birthday'].forEach(key => {
    const btn = document.getElementById(`calFilter_${key}`);
    if (!btn) return;
    if (key === f) {
      btn.className = 'px-3 py-1 rounded-xl text-xs font-bold bg-[#3E5247] text-[#FFF9F6] cursor-pointer shrink-0 whitespace-nowrap';
    } else {
      btn.className = 'px-3 py-1 rounded-xl text-xs font-semibold bg-[#FFF0E9] text-[#6F7C6B] border border-[#BABDB2] cursor-pointer shrink-0 whitespace-nowrap';
    }
  });
  renderUnifiedCalendar();
}

function selectCalendarDay(dateIso) {
  calState.selectedDate = dateIso;
  renderUnifiedCalendar();
}

function _calBadgeStyle(source) {
  if (source === 'gcal') return { chip: 'bg-[#EEF1ED] text-[#3E5247] border-[#CFD5CE]', tag: 'Google' };
  if (source === 'subscription') return { chip: 'bg-[#FCF0E3] text-[#D05D0A] border-[#E7A366]', tag: 'Sub' };
  if (source === 'birthday') return { chip: 'bg-[#FCEEED] text-[#B34E06] border-[#E7A366]', tag: 'Birthday' };
  return { chip: 'bg-[#F2E4DC] text-[#352116] border-[#BABDB2]', tag: 'Task' };
}

function renderUnifiedCalendar() {
  const [year, month] = calState.month.split('-').map(Number);
  const titleEl = document.getElementById('calMonthTitle');
  if (titleEl) {
    const dt = new Date(year, month - 1, 1);
    titleEl.textContent = dt.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
  }

  const gBadge = document.getElementById('calGoogleStatusBadge');
  if (gBadge) {
    if (calState.googleConnected) {
      gBadge.textContent = calState.lastSync ? `Synced • ${calState.lastSync}` : 'Google Calendar';
      gBadge.className = 'hidden sm:inline-block text-[11px] px-2.5 py-1 rounded-full bg-[#EEF1ED] text-[#3E5247] font-bold border border-[#CFD5CE] max-w-[165px] truncate shrink-0';
    } else {
      gBadge.textContent = calState.lastSync ? `Local (${calState.lastSync})` : 'Local Calendar';
      gBadge.className = 'hidden sm:inline-block text-[11px] px-2.5 py-1 rounded-full bg-[#FCF0E3] text-[#D05D0A] font-semibold border border-[#E7A366] max-w-[165px] truncate shrink-0';
    }
  }

  const cSum = document.getElementById('calCountsSummary');
  if (cSum) {
    const c = calState.counts || {};
    cSum.textContent = `${c.gcal || 0} Google • ${c.task || 0} Tasks • ${c.subscription || 0} Subs • ${c.birthday || 0} Birthdays`;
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
  if (calState.viewMode === 'week') {
    if (grid) grid.classList.add('hidden');
    if (monthHdr) monthHdr.classList.add('hidden');
    if (weekGrid) {
      weekGrid.classList.remove('hidden');
      renderWeekTimeGrid(weekGrid, filtered, holidaysByDate);
    }
  } else {
    if (weekGrid) weekGrid.classList.add('hidden');
    if (monthHdr) monthHdr.classList.remove('hidden');
    if (grid) {
      grid.classList.remove('hidden');
      const firstDay = new Date(year, month - 1, 1);
      const startOffset = (firstDay.getDay() + 6) % 7; // Monday = 0
      const daysInMonth = new Date(year, month, 0).getDate();
      const cells = [];

      for (let i = 0; i < startOffset; i++) {
        cells.push('<div class="min-h-[68px] rounded-xl bg-[#FFF0E9]/30 border border-transparent"></div>');
      }

      for (let d = 1; d <= daysInMonth; d++) {
        const dateIso = `${year}-${String(month).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
        const isToday = dateIso === calState.today;
        const isSel = dateIso === calState.selectedDate;
        const dayEvents = byDate[dateIso] || [];
        const dayHolidays = holidaysByDate[dateIso] || [];
        const isHoliday = dayHolidays.length > 0;

        const borderCls = isHoliday
          ? (isSel
            ? 'border-[#3E5247] ring-2 ring-[#3E5247]/40 bg-[#BDD2C5]'
            : (isToday ? 'border-[#D05D0A] ring-1 ring-[#D05D0A] bg-[#C9DACF]' : 'border-[#3E5247] bg-[#C9DACF] hover:bg-[#BBD0C2]'))
          : (isSel
            ? 'border-[#3E5247] ring-2 ring-[#3E5247]/20 bg-white'
            : (isToday ? 'border-[#D05D0A] bg-[#FCF0E3]/40' : 'border-[#BABDB2]/70 bg-[#FFF0E9]/50 hover:bg-white'));

        const holidayTitle = isHoliday ? ` title="${_calEsc(dayHolidays.map(h => h.name).join(' • '))}"` : '';

        const chips = dayEvents.slice(0, 3).map(ev => {
          const st = _calBadgeStyle(ev.source);
          return `<div class="truncate px-2 py-0.5 rounded-md border text-[11px] sm:text-xs font-semibold leading-tight ${st.chip}">${_calEsc(ev.title)}</div>`;
        }).join('');
        const more = dayEvents.length > 3 ? `<div class="text-[11px] font-bold text-[#6F7C6B] px-1">+${dayEvents.length - 3} more</div>` : '';

        cells.push(`
          <div onclick="selectCalendarDay('${dateIso}')"${holidayTitle} class="h-full min-h-[84px] rounded-xl border p-2 cursor-pointer transition flex flex-col gap-1 overflow-hidden ${borderCls}">
            <div class="flex items-center justify-between shrink-0">
              <span class="text-xs sm:text-sm font-extrabold ${isToday ? 'px-1.5 py-0.5 rounded-md bg-[#D05D0A] text-white' : (isHoliday ? 'text-[#203329]' : 'text-[#352116]')}">${d}</span>
            </div>
            <div class="space-y-1 overflow-hidden flex-1 min-h-0">${chips}${more}</div>
          </div>
        `);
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
  modal.classList.remove('hidden');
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
  modal.classList.remove('hidden');
}

function closeCalendarEventModal() {
  const modal = document.getElementById('calendarEventModal');
  if (modal) modal.classList.add('hidden');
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


// ================= CALENDAR WEEK TIME-GRID (06:00-23:00) =================
function setCalendarViewMode(mode) {
  calState.viewMode = mode === 'week' ? 'week' : 'month';
  const mBtn = document.getElementById('calViewBtn_month');
  const wBtn = document.getElementById('calViewBtn_week');
  if (mBtn && wBtn) {
    if (calState.viewMode === 'week') {
      wBtn.className = 'px-2.5 py-1 rounded-lg font-bold bg-[#3E5247] text-[#FFF9F6] cursor-pointer';
      mBtn.className = 'px-2.5 py-1 rounded-lg font-semibold text-[#6F7C6B] cursor-pointer';
    } else {
      mBtn.className = 'px-2.5 py-1 rounded-lg font-bold bg-[#3E5247] text-[#FFF9F6] cursor-pointer';
      wBtn.className = 'px-2.5 py-1 rounded-lg font-semibold text-[#6F7C6B] cursor-pointer';
    }
  }
  renderUnifiedCalendar();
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
    const cls = isH ? 'bg-[#C9DACF] text-[#203329]' : (isT ? 'bg-[#FCF0E3] text-[#D05D0A]' : (isS ? 'bg-white' : ''));
    html += `<div onclick="selectCalendarDay('${wd.iso}')" class="p-2 text-center border-l border-[#BABDB2]/70 cursor-pointer ${cls}">${wd.label}</div>`;
  });
  html += '</div>';

  // All-day / tasks / subs / holidays strip
  html += '<div class="grid grid-cols-8 border-b border-[#BABDB2] bg-[#FFF0E9]/40 text-[10px]">';
  html += '<div class="p-1.5 text-center font-bold text-[#6F7C6B]">All day</div>';
  weekDays.forEach(wd => {
    const items = (byDate[wd.iso] || []).filter(e => !String(e.time || '').includes(':'));
    const hols = holidaysByDate[wd.iso] || [];
    const holBadges = hols.map(h => `<div class="truncate px-1 py-0.5 rounded bg-[#C84B09] text-white font-bold">${_calEsc(h.name)}</div>`).join('');
    const evBadges = items.slice(0, 3).map(ev => {
      const st = _calBadgeStyle(ev.source);
      return `<div class="truncate px-1 py-0.5 rounded border font-semibold ${st.chip}">${_calEsc(ev.title)}</div>`;
    }).join('');
    html += `<div onclick="selectCalendarDay('${wd.iso}')" class="p-1 border-l border-[#BABDB2]/60 space-y-0.5 cursor-pointer">${holBadges}${evBadges}</div>`;
  });
  html += '</div>';

  // Hourly rows 06:00 -> 23:00
  hours.forEach(h => {
    const hStr = String(h).padStart(2, '0');
    html += '<div class="grid grid-cols-8 border-b border-[#BABDB2]/40 text-[10px] min-h-[34px]">';
    html += `<div class="px-1.5 py-1 text-right text-[#6F7C6B] font-semibold tabular-nums">${hStr}:00</div>`;
    weekDays.forEach(wd => {
      const slotItems = (byDate[wd.iso] || []).filter(ev => {
        const t = String(ev.time || '');
        return t.includes(':') && parseInt(t.slice(0, 2), 10) === h;
      });
      const chips = slotItems.map(ev => `<div class="truncate px-1.5 py-0.5 rounded bg-[#EEF1ED] border border-[#CFD5CE] text-[#3E5247] font-bold" title="${_calEsc(ev.time + ' ' + ev.title)}">${_calEsc(ev.time.slice(0, 5))} ${_calEsc(ev.title)}</div>`).join('');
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
    const res = await fetch('/api/debts');
    if (!res.ok) return;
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
  const res = await fetch(`/api/debts/${id}/settle`, { method: 'POST' });
  if (res.ok) await loadDebts();
}

async function deleteDebt(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Debt Entry',
    message: 'Delete this debt entry?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  const res = await fetch(`/api/debts/${id}`, { method: 'DELETE' });
  if (res.ok) await loadDebts();
}

// ================= AI MEMORY MANAGER =================
function openAiMemoryModal() {
  const modal = document.getElementById('aiMemoryModal');
  if (modal) {
    modal.classList.remove('hidden');
    loadAiMemories();
  }
}

function closeAiMemoryModal() {
  const modal = document.getElementById('aiMemoryModal');
  if (modal) modal.classList.add('hidden');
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
  await fetch('/api/notes', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title: formRes.title.trim(), content: formRes.content.trim(), category: (formRes.category || 'Personal').trim(), is_pinned: 1 })
  });
  await loadAiMemories();
}

async function deleteAiMemory(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete AI Memory',
    message: 'Delete this AI memory note?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  await fetch(`/api/notes/${id}`, { method: 'DELETE' });
  await loadAiMemories();
}

// ================= STUDIO DARK MODE WITH RADIAL REVEAL =================
function _syncThemeColorMeta(isDark) {
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', isDark ? '#0F1110' : '#ECEAE4');
}

function _applyThemeToggleDom() {
  const isDark = document.documentElement.classList.toggle('warm-dark');
  localStorage.setItem('lh_theme', isDark ? 'warm-dark' : 'light');
  _syncThemeColorMeta(isDark);
  const btn = document.getElementById('themeToggleBtn');
  if (btn) btn.textContent = isDark ? '☀️' : '🌙';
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
});
