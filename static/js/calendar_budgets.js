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
    const barColor = b.status === 'exceeded' ? '#D05D0A' : (b.status === 'warning' ? '#E7A366' : '#3E5247');
    const badgeHtml = !hasLimit
      ? '<span class="text-[10px] font-semibold text-[#9BA59D]">No limit</span>'
      : (b.status === 'exceeded'
        ? `<span class="text-[10px] font-extrabold text-[#D05D0A]">${b.pct}% (Over)</span>`
        : (b.status === 'warning'
          ? `<span class="text-[10px] font-extrabold text-[#B34E06]">${b.pct}%</span>`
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
  const val = prompt(`Monthly budget limit (VND) for "${category}" (0 to remove limit):`, currentLimit > 0 ? String(currentLimit) : '');
  if (val === null) return;
  const num = Number(String(val).replace(/[^\d.]/g, '')) || 0;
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
    grid.innerHTML = '<div class="col-span-7 py-10 text-center text-xs text-[#6F7C6B]">Loading calendar...</div>';
  }
  try {
    const res = await fetch(`/api/calendar/month?month=${encodeURIComponent(calState.month)}`);
    if (!res.ok) return;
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
      btn.className = 'px-3 py-1 rounded-xl text-xs font-bold bg-[#3E5247] text-[#FFF9F6] cursor-pointer';
    } else {
      btn.className = 'px-3 py-1 rounded-xl text-xs font-semibold bg-[#FFF0E9] text-[#6F7C6B] border border-[#BABDB2] cursor-pointer';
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
      gBadge.textContent = calState.lastSync ? `Synced • ${calState.lastSync}` : 'Google Calendar: Connected';
      gBadge.className = 'text-[11px] px-2.5 py-1 rounded-full bg-[#EEF1ED] text-[#3E5247] font-bold border border-[#CFD5CE]';
    } else {
      gBadge.textContent = calState.lastSync ? `Saved in Turso (${calState.lastSync})` : 'Turso Local Calendar';
      gBadge.className = 'text-[11px] px-2.5 py-1 rounded-full bg-[#FCF0E3] text-[#D05D0A] font-semibold border border-[#E7A366]';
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
  if (grid) {
    const firstDay = new Date(year, month - 1, 1);
    const startOffset = (firstDay.getDay() + 6) % 7; // Monday = 0
    const daysInMonth = new Date(year, month, 0).getDate();
    const cells = [];

    for (let i = 0; i < startOffset; i++) {
      cells.push('<div class="min-h-[92px] rounded-xl bg-[#FFF0E9]/30 border border-transparent"></div>');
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
        return `<div class="truncate px-1.5 py-0.5 rounded-md border text-[10px] font-semibold leading-tight ${st.chip}">${_calEsc(ev.title)}</div>`;
      }).join('');
      const more = dayEvents.length > 3 ? `<div class="text-[10px] font-bold text-[#6F7C6B] px-1">+${dayEvents.length - 3} more</div>` : '';

      cells.push(`
        <div onclick="selectCalendarDay('${dateIso}')"${holidayTitle} class="min-h-[92px] rounded-xl border p-1.5 cursor-pointer transition flex flex-col gap-1 ${borderCls}">
          <div class="flex items-center justify-between">
            <span class="text-xs font-extrabold ${isToday ? 'px-1.5 py-0.5 rounded-md bg-[#D05D0A] text-white' : (isHoliday ? 'text-[#203329]' : 'text-[#352116]')}">${d}</span>
            ${dayEvents.length ? `<span class="text-[10px] ${isHoliday ? 'text-[#2F4037]' : 'text-[#6F7C6B]'} font-bold">${dayEvents.length}</span>` : ''}
          </div>
          <div class="space-y-0.5 overflow-hidden">${chips}${more}</div>
        </div>
      `);
    }
    grid.innerHTML = cells.join('');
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
          ? `<button type="button" onclick="deleteCalendarEvent('${_calEsc(ev.id)}')" class="text-[10px] text-[#9BA59D] hover:text-[#D05D0A] px-1 cursor-pointer" title="Remove">✕</button>`
          : '';
        return `
          <div class="p-2.5 rounded-xl border bg-[#FFF0E9]/60 border-[#BABDB2]/80 space-y-1">
            <div class="flex items-center justify-between gap-2">
              <span class="px-2 py-0.5 rounded-md border text-[10px] font-bold ${st.chip}">${st.tag}</span>
              <div class="flex items-center gap-1">
                <span class="text-[11px] font-semibold text-[#6F7C6B]">${_calEsc(ev.time)}</span>
                ${delBtn}
              </div>
            </div>
            <div class="text-xs font-extrabold text-[#352116]">${_calEsc(ev.title)}</div>
            ${ev.subtitle ? `<div class="text-[11px] text-[#6F7C6B]">${_calEsc(ev.subtitle)}</div>` : ''}
            ${ev.location ? `<div class="text-[11px] text-[#3E5247]">📍 ${_calEsc(ev.location)}</div>` : ''}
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

  if (window.lucide) window.lucide.createIcons();
}

function openCalendarEventModal(dateOverride) {
  const modal = document.getElementById('calendarEventModal');
  if (!modal) return;
  document.getElementById('calEvTitle').value = '';
  document.getElementById('calEvDate').value = dateOverride || calState.selectedDate || calState.today;
  document.getElementById('calEvStart').value = '09:00';
  document.getElementById('calEvEnd').value = '10:00';
  document.getElementById('calEvLocation').value = '';
  document.getElementById('calEvDesc').value = '';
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
  const payload = {
    title: document.getElementById('calEvTitle').value.trim(),
    date: document.getElementById('calEvDate').value,
    start_time: document.getElementById('calEvStart').value,
    end_time: document.getElementById('calEvEnd').value,
    location: document.getElementById('calEvLocation').value.trim(),
    description: document.getElementById('calEvDesc').value.trim(),
  };
  try {
    const res = await fetch('/api/calendar/events', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Failed to create event');
    closeCalendarEventModal();
    calState.selectedDate = payload.date;
    await loadCalendarMonth(payload.date.slice(0, 7));
    if (typeof showToast === 'function') showToast('Event added to Google Calendar!', 'success');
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
  if (!confirm('Remove this calendar event?')) return;
  try {
    const res = await fetch(`/api/calendar/events/${encodeURIComponent(eventId)}`, { method: 'DELETE' });
    if (res.ok) await loadCalendarMonth();
  } catch (err) {
    console.warn('[Calendar] Delete error:', err);
  }
}
