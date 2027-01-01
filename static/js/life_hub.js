
// Global App Font Family matching Vintage Editorial System
const APP_FONT_FAMILY = "-apple-system, BlinkMacSystemFont, 'SF Pro Display', 'SF Pro Text', 'Helvetica Neue', Arial, sans-serif";
if (typeof Chart !== 'undefined' && Chart.defaults) {
  Chart.defaults.font.family = APP_FONT_FAMILY;
}

// =========================================================================
// ANIMATE-UI ENGINE (Micro-interactions, Springs, Sliding Pills, Numbers, Ripples)
// Inspired by: imskyleen/animate-ui
// =========================================================================

// 1. Curved-Notch Soft Capsule Dock & Wavy Boundary Rail Engine
let _sidebarWaveCurrentY = null;
let _sidebarWaveRafId = null;

function _buildRoundedRightShellPath(Wr, Hr, cr, cxLocal, cyLocal, R, rf) {
  const x0 = 0.5;
  const xMax = Math.max(cr * 2 + 20, Wr - 0.5);
  const y0 = 0.5;
  const yMax = Math.max(cr * 2 + 20, Hr - 0.5);

  const fdx = Math.max(1, (x0 + rf) - cxLocal);
  const dy = fdx < (R + rf) ? Math.sqrt((R + rf) * (R + rf) - fdx * fdx) : 28.844;
  const ratio = R / (R + rf);
  const tx = (cxLocal + fdx * ratio).toFixed(2);
  const tyOff = dy * ratio;

  const cy = Math.max(y0 + cr + dy + 2, Math.min(yMax - cr - dy - 2, cyLocal));
  const yTopTan = (cy - dy).toFixed(2);
  const yBotTan = (cy + dy).toFixed(2);
  const yArcTop = (cy - tyOff).toFixed(2);
  const yArcBot = (cy + tyOff).toFixed(2);

  return [
    `M ${x0 + cr},${y0}`,
    `L ${xMax - cr},${y0}`,
    `A ${cr},${cr} 0 0 1 ${xMax},${y0 + cr}`,
    `L ${xMax},${yMax - cr}`,
    `A ${cr},${cr} 0 0 1 ${xMax - cr},${yMax}`,
    `L ${x0 + cr},${yMax}`,
    `A ${cr},${cr} 0 0 1 ${x0},${yMax - cr}`,
    `L ${x0},${yBotTan}`,
    `A ${rf},${rf} 0 0 1 ${tx},${yArcBot}`,
    `A ${R},${R} 0 0 0 ${tx},${yArcTop}`,
    `A ${rf},${rf} 0 0 1 ${x0},${yTopTan}`,
    `L ${x0},${y0 + cr}`,
    `A ${cr},${cr} 0 0 1 ${x0 + cr},${y0}`,
    'Z',
  ].join(' ');
}

function _renderSidebarWaveSvg(notchY) {
  const sidebar = document.getElementById('appSidebar');
  const inner = document.getElementById('sidebarCapsuleInner');
  const svg = document.getElementById('sidebarWaveSvg');
  const capPath = document.getElementById('sidebarCapsulePath');
  if (!sidebar || !inner || !svg || !capPath) return;

  const sbRect = sidebar.getBoundingClientRect();
  const inRect = inner.getBoundingClientRect();
  const H = Math.max(200, Math.round(sbRect.height || window.innerHeight));
  const W = Math.max(70, Math.round(sbRect.width || 74));
  if (sbRect.width < 10) return;

  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);

  // Capsule bounds relative to #appSidebar (cx = 37, width = 50, r = 25)
  const xL = 12;
  const xR = 62;
  const r = 25;
  const R = 25;
  const rf = 12;
  const fdx = 68 - (xR - rf); // 18px
  const dy = Math.sqrt((R + rf) * (R + rf) - fdx * fdx); // 32.326px
  const ratio = R / (R + rf);
  const txL = (68 - fdx * ratio).toFixed(2);
  const tyOff = dy * ratio;

  const topY = Math.max(6, inRect.top - sbRect.top);
  const botY = Math.min(H - 6, inRect.bottom - sbRect.top);
  const minCy = topY + r + dy + 1;
  const maxCy = botY - r - dy - 1;
  const cy = Math.max(minCy, Math.min(maxCy, notchY));

  const yTopTan = (cy - dy).toFixed(2);
  const yBotTan = (cy + dy).toFixed(2);
  const yArcTop = (cy - tyOff).toFixed(2);
  const yArcBot = (cy + tyOff).toFixed(2);

  const capsuleD = [
    `M ${xL},${topY + r}`,
    `A ${r},${r} 0 0 1 ${xR},${topY + r}`,
    `L ${xR},${yTopTan}`,
    `A ${rf},${rf} 0 0 1 ${txL},${yArcTop}`,
    `A ${R},${R} 0 0 0 ${txL},${yArcBot}`,
    `A ${rf},${rf} 0 0 1 ${xR},${yBotTan}`,
    `L ${xR},${botY - r}`,
    `A ${r},${r} 0 0 1 ${xL},${botY - r}`,
    'Z',
  ].join(' ');
  capPath.setAttribute('d', capsuleD);
}

function updateSlidingPills(activeTabKey, instant = false) {
  if (!activeTabKey) activeTabKey = lifeState.currentTab || 'dashboard';
  const sidebar = document.getElementById('appSidebar');
  const activeBtn = document.getElementById(`navTab${activeTabKey.charAt(0).toUpperCase() + activeTabKey.slice(1)}`);
  if (!sidebar || !activeBtn) return;

  const sbRect = sidebar.getBoundingClientRect();
  if (sbRect.width < 10) return;
  const btnRect = activeBtn.getBoundingClientRect();
  const targetY = (btnRect.top - sbRect.top) + (btnRect.height / 2);

  if (instant || _sidebarWaveCurrentY === null || Math.abs(_sidebarWaveCurrentY - targetY) < 0.5) {
    if (_sidebarWaveRafId) {
      cancelAnimationFrame(_sidebarWaveRafId);
      _sidebarWaveRafId = null;
    }
    _sidebarWaveCurrentY = targetY;
    _renderSidebarWaveSvg(targetY);
    return;
  }

  const reduced = typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduced) {
    _sidebarWaveCurrentY = targetY;
    _renderSidebarWaveSvg(targetY);
    return;
  }

  if (_sidebarWaveRafId) cancelAnimationFrame(_sidebarWaveRafId);
  const startY = _sidebarWaveCurrentY;
  const deltaY = targetY - startY;
  const startTime = performance.now();
  const duration = 560;

  function step(now) {
    const t = Math.min(1, (now - startTime) / duration);
    const ease = 1 - Math.pow(1 - t, 4);
    _sidebarWaveCurrentY = startY + deltaY * ease;
    _renderSidebarWaveSvg(_sidebarWaveCurrentY);
    if (t < 1) {
      _sidebarWaveRafId = requestAnimationFrame(step);
    } else {
      _sidebarWaveRafId = null;
    }
  }
  _sidebarWaveRafId = requestAnimationFrame(step);
}

function initSidebarHoverTooltips() {
  if (window._sidebarHoverTooltipInit) return;
  window._sidebarHoverTooltipInit = true;
  let tip = document.getElementById('sidebarHoverTooltip');
  if (!tip) {
    tip = document.createElement('div');
    tip.id = 'sidebarHoverTooltip';
    tip.className = 'sidebar-hover-pill-tooltip hidden';
    document.body.appendChild(tip);
  }
  const hideTip = () => {
    tip.classList.remove('visible');
    tip.classList.add('hidden');
  };
  document.querySelectorAll('#appSidebar .sidebar-dock-btn[data-tooltip]').forEach((btn) => {
    btn.addEventListener('mouseenter', () => {
      if (window.innerWidth < 768) return;
      const text = btn.getAttribute('data-tooltip');
      if (!text) return;
      const rect = btn.getBoundingClientRect();
      tip.textContent = text;
      tip.style.left = `${Math.round(rect.right + 12)}px`;
      tip.style.top = `${Math.round(rect.top + rect.height / 2)}px`;
      tip.classList.remove('hidden');
      requestAnimationFrame(() => tip.classList.add('visible'));
    });
    btn.addEventListener('mouseleave', hideTip);
    btn.addEventListener('click', hideTip);
  });
  window.addEventListener('scroll', hideTip, { passive: true });
}

document.addEventListener('DOMContentLoaded', () => {
  initSidebarHoverTooltips();
  const syncInstant = () => updateSlidingPills(lifeState.currentTab || 'dashboard', true);
  requestAnimationFrame(syncInstant);
  setTimeout(syncInstant, 80);

  const inner = document.getElementById('sidebarCapsuleInner');
  const sidebar = document.getElementById('appSidebar');
  const rightShell = document.getElementById('rightMainShell');
  if (typeof ResizeObserver !== 'undefined') {
    const ro = new ResizeObserver(syncInstant);
    if (inner) ro.observe(inner);
    if (sidebar) ro.observe(sidebar);
    if (rightShell) ro.observe(rightShell);
  }
  const lockBtn = document.getElementById('sidebarLockBtn');
  if (lockBtn && typeof MutationObserver !== 'undefined') {
    new MutationObserver(syncInstant).observe(lockBtn, { attributes: true, attributeFilter: ['class'] });
  }
  window.addEventListener('app:unlocked', () => setTimeout(syncInstant, 50));
});

window.addEventListener('resize', () => {
  if (lifeState.currentTab) updateSlidingPills(lifeState.currentTab, true);
});

// 2. Rolling Number Counter (Odometer Animation)
function animateNumberValue(elOrId, targetValue, duration = 350, formatFn = null) {
  const el = typeof elOrId === 'string' ? document.getElementById(elOrId) : elOrId;
  if (!el) return;

  if (el._animRafId) {
    cancelAnimationFrame(el._animRafId);
    el._animRafId = null;
  }

  const prevStored = Number(el.dataset.animValue);
  const startValue = Number.isFinite(prevStored) ? prevStored : 0;
  el.dataset.animValue = String(targetValue);

  const effectiveDuration = Math.min(Number(duration) || 0, 350);
  const diff = targetValue - startValue;
  if (effectiveDuration <= 0 || Math.abs(diff) < 0.001) {
    el.textContent = formatFn ? formatFn(targetValue) : targetValue;
    return;
  }

  const startTime = performance.now();
  el.classList.add('number-counter');

  function update(now) {
    const elapsed = now - startTime;
    const progress = Math.min(elapsed / effectiveDuration, 1);
    const ease = 1 - Math.pow(1 - progress, 3);
    const currentVal = startValue + diff * ease;

    el.textContent = formatFn ? formatFn(currentVal) : Math.round(currentVal);

    if (progress < 1) {
      el._animRafId = requestAnimationFrame(update);
    } else {
      el._animRafId = null;
      el.textContent = formatFn ? formatFn(targetValue) : targetValue;
    }
  }

  el._animRafId = requestAnimationFrame(update);
}

// 3. Dopamine Checkmark Pop & Micro-Confetti Sparkles
function triggerDopamineCheck(element, x, y) {
  if (!element) return;

  element.classList.remove('animate-checkmark-pop');
  void element.offsetWidth;
  element.classList.add('animate-checkmark-pop');

  if (typeof navigator !== 'undefined' && navigator.vibrate) {
    try { navigator.vibrate([15, 25, 20]); } catch (e) {}
  }

  if (x === undefined || y === undefined) {
    const rect = element.getBoundingClientRect();
    x = rect.left + rect.width / 2;
    y = rect.top + rect.height / 2;
  }

  const colors = ['#526F5D', '#C25E3A', '#3B6B9B', '#B07D35', '#6D5BA3', '#9B536D'];
  for (let i = 0; i < 6; i++) {
    const angle = (i / 6) * 2 * Math.PI + (Math.random() * 0.4 - 0.2);
    const dist = 24 + Math.random() * 18;
    const dx = Math.cos(angle) * dist;
    const dy = Math.sin(angle) * dist;
    const size = 4 + Math.random() * 4;

    const p = document.createElement('div');
    p.className = 'sparkle-particle';
    p.style.width = `${size}px`;
    p.style.height = `${size}px`;
    p.style.backgroundColor = colors[i % colors.length];
    p.style.left = `${x}px`;
    p.style.top = `${y}px`;
    p.style.setProperty('--dx', `${dx}px`);
    p.style.setProperty('--dy', `${dy}px`);

    document.body.appendChild(p);
    setTimeout(() => p.remove(), 700);
  }
}

// 4. Interactive Ripple Wave on Tap/Click
function initRippleEffects() {
  document.addEventListener('pointerdown', (e) => {
    const target = e.target.closest('button, .tap-spring, [role="button"]');
    if (!target || target.hasAttribute('data-no-ripple')) return;

    const rect = target.getBoundingClientRect();
    const circle = document.createElement('span');
    const diameter = Math.max(rect.width, rect.height);
    const radius = diameter / 2;

    target.classList.add('ripple-container');
    circle.style.width = circle.style.height = `${diameter}px`;
    circle.style.left = `${e.clientX - rect.left - radius}px`;
    circle.style.top = `${e.clientY - rect.top - radius}px`;
    circle.classList.add('ripple-wave');

    const prevWave = target.querySelector('.ripple-wave');
    if (prevWave) prevWave.remove();

    target.appendChild(circle);
    setTimeout(() => circle.remove(), 600);
  }, { passive: true });
}

// 5. Modal Spring Slide-up & Bottom Sheet Controller
function openAnimatedModal(modalId) {
  const modal = typeof modalId === 'string' ? document.getElementById(modalId) : modalId;
  if (!modal) return;
  modal.classList.remove('hidden');
  requestAnimationFrame(() => {
    modal.classList.add('modal-visible'); syncAllCustomSelects();
  });
  if (window.lucide) lucide.createIcons({ root: modal });
}

function closeAnimatedModal(modalId) {
  const modal = typeof modalId === 'string' ? document.getElementById(modalId) : modalId;
  if (!modal) return;
  modal.classList.remove('modal-visible');
  setTimeout(() => {
    if (!modal.classList.contains('modal-visible')) {
      modal.classList.add('hidden');
    }
  }, 320);
}

// Global click outside modal dialog closes modal smoothly
document.addEventListener('click', (e) => {
  if (e.target.classList.contains('modal-overlay-animate') && e.target.classList.contains('modal-visible')) {
    if (typeof window.closeAppModal === 'function' && e.target.id) {
      window.closeAppModal(e.target.id);
    } else {
      closeAnimatedModal(e.target);
    }
  }
});


/**
 * LIFE HUB - Personal Life OS & Tracking System v1.0
 * Modules:
 * 1. Finance (Integrated from app.js)
 * 2. To-Do List & Productivity Charts (Vikunja & Super Productivity)
 * 3. Habit Tracker & Streaks (Habitica)
 * 4. Daily Journal & Mood Reflection (AppFlowy)
 * 5. Notes & Second Brain (AppFlowy & Vikunja)
 * 6. Global Pomodoro Focus Timer (Super Productivity)
 */

// Vintage Brand Category Palette
const TODO_CAT_MAP = {
  'Công việc': 'Work',
  'Học tập': 'Study',
  'Sức khỏe': 'Health',
  'Cá nhân': 'Personal',
  'Tài chính': 'Finance',
  'Khác': 'Other',
};
function displayTodoCategory(name) {
  return TODO_CAT_MAP[name] || name || 'Work';
}

const VINTAGE_CATEGORY_PALETTE = {
  'Công việc': { color: '#3B6B9B', bg: '#D7E5F0', border: '#B9D0E3', chartColor: '#3B6B9B', dot: 'bg-[#3B6B9B]' },
  'Học tập': { color: '#6D5BA3', bg: '#E6E0F5', border: '#D0C6EC', chartColor: '#6D5BA3', dot: 'bg-[#6D5BA3]' },
  'Sức khỏe': { color: '#526F5D', bg: '#D8EBE4', border: '#B8D8CC', chartColor: '#526F5D', dot: 'bg-[#526F5D]' },
  'Cá nhân': { color: '#9B536D', bg: '#F2DCE4', border: '#E4C2CF', chartColor: '#9B536D', dot: 'bg-[#9B536D]' },
  'Tài chính': { color: '#B07D35', bg: '#F3E6CE', border: '#E5D1AE', chartColor: '#B07D35', dot: 'bg-[#B07D35]' },
  'Khác': { color: '#2E7A80', bg: '#D9E8EE', border: '#BAD3DD', chartColor: '#2E7A80', dot: 'bg-[#2E7A80]' }
};

function getCategoryBadgeHtml(catName) {
  const meta = VINTAGE_CATEGORY_PALETTE[catName] || VINTAGE_CATEGORY_PALETTE['Khác'];
  return `<span class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-lg text-[11px] font-bold border transition shadow-2xs" style="color: ${meta.color}; background-color: ${meta.bg}; border-color: ${meta.border};">
    <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background-color: ${meta.chartColor};"></span>
    <span>${escapeHtml(displayTodoCategory(catName || 'Công việc'))}</span>
  </span>`;
}

let lifeState = {
  currentTab: 'dashboard', // dashboard, finance, calendar, journal
  plannerSubTab: 'todos', // todos or habits
  unifiedCalSection: 'calendar', // calendar, tasks, habits
  notebookSubTab: 'journal',
  dashboardData: null,
  todos: [],
  todoFilter: 'all', // all, today, week, urgent, completed
  todoCategory: 'all',
  todoView: 'list', // list or kanban
  todoStats: null,
  habits: [],
  lastHabitData: null,
  habitSelectedMonth: (typeof getLocalTodayIso === 'function' ? getLocalTodayIso() : new Date().toLocaleDateString('en-CA')).slice(0, 7), // YYYY-MM
  currentJournalDate: (typeof getLocalTodayIso === 'function' ? getLocalTodayIso() : new Date().toLocaleDateString('en-CA')),
  currentJournalMood: 'good',
  notes: [],
  notesCategory: 'all',
  notesSearch: '',
  // Pomodoro
  pomoMode: 'focus', // 'focus' (25m), 'short' (5m), 'long' (15m)
  pomoTimeLeft: 25 * 60,
  pomoIsRunning: false,
  pomoTimerId: null,
  pomoSessions: 0,
  pomoActiveTodo: null // { id, title }
};

// Chart instances for Todos & Habits
let todoCharts = {
  velocity: null,
  category: null
};

let habitCharts = {
  area: null
};

// Instant client greeting localized to Vietnam time (UTC+7) across 4 periods
function getClientGreeting() {
  try {
    const vnFormatter = new Intl.DateTimeFormat('en-US', { timeZone: 'Asia/Ho_Chi_Minh', hour: 'numeric', hour12: false });
    const h = parseInt(vnFormatter.format(new Date()), 10);
    if (!isNaN(h)) {
      if (h >= 5 && h < 11) return 'Good morning!';
      if (h >= 11 && h < 14) return 'Good afternoon!';
      if (h >= 14 && h < 18) return 'Good afternoon!';
      return 'Good evening!';
    }
  } catch (e) {}
  const h = new Date().getHours();
  if (h >= 5 && h < 11) return 'Good morning!';
  if (h >= 11 && h < 14) return 'Good afternoon!';
  if (h >= 14 && h < 18) return 'Good afternoon!';
  return 'Good evening!';
}

// Immediate application upon script load
try {
  const heroElem = document.getElementById('dashHeroGreeting');
  if (heroElem) heroElem.textContent = getClientGreeting();
} catch (e) {}

// =========================================================================
// TAB SWITCHING LOGIC WITH SMOOTH FADE UP/OUT & FLOAT UP/IN ANIMATIONS
// =========================================================================


// Tactile & Haptic Feedback Helpers (iOS Safari & WebKit vibration)
function triggerHaptic(duration = 25) {
  try {
    if (typeof navigator !== 'undefined' && navigator.vibrate) {
      navigator.vibrate(duration);
    }
  } catch (e) {}
}

let todoTouchStartCoords = {};
function handleTodoTouchStart(e, id) {
  if (e.touches && e.touches[0]) {
    todoTouchStartCoords[id] = {
      x: e.touches[0].clientX,
      y: e.touches[0].clientY,
      time: Date.now()
    };
  }
}

function handleTodoTouchEnd(e, id) {
  const start = todoTouchStartCoords[id];
  if (!start || !e.changedTouches || !e.changedTouches[0]) return;
  const dx = e.changedTouches[0].clientX - start.x;
  const dy = e.changedTouches[0].clientY - start.y;
  const dt = Date.now() - start.time;
  delete todoTouchStartCoords[id];

  // If clean horizontal swipe: dx > 55, dy < 45, dt < 500
  if (Math.abs(dx) > 55 && Math.abs(dy) < 45 && dt < 500) {
    if (dx > 55) {
      // Swipe right -> complete task
      triggerHaptic([25, 35]);
      playTickSound();
      toggleTodo(id);
    } else if (dx < -55) {
      // Swipe left -> open edit modal
      openTodoModal(id);
    }
  }
}

function toggleHabitMonthView(habitId) {
  const el = document.getElementById(`habitMonthGrid_${habitId}`);
  const chev = document.getElementById(`habitMonthChevron_${habitId}`);
  const txt = document.getElementById(`habitMonthToggleText_${habitId}`);
  if (!el) return;
  const isHidden = el.classList.contains('hidden');
  if (isHidden) {
    el.classList.remove('hidden');
    if (chev) chev.style.transform = 'rotate(180deg)';
    if (txt) txt.textContent = 'Collapse';
  } else {
    el.classList.add('hidden');
    if (chev) chev.style.transform = 'rotate(0deg)';
    if (txt) txt.textContent = 'Month Grid';
  }
  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

/*
 * From Uiverse.io by SelfMadeSystem - https://uiverse.io/SelfMadeSystem/green-bobcat-29
 * MIT License, Copyright (c) SelfMadeSystem (SelfMadeSystem)
 */
function renderUiverseCheckboxHtml({ checked = false, onchange = '', title = '', size = '1.25em', extraClass = '', labelText = '', wrapClass = '' } = {}) {
  const safeTitle = escapeHtml(title);
  const svgHtml = `<svg viewBox="0 0 64 64" height="${size}" width="${size}" aria-hidden="true">
      <path d="M 0 16 V 56 A 8 8 90 0 0 8 64 H 56 A 8 8 90 0 0 64 56 V 8 A 8 8 90 0 0 56 0 H 8 A 8 8 90 0 0 0 8 V 16 L 32 48 L 64 16 V 8 A 8 8 90 0 0 56 0 H 8 A 8 8 90 0 0 0 8 V 56 A 8 8 90 0 0 8 64 H 56 A 8 8 90 0 0 64 56 V 16" pathLength="575.0541381835938" class="uiverse-cbx-path"></path>
    </svg>`;
  const inputTag = `<input type="checkbox"${checked ? ' checked' : ''}${onchange ? ` onchange="${onchange}"` : ''}>`;
  if (labelText) {
    return `<label class="uiverse-cbx-wrap inline-flex items-center gap-2 ${wrapClass} select-none"${safeTitle ? ` title="${safeTitle}"` : ''} onclick="event.stopPropagation()">
      <span class="uiverse-cbx ${extraClass}">${inputTag}${svgHtml}</span>
      <span>${escapeHtml(labelText)}</span>
    </label>`;
  }
  return `<label class="uiverse-cbx ${extraClass}"${safeTitle ? ` title="${safeTitle}"` : ''} onclick="event.stopPropagation()">
    ${inputTag}
    ${svgHtml}
  </label>`;
}

const habitToggleLock = new Set();
const todoToggleLock = new Set();
const _habitSyncQueues = new Map();

function _recomputeHabitMetricsAndPatchDom(habitId, dateStr) {
  const data = lifeState.lastHabitsData || lifeState.lastHabitData;
  if (!data || !Array.isArray(data.habits)) return null;
  const h = data.habits.find((x) => x.id === habitId);
  if (!h) return null;

  const daysInMonth = data.days_in_month || 30;
  const todayStr = data.today_str || getLocalTodayIso();
  const ws = (h.month_days || []).find((d) => d.date === dateStr);
  const prevDone = ws ? Boolean(ws.completed) : Boolean(h.completed_today);
  const nextDone = !prevDone;
  const delta = nextDone ? 1 : -1;

  if (ws) ws.completed = nextDone;
  if (dateStr === todayStr) h.completed_today = nextDone;
  h.month_completed_count = Math.max(0, (Number(h.month_completed_count) || 0) + delta);
  h.streak = Math.max(0, (Number(h.streak) || 0) + delta);
  h.best_streak = Math.max(Number(h.best_streak) || 0, h.streak);

  if (data.chart && data.chart.daily_counts && typeof data.chart.daily_counts === 'object') {
    data.chart.daily_counts[dateStr] = Math.max(0, (Number(data.chart.daily_counts[dateStr]) || 0) + delta);
  }
  if (data.chart && Array.isArray(data.chart.completed) && Array.isArray(h.month_days)) {
    const dayIdx = h.month_days.findIndex((d) => d.date === dateStr);
    if (dayIdx >= 0 && dayIdx < data.chart.completed.length) {
      data.chart.completed[dayIdx] = Math.max(0, (Number(data.chart.completed[dayIdx]) || 0) + delta);
    }
  }

  // Synchronously update KPIs (0ms UI responsiveness)
  let doneToday = 0;
  let totalChecks = 0;
  const possibleChecks = data.habits.length * daysInMonth;
  data.habits.forEach((item) => {
    if (item.completed_today) doneToday++;
    totalChecks += (Number(item.month_completed_count) || 0);
  });
  const consistencyRate = possibleChecks > 0 ? Math.round((totalChecks / possibleChecks) * 100) : 0;

  let maxStreak = 0;
  if (data.chart && Array.isArray(data.chart.completed) && data.habits.length > 0) {
    let curRun = 0;
    data.chart.completed.forEach((cnt) => {
      if ((cnt / data.habits.length) >= 0.75) {
        curRun++;
        if (curRun > maxStreak) maxStreak = curRun;
      } else {
        curRun = 0;
      }
    });
    data.discipline_max_streak = maxStreak;
  } else {
    maxStreak = typeof data.discipline_max_streak === 'number' ? data.discipline_max_streak : 0;
  }

  const maxStreakElem = document.getElementById('habitKpiMaxStreak');
  const todayDoneElem = document.getElementById('habitKpiTodayDone');
  const consistencyElem = document.getElementById('habitKpiConsistency');
  if (maxStreakElem) maxStreakElem.textContent = `${maxStreak} days`;
  if (todayDoneElem) todayDoneElem.textContent = `${doneToday} / ${data.habits.length}`;
  if (consistencyElem) {
    consistencyElem.dataset.animValue = String(consistencyRate);
    consistencyElem.textContent = `${consistencyRate}%`;
  }

  // Patch the specific Habit Card DOM without replacing the animated checkbox element
  const card = document.getElementById(`habitCard_${habitId}`);
  if (card) {
    const rate = Math.round(((h.month_completed_count || 0) / daysInMonth) * 100);
    const progCountEl = card.querySelector(`[data-habit-progress-count="${habitId}"]`);
    const progPctEl = card.querySelector(`[data-habit-progress-pct="${habitId}"]`);
    const progBarEl = card.querySelector(`[data-habit-progress-bar="${habitId}"]`);
    const streakEl = card.querySelector(`[data-habit-streak="${habitId}"]`);
    const bestEl = card.querySelector(`[data-habit-best="${habitId}"]`);
    const monthSummaryEl = card.querySelector(`[data-habit-month-summary="${habitId}"]`);
    if (progCountEl) progCountEl.textContent = `${h.month_completed_count || 0} / ${daysInMonth}`;
    if (progPctEl) progPctEl.textContent = `${rate}%`;
    if (progBarEl) progBarEl.style.width = `${rate}%`;
    if (streakEl) streakEl.innerHTML = `<i data-lucide="flame" class="w-3.5 h-3.5 fill-[#D05D0A]"></i> ${h.streak} day streak`;
    if (bestEl) bestEl.textContent = `Best: ${h.best_streak} days`;
    if (monthSummaryEl) monthSummaryEl.textContent = `${h.month_completed_count || 0}/${daysInMonth} days`;

    if (dateStr === todayStr) {
      const cbx = card.querySelector('input[type="checkbox"]');
      if (cbx && cbx.checked !== nextDone) cbx.checked = nextDone;
      const lblWrap = cbx ? cbx.closest('.uiverse-cbx-wrap') : null;
      if (lblWrap) {
        const textSpan = lblWrap.querySelector('span:last-child');
        if (textSpan) textSpan.textContent = nextDone ? 'Done today' : 'Check in';
        lblWrap.classList.toggle('text-[#3E5247]', nextDone);
        lblWrap.classList.toggle('text-[#6F7C6B]', !nextDone);
      }
      if (window.lucide) lucide.createIcons({ root: card });
    }
    const monthBtn = card.querySelector(`[data-habit-month-btn="${habitId}_${dateStr}"]`);
    if (monthBtn) {
      const isTodayCell = dateStr === todayStr;
      monthBtn.className = nextDone
        ? 'aspect-square w-full rounded-[4px] bg-[#3E5247] text-[#FFF9F6] border border-[#3E5247] flex items-center justify-center text-[11px] font-semibold cursor-pointer select-none transition hover:opacity-85 tabular-nums'
        : isTodayCell
          ? 'aspect-square w-full rounded-[4px] bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] border-2 border-[#3E5247] flex items-center justify-center text-[11px] font-bold cursor-pointer select-none transition hover:bg-[#F2E4DC] tabular-nums'
          : 'aspect-square w-full rounded-[4px] bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#9BA59D] border border-[#BABDB2]/50 flex items-center justify-center text-[11px] font-medium cursor-pointer select-none transition hover:border-[#3E5247] hover:text-[#352116] dark:text-[#F4F5F3] tabular-nums';
    }
    const weekBtn = card.querySelector(`[data-habit-week-btn="${habitId}_${dateStr}"]`);
    if (weekBtn) {
      const isTodayCell = dateStr === todayStr;
      weekBtn.className = nextDone
        ? 'w-6 h-6 rounded-full bg-[#3E5247] text-[#FFF9F6] flex items-center justify-center text-[11px] font-bold cursor-pointer transition tabular-nums'
        : isTodayCell
          ? 'w-6 h-6 rounded-full border-2 border-[#3E5247] text-[#352116] flex items-center justify-center text-[11px] font-bold cursor-pointer transition tabular-nums'
          : 'w-6 h-6 rounded-full bg-[#F2E4DC]/60 text-[#6F7C6B] hover:bg-[#F2E4DC] flex items-center justify-center text-[11px] font-medium cursor-pointer transition tabular-nums';
    }
  }

  // Re-render BoardUI Contributions heatmap immediately
  if (data.chart) {
    renderHabitAreaChart(data.chart, data);
  }
  return { prevDone, nextDone };
}

function toggleHabitLogWithFeedback(event, habitId, date) {
  const lockKey = `${habitId}_${date}`;
  const btn = event ? event.currentTarget : null;
  triggerHaptic([20, 30, 40]);
  playTickSound();

  if (btn) {
    triggerDopamineCheck(btn, event?.clientX, event?.clientY);
  }

  // Apply optimistic update synchronously at 0ms
  const snap = _recomputeHabitMetricsAndPatchDom(habitId, date);

  // Serialize network POSTs per habit+date so rapid taps settle cleanly without dropping clicks
  const prevChain = _habitSyncQueues.get(lockKey) || Promise.resolve();
  const nextChain = prevChain.then(async () => {
    try {
      await toggleHabitLog(habitId, date, { skipReload: true });
    } catch (err) {
      // Revert optimistic state on error
      if (snap) _recomputeHabitMetricsAndPatchDom(habitId, date);
      loadHabits();
    } finally {
      if (_habitSyncQueues.get(lockKey) === nextChain) {
        _habitSyncQueues.delete(lockKey);
        if (typeof window.invalidateBootstrapCache === 'function') window.invalidateBootstrapCache();
        loadDashboard();
      }
    }
  });
  _habitSyncQueues.set(lockKey, nextChain);
  return nextChain;
}

async function toggleTodoWithFeedback(event, id) {
  if (todoToggleLock.has(id)) return;
  todoToggleLock.add(id);

  if (event && event.currentTarget) {
    triggerDopamineCheck(event.currentTarget, event?.clientX, event?.clientY);
  }
  triggerHaptic(30);
  playTickSound();

  try {
    await toggleTodo(id);
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    todoToggleLock.delete(id);
  }
}

// Vintage Skeleton Loading Placeholders
function renderHabitSkeletons() {
  const container = document.getElementById('habitListContainer');
  if (!container) return;
  container.innerHTML = [1, 2, 3].map(() => `
    <div class="p-4 sm:p-5 rounded-2xl bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2]/70 shadow-xs flex flex-col md:flex-row gap-4 items-stretch justify-between">
      <div class="flex items-start gap-3.5 flex-1 min-w-0">
        <div class="w-10 h-10 rounded-2xl skeleton shrink-0"></div>
        <div class="space-y-2 flex-1 min-w-0">
          <div class="h-4 w-44 rounded-md skeleton"></div>
          <div class="h-3 w-28 rounded-full skeleton"></div>
          <div class="h-2 w-52 rounded-full skeleton"></div>
        </div>
      </div>
      <div class="w-full md:w-[260px] h-14 rounded-xl skeleton shrink-0"></div>
    </div>
  `).join('');
}

function renderTodoSkeletons() {
  const container = document.getElementById('todoListItems') || document.getElementById('todoListContainer');
  if (!container) return;
  container.innerHTML = [1, 2, 3, 4].map(() => `
    <div class="p-3.5 rounded-2xl bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2]/70 shadow-xs flex items-start gap-3">
      <div class="w-5 h-5 rounded-full skeleton shrink-0 mt-0.5"></div>
      <div class="space-y-2 flex-1">
        <div class="h-4 w-2/3 rounded-md skeleton"></div>
        <div class="h-3 w-1/3 rounded-full skeleton"></div>
      </div>
    </div>
  `).join('');
}

let tabSwitchTransitionId = 0;

function _initPlannerCalmUI() {
  const sec = document.getElementById('section-todos');
  if (!sec || sec.dataset.plannerCalmInit === '1') return;
  sec.dataset.plannerCalmInit = '1';

  const tBtn = document.getElementById('subtabBtnTodos');
  if (tBtn && tBtn.parentElement) {
    tBtn.parentElement.className = 'apple-segmented inline-grid grid-cols-2 gap-1 p-1 bg-[#F2E4DC] rounded-xl border border-[#BABDB2]/70';
  }

  // Progressive Quick-Add: collapse secondary chips until input focused or non-empty
  const titleEl = document.getElementById('todoQuickTitle');
  const priEl = document.getElementById('todoQuickPriority');
  const ctrlWrap = priEl ? priEl.parentElement : null;
  if (priEl) {
    const cleanLabels = { urgent: 'Urgent', high: 'High', normal: 'Normal', low: 'Low' };
    Array.from(priEl.options || []).forEach((opt) => {
      if (cleanLabels[opt.value]) opt.textContent = cleanLabels[opt.value];
    });
  }
  if (titleEl && ctrlWrap) {
    const bar = ctrlWrap.parentElement;
    if (bar) bar.classList.add('transition-all');
    const syncQuickAddDisclosure = () => {
      const hasFocus = document.activeElement === titleEl || ctrlWrap.contains(document.activeElement);
      const hasVal = titleEl.value.trim().length > 0;
      ctrlWrap.classList.toggle('hidden', !hasFocus && !hasVal);
    };
    ctrlWrap.classList.add('hidden');
    titleEl.addEventListener('focus', () => ctrlWrap.classList.remove('hidden'));
    titleEl.addEventListener('input', syncQuickAddDisclosure);
    titleEl.addEventListener('blur', () => setTimeout(syncQuickAddDisclosure, 180));
    ctrlWrap.addEventListener('focusout', () => setTimeout(syncQuickAddDisclosure, 180));
  }

  // Style filter row as segmented bar
  const filterFirst = document.getElementById('todoFilterBtn_all');
  if (filterFirst && filterFirst.parentElement) {
    filterFirst.parentElement.className = 'apple-segmented inline-flex items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70 flex-wrap';
  }
}

function _emitPlannerMutated(detail = {}) {
  try {
    window.dispatchEvent(new CustomEvent('lh:planner-mutated', { detail }));
  } catch (_) {}
}
window.emitPlannerMutated = _emitPlannerMutated;

if (typeof window !== 'undefined' && !window.__lhHealthOverviewSyncBound) {
  window.__lhHealthOverviewSyncBound = true;
  window.addEventListener('lh:health-mutated', () => {
    if (typeof window.invalidateBootstrapCache === 'function') {
      window.invalidateBootstrapCache();
    }
    if (typeof loadDashboard === 'function') {
      loadDashboard();
    }
  });
}

function switchUnifiedCalSection(sectionName) {
  const valid = ['calendar', 'tasks', 'habits'];
  const norm = sectionName === 'todos' ? 'tasks' : sectionName;
  const target = valid.includes(norm) ? norm : 'calendar';
  lifeState.unifiedCalSection = target;
  try { localStorage.setItem('lh_ucal_section', target); } catch (_) {}
  if (target === 'tasks' || target === 'habits') {
    lifeState.plannerSubTab = target === 'habits' ? 'habits' : 'todos';
    _initPlannerCalmUI();
  }

  document.querySelectorAll('[data-ucal-tab]').forEach((btn) => {
    const active = btn.getAttribute('data-ucal-tab') === target;
    btn.classList.toggle('is-active', active);
    btn.setAttribute('aria-selected', active ? 'true' : 'false');
  });

  const calSec = document.getElementById('section-calendar');
  const xcalShell = document.getElementById('xcalShell');
  const tView = document.getElementById('plannerTodosView');
  const hView = document.getElementById('plannerHabitsView');

  // If Tasks/Habits nodes are still outside #section-calendar, mount them cleanly inside
  if (calSec && calSec.querySelector('.unified-cal-mode-bar')) {
    if (tView && !calSec.contains(tView)) calSec.appendChild(tView);
    if (hView && !calSec.contains(hView)) calSec.appendChild(hView);
  }

  const hdrCal = document.getElementById('headerCalendarControls');
  const hdrTodos = document.getElementById('headerTodosControls');
  const btnNewTodo = document.getElementById('headerBtnNewTodo');
  const btnClearTodos = document.getElementById('headerBtnClearTodos');
  const btnNewHabit = document.getElementById('headerBtnNewHabit');
  const habitMonthCtrl = document.getElementById('headerHabitMonthControls');
  const sa = document.getElementById('mainScrollArea');

  const isCal = target === 'calendar';
  document.body.classList.toggle('calendar-locked-view', lifeState.currentTab === 'calendar' && isCal);
  if (sa) {
    sa.scrollTop = 0;
    sa.classList.toggle('md:overflow-y-hidden', lifeState.currentTab === 'calendar' && isCal);
    sa.classList.toggle('lg:overflow-y-hidden', lifeState.currentTab === 'calendar' && isCal);
  }

  if (xcalShell) {
    xcalShell.classList.toggle('hidden', !isCal);
    if (isCal) {
      xcalShell.classList.remove('ucal-pane-enter');
      void xcalShell.offsetWidth;
      xcalShell.classList.add('ucal-pane-enter');
    }
  }
  if (tView) {
    tView.classList.toggle('hidden', target !== 'tasks');
    if (target === 'tasks') {
      tView.classList.remove('ucal-pane-enter');
      void tView.offsetWidth;
      tView.classList.add('ucal-pane-enter');
    }
  }
  if (hView) {
    hView.classList.toggle('hidden', target !== 'habits');
    if (target === 'habits') {
      hView.classList.remove('ucal-pane-enter');
      void hView.offsetWidth;
      hView.classList.add('ucal-pane-enter');
    }
  }

  if (hdrCal) hdrCal.classList.toggle('hidden', !isCal);
  if (hdrTodos) {
    hdrTodos.classList.toggle('hidden', isCal);
    if (!isCal) hdrTodos.classList.add('flex');
  }

  if (target === 'tasks') {
    if (btnNewTodo) {
      btnNewTodo.classList.remove('hidden');
      btnNewTodo.classList.add('md:inline-flex');
    }
    if (btnClearTodos) btnClearTodos.classList.remove('hidden');
    if (btnNewHabit) {
      btnNewHabit.classList.remove('md:inline-flex');
      btnNewHabit.classList.add('hidden');
    }
    if (habitMonthCtrl) {
      habitMonthCtrl.classList.remove('flex');
      habitMonthCtrl.classList.add('hidden');
    }
    if (!lifeState.todos || lifeState.todos.length === 0) renderTodoSkeletons();
    loadTodos();
    loadTodoStats();
  } else if (target === 'habits') {
    if (btnNewTodo) {
      btnNewTodo.classList.remove('md:inline-flex');
      btnNewTodo.classList.add('hidden');
    }
    if (btnClearTodos) btnClearTodos.classList.add('hidden');
    if (btnNewHabit) {
      btnNewHabit.classList.remove('hidden');
      btnNewHabit.classList.add('md:inline-flex');
    }
    if (habitMonthCtrl) {
      habitMonthCtrl.classList.remove('hidden');
      habitMonthCtrl.classList.add('flex');
    }
    if (!lifeState.habits || lifeState.habits.length === 0) renderHabitSkeletons();
    loadHabits();
  } else {
    if (typeof closeCalPopovers === 'function') closeCalPopovers();
    if (typeof loadCalendarMonth === 'function') loadCalendarMonth();
  }

  if (target === 'habits' && lifeState.lastHabitsData && lifeState.lastHabitsData.chart) {
    renderHabitAreaChart(lifeState.lastHabitsData.chart, lifeState.lastHabitsData);
  }
  const activePane = target === 'tasks' ? tView : (target === 'habits' ? hView : xcalShell);
  if (activePane && typeof window.replayTabStagger === 'function') {
    window.replayTabStagger(activePane);
  }
  if (typeof window.syncAllSlidingSegmentedIndicators === 'function') {
    window.syncAllSlidingSegmentedIndicators();
  }
  if (window.lucide) lucide.createIcons({ root: calSec || document.body });
}
window.switchUnifiedCalSection = switchUnifiedCalSection;

function switchPlannerSubTab(sub) {
  if (document.querySelector('.unified-cal-mode-bar') || document.querySelector('[data-ucal-tab]')) {
    const mapped = sub === 'habits' ? 'habits' : 'tasks';
    if (lifeState.currentTab !== 'calendar') {
      lifeState.unifiedCalSection = mapped;
      switchLifeTab('calendar');
      return;
    }
    switchUnifiedCalSection(mapped);
    return;
  }
  _initPlannerCalmUI();
  const target = sub === 'habits' ? 'habits' : 'todos';
  lifeState.plannerSubTab = target;
  const tView = document.getElementById('plannerTodosView');
  const hView = document.getElementById('plannerHabitsView');
  const tKpis = document.getElementById('plannerTodosKpis');
  const hKpis = document.getElementById('plannerHabitsKpis');
  const tBtn = document.getElementById('subtabBtnTodos');
  const hBtn = document.getElementById('subtabBtnHabits');
  const btnNewTodo = document.getElementById('headerBtnNewTodo');
  const btnClearTodos = document.getElementById('headerBtnClearTodos');
  const btnNewHabit = document.getElementById('headerBtnNewHabit');
  const habitMonthCtrl = document.getElementById('headerHabitMonthControls');

  if (target === 'todos') {
    if (tView) tView.classList.remove('hidden');
    if (hView) hView.classList.add('hidden');
    if (tKpis) tKpis.classList.remove('hidden');
    if (hKpis) hKpis.classList.add('hidden');
    if (tBtn) tBtn.className = 'apple-seg-btn is-active flex items-center justify-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer';
    if (hBtn) hBtn.className = 'apple-seg-btn flex items-center justify-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium transition cursor-pointer';
    if (btnNewTodo) {
      btnNewTodo.classList.remove('hidden');
      btnNewTodo.classList.add('md:inline-flex');
    }
    if (btnClearTodos) btnClearTodos.classList.remove('hidden');
    if (btnNewHabit) {
      btnNewHabit.classList.remove('md:inline-flex');
      btnNewHabit.classList.add('hidden');
    }
    if (habitMonthCtrl) {
      habitMonthCtrl.classList.remove('flex');
      habitMonthCtrl.classList.add('hidden');
    }
    if (!lifeState.todos || lifeState.todos.length === 0) renderTodoSkeletons();
    loadTodos();
    loadTodoStats();
  } else {
    if (tView) tView.classList.add('hidden');
    if (hView) hView.classList.remove('hidden');
    if (tKpis) tKpis.classList.add('hidden');
    if (hKpis) hKpis.classList.add('hidden');
    if (hBtn) hBtn.className = 'apple-seg-btn is-active flex items-center justify-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer';
    if (tBtn) tBtn.className = 'apple-seg-btn flex items-center justify-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium transition cursor-pointer';
    if (btnNewTodo) {
      btnNewTodo.classList.remove('md:inline-flex');
      btnNewTodo.classList.add('hidden');
    }
    if (btnClearTodos) btnClearTodos.classList.add('hidden');
    if (btnNewHabit) {
      btnNewHabit.classList.remove('hidden');
      btnNewHabit.classList.add('md:inline-flex');
    }
    if (habitMonthCtrl) {
      habitMonthCtrl.classList.remove('hidden');
      habitMonthCtrl.classList.add('flex');
    }
    if (!lifeState.habits || lifeState.habits.length === 0) renderHabitSkeletons();
    loadHabits();
  }
  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

function switchLifeTab(tabName) {
  const hasUnifiedCal = Boolean(document.querySelector('.unified-cal-mode-bar') || document.querySelector('[data-ucal-tab]'));
  if (hasUnifiedCal) {
    if (tabName === 'todos') {
      lifeState.plannerSubTab = 'todos';
      lifeState.unifiedCalSection = 'tasks';
      tabName = 'calendar';
    } else if (tabName === 'habits') {
      lifeState.plannerSubTab = 'habits';
      lifeState.unifiedCalSection = 'habits';
      tabName = 'calendar';
    }
  } else if (tabName === 'habits') {
    lifeState.plannerSubTab = 'habits';
    tabName = 'todos';
  }
  if (tabName === 'notebook' || tabName === 'notes') {
    tabName = 'journal';
  }

  const prevTab = lifeState.currentTab;
  const activeUnifiedSection = lifeState.unifiedCalSection || 'calendar';

  // Reset scroll to top immediately on container and window
  const scrollArea = document.getElementById('mainScrollArea');
  if (scrollArea) scrollArea.scrollTop = 0;
  document.body.classList.toggle('calendar-locked-view', tabName === 'calendar' && activeUnifiedSection === 'calendar');
  window.scrollTo(0, 0);
  document.documentElement.scrollTop = 0;
  document.body.scrollTop = 0;

  if (prevTab === tabName) {
    if (tabName === 'todos') {
      switchPlannerSubTab(lifeState.plannerSubTab || 'todos');
    } else if (tabName === 'routes') {
      if (typeof window.initRoutesTab === 'function') window.initRoutesTab();
    } else if (tabName === 'health') {
      if (typeof window.loadHealthSummary === 'function') window.loadHealthSummary();
    } else if (tabName === 'calendar') {
      if (hasUnifiedCal) switchUnifiedCalSection(lifeState.unifiedCalSection || 'calendar');
      else loadCalendarMonth();
    } else if (tabName === 'journal') {
      loadJournal(lifeState.currentJournalDate);
      loadJournalHistory();
    }
    return;
  }

  const currentTransitionId = ++tabSwitchTransitionId;
  lifeState.currentTab = tabName;

  // 10 unified tabs
  const tabs = ['dashboard', 'finance', 'subscriptions', 'calendar', 'todos', 'routes', 'health', 'study', 'english', 'journal'];

  // Immediately spring slide navigation indicator pill on both desktop & mobile
  updateSlidingPills(tabName);

  // Update sidebar active classes immediately (Curved-Notch Capsule pop-out active button)
  tabs.forEach(t => {
    const btn = document.getElementById(`navTab${t.charAt(0).toUpperCase() + t.slice(1)}`);
    if (btn) {
      btn.classList.add('sidebar-dock-btn');
      if (t === tabName) {
        btn.classList.add('sidebar-tab-active');
        btn.classList.remove('sidebar-tab-idle');
      } else {
        btn.classList.remove('sidebar-tab-active');
        btn.classList.add('sidebar-tab-idle');
      }
    }
  });

  // Update sidebar badge styling cleanly
  const dashBadge = document.getElementById('sidebarDashBadge');
  if (dashBadge) dashBadge.className = 'hidden';
  const todosBadge = document.getElementById('sidebarTodosBadge');
  if (todosBadge) todosBadge.className = 'hidden';

  // Update mobile bottom navigation bar active button state and center active tab in view
  tabs.forEach(t => {
    const mBtn = document.getElementById(`mobileNav_${t}`);
    if (mBtn) {
      const isSelected = t === tabName;
      mBtn.setAttribute('aria-selected', isSelected ? 'true' : 'false');
      if (isSelected && typeof mBtn.scrollIntoView === 'function') {
        mBtn.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' });
      }
    }
  });

  // Minimalist, crisp header titles
  const titles = {
    dashboard: { title: 'Overview', sub: '' },
    finance: { title: 'Finance', sub: '' },
    subscriptions: { title: 'Subscriptions', sub: '' },
    calendar: { title: 'Calendar', sub: '' },
    todos: { title: 'Planner', sub: '' },
    routes: { title: 'Routes', sub: '' },
    health: { title: 'Health', sub: '' },
    study: { title: 'HUST Academic', sub: '' },
    english: { title: 'English', sub: '' },
    journal: { title: 'Journal', sub: '' }
  };

  const pTitle = document.getElementById('pageTitle');
  const pSub = document.getElementById('pageSubtitle');
  if (pTitle && titles[tabName]) pTitle.textContent = titles[tabName].title;
  if (pSub) pSub.textContent = '';

  // Toggle Header action button groups
  const ctrlGroups = ['Dashboard', 'Finance', 'Subscriptions', 'Calendar', 'Todos', 'Routes', 'Health', 'Study', 'English', 'Journal'];
  ctrlGroups.forEach(g => {
    const ctrl = document.getElementById(`header${g}Controls`);
    if (ctrl) {
      if (g.toLowerCase() === tabName) {
        ctrl.classList.remove('hidden');
      } else {
        ctrl.classList.add('hidden');
      }
    }
  });

  // Pre-fetch active tab data with immediate skeleton fallback
  if (tabName === 'dashboard') {
    loadDashboard();
  } else if (tabName === 'finance') {
    if (typeof window.ensureFinanceLoaded === 'function') {
      const needsLoad = (typeof state === 'undefined') || !state.financeLoaded;
      window.ensureFinanceLoaded(needsLoad);
    }
  } else if (tabName === 'subscriptions') {
    loadSubscriptions();
  } else if (tabName === 'calendar') {
    if (hasUnifiedCal) switchUnifiedCalSection(lifeState.unifiedCalSection || 'calendar');
    else loadCalendarMonth();
  } else if (tabName === 'todos') {
    switchPlannerSubTab(lifeState.plannerSubTab || 'todos');
  } else if (tabName === 'routes') {
    if (typeof window.initRoutesTab === 'function') window.initRoutesTab();
  } else if (tabName === 'health') {
    if (typeof window.loadHealthSummary === 'function') window.loadHealthSummary();
  } else if (tabName === 'study') {
    if (typeof loadHustAcademic === 'function') loadHustAcademic();
  } else if (tabName === 'english') {
    if (typeof loadEnglishData === 'function') loadEnglishData();
  } else if (tabName === 'journal') {
    loadJournal(lifeState.currentJournalDate);
    loadJournalHistory();
  }

  const oldSec = document.getElementById(`section-${prevTab}`);
  const newSec = document.getElementById(`section-${tabName}`);

  const getBoxChildren = (sec) => {
    if (!sec) return [];
    return Array.from(sec.children).filter(el => el.nodeType === 1 && !el.classList.contains('hidden'));
  };

  const oldBoxes = getBoxChildren(oldSec);

  const triggerSectionStagger = (sec) => {
    if (!sec || sec.id === 'section-calendar') return;
    if (typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const targets = [];
    Array.from(sec.children).forEach((el) => {
      if (el.nodeType !== 1 || el.classList.contains('hidden')) return;
      if (el.classList.contains('grid') && el.children.length > 0 && el.children.length <= 6) {
        Array.from(el.children).forEach((child) => {
          if (child.nodeType === 1 && !child.classList.contains('hidden')) targets.push(child);
        });
      } else if (el.id === 'notebookJournalView' || el.id === 'plannerTodosView' || el.id === 'plannerHabitsView') {
        Array.from(el.children).forEach((child) => {
          if (child.nodeType === 1 && !child.classList.contains('hidden')) targets.push(child);
        });
      } else {
        targets.push(el);
      }
    });
    targets.forEach((card, idx) => {
      card.classList.remove('soft-card-enter');
      void card.offsetWidth;
      card.style.animationDelay = `${Math.min(idx, 8) * 28}ms`;
      card.classList.add('soft-card-enter');
      const cleanup = () => {
        card.classList.remove('soft-card-enter');
        card.style.animationDelay = '';
        card.removeEventListener('animationend', cleanup);
      };
      card.addEventListener('animationend', cleanup);
      setTimeout(cleanup, 500 + Math.min(idx, 8) * 28);
    });
  };
  window.triggerSectionStagger = triggerSectionStagger;

  const showNewSection = () => {
    if (currentTransitionId !== tabSwitchTransitionId) return;

    // Reset scroll to top & lock outer scroll completely on Calendar tab
    const sa = document.getElementById('mainScrollArea');
    if (sa) {
      sa.scrollTop = 0;
      const lockCal = tabName === 'calendar' && (lifeState.unifiedCalSection || 'calendar') === 'calendar';
      document.body.classList.toggle('calendar-locked-view', lockCal);
      sa.classList.toggle('md:overflow-y-hidden', lockCal);
      sa.classList.toggle('lg:overflow-y-hidden', lockCal);
    }
    window.scrollTo(0, 0);

    // Switch active tab and play staggered Soft UI card entrance
    tabs.forEach(t => {
      const s = document.getElementById(`section-${t}`);
      if (s) {
        if (t === tabName) {
          s.classList.remove('hidden');
          if (typeof window.replayTabStagger === 'function') window.replayTabStagger(s);
          else triggerSectionStagger(s);
        } else {
          s.classList.add('hidden');
        }
      }
    });
    if (typeof window.syncAllSlidingSegmentedIndicators === 'function') {
      window.syncAllSlidingSegmentedIndicators();
    }

    if (tabName === 'routes') {
      if (typeof window.initRoutesTab === 'function') window.initRoutesTab();
    } else if (tabName === 'todos') {
      if (lifeState.plannerSubTab === 'habits') {
        if (lifeState.lastHabitsData && lifeState.lastHabitsData.chart) {
          renderHabitAreaChart(lifeState.lastHabitsData.chart, lifeState.lastHabitsData);
        }
      } else if (todoCharts) {
        if (todoCharts.velocity) todoCharts.velocity.resize();
      }
    } else if (tabName === 'finance') {
      if (typeof state !== 'undefined') {
        if (!state.financeLoaded && typeof window.ensureFinanceLoaded === 'function') {
          window.ensureFinanceLoaded();
          if (window.lucide) lucide.createIcons({ root: newSec || document });
          return;
        }
        if (!state.selectedMonth && state.availableMonths && state.availableMonths.length > 0) {
          state.selectedMonth = state.availableMonths[0];
          if (typeof updateMonthDropdownUI === 'function') updateMonthDropdownUI();
          if (typeof refreshDashboard === 'function') {
            refreshDashboard();
            return;
          }
        }
        if (state.financeChartsPending) {
          state.financeChartsPending = false;
          requestAnimationFrame(() => {
            if (typeof renderCategoryPieChart === 'function') renderCategoryPieChart();
            if (typeof renderActiveTrendChart === 'function') renderActiveTrendChart();
          });
          if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
          return;
        }
      }
      // Resize existing charts smoothly without re-animating / lagging
      if (typeof charts !== 'undefined') {
        if (charts.monthly) charts.monthly.resize();
        if (charts.weekly) charts.weekly.resize();
      }
    }

    if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
  };

  showNewSection();
  updateSlidingPills(tabName);
}

async function reloadActiveTabData(silent = false) {
  const icon = document.getElementById('reloadIcon');
  if (icon && !silent) icon.classList.add('animate-spin');

  if (!silent) {
    try {
      await fetch('/api/sync/refresh-latest', { method: 'POST' });
    } catch (_) {}
  }

  if (lifeState.currentTab === 'dashboard') {
    if (typeof window.invalidateBootstrapCache === 'function') window.invalidateBootstrapCache();
    loadDashboard(true);
  } else if (lifeState.currentTab === 'finance') {
    if (typeof reloadAllData === 'function') reloadAllData(silent);
  } else if (lifeState.currentTab === 'todos') {
    if (lifeState.plannerSubTab === 'habits') {
      loadHabits();
    } else {
      loadTodos();
      loadTodoStats();
    }
  } else if (lifeState.currentTab === 'english') {
    if (typeof loadEnglishData === 'function') loadEnglishData(true);
  } else if (lifeState.currentTab === 'journal') {
    loadJournal(lifeState.currentJournalDate);
    loadJournalHistory();
  }

  setTimeout(() => {
    if (icon && !silent) icon.classList.remove('animate-spin');
    if (!silent) {
      showToast('Data refreshed!', 'success');
    }
  }, 500);
}

// =========================================================================
// SECTION 0: DASHBOARD / EXECUTIVE SUMMARY (All-in-One Life Overview)
// =========================================================================

function formatVND(amount) {
  if (amount === undefined || amount === null || isNaN(amount)) return '0 ₫';
  return Math.round(amount).toLocaleString('vi-VN') + ' ₫';
}

function _renderBootstrapExamCountdown(exams, todayIso) {
  const badgeEl = document.getElementById('dashExamNextBadge');
  const listEl = document.getElementById('dashExamCountdownList');
  if (!listEl || !Array.isArray(exams)) return false;

  const todayDate = todayIso ? new Date(`${todayIso}T00:00:00`) : new Date();
  todayDate.setHours(0, 0, 0, 0);
  const enriched = exams
    .filter((ex) => ex && ex.date)
    .map((ex) => {
      const d = new Date(`${ex.date}T00:00:00`);
      const diff = Number.isFinite(d.getTime()) ? Math.round((d - todayDate) / 86400000) : null;
      return {
        ...ex,
        title: ex.title || ex.course_name || ex.course_code || 'Exam',
        start_time: ex.start_time || ex.time || '',
        end_time: ex.end_time || '',
        location: ex.location || ex.room || '',
        days_until: diff,
      };
    })
    .filter((ex) => ex.days_until === null || ex.days_until >= 0);

  const next = enriched[0] || null;
  if (badgeEl) {
    if (next && next.days_until !== null && next.days_until !== undefined) {
      badgeEl.textContent = `Còn ${next.days_until} ngày tới môn đầu`;
    } else {
      badgeEl.textContent = 'Không có lịch thi sắp tới';
    }
  }
  if (!enriched.length) {
    listEl.innerHTML = '<div class="text-xs text-[#9BA59D] py-2">Chưa có lịch thi nào được đồng bộ.</div>';
    return true;
  }
  listEl.classList.add('max-h-[210px]', 'overflow-y-auto', 'pr-0.5');
  listEl.innerHTML = enriched.map((ex) => {
    const dParts = String(ex.date || '').split('-');
    const dShort = dParts.length === 3 ? `${dParts[2]}/${dParts[1]}` : ex.date;
    const loc = ex.location ? ` • ${escapeHtml(ex.location)}` : '';
    const timeStr = ex.start_time ? ` (${escapeHtml(ex.start_time)}${ex.end_time ? `–${escapeHtml(ex.end_time)}` : ''})` : '';
    const daysTxt = ex.days_until === 0 ? 'Hôm nay' : `Còn ${ex.days_until} ngày`;
    return `
      <div class="w-full flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#F2E4DC]/40 border border-[#BABDB2]/60 text-xs">
        <div class="flex-1 min-w-0">
          <div class="font-bold text-[#352116] leading-snug break-words">${escapeHtml(String(ex.title).replace('📝 Thi CK: ', ''))}</div>
          <div class="text-[11px] text-[#6F7C6B] leading-snug break-words">${escapeHtml(dShort)}${timeStr}${loc}</div>
        </div>
        <span class="px-2 py-0.5 rounded-full bg-[#EEF1ED] text-[#3E5247] font-bold text-[11px] shrink-0 whitespace-nowrap">${daysTxt}</span>
      </div>
    `;
  }).join('');
  return true;
}

function _renderBootstrapHealthToday(healthToday) {
  if (!healthToday) return false;
  const st = Number(healthToday.steps || 0);
  const sm = Number(healthToday.sleep_minutes || 0);
  const kcal = Math.round(Number(healthToday.active_calories || 0));
  if (!(st > 0 || sm > 0 || kcal > 0)) return false;

  const stepsEl = document.getElementById('ovHealthSteps');
  if (!stepsEl) return false;
  const dateEl = document.getElementById('ovHealthDateLabel');
  const sleepEl = document.getElementById('ovHealthSleep');
  const hrEl = document.getElementById('ovHealthHr');
  const calEl = document.getElementById('ovHealthCal');

  if (dateEl && healthToday.date) dateEl.textContent = `(${healthToday.date})`;
  stepsEl.textContent = st > 0 ? st.toLocaleString('en-US') : '--';
  if (sleepEl) sleepEl.textContent = sm > 0 ? `${Math.floor(sm / 60)}h ${sm % 60}m` : '--';
  const rhr = Number(healthToday.resting_hr || healthToday.avg_hr || 0);
  if (hrEl) hrEl.textContent = rhr > 0 ? `${rhr} bpm` : '--';
  if (calEl) calEl.textContent = kcal > 0 ? `${kcal} kcal` : '--';
  return true;
}

function _applyBootstrapToOverview(boot) {
  if (!boot) return { healthHydrated: false, examsHydrated: false };
  const todayIso = boot.today || getLocalTodayIso();
  const allTodos = Array.isArray(boot.todos) ? boot.todos : [];
  const pendingTodos = allTodos.filter((t) => t.status !== 'completed');
  const completedCount = allTodos.length - pendingTodos.length;
  const rolloverCount = pendingTodos.filter((t) => t.due_date && t.due_date < todayIso).length;
  const todoRate = allTodos.length > 0 ? Math.round((completedCount / allTodos.length) * 100) : 0;

  const allHabits = Array.isArray(boot.habits) ? boot.habits : [];
  const habitsDone = allHabits.filter((h) => h.completed_today === true || h.completed_today === 1).length;
  const habitRate = allHabits.length > 0 ? Math.round((habitsDone / allHabits.length) * 100) : 0;

  const fin = boot.finance_summary || boot.finance_month_summary || {};
  const monthStr = fin.month || todayIso.slice(0, 7);

  renderDashboard({
    today_str: todayIso,
    today_formatted: todayIso,
    greeting: typeof getClientGreeting === 'function' ? getClientGreeting() : 'Welcome back',
    finance: {
      month_label: monthStr,
      total_income: Number(fin.total_income || 0),
      total_expense: Number(fin.total_expense || 0),
      balance: Number(fin.net_balance || 0),
      recent_transactions: lifeState.dashboardData?.finance?.recent_transactions || []
    },
    todos: {
      total: allTodos.length,
      pending_count: pendingTodos.length,
      completed_count: completedCount,
      rollover_count: rolloverCount,
      rate: todoRate,
      top_todos: pendingTodos
    },
    habits: {
      total: allHabits.length,
      completed_today: habitsDone,
      rate: habitRate,
      items: allHabits.map((h) => ({
        ...h,
        completed_today: (h.completed_today === true || h.completed_today === 1) ? 1 : 0,
        streak: h.streak || 0
      }))
    }
  });

  const sideTodo = document.getElementById('sidebarTodosBadge');
  if (sideTodo) sideTodo.textContent = pendingTodos.length;
  const sideHabit = document.getElementById('sidebarHabitsBadge');
  if (sideHabit) sideHabit.textContent = `${habitsDone}/${allHabits.length}`;

  const healthHydrated = _renderBootstrapHealthToday(boot.health_today);
  const examsHydrated = Array.isArray(boot.hust_exams) ? _renderBootstrapExamCountdown(boot.hust_exams, todayIso) : false;
  return { healthHydrated, examsHydrated };
}

async function loadDashboard(forceRefresh = false) {
  let bootFlags = { healthHydrated: false, examsHydrated: false };
  try {
    let boot = null;
    if (typeof window.fetchBootstrapData === 'function') {
      boot = await window.fetchBootstrapData(forceRefresh);
      if (boot) {
        bootFlags = _applyBootstrapToOverview(boot);
      }
    }

    if (forceRefresh || !boot || !lifeState.dashboardData) {
      const res = await fetch('/api/dashboard', { credentials: 'same-origin' });
      if (!res.ok) throw new Error('Failed to load Dashboard data');
      const data = await res.json();
      lifeState.dashboardData = data;
      renderDashboard(data);
    }
    if (!bootFlags.healthHydrated) {
      loadDashboardHealthOverview();
    }
    if (!bootFlags.examsHydrated && typeof window.loadExamCountdown === 'function') {
      window.loadExamCountdown();
    }

    // Keep sidebar badges updated
    const dashData = lifeState.dashboardData;
    const sideTodo = document.getElementById('sidebarTodosBadge');
    if (sideTodo && dashData && dashData.todos) sideTodo.textContent = dashData.todos.pending_count;

    const sideHabit = document.getElementById('sidebarHabitsBadge');
    if (sideHabit && dashData && dashData.habits) sideHabit.textContent = `${dashData.habits.completed_today}/${dashData.habits.total}`;

    const sideNotes = document.getElementById('sidebarNotebookBadge') || document.getElementById('sidebarNotesBadge');
    if (sideNotes && dashData && dashData.notes) sideNotes.textContent = dashData.notes.length;
  } catch (err) {
    console.error('Error loading dashboard:', err);
    showToast('Failed to load overview data', 'error');
  }
}

async function loadDashboardHealthOverview() {
  const stepsEl = document.getElementById('ovHealthSteps');
  if (!stepsEl) return;
  try {
    const res = await fetch('/api/health-metrics/summary?days=7');
    if (!res.ok) return;
    const data = await res.json();
    const hist = Array.isArray(data.history) ? data.history : [];
    const target = hist.find(h => (Number(h.steps || 0) > 0 || Number(h.sleep_minutes || 0) > 0 || Number(h.active_calories || 0) > 0)) || hist[0];
    if (!target) return;

    const dateEl = document.getElementById('ovHealthDateLabel');
    const sleepEl = document.getElementById('ovHealthSleep');
    const hrEl = document.getElementById('ovHealthHr');
    const calEl = document.getElementById('ovHealthCal');
    const scoreEl = document.getElementById('ovHealthScore');

    if (dateEl && target.date) dateEl.textContent = `(${target.date})`;
    const st = Number(target.steps || 0);
    stepsEl.textContent = st > 0 ? st.toLocaleString('en-US') : '--';

    const sm = Number(target.sleep_minutes || 0);
    if (sleepEl) {
      sleepEl.textContent = sm > 0 ? `${Math.floor(sm / 60)}h ${sm % 60}m` : '--';
    }
    const rhr = Number(target.resting_hr || target.avg_hr || 0);
    if (hrEl) hrEl.textContent = rhr > 0 ? `${rhr} bpm` : '--';

    const kcal = Math.round(Number(target.active_calories || 0));
    if (calEl) calEl.textContent = kcal > 0 ? `${kcal} kcal` : '--';

    const sc = target.daily_score && target.daily_score.total != null ? target.daily_score.total : null;
    if (scoreEl) scoreEl.textContent = sc !== null ? `${sc}/100` : '--';
  } catch (e) {
    console.error('loadDashboardHealthOverview error:', e);
  }
}

function renderDashboard(data) {
  if (!data) return;

  // 1. Hero greeting & date & dynamic quote
  const heroGreeting = document.getElementById('dashHeroGreeting');
  const heroDate = document.getElementById('dashHeroDate');
  const headerDate = document.getElementById('dashHeaderDate');
  const heroQuote = document.getElementById('dashHeroQuote');

  if (heroGreeting) heroGreeting.textContent = data.greeting || getClientGreeting();
  if (heroDate) heroDate.textContent = data.today_formatted || '';
  if (headerDate) headerDate.textContent = data.today_formatted || 'Today';

  if (heroQuote) {
    const quotes = [
      '"Small daily consistency compounds into extraordinary results."',
      '"Focus on the present; small steps take you far."',
      '"Discipline is the bridge between goals and accomplishment."',
      '"A productive day starts with positive daily habits."',
      '"Be grateful for what you have while striving to grow."'
    ];
    const hour = new Date().getHours();
    const idx = Math.floor(hour / 5) % quotes.length;
    heroQuote.textContent = quotes[idx];
  }

  // 2. Pulse metric cards (Dashboard v14 Hero + 2x2 KPI + Mini Cashflow Bar Chart)
  const pulseBalance = document.getElementById('dashPulseBalance');
  const pulseExpenseSub = document.getElementById('dashPulseExpenseSub');
  if (pulseBalance && data.finance) {
    animateNumberValue(pulseBalance, data.finance.balance, 650, v => formatVND(v));
    pulseBalance.className = `text-[clamp(1.65rem,2.6vw,2.15rem)] font-semibold tracking-tight leading-none whitespace-nowrap tabular-nums ${data.finance.balance >= 0 ? 'text-[#111312] dark:text-[#F4F5F3]' : 'text-[#C25E3A]'}`;
  }
  if (pulseExpenseSub && data.finance) {
    pulseExpenseSub.textContent = `Spent ${formatVND(data.finance.total_expense)} (${data.finance.month_label})`;
  }

  // Monthly Spending Limit progress bar inside Hero Card
  const spendText = document.getElementById('ovSpendLimitText');
  const spendBar = document.getElementById('ovSpendLimitBar');
  if (data.finance && (spendText || spendBar)) {
    const expVal = Math.max(0, Number(data.finance.total_expense || 0));
    const incVal = Math.max(0, Number(data.finance.total_income || 0));
    const denom = Math.max(incVal, expVal, 1);
    const pct = incVal > 0 ? Math.min(100, Math.round((expVal / denom) * 100)) : 0;
    if (spendText) spendText.textContent = incVal > 0 ? `${pct}% of income` : formatVND(expVal);
    if (spendBar) {
      spendBar.style.width = `${pct}%`;
      spendBar.className = `h-full rounded-full transition-all duration-700 ease-out ${pct > 90 ? 'bg-[#C25E3A]' : 'bg-[#526F5D]'}`;
    }
  }

  // Mini Cashflow Vertical Bar Chart (Income vs Expense vs Net)
  const miniCfEl = document.getElementById('ovMiniCashflowChart');
  const miniCfSub = document.getElementById('ovMiniCashflowSub');
  if (miniCfEl && data.finance) {
    const inc = Math.max(0, Number(data.finance.total_income || 0));
    const exp = Math.max(0, Number(data.finance.total_expense || 0));
    const net = Number(data.finance.balance || (inc - exp));
    const maxV = Math.max(inc, exp, Math.abs(net), 1);
    const fmtCompact = (v) => {
      const av = Math.abs(v);
      const sign = v < 0 ? '-' : '';
      if (av >= 1e6) return `${sign}${(av / 1e6).toFixed(1)}M`;
      if (av >= 1e3) return `${sign}${Math.round(av / 1e3)}k`;
      return `${sign}${Math.round(av)}`;
    };
    const barDefs = [
      { label: 'Income', val: inc, cls: 'bg-[#18181B] dark:bg-[#E4E4E7]' },
      { label: 'Expense', val: exp, cls: 'bg-[#526F5D]' },
      { label: 'Net', val: Math.abs(net), rawVal: net, cls: net >= 0 ? 'bg-[#A7D7B8] dark:bg-[#639278]' : 'bg-[#C25E3A]' },
    ];
    miniCfEl.innerHTML = barDefs.map((b, i) => {
      const hPct = Math.max(10, Math.round((b.val / maxV) * 84));
      return `
        <div class="flex flex-col items-center gap-1.5 h-full justify-end flex-1 min-w-0">
          <span class="text-[11px] font-semibold text-[#111312] dark:text-[#F4F5F3] tabular-nums whitespace-nowrap">${fmtCompact(b.rawVal !== undefined ? b.rawVal : b.val)}</span>
          <div class="w-9 sm:w-12 rounded-t-[10px] v14-bar ${b.cls}" style="height:${hPct}%; --bar-i:${i}"></div>
          <span class="text-[11px] font-medium text-[#6E726E]">${b.label}</span>
        </div>
      `;
    }).join('');
    if (miniCfSub && data.finance.month_label) miniCfSub.textContent = data.finance.month_label;
  }

  const pulseTodos = document.getElementById('dashPulseTodos');
  const pulseTodosSub = document.getElementById('dashPulseTodosSub');
  if (pulseTodos && data.todos) {
    pulseTodos.textContent = `${data.todos.pending_count || 0} pending`;
  }
  if (pulseTodosSub && data.todos) {
    if (!data.todos.total || data.todos.total === 0) {
      pulseTodosSub.textContent = 'No tasks planned today';
    } else if (data.todos.rollover_count > 0 && (!data.todos.completed_count || data.todos.completed_count === 0)) {
      pulseTodosSub.textContent = `${data.todos.rollover_count} carried over`;
    } else {
      pulseTodosSub.textContent = `${data.todos.rate}% done today`;
    }
  }

  const pulseHabits = document.getElementById('dashPulseHabits');
  const pulseHabitsSub = document.getElementById('dashPulseHabitsSub');
  if (pulseHabits && data.habits) {
    pulseHabits.textContent = `${data.habits.completed_today}/${data.habits.total} done`;
  }
  if (pulseHabitsSub && data.habits) {
    pulseHabitsSub.textContent = `${data.habits.rate}% done today`;
  }

  const pulseMood = document.getElementById('dashPulseMood');
  if (pulseMood && data.journal) {
    const moodMap = {
      great: 'Great ✨',
      good: 'Good 🌱',
      neutral: 'Okay ☕',
      tired: 'Tired 🥱',
      stressed: 'Stressed 😰',
      low: 'Low 🌧️',
      bad: 'Need rest ⚡'
    };
    pulseMood.textContent = moodMap[data.journal.mood] || 'Not logged';
  }

  const pulseSpeaking = document.getElementById('dashPulseSpeaking');
  const pulseSpeakingSub = document.getElementById('dashPulseSpeakingSub');
  if (pulseSpeaking && data.speaking) {
    const sp = data.speaking;
    pulseSpeaking.textContent = sp.streak > 0 ? `🔥 ${sp.streak}d streak` : `${sp.sessions_today || 0}/${sp.daily_goal || 1} today`;
    if (pulseSpeakingSub) {
      const goalTxt = (sp.sessions_today || 0) >= (sp.daily_goal || 1) ? 'Goal met today' : '0/1 today';
      pulseSpeakingSub.textContent = sp.latest_avg ? `${goalTxt} • Avg ${sp.latest_avg}` : `${goalTxt} • Tap to speak`;
    }
  }

  // 3. To-Do List Container
  const todoContainer = document.getElementById('dashTodoListContainer');
  if (todoContainer && data.todos) {
    if (!data.todos.top_todos || data.todos.top_todos.length === 0) {
      todoContainer.innerHTML = `
        <div class="text-center py-6 px-4 bg-[#FFF0E9] rounded-xl border border-[#BABDB2]/60">
          <i data-lucide="check-circle-2" class="w-7 h-7 text-[#6F7C6B] mx-auto mb-1.5 opacity-80"></i>
          <p class="text-xs font-bold text-[#352116]">All clear! No pending tasks</p>
          <p class="text-[11px] text-[#6F7C6B] mt-0.5">Add a new task below anytime</p>
        </div>
      `;
    } else {
      const priorityMap = {
        urgent: { label: 'Urgent', class: 'bg-[#FCEEED] text-[#D05D0A] border-[#F7D9C4]' },
        high: { label: 'High', class: 'bg-[#FCF0E3] text-[#E7A366] border-[#F5D7B8]' },
        normal: { label: 'Normal', class: 'bg-[#F2E4DC] text-[#3E5247] border-[#BABDB2]' },
        low: { label: 'Low', class: 'bg-[#EEF1ED] text-[#6F7C6B] border-[#CFD5CE]' }
      };

      const allTopTodos = data.todos.top_todos || [];
      const displayTodos = allTopTodos.slice(0, 3);
      const remainingTodosCount = allTopTodos.length - displayTodos.length;

      todoContainer.innerHTML = displayTodos.map(t => {
        const pInfo = priorityMap[t.priority] || priorityMap.normal;
        const isOverdue = t.due_date && t.due_date < data.today_str;
        return `
          <div class="p-3 rounded-xl bg-[#FFF0E9]/60 hover:bg-[#FFF0E9] border border-[#BABDB2]/70 transition shadow-2xs group flex items-start justify-between gap-2.5">
            <div class="flex items-start gap-2.5 min-w-0 flex-1">
              ${renderUiverseCheckboxHtml({ checked: false, onchange: `toggleTodoFromDash(${t.id})`, title: 'Mark complete', size: '1.2em', extraClass: 'mt-0.5' })}
              <div class="min-w-0 flex-1 space-y-1">
                <p class="text-xs sm:text-[13px] font-bold text-[#352116] leading-snug break-words">${escapeHtml(t.title)}</p>
                <div class="flex items-center gap-1.5 text-[11px] text-[#6F7C6B]">
                  ${getCategoryBadgeHtml(t.category)}
                  <span class="text-[#BABDB2]">•</span>
                  <span class="${isOverdue ? 'text-[#D05D0A] font-bold' : ''}">${t.due_date ? formatDisplayDate(t.due_date) : 'No due date'}</span>
                  ${t.priority === 'urgent' ? '<span class="text-[#D05D0A] font-bold ml-1">• Urgent</span>' : (t.priority === 'high' ? '<span class="text-[#E7A366] font-bold ml-1">• High</span>' : '')}
                  ${isOverdue ? '<span class="text-[#D05D0A] font-bold ml-1">• Overdue</span>' : ''}
                </div>
              </div>
            </div>
            <div class="flex items-center gap-1 shrink-0 self-center">
              <button onclick="openTodoModal(${t.id})" class="p-1.5 rounded-lg hover:bg-[#F2E4DC] text-[#6F7C6B] hover:text-[#352116] transition cursor-pointer" title="Edit">
                <i data-lucide="edit-3" class="w-3.5 h-3.5"></i>
              </button>
            </div>
          </div>
        `;
      }).join('') + (remainingTodosCount > 0 ? `
        <button onclick="switchLifeTab('todos')" class="w-full text-center py-2 text-xs font-bold text-[#6F7C6B] hover:text-[#3E5247] hover:bg-[#FFF0E9] rounded-xl transition cursor-pointer border border-dashed border-[#BABDB2]/80">
          View ${remainingTodosCount} more tasks →
        </button>
      ` : '');
    }
  }

  // 4. Habits List Container
  const habitRateBadge = document.getElementById('dashHabitsRateBadge');
  const habitProgressBar = document.getElementById('dashHabitsProgressBar');
  const habitFraction = document.getElementById('dashHabitsFraction');
  if (habitRateBadge && data.habits) habitRateBadge.textContent = `${data.habits.rate}%`;
  if (habitProgressBar && data.habits) habitProgressBar.style.width = `${data.habits.rate}%`;
  if (habitFraction && data.habits) habitFraction.textContent = `${data.habits.completed_today}/${data.habits.total}`;

  const habitContainer = document.getElementById('dashHabitsListContainer');
  if (habitContainer && data.habits) {
    if (!data.habits.items || data.habits.items.length === 0) {
      habitContainer.innerHTML = '<p class="col-span-2 text-xs text-[#6F7C6B] text-center py-4">No habits yet. Go to Habits to create one!</p>';
    } else {
      const allHabitItems = data.habits.items || [];
      const displayHabits = allHabitItems.slice(0, 4);
      const remainingHabitsCount = allHabitItems.length - displayHabits.length;

      habitContainer.innerHTML = displayHabits.map(h => {
        const isDone = h.completed_today === 1;
        return `
          <div class="flex items-center justify-between p-3 rounded-xl border ${isDone ? 'bg-[#EEF1ED] border-[#CFD5CE]' : 'bg-[#FFF0E9]/60 border-[#BABDB2]/60 hover:bg-[#FFF0E9]'} transition">
            <div class="flex items-center gap-2.5 min-w-0">
              ${renderUiverseCheckboxHtml({ checked: isDone, onchange: `toggleHabitLogFromDash(${h.id}, '${data.today_str}')`, title: isDone ? 'Uncheck' : 'Check in', size: '1.25em' })}
              <div class="min-w-0">
                <span class="text-xs font-bold text-[#352116] truncate block ${isDone ? 'line-through text-[#6F7C6B]' : ''}">${escapeHtml(h.name)}</span>
                <span class="inline-flex items-center gap-1 text-[11px] text-[#D05D0A] font-bold mt-0.5">
                  <i data-lucide="flame" class="w-3 h-3 text-[#D05D0A]"></i>
                  <span>${h.streak} days</span>
                </span>
              </div>
            </div>
          </div>
        `;
      }).join('') + (remainingHabitsCount > 0 ? `
        <div class="col-span-full pt-1">
          <button onclick="switchLifeTab('habits')" class="w-full text-center py-2 text-xs font-bold text-[#6F7C6B] hover:text-[#3E5247] hover:bg-[#FFF0E9] rounded-xl transition cursor-pointer border border-dashed border-[#BABDB2]/80">
            View all ${allHabitItems.length} habits →
          </button>
        </div>
      ` : '');
    }
  }

  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

async function quickAddTodoFromDash() {
  const input = document.getElementById('dashQuickTodoTitle');
  const title = input ? input.value.trim() : '';
  if (!title) return;

  const payload = {
    title: title,
    priority: 'normal',
    category: 'Cá nhân',
    due_date: getLocalTodayIso(),
    pomodoro_est: 1
  };

  try {
    const res = await (window.offlineAwareFetch || fetch)('/api/todos', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    if (!res.ok) throw new Error('Failed to add task');
    input.value = '';
    showToast('Task added!', 'success');
    loadDashboard();
    loadTodoStats();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function toggleTodoFromDash(id) {
  try {
    playTickSound();
    const [res] = await Promise.all([
      (window.offlineAwareFetch || fetch)(`/api/todos/${id}/toggle`, { method: 'PATCH' }),
      new Promise((r) => setTimeout(r, 380)),
    ]);
    if (!res.ok) throw new Error('Failed to update task');
    showToast('Task status updated!', 'success');
    loadDashboard();
    loadTodoStats();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function toggleHabitLogFromDash(habitId, date) {
  try {
    playTickSound();
    const [res] = await Promise.all([
      (window.offlineAwareFetch || fetch)(`/api/habits/${habitId}/toggle?date=${date}`, { method: 'POST' }),
      new Promise((r) => setTimeout(r, 380)),
    ]);
    if (!res.ok) throw new Error('Failed to update habit');
    showToast('Habit updated!', 'success');
    loadDashboard();
    loadHabits();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

// =========================================================================
// SECTION 2: TO-DO LIST & PRODUCTIVITY CHARTS (Super Productivity & Vikunja)
// =========================================================================

async function loadTodos() {
  try {
    let url = `/api/todos?filter_by=${lifeState.todoFilter}`;
    if (lifeState.todoCategory !== 'all') {
      url += `&category=${encodeURIComponent(lifeState.todoCategory)}`;
    }
    const res = await fetch(url);
    if (!res.ok) throw new Error('Failed to load tasks');
    lifeState.todos = await res.json();
    renderTodos();
    updateTodoBadges();
  } catch (err) {
    console.error('loadTodos error:', err);
  }
}

async function loadTodoStats() {
  try {
    const res = await fetch('/api/todos/stats');
    if (!res.ok) return;
    const stats = await res.json();
    lifeState.todoStats = stats;
    renderTodoStats(stats);
    renderTodoCharts(stats);
  } catch (err) {
    console.error('loadTodoStats error:', err);
  }
}

function renderTodoStats(stats) {
  const rateElem = document.getElementById('todoKpiTodayRate');
  const barElem = document.getElementById('todoKpiProgressBar');
  const countElem = document.getElementById('todoKpiTodayCount');
  const urgentElem = document.getElementById('todoKpiUrgentCount');
  const weekElem = document.getElementById('todoKpiWeekDone');

  if (rateElem) rateElem.textContent = `${stats.today_rate}%`;
  if (barElem) barElem.style.width = `${Math.min(stats.today_rate, 100)}%`;
  
  if (countElem) {
    if (!stats.today_total || stats.today_total === 0) {
      countElem.textContent = '0 / 0 tasks today';
    } else if (stats.rollover_count > 0 && (!stats.today_planned || stats.today_planned === 0)) {
      countElem.textContent = `${stats.today_completed} / ${stats.today_total} tasks (carried over)`;
    } else if (stats.rollover_count > 0) {
      countElem.textContent = `${stats.today_completed} / ${stats.today_total} tasks (${stats.rollover_count} carried over)`;
    } else {
      countElem.textContent = `${stats.today_completed} / ${stats.today_total} tasks today`;
    }
  }

  if (urgentElem) urgentElem.textContent = stats.urgent_count;
  if (weekElem) weekElem.textContent = `${stats.week_completed} tasks`;
  const catCountElem = document.getElementById('todoKpiCategoryCount');
  if (catCountElem) {
    const catKeys = stats.by_category ? Object.keys(stats.by_category).filter(k => (stats.by_category[k] || 0) > 0) : [];
    const fallbackCats = new Set((lifeState.todos || []).filter(t => t.status !== 'completed').map(t => t.category || 'Other'));
    const cnt = catKeys.length || fallbackCats.size || 0;
    catCountElem.textContent = `${cnt} active`;
  }
}

function renderTodoCharts(stats) {
  if (!stats || !stats.chart) return;

  const sec = document.getElementById('section-todos');
  if (sec && sec.classList.contains('hidden')) {
    return; // Will be animated cleanly once unhidden
  }

  // Velocity mode: Strictly Stacked as requested ("chỉ để bảng xếp chồng thôi")
  // Soft, muted pastel vintage tones so it doesn't clash with the adjacent Category chart
  const ctxVel = document.getElementById('todoVelocityChart');
  if (ctxVel) {
    const backlogData = stats.chart.backlog || [];
    const newData = stats.chart.new_tasks || stats.chart.created || [];
    const completedData = stats.chart.completed || [];

    if (todoCharts.velocity) {
      todoCharts.velocity.data.labels = stats.chart.labels;
      todoCharts.velocity.data.datasets[0].data = completedData;
      todoCharts.velocity.data.datasets[0].stack = 'completed';
      todoCharts.velocity.data.datasets[1].data = backlogData;
      todoCharts.velocity.data.datasets[1].stack = 'workload';
      todoCharts.velocity.data.datasets[2].data = newData;
      todoCharts.velocity.data.datasets[2].stack = 'workload';
      todoCharts.velocity.update('none');
    } else {
      const theme = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
      todoCharts.velocity = new Chart(ctxVel.getContext('2d'), {
        type: 'bar',
        data: {
          labels: stats.chart.labels,
          datasets: [
            {
              label: 'Completed',
              data: completedData,
              backgroundColor: theme ? theme.catMint : '#526F5D',
              hoverBackgroundColor: theme ? theme.catMint : '#425B4C',
              borderRadius: { topLeft: 6, topRight: 6, bottomLeft: 0, bottomRight: 0 },
              borderSkipped: 'bottom',
              borderWidth: 0,
              barPercentage: 0.82,
              categoryPercentage: 0.64,
              maxBarThickness: 24,
              stack: 'completed',
              pointStyle: 'circle'
            },
            {
              label: 'Carried over',
              data: backlogData,
              backgroundColor: theme ? theme.catCoral : '#C25E3A',
              hoverBackgroundColor: theme ? theme.catCoral : '#A64D2D',
              borderRadius: function(ctx) {
                const idx = ctx.dataIndex;
                const topVal = (ctx.chart.data.datasets[2]?.data?.[idx]) || 0;
                return topVal > 0
                  ? { topLeft: 0, topRight: 0, bottomLeft: 0, bottomRight: 0 }
                  : { topLeft: 6, topRight: 6, bottomLeft: 0, bottomRight: 0 };
              },
              borderSkipped: false,
              borderWidth: 0,
              barPercentage: 0.82,
              categoryPercentage: 0.64,
              maxBarThickness: 24,
              stack: 'workload',
              pointStyle: 'circle'
            },
            {
              label: 'New today',
              data: newData,
              backgroundColor: theme ? theme.catAmber : '#B07D35',
              hoverBackgroundColor: theme ? theme.catAmber : '#966A2C',
              borderRadius: { topLeft: 6, topRight: 6, bottomLeft: 0, bottomRight: 0 },
              borderSkipped: 'bottom',
              borderWidth: 0,
              barPercentage: 0.82,
              categoryPercentage: 0.64,
              maxBarThickness: 24,
              stack: 'workload',
              pointStyle: 'circle'
            }
          ]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          layout: {
            padding: { top: 4, right: 8, bottom: 0, left: 0 }
          },
          interaction: {
            mode: 'index',
            intersect: false
          },
          plugins: {
            legend: {
              position: 'top',
              labels: {
                font: { family: APP_FONT_FAMILY, size: 11, weight: '700' },
                color: theme ? theme.text : '#352116',
                boxWidth: 10,
                boxHeight: 10,
                usePointStyle: true,
                pointStyle: 'circle',
                padding: 16
              }
            },
            tooltip: {
              backgroundColor: theme ? theme.tooltipBg : '#3E5247',
              titleColor: theme ? theme.tooltipTitle : '#FFF9F6',
              bodyColor: theme ? theme.tooltipBody : '#FFF0E9',
              borderColor: theme ? theme.tooltipBorder : '#BABDB2',
              borderWidth: 1,
              titleFont: { family: APP_FONT_FAMILY, size: 12, weight: 'bold' },
              bodyFont: { family: APP_FONT_FAMILY, size: 11 },
              padding: 10,
              cornerRadius: 12,
              boxPadding: 4,
              usePointStyle: true,
              boxWidth: 8,
              boxHeight: 8,
              callbacks: {
                label: function(context) {
                  const label = context.dataset.label || '';
                  const val = context.parsed.y || 0;
                  return `  ${label}: ${val} tasks`;
                },
                footer: function(items) {
                  let totalWorkload = 0;
                  let done = 0;
                  items.forEach(it => {
                    if (it.datasetIndex === 0) done += (it.parsed.y || 0);
                    if (it.datasetIndex === 1 || it.datasetIndex === 2) totalWorkload += (it.parsed.y || 0);
                  });
                  const rateStr = totalWorkload > 0 ? ` (${Math.round(done / totalWorkload * 100)}%)` : '';
                  return `──────────────────────\n📌 Total: ${totalWorkload} tasks | ✓ Done: ${done} tasks${rateStr}`;
                }
              }
            }
          },
          scales: {
            x: {
              stacked: true,
              grid: { display: false },
              border: { color: theme ? theme.border : '#BABDB2', width: 1 },
              ticks: { font: { family: APP_FONT_FAMILY, size: 11, weight: '600' }, color: theme ? theme.muted : '#6F7C6B', padding: 6 }
            },
            y: {
              stacked: true,
              beginAtZero: true,
              grace: '10%',
              border: { display: false },
              grid: { color: theme ? theme.gridAlpha : 'rgba(186, 189, 178, 0.35)', drawTicks: false },
              ticks: { stepSize: 1, precision: 0, font: { family: APP_FONT_FAMILY, size: 10, weight: '600' }, color: theme ? theme.subtle : '#9BA59D', padding: 8 }
            }
          }
        }
      });
    }
  }

  // 2. Bencho Context Meter: Task Category Breakdown
  const todoMeterEl = document.getElementById('todoCategoryMeter');
  if (todoMeterEl) {
    if (todoCharts.category) {
      todoCharts.category.destroy();
      todoCharts.category = null;
    }
    const cats = Array.isArray(stats.categories) ? stats.categories.filter(c => Number(c.count) > 0) : [];
    const totalTasks = cats.reduce((s, c) => s + (Number(c.count) || 0), 0);
    const items = cats.map((c) => {
      const meta = VINTAGE_CATEGORY_PALETTE[c.category] || VINTAGE_CATEGORY_PALETTE['Khác'];
      const pct = totalTasks > 0 ? ((Number(c.count) / totalTasks) * 100).toFixed(1).replace(/\.0$/, '') : '0';
      return {
        id: c.category,
        label: displayTodoCategory(c.category),
        value: Number(c.count) || 0,
        color: meta.chartColor,
        subLabel: `${pct}%`,
      };
    });

    if (window.ContextMeterUI) {
      window.ContextMeterUI.render(todoMeterEl, {
        items,
        windowTotal: totalTasks,
        restSubtitle: cats.length > 0 ? `tasks · ${cats.length} categories` : 'tasks total',
        formatValue: window.ContextMeterUI.formatCompactCount,
        toggleButtonId: 'todoCtxModeBtn',
        storageKey: 'lh_ctx_mode_todos',
        emptyText: 'No tasks yet',
      });
    }
  }
}

function getLocalTodayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function renderTodos() {
  renderTodoList();
}

const _todoBulkSelectedIds = new Set();

function _syncTodoBulkBar() {
  const bar = document.getElementById('todoBulkActionBar');
  const lbl = document.getElementById('todoBulkCountLabel');
  if (!bar) return;
  const count = _todoBulkSelectedIds.size;
  bar.classList.toggle('hidden', count === 0);
  if (lbl) lbl.textContent = `${count} selected`;
}

function toggleTodoBulkSelect(id, checked) {
  const numId = Number(id);
  if (checked) _todoBulkSelectedIds.add(numId);
  else _todoBulkSelectedIds.delete(numId);
  _syncTodoBulkBar();
}

function clearTodoBulkSelection() {
  _todoBulkSelectedIds.clear();
  document.querySelectorAll('[data-todo-bulk-chk]').forEach((c) => { c.checked = false; });
  _syncTodoBulkBar();
}

async function runTodoBulkAction(action) {
  const ids = Array.from(_todoBulkSelectedIds);
  if (!ids.length) return;
  if (action === 'delete' && typeof window.openConfirmDialog === 'function') {
    const ok = await window.openConfirmDialog({
      title: 'Delete Selected Tasks',
      message: `Delete ${ids.length} selected task(s)?`,
      confirmText: 'Delete',
      danger: true,
    });
    if (!ok) return;
  }
  try {
    const res = await fetch('/api/todos/bulk', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids, action }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    clearTodoBulkSelection();
    showToast(`Updated ${ids.length} task(s)`, 'success');
    loadTodos();
    loadTodoStats();
    loadDashboard();
    _emitPlannerMutated({ type: 'todo_bulk', action });
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message || 'Bulk action failed', 'error');
  }
}

function renderTodoList() {
  _initPlannerCalmUI();
  const container = document.getElementById('todoListItems');
  if (!container) return;

  const todayStr = getLocalTodayIso();
  const activeFilter = lifeState.todoFilter || 'all';
  const filteredTodos = (lifeState.todos || []).filter((t) => {
    const isDone = t.status === 'completed';
    if (activeFilter === 'overdue') return !isDone && Boolean(t.due_date && t.due_date < todayStr);
    if (activeFilter === 'upcoming') return !isDone && Boolean(t.due_date && t.due_date > todayStr);
    if (activeFilter === 'in_progress') return !isDone && (t.status === 'in_progress' || Number(t.subtask_done_count || 0) > 0 || Number(t.pomodoro_done || 0) > 0);
    return true;
  });

  if (filteredTodos.length === 0) {
    container.innerHTML = `
      <div class="col-span-full text-center py-12 text-[#9BA59D]">
        <i data-lucide="check-circle" class="w-10 h-10 mx-auto mb-2 opacity-40"></i>
        <p class="font-semibold text-sm text-[#6F7C6B]">No tasks in this view</p>
        <p class="text-xs">Type a task above or switch filters.</p>
      </div>
    `;
    if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
    _syncTodoBulkBar();
    return;
  }

  const priorityDot = {
    urgent: 'bg-[#C25E3A]',
    high: 'bg-[#B07D35]',
    normal: 'bg-[#526F5D]',
    low: 'bg-[#9BA59D]'
  };

  container.innerHTML = filteredTodos.map(t => {
    const isDone = t.status === 'completed';
    const dotCls = priorityDot[t.priority] || priorityDot.normal;
    const isOverdue = !isDone && t.due_date && t.due_date < todayStr;
    const dateTxt = t.due_date ? formatDisplayDate(t.due_date) : 'No date';
    const subCount = Number(t.subtask_count || (Array.isArray(t.subtasks) ? t.subtasks.length : 0));
    const subDone = Number(t.subtask_done_count || 0);
    const recLabel = (t.recurrence && t.recurrence !== 'none') ? String(t.recurrence) : '';
    const isBulkSel = _todoBulkSelectedIds.has(Number(t.id));

    return `
      <div ontouchstart="handleTodoTouchStart(event, ${t.id})" ontouchend="handleTodoTouchEnd(event, ${t.id})" 
           class="p-3 sm:p-3.5 rounded-2xl bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2]/80 hover:border-[#6F7C6B] transition shadow-2xs group">
        <div class="flex items-start justify-between gap-2.5">
          <div class="flex items-start gap-2 min-w-0 flex-1">
            <input type="checkbox" data-todo-bulk-chk="${t.id}" ${isBulkSel ? 'checked' : ''} onchange="toggleTodoBulkSelect(${t.id}, this.checked)" title="Select for bulk action" aria-label="Select task" class="mt-1.5 w-3.5 h-3.5 accent-[#3E5247] opacity-40 group-hover:opacity-100 checked:opacity-100 transition cursor-pointer shrink-0">
            <div class="min-w-[28px] min-h-[28px] flex items-center justify-center shrink-0">
              ${renderUiverseCheckboxHtml({ checked: isDone, onchange: `toggleTodoWithFeedback(event, ${t.id})`, title: isDone ? 'Mark incomplete' : 'Mark complete', size: '1.2em' })}
            </div>
            <div class="min-w-0 flex-1">
              <h4 class="font-semibold text-xs sm:text-sm leading-snug ${isDone ? 'line-through text-[#6F7C6B] opacity-75' : 'text-[#352116]'} break-words">${escapeHtml(t.title)}</h4>
              ${t.description ? `<p class="text-[11px] text-[#6F7C6B] mt-0.5 line-clamp-1 break-words">${escapeHtml(t.description)}</p>` : ''}
              <div class="mt-1 flex items-center gap-1.5 text-[11px] text-[#6F7C6B] tabular-nums flex-wrap">
                <span class="w-1.5 h-1.5 rounded-full shrink-0 ${dotCls}" title="${escapeHtml(t.priority || 'normal')}"></span>
                <span>${escapeHtml(displayTodoCategory(t.category))}</span>
                <span class="text-[#BABDB2]">·</span>
                <span class="${isOverdue ? 'text-[#C25E3A] font-semibold' : ''}">${dateTxt}${isOverdue ? ' (Overdue)' : ''}</span>
                ${recLabel ? `<span class="px-1.5 py-0.5 rounded-md bg-[#EEF1ED] dark:bg-white/[0.08] text-[#3E5247] dark:text-[#A7D7B8] text-[11px] font-semibold">${escapeHtml(recLabel)}</span>` : ''}
                ${subCount > 0
                  ? `<span class="text-[#BABDB2]">·</span><button type="button" onclick="toggleTodoSubtasks(${t.id})" class="px-1.5 py-0.5 rounded-md bg-[#F4F3EF] dark:bg-white/[0.06] font-semibold text-[#3E5247] dark:text-[#A7D7B8] hover:underline cursor-pointer tabular-nums">${subDone}/${subCount} subtasks</button>`
                  : `<button type="button" onclick="toggleTodoSubtasks(${t.id})" class="opacity-70 sm:opacity-0 sm:group-hover:opacity-100 focus:opacity-100 transition-opacity text-[#6F7C6B] hover:text-[#3E5247] cursor-pointer">+ subtask</button>`}
              </div>
              <div id="todoSubtasks_${t.id}" class="hidden mt-2 pt-2 border-t border-[#BABDB2]/40 space-y-1.5 text-xs"></div>
            </div>
          </div>

          <div class="flex items-center gap-0.5 shrink-0 opacity-80 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity">
            <button type="button" data-todo-title="${escapeHtml(t.title)}" onclick="startPomoForTodo(${t.id}, this.dataset.todoTitle)" class="p-1.5 rounded-lg text-[#526F5D] hover:bg-[#EEF1ED] transition cursor-pointer" title="Focus 25m">
              <i data-lucide="timer" class="w-3.5 h-3.5"></i>
            </button>
            <button type="button" onclick="openTodoModal(${t.id})" class="p-1.5 rounded-lg text-[#6F7C6B] hover:text-[#352116] hover:bg-[#EEF1ED] transition cursor-pointer" title="Edit task">
              <i data-lucide="edit-3" class="w-3.5 h-3.5"></i>
            </button>
            <button type="button" onclick="deleteTodo(${t.id})" class="p-1.5 rounded-lg text-[#9BA59D] hover:text-[#C25E3A] hover:bg-[#FCEEED] transition cursor-pointer" title="Delete task">
              <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
            </button>
          </div>
        </div>
      </div>
    `;
  }).join('');
  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
  _syncTodoBulkBar();
}

function setTodoFilter(filter) {
  lifeState.todoFilter = filter;
  try { localStorage.setItem('lh_todo_filter', String(filter || 'all')); } catch (_) {}
  const filters = ['all', 'today', 'overdue', 'upcoming', 'in_progress', 'week', 'urgent', 'completed'];
  filters.forEach(f => {
    const btn = document.getElementById(`todoFilterBtn_${f}`);
    if (btn) {
      if (f === filter) {
        btn.className = 'apple-seg-btn is-active px-3 py-1 text-xs font-semibold rounded-lg bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] shadow-2xs cursor-pointer';
      } else {
        btn.className = 'apple-seg-btn px-3 py-1 text-xs font-medium rounded-lg text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
      }
    }
  });
  loadTodos();
}

async function quickAddTodo(e) {
  if (e && e.key && e.key !== 'Enter') return;
  const titleInput = document.getElementById('todoQuickTitle');
  const priSelect = document.getElementById('todoQuickPriority');
  const catSelect = document.getElementById('todoQuickCategory');
  const dateInput = document.getElementById('todoQuickDate');

  const title = titleInput ? titleInput.value.trim() : '';
  if (!title) return;

  const payload = {
    title: title,
    priority: priSelect ? priSelect.value : 'normal',
    category: catSelect ? catSelect.value : 'Công việc',
    due_date: (dateInput && dateInput.value) ? dateInput.value : getLocalTodayIso(),
    pomodoro_est: 1
  };

  try {
    const res = await (window.offlineAwareFetch || fetch)('/api/todos', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    if (!res.ok) throw new Error('Failed to add task');
    titleInput.value = '';
    showToast('Task added!', 'success');
    loadTodos();
    loadTodoStats();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function toggleTodo(id) {
  const isLocal = isLocalEnvironment();
  const todoItem = (lifeState.todos || []).find(t => t.id === id);

  try {
    const res = await (window.offlineAwareFetch || fetch)(`/api/todos/${id}/toggle`, { method: 'PATCH' });
    if (!res.ok) throw new Error('Failed to update task');
    const updated = await res.json();

    window.invalidateBootstrapCache?.();
    loadTodos();
    loadTodoStats();
    loadDashboard();

    if (isLocal && todoItem) {
      // Instant direct delta sync to Cloud Render (< 200ms)
      const cloudUrl = (lifeState.cloudRunUrl || 'https://life-hub-cv9l.onrender.com').trim().replace(/\/+$/, '');
      if (cloudUrl) {
        updateSyncStatusUI('syncing');
        fetch(`${cloudUrl}/api/sync/todo-toggle`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            title: todoItem.title,
            due_date: todoItem.due_date,
            status: updated.status
          })
        }).then(() => {
          updateSyncStatusUI('synced');
        }).catch((err) => {
          console.warn('Delta todo sync warning:', err);
          updateSyncStatusUI('synced');
        });
      }
    }
  } catch (err) {
    showToast(err.message, 'error');
    throw err;
  }
}

async function deleteTodo(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Task',
    message: 'Delete this task?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch(`/api/todos/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete task');
    showToast('Task deleted', 'success');
    window.invalidateBootstrapCache?.();
    loadTodos();
    loadTodoStats();
    loadDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function updateTodoStatus(id, status) {
  try {
    playTickSound();
    const res = await fetch(`/api/todos/${id}/status`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status })
    });
    if (!res.ok) throw new Error('Failed to update task status');
    showToast('Task progress updated!', 'success');
    loadTodos();
    loadTodoStats();
    loadDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function clearCompletedTodosAction() {
  const ok = await window.openConfirmDialog({
    title: 'Clear Completed Tasks',
    message: 'Clear all completed tasks?',
    confirmText: 'Clear All',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch('/api/todos/completed/clear', { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to clear completed tasks');
    const data = await res.json();
    showToast(`Cleared ${data.deleted_count || 0} completed tasks!`, 'success');
    loadTodos();
    loadTodoStats();
    loadDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function openTodoModal(todoId = null) {
  const modal = document.getElementById('todoModal');
  const idInput = document.getElementById('todoModalId');
  const header = document.getElementById('todoModalHeader');
  const title = document.getElementById('todoModalTitle');
  const desc = document.getElementById('todoModalDesc');
  const due = document.getElementById('todoModalDueDate');
  const priority = document.getElementById('todoModalPriority');
  const cat = document.getElementById('todoModalCategory');
  const rec = document.getElementById('todoModalRecurrence');
  const pomo = document.getElementById('todoModalPomoEst');

  if (!modal) return;

  if (todoId) {
    const todo = lifeState.todos.find(t => t.id === todoId);
    if (!todo) return;
    if (idInput) idInput.value = todo.id;
    if (header) header.textContent = 'Edit Task';
    if (title) title.value = todo.title;
    if (desc) desc.value = todo.description || '';
    if (due) due.value = todo.due_date || getLocalTodayIso();
    if (priority) priority.value = todo.priority || 'normal';
    if (cat) cat.value = todo.category || 'Công việc';
    if (rec) rec.value = todo.recurrence || 'none';
    if (pomo) pomo.value = todo.pomodoro_est || 1;
  } else {
    if (idInput) idInput.value = '';
    if (header) header.textContent = 'New Task';
    if (title) title.value = '';
    if (desc) desc.value = '';
    if (due) due.value = getLocalTodayIso();
    if (priority) priority.value = 'normal';
    if (cat) cat.value = 'Công việc';
    if (rec) rec.value = 'none';
    if (pomo) pomo.value = 1;
  }

  openAnimatedModal('todoModal');
  setTimeout(() => title?.focus(), 80);
}

function closeTodoModal() {
  closeAnimatedModal('todoModal');
}

async function saveTodoModalAction() {
  const idInput = document.getElementById('todoModalId');
  const title = document.getElementById('todoModalTitle')?.value.trim();
  const desc = document.getElementById('todoModalDesc')?.value.trim();
  const due = document.getElementById('todoModalDueDate')?.value;
  const priority = document.getElementById('todoModalPriority')?.value || 'normal';
  const category = document.getElementById('todoModalCategory')?.value || 'Công việc';
  const recurrence = document.getElementById('todoModalRecurrence')?.value || 'none';
  const pomo = parseInt(document.getElementById('todoModalPomoEst')?.value || '1', 10);

  if (!title) {
    showToast('Please enter a task title!', 'error');
    return;
  }

  const isEdit = idInput && idInput.value;
  const payload = {
    title,
    description: desc || '',
    due_date: due || getLocalTodayIso(),
    priority,
    category,
    recurrence,
    pomodoro_est: isNaN(pomo) ? 1 : pomo
  };

  try {
    let res;
    if (isEdit) {
      res = await fetch(`/api/todos/${idInput.value}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    } else {
      res = await fetch('/api/todos', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    }

    if (!res.ok) throw new Error('Failed to save task');
    closeTodoModal();
    showToast(isEdit ? 'Task updated!' : 'Task created!', 'success');
    loadTodos();
    loadTodoStats();
    loadDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function updateTodoBadges() {
  const pendingCount = lifeState.todos.filter(t => t.status !== 'completed').length;
  const badge = document.getElementById('sidebarTodosBadge');
  if (badge) badge.textContent = pendingCount;
}

// =========================================================================
// SECTION 3: HABITS TRACKER & STREAKS (Habitica) - FULL MONTH CALENDAR
// =========================================================================

async function loadHabits() {
  try {
    let url = '/api/habits';
    if (lifeState.habitSelectedMonth) {
      url += `?month=${encodeURIComponent(lifeState.habitSelectedMonth)}`;
    }
    const res = await fetch(url);
    if (!res.ok) throw new Error('Failed to load habits');
    const data = await res.json();
    lifeState.lastHabitData = data;
    lifeState.habits = data.habits || [];
    renderHabits(data);
  } catch (err) {
    console.error('loadHabits error:', err);
  }
}

function stepHabitMonth(delta) {
  if (!lifeState.habitSelectedMonth) {
    const today = new Date();
    lifeState.habitSelectedMonth = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`;
  }
  let [y, m] = lifeState.habitSelectedMonth.split('-').map(Number);
  m += delta;
  if (m > 12) { m = 1; y += 1; }
  else if (m < 1) { m = 12; y -= 1; }
  lifeState.habitSelectedMonth = `${y}-${String(m).padStart(2, '0')}`;
  loadHabits();
}

function toggleHabitMonthDropdown(event) {
  if (event) event.stopPropagation();
  const menu = document.getElementById('habitMonthDropdownMenu');
  if (menu) menu.classList.toggle('hidden');
}

function selectHabitMonth(ym) {
  lifeState.habitSelectedMonth = ym;
  const menu = document.getElementById('habitMonthDropdownMenu');
  if (menu) menu.classList.add('hidden');
  loadHabits();
}

function jumpHabitCurrentMonth() {
  const today = new Date();
  lifeState.habitSelectedMonth = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`;
  loadHabits();
}

function _resolveHabitIcon(habit) {
  const name = String((habit && habit.name) || '').toLowerCase();
  if (/wake|morning|sáng|dậy|sunrise/.test(name)) return 'sunrise';
  if (/sleep|ngủ|bed|night|tối/.test(name)) return 'moon';
  if (/step|walk|run|chạy|bộ/.test(name)) return 'footprints';
  if (/water|nước|drink|uống|liter|lit/.test(name)) return 'droplets';
  if (/plank|gym|workout|tập|pushup|exercise/.test(name)) return 'dumbbell';
  if (/journal|nhật ký|write|viết|diary/.test(name)) return 'book-open';
  if (/read|đọc|book|sách|study|học/.test(name)) return 'book';
  if (/pill|thuốc|vitamin|med/.test(name)) return 'pill';
  if (/english|speak|nói|tiếng anh/.test(name)) return 'mic';
  if (/meditat|thiền|breath|thở/.test(name)) return 'wind';
  const raw = String((habit && habit.icon) || '').trim();
  if (raw && raw !== 'flame' && raw !== 'sparkles') return raw;
  return 'check-circle-2';
}

function renderHabits(data) {
  const container = document.getElementById('habitListContainer');
  const maxStreakElem = document.getElementById('habitKpiMaxStreak');
  const todayDoneElem = document.getElementById('habitKpiTodayDone');
  const consistencyElem = document.getElementById('habitKpiConsistency');

  if (!container) return;

  const habits = data.habits || [];
  const daysInMonth = data.days_in_month || 30;
  const firstWeekday = data.first_weekday || 0;
  const todayStr = data.today_str || getLocalTodayIso();

  // Update Month Dropdown Header & Menu
  const mLabel = document.getElementById('habitMonthDropdownLabel');
  if (mLabel && data.month_label) {
    mLabel.textContent = data.month_label;
  }

  const mMenu = document.getElementById('habitMonthDropdownMenu');
  if (mMenu && data.available_months) {
    mMenu.innerHTML = data.available_months.map(ym => {
      const parts = ym.split('-');
      const label = `${parts[1]}/${parts[0]}`;
      const isSelected = ym === data.selected_month;
      return `
        <button onclick="selectHabitMonth('${ym}')" class="w-full text-left px-3 py-1.5 rounded-xl transition text-xs font-semibold cursor-pointer ${
          isSelected ? 'bg-[#6F7C6B] text-white font-bold' : 'text-[#352116] hover:bg-[#F2E4DC]'
        }">
          ${label}
        </button>
      `;
    }).join('');
  }

  // KPIs
  let doneToday = 0;
  let totalChecks = 0;
  let possibleChecks = habits.length * daysInMonth;

  habits.forEach(h => {
    if (h.completed_today) doneToday++;
    totalChecks += (h.month_completed_count || 0);
  });

  // Chuỗi kỷ luật dài nhất: chỉ tính những ngày có tỷ lệ hoàn thành thói quen >= 75%
  let maxStreak = 0;
  if (typeof data.discipline_max_streak === 'number') {
    maxStreak = data.discipline_max_streak;
  } else if (data.chart && Array.isArray(data.chart.completed) && habits.length > 0) {
    let curRun = 0;
    data.chart.completed.forEach(cnt => {
      if ((cnt / habits.length) >= 0.75) {
        curRun++;
        if (curRun > maxStreak) maxStreak = curRun;
      } else {
        curRun = 0;
      }
    });
  }

  const consistencyRate = possibleChecks > 0 ? Math.round((totalChecks / possibleChecks) * 100) : 0;

  if (maxStreakElem) maxStreakElem.textContent = `${maxStreak} days`;
  if (todayDoneElem) todayDoneElem.textContent = `${doneToday} / ${habits.length}`;
  if (consistencyElem) animateNumberValue(consistencyElem, consistencyRate, 650, v => `${Math.round(v)}%`);

  lifeState.lastHabitsData = data;
  // Render BoardUI Contributions Card (works whether inside #section-todos or unified #section-calendar)
  if (data.chart) {
    const habView = document.getElementById('plannerHabitsView');
    const habHostSec = habView ? habView.closest('section') : document.getElementById('section-todos');
    if (habView && !habView.classList.contains('hidden') && (!habHostSec || !habHostSec.classList.contains('hidden'))) {
      renderHabitAreaChart(data.chart, data);
    }
  }

  const badge = document.getElementById('sidebarHabitsBadge');
  if (badge) badge.textContent = habits.length;

  container.innerHTML = habits.map(h => {
    // 1. Generate empty padding cells for 1st day offset in full month
    let paddingCells = '';
    for (let p = 0; p < firstWeekday; p++) {
      paddingCells += '<div class="aspect-square w-full"></div>';
    }

    // 2. Generate Inline Square Month Calendar Cells (for expandable detail)
    const monthDays = h.month_days || [];
    const daysCells = monthDays.map(ws => {
      const isDone = ws.completed;
      const isToday = ws.is_today;
      const isPast = ws.is_past;

      if (isToday || isPast) {
        const cls = isDone
          ? 'aspect-square w-full rounded-[4px] bg-[#3E5247] text-[#FFF9F6] border border-[#3E5247] flex items-center justify-center text-[11px] font-semibold cursor-pointer select-none transition hover:opacity-85 tabular-nums'
          : isToday
            ? 'aspect-square w-full rounded-[4px] bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] border-2 border-[#3E5247] flex items-center justify-center text-[11px] font-bold cursor-pointer select-none transition hover:bg-[#F2E4DC] tabular-nums'
            : 'aspect-square w-full rounded-[4px] bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#9BA59D] border border-[#BABDB2]/50 flex items-center justify-center text-[11px] font-medium cursor-pointer select-none transition hover:border-[#3E5247] hover:text-[#352116] dark:text-[#F4F5F3] tabular-nums';
        const title = isToday
          ? `Today (${ws.day}): Click to ${isDone ? 'undo' : 'check in'}`
          : `Day ${ws.day}: ${isDone ? 'Completed' : 'Incomplete'} (click to toggle)`;
        return `<button type="button" data-habit-month-btn="${h.id}_${ws.date}" onclick="toggleHabitLogWithFeedback(event, ${h.id}, '${ws.date}')" class="${cls}" title="${title}"><span>${ws.day}</span></button>`;
      }

      return `<div class="aspect-square w-full rounded-[4px] bg-transparent text-[#BABDB2]/55 flex items-center justify-center text-[11px] select-none tabular-nums" title="Day ${ws.day}"><span>${ws.day}</span></div>`;
    }).join('');

    // 7-day rolling dot strip up to today (or last 7 active days of selected month)
    const pastOrToday = monthDays.filter((ws) => ws.is_today || ws.is_past);
    const weekSlice = (pastOrToday.length ? pastOrToday : monthDays).slice(-7);
    const weekDotsHtml = weekSlice.map((ws) => {
      const isDone = ws.completed;
      const isToday = ws.is_today;
      const cls = isDone
        ? 'w-6 h-6 rounded-full bg-[#3E5247] text-[#FFF9F6] flex items-center justify-center text-[11px] font-bold cursor-pointer transition tabular-nums'
        : isToday
          ? 'w-6 h-6 rounded-full border-2 border-[#3E5247] text-[#352116] flex items-center justify-center text-[11px] font-bold cursor-pointer transition tabular-nums'
          : 'w-6 h-6 rounded-full bg-[#F2E4DC]/60 text-[#6F7C6B] hover:bg-[#F2E4DC] flex items-center justify-center text-[11px] font-medium cursor-pointer transition tabular-nums';
      return `<button type="button" data-habit-week-btn="${h.id}_${ws.date}" onclick="toggleHabitLogWithFeedback(event, ${h.id}, '${ws.date}')" class="${cls}" title="Day ${ws.day}">${ws.day}</button>`;
    }).join('');

    const completedRate = Math.round(((h.month_completed_count || 0) / daysInMonth) * 100);
    const resolvedIcon = _resolveHabitIcon(h);

    return `
      <div id="habitCard_${h.id}" class="p-4 rounded-2xl bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2]/80 hover:border-[#6F7C6B] transition shadow-2xs space-y-3">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="flex items-center gap-3 min-w-0 flex-1">
            <div class="shrink-0">
              ${renderUiverseCheckboxHtml({
                checked: Boolean(h.completed_today),
                onchange: `toggleHabitLogWithFeedback(event, ${h.id}, '${todayStr}')`,
                title: h.completed_today ? 'Done today' : 'Check in today',
                size: '1.25em'
              })}
            </div>
            <div class="w-9 h-9 rounded-xl flex items-center justify-center bg-[#EEF1ED] text-[#3E5247] shrink-0">
              <i data-lucide="${resolvedIcon}" class="w-4 h-4"></i>
            </div>
            <div class="min-w-0 flex-1">
              <h4 onclick="editHabit(${h.id})" class="font-semibold text-sm sm:text-base text-[#352116] hover:text-[#3E5247] cursor-pointer transition truncate" title="Click to edit habit">${escapeHtml(h.name)}</h4>
              <div class="flex items-center gap-2 text-[11px] text-[#6F7C6B] tabular-nums flex-wrap">
                <span data-habit-streak="${h.id}" class="inline-flex items-center gap-1 font-semibold text-[#C25E3A]">
                  <i data-lucide="flame" class="w-3 h-3 fill-[#C25E3A]"></i> ${h.streak}d streak
                </span>
                <span>·</span>
                <span data-habit-progress-count="${h.id}">${h.month_completed_count || 0}/${daysInMonth}</span>
                <span>(<span data-habit-progress-pct="${h.id}">${completedRate}%</span>)</span>
                ${h.target_days ? `<span class="px-1.5 py-0.5 rounded-md bg-[#EEF1ED] dark:bg-white/[0.08] text-[#3E5247] dark:text-[#A7D7B8] font-semibold" title="Weekly target">${Number(h.week_done || 0)}/${Number(h.target_days)} wk</span>` : ''}
                <button type="button" onclick="freezeHabitToday(${h.id}, '${todayStr}')" title="Freeze today (protect streak)" class="px-1.5 py-0.5 rounded-md bg-[#E0F2FE] dark:bg-[#38BDF8]/15 text-[#0369A1] dark:text-[#7DD3FC] font-semibold cursor-pointer hover:opacity-85 transition">Freeze</button>
              </div>
            </div>
          </div>

          <div class="flex items-center gap-1 shrink-0 self-end sm:self-center">
            ${weekDotsHtml}
          </div>
        </div>

        <details class="apple-inset-detail pt-2 border-t border-[#BABDB2]/40 group">
          <summary class="flex items-center justify-between text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] cursor-pointer list-none select-none">
            <span data-habit-best="${h.id}" class="tabular-nums">Best streak: ${h.best_streak} days</span>
            <span class="inline-flex items-center gap-1">Month grid <span class="group-open:rotate-90 transition-transform">›</span></span>
          </summary>
          <div class="mt-3 space-y-2.5">
            <div class="h-1.5 w-full bg-[#F2E4DC] rounded-full overflow-hidden">
              <div data-habit-progress-bar="${h.id}" class="h-full bg-[#526F5D] rounded-full transition-all duration-300" style="width: ${completedRate}%;"></div>
            </div>
            <div class="flex items-center justify-between text-[11px] font-semibold text-[#6F7C6B]">
              <span class="text-[#352116]">${data.month_label}</span>
              <div class="flex items-center gap-2">
                <span data-habit-month-summary="${h.id}" class="tabular-nums">${h.month_completed_count || 0}/${daysInMonth}</span>
                <button type="button" onclick="editHabit(${h.id})" class="px-2 py-0.5 rounded-lg bg-[#FFF0E9] text-[#352116] hover:bg-[#F2E4DC] cursor-pointer">Edit</button>
                <button type="button" onclick="deleteHabit(${h.id})" class="px-2 py-0.5 rounded-lg bg-[#FCEEED] text-[#C25E3A] cursor-pointer">Delete</button>
              </div>
            </div>
            <div class="grid grid-cols-7 gap-1 text-center text-[11px] font-semibold text-[#6F7C6B] uppercase tracking-wider">
              <span>M</span><span>T</span><span>W</span><span>T</span><span>F</span><span>S</span><span>S</span>
            </div>
            <div class="grid grid-cols-7 gap-1">
              ${paddingCells}
              ${daysCells}
            </div>
          </div>
        </details>
      </div>
    `;
  }).join('');
  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

window.setHabitContribPeriod = function (weeks) {
  lifeState.habitContribWeeks = Number(weeks) || 53;
  try { localStorage.setItem('lh_habit_contrib_weeks', String(lifeState.habitContribWeeks)); } catch (_) {}
  if (lifeState.lastHabitsData && lifeState.lastHabitsData.chart) {
    renderHabitAreaChart(lifeState.lastHabitsData.chart, lifeState.lastHabitsData);
  }
};

window.setHabitContribAccent = function (accent) {
  lifeState.habitContribAccent = accent || 'emerald';
  try { localStorage.setItem('lh_habit_contrib_accent', lifeState.habitContribAccent); } catch (_) {}
  if (lifeState.lastHabitsData && lifeState.lastHabitsData.chart) {
    renderHabitAreaChart(lifeState.lastHabitsData.chart, lifeState.lastHabitsData);
  }
};

function _showHabitContribTooltip(cellEl) {
  const tip = document.getElementById('habitContribTooltip');
  if (!tip || !cellEl) return;
  const text = cellEl.dataset.tip || '';
  if (!text) return;
  tip.textContent = text;
  tip.classList.remove('hidden');
  const rect = cellEl.getBoundingClientRect();
  tip.style.left = `${Math.round(rect.left + rect.width / 2)}px`;
  tip.style.top = `${Math.round(rect.top - 8)}px`;
}

function _hideHabitContribTooltip() {
  document.getElementById('habitContribTooltip')?.classList.add('hidden');
}

function renderHabitAreaChart(chartData, fullData) {
  if (!chartData) return;
  const mount = document.getElementById('habitContribCardMount');
  if (!mount) return;

  const habView = document.getElementById('plannerHabitsView');
  const habHostSec = habView ? habView.closest('section') : document.getElementById('section-todos');
  if ((habHostSec && habHostSec.classList.contains('hidden')) || (habView && habView.classList.contains('hidden'))) {
    return;
  }

  if (habitCharts.area) {
    try { habitCharts.area.destroy(); } catch (_) {}
    habitCharts.area = null;
  }

  const dataRef = fullData || lifeState.lastHabitsData || {};
  const habits = Array.isArray(dataRef.habits) ? dataRef.habits : [];
  const totalHabits = Math.max(1, Number(chartData.total_habits) || habits.length || 1);
  const dailyCounts = (chartData.daily_counts && typeof chartData.daily_counts === 'object') ? chartData.daily_counts : {};
  const todayStr = dataRef.today_str || getLocalTodayIso();

  let savedWeeks = 53;
  let savedAccent = 'emerald';
  try {
    const w = parseInt(localStorage.getItem('lh_habit_contrib_weeks') || '53', 10);
    if ([13, 26, 53].includes(w)) savedWeeks = w;
    const a = localStorage.getItem('lh_habit_contrib_accent') || 'emerald';
    if (['emerald', 'violet', 'blue', 'green', 'amber'].includes(a)) savedAccent = a;
  } catch (_) {}

  const weeksCount = lifeState.habitContribWeeks || savedWeeks;
  const accent = lifeState.habitContribAccent || savedAccent;

  // Build N x 7 Sunday-to-Saturday grid ending on the week containing todayStr
  const [ty, tm, td] = todayStr.split('-').map(Number);
  const todayDate = new Date(ty, (tm || 1) - 1, td || 1);
  const todayDow = todayDate.getDay(); // 0=Sun..6=Sat
  const endDate = new Date(todayDate);
  endDate.setDate(todayDate.getDate() + (6 - todayDow));
  const totalGridDays = weeksCount * 7;
  const startDate = new Date(endDate);
  startDate.setDate(endDate.getDate() - (totalGridDays - 1));

  const cells = [];
  let sumInWindow = 0;
  let peakDay = 0;
  let last30Sum = 0;
  let prev30Sum = 0;

  for (let i = 0; i < totalGridDays; i++) {
    const d = new Date(startDate);
    d.setDate(startDate.getDate() + i);
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    const isFuture = iso > todayStr;
    const cnt = isFuture ? 0 : (Number(dailyCounts[iso]) || 0);
    if (!isFuture) {
      sumInWindow += cnt;
      if (cnt > peakDay) peakDay = cnt;
      const diffDays = Math.round((todayDate - d) / 86400000);
      if (diffDays >= 0 && diffDays < 30) last30Sum += cnt;
      else if (diffDays >= 30 && diffDays < 60) prev30Sum += cnt;
    }
    cells.push({
      iso,
      month: d.getMonth(),
      day: d.getDate(),
      weekIdx: Math.floor(i / 7),
      cnt,
      isFuture,
    });
  }

  const maxRef = Math.max(totalHabits, peakDay, 1);
  const monthNames = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  // Month labels placed once per first week containing day <= 7 (spaced cleanly)
  const monthLabels = [];
  let lastWeekIdx = -4;
  for (let w = 0; w < weeksCount; w++) {
    const firstCell = cells[w * 7];
    if (firstCell && firstCell.day <= 7 && (w - lastWeekIdx) >= 3) {
      monthLabels.push({ weekIdx: w, label: monthNames[firstCell.month] });
      lastWeekIdx = w;
    }
  }
  if (!monthLabels.length && cells[0]) {
    monthLabels.push({ weekIdx: 0, label: monthNames[cells[0].month] });
  }

  const completedThisMonth = chartData.completed || [];
  const monthAvg = completedThisMonth.length > 0
    ? (completedThisMonth.reduce((a, b) => a + b, 0) / completedThisMonth.length).toFixed(1)
    : '0.0';
  const doneToday = Number(dailyCounts[todayStr]) || 0;
  const maxStreak = typeof dataRef.discipline_max_streak === 'number' ? dataRef.discipline_max_streak : 0;

  let deltaText = '';
  if (prev30Sum > 0) {
    const pct = (((last30Sum - prev30Sum) / prev30Sum) * 100).toFixed(1).replace(/\.0$/, '');
    deltaText = `${Number(pct) >= 0 ? '+' : ''}${pct}%`;
  } else {
    const rate = Math.round((doneToday / totalHabits) * 100);
    deltaText = `${rate}% today`;
  }

  const periodBtn = (w, lbl) => {
    const active = weeksCount === w;
    return `<button type="button" onclick="setHabitContribPeriod(${w})" class="px-2.5 py-1 rounded-md text-xs transition cursor-pointer ${active ? 'font-bold text-[#352116] dark:text-[#F4F5F3] bg-[#FFF9F6] dark:bg-[#1B1E1C] shadow-2xs' : 'font-medium text-[#6F7C6B] hover:text-[#352116] dark:text-[#F4F5F3]'}">${lbl}</button>`;
  };

  const accentDot = (key, hex) => {
    const active = accent === key;
    return `<button type="button" onclick="setHabitContribAccent('${key}')" title="Palette: ${key}" aria-label="${key}" class="w-3.5 h-3.5 rounded-full transition cursor-pointer ${active ? 'ring-2 ring-offset-1 ring-[#352116] scale-110' : 'opacity-65 hover:opacity-100'}" style="background-color:${hex};"></button>`;
  };

  const cellsHtml = cells.map((c) => {
    const tier = c.cnt <= 0 ? 0 : Math.min(5, Math.max(1, Math.ceil((c.cnt / maxRef) * 5)));
    const dateLabel = `${monthNames[c.month]} ${c.day}`;
    const tipText = c.isFuture
      ? `Upcoming: ${dateLabel}`
      : (c.cnt === 0 ? `No habits on ${dateLabel}` : `${c.cnt} ${c.cnt === 1 ? 'habit' : 'habits'} completed on ${dateLabel}`);
    const safeTip = String(tipText).replace(/&/g, '&amp;').replace(/"/g, '&quot;');
    return `<button type="button" class="bui-contrib-cell${c.isFuture ? ' is-future' : ''}" data-date="${c.date}" data-tier="${tier}" data-tip="${safeTip}" aria-label="${safeTip}"></button>`;
  }).join('');

  const monthRowHtml = monthLabels.map((m) =>
    `<span style="grid-column-start:${m.weekIdx + 1};">${m.label}</span>`
  ).join('');

  const periodLabel = weeksCount === 53 ? 'this year' : (weeksCount === 26 ? 'last 6 months' : 'last 3 months');

  mount.innerHTML = `
    <section class="bui-contrib-card">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="flex flex-col gap-0.5">
          <span class="text-sm font-medium text-[#6F7C6B]">Habit completions ${periodLabel}</span>
          <div class="flex items-center gap-2.5">
            <span class="text-2xl sm:text-[26px] font-semibold tracking-tight text-[#352116] tabular-nums leading-tight">${sumInWindow.toLocaleString('en-US')}</span>
            <span class="bui-contrib-delta">${deltaText}</span>
          </div>
        </div>
      </div>

      <div class="flex items-center justify-between gap-2">
        <span class="text-sm font-medium text-[#737373]">Activity</span>
        <div class="flex items-center gap-0.5" role="radiogroup" aria-label="Activity period">
          ${periodBtn(13, '3M')}
          ${periodBtn(26, '6M')}
          ${periodBtn(53, 'Year')}
        </div>
      </div>

      <div class="overflow-x-auto sm:overflow-visible pb-0.5">
        <div class="flex w-max sm:w-full flex-col gap-1.5">
          <div
            class="bui-contrib-grid"
            data-accent="mono"
            style="grid-template-columns: repeat(${weeksCount}, minmax(12px, 1fr));"
            onpointerleave="_hideHabitContribTooltip()"
          >
            ${cellsHtml}
          </div>
          <div
            class="grid gap-[4px] text-[11px] font-medium text-[#A1A1A1]"
            style="grid-template-columns: repeat(${weeksCount}, minmax(12px, 1fr));"
          >
            ${monthRowHtml}
          </div>
        </div>
      </div>
    </section>
  `;

  mount.querySelectorAll('.bui-contrib-cell').forEach((cellEl) => {
    cellEl.addEventListener('pointerenter', () => _showHabitContribTooltip(cellEl));
    cellEl.addEventListener('focus', () => _showHabitContribTooltip(cellEl));
    cellEl.addEventListener('blur', _hideHabitContribTooltip);
    cellEl.addEventListener('click', () => {
      const d = cellEl.getAttribute('data-date');
      if (!d || cellEl.classList.contains('is-future')) return;
      if (typeof switchUnifiedCalSection === 'function') switchUnifiedCalSection('calendar');
      if (typeof openCalendarDayView === 'function') openCalendarDayView(d);
    });
  });
}

async function toggleHabitLog(habitId, date, opts = {}) {
  const isLocal = isLocalEnvironment();
  const habitObj = (lifeState.habits || []).find(h => h.id === habitId);
  const habitName = habitObj ? habitObj.name : '';

  try {
    const res = await (window.offlineAwareFetch || fetch)(`/api/habits/${habitId}/toggle?date=${date}`, { method: 'POST', credentials: 'same-origin' });
    if (!res.ok) throw new Error('Failed to update habit');
    const resData = await res.json();

    if (!opts.skipReload) {
      window.invalidateBootstrapCache?.();
      loadHabits();
      loadDashboard();
    }

    if (isLocal && habitName) {
      // Instant direct delta sync to Cloud Render (< 200ms)
      const cloudUrl = (lifeState.cloudRunUrl || 'https://life-hub-cv9l.onrender.com').trim().replace(/\/+$/, '');
      if (cloudUrl) {
        updateSyncStatusUI('syncing');
        fetch(`${cloudUrl}/api/sync/habit-toggle`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            habit_name: habitName,
            date: date,
            status: resData.is_done ? 1 : 0
          })
        }).then(() => {
          updateSyncStatusUI('synced');
        }).catch((err) => {
          console.warn('Delta sync warning:', err);
          updateSyncStatusUI('synced');
        });
      }
    }
  } catch (err) {
    showToast(err.message, 'error');
    throw err;
  }
}

function openHabitModal(habitId = null) {
  const header = document.getElementById('habitModalHeader');
  const idInput = document.getElementById('habitModalId');
  const nameInput = document.getElementById('habitModalName');
  const iconInput = document.getElementById('habitModalIcon');
  const targetDaysInput = document.getElementById('habitModalTargetDays');

  if (habitId) {
    const habit = lifeState.habits.find(h => h.id === habitId);
    if (!habit) return;
    if (idInput) idInput.value = habit.id;
    if (header) header.textContent = 'Edit Habit';
    if (nameInput) nameInput.value = habit.name || '';
    if (iconInput) iconInput.value = habit.icon || 'sparkles';
    if (targetDaysInput) targetDaysInput.value = habit.target_days || 7;
  } else {
    if (idInput) idInput.value = '';
    if (header) header.textContent = 'New Habit';
    if (nameInput) nameInput.value = '';
    if (iconInput) iconInput.value = 'sparkles';
    if (targetDaysInput) targetDaysInput.value = 7;
  }

  openAnimatedModal('habitModal');
  setTimeout(() => nameInput?.focus(), 80);
}

function closeHabitModal() {
  closeAnimatedModal('habitModal');
}

async function saveHabitModalAction() {
  const idInput = document.getElementById('habitModalId');
  const name = document.getElementById('habitModalName')?.value.trim();
  const icon = document.getElementById('habitModalIcon')?.value || 'sparkles';
  const target_days = parseInt(document.getElementById('habitModalTargetDays')?.value) || 7;

  if (!name) {
    showToast('Please enter a habit name!', 'error');
    return;
  }

  const isEdit = idInput && idInput.value;
  try {
    if (isEdit) {
      const res = await fetch(`/api/habits/${idInput.value}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, icon, target_days })
      });
      if (!res.ok) throw new Error('Failed to update habit');
      showToast(`Updated habit: "${name}"`, 'success');
    } else {
      const res = await fetch('/api/habits', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, icon, color: '#6F7C6B', target_days })
      });
      if (!res.ok) throw new Error('Failed to add habit');
      showToast('Habit added!', 'success');
    }
    closeHabitModal();
    loadHabits();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function quickAddHabit() {
  openHabitModal(null);
}

function editHabit(id) {
  openHabitModal(id);
}

async function deleteHabit(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Habit',
    message: 'Delete this habit?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch(`/api/habits/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete habit');
    showToast('Habit deleted', 'success');
    loadHabits();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

// =========================================================================
// SECTION 4: DAILY JOURNAL & MOOD (AppFlowy)
// =========================================================================

function _localDateIso(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function stepJournalDate(delta) {
  const parts = lifeState.currentJournalDate.split('-');
  const d = new Date(parseInt(parts[0], 10), parseInt(parts[1], 10) - 1, parseInt(parts[2], 10));
  d.setDate(d.getDate() + delta);
  loadJournal(_localDateIso(d));
}

function jumpJournalToday() {
  const todayStr = getLocalTodayIso();
  loadJournal(todayStr);
}

let _journalAutoSaveTimer = null;
let _journalHistoryEntries = [];
let _journalHistoryQuery = '';

function _initJournalCalmUI() {
  const view = document.getElementById('notebookJournalView');
  if (!view || view.dataset.journalCalmInit === '1') return;
  view.dataset.journalCalmInit = '1';

  // Clean mood button labels only if emojis remain in initial HTML (idempotent)
  const moodMap = {
    great: 'Great',
    good: 'Good',
    neutral: 'Okay',
    tired: 'Tired',
    stressed: 'Stressed',
  };
  Object.entries(moodMap).forEach(([k, label]) => {
    const btn = document.getElementById(`moodBtn_${k}`);
    if (btn && btn.textContent.trim() !== label) btn.textContent = label;
  });

  // Soften prompt cards into distraction-free Notes canvas
  ['journalGratitudeInput', 'journalImprovementInput'].forEach((id) => {
    const el = document.getElementById(id);
    if (el && el.parentElement) {
      el.parentElement.classList.remove('pastel-rose', 'pastel-mint');
      el.parentElement.classList.add('bg-[#FFF0E9]/35', 'border-l-2', 'border-[#526F5D]/50');
    }
  });

  const saveStatus = document.getElementById('journalSaveStatus');
  if (saveStatus) saveStatus.classList.remove('hidden');

  // Wire debounced auto-save on journal inputs
  ['journalTitleInput', 'journalGratitudeInput', 'journalImprovementInput', 'journalContentInput'].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener('input', () => {
      const st = document.getElementById('journalSaveStatus');
      if (st) st.textContent = 'Editing...';
      clearTimeout(_journalAutoSaveTimer);
      _journalAutoSaveTimer = setTimeout(() => {
        saveCurrentJournal({ silent: true });
      }, 950);
    });
  });

  // Inject search filter above #journalHistoryList
  const histList = document.getElementById('journalHistoryList');
  if (histList && histList.parentElement && !document.getElementById('journalHistorySearch')) {
    const inp = document.createElement('input');
    inp.id = 'journalHistorySearch';
    inp.type = 'search';
    inp.placeholder = 'Search entries...';
    inp.className = 'w-full px-3 py-1.5 rounded-xl bg-[#FFF0E9]/70 border border-[#BABDB2]/70 text-xs text-[#352116] outline-none focus:border-[#3E5247]';
    inp.addEventListener('input', (ev) => {
      _journalHistoryQuery = String(ev.target.value || '').trim().toLowerCase();
      _renderJournalHistoryList();
    });
    histList.parentElement.insertBefore(inp, histList);
  }
}

let _journalLoadSeq = 0;

async function loadJournal(date) {
  _initJournalCalmUI();
  const nextDate = date || _localDateIso(new Date());
  if (_journalAutoSaveTimer) {
    clearTimeout(_journalAutoSaveTimer);
    _journalAutoSaveTimer = null;
    if (lifeState.currentJournalDate && lifeState.currentJournalDate !== nextDate) {
      await saveCurrentJournal({ silent: true, skipReload: true });
    }
  }
  lifeState.currentJournalDate = nextDate;
  const loadSeq = ++_journalLoadSeq;
  const dateInput = document.getElementById('journalDateInput');
  if (dateInput) dateInput.value = lifeState.currentJournalDate;

  const saveStatus = document.getElementById('journalSaveStatus');
  if (saveStatus) saveStatus.textContent = '';

  if (typeof window.loadJournalActivityLogs === 'function') {
    window.loadJournalActivityLogs(lifeState.currentJournalDate);
  }

  try {
    const res = await fetch(`/api/journal?date=${encodeURIComponent(lifeState.currentJournalDate)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (loadSeq !== _journalLoadSeq) return;
    const entry = data.entry;

    const titleElem = document.getElementById('journalTitleInput');
    const gratElem = document.getElementById('journalGratitudeInput');
    const impElem = document.getElementById('journalImprovementInput');
    const contentElem = document.getElementById('journalContentInput');

    if (entry) {
      if (titleElem) titleElem.value = entry.title || '';
      if (gratElem) gratElem.value = entry.gratitude || '';
      if (impElem) impElem.value = entry.improvement || '';
      if (contentElem) contentElem.value = entry.content || '';
      setJournalMood(entry.mood || 'good', { skipAutoSave: true });
    } else {
      if (titleElem) titleElem.value = '';
      if (gratElem) gratElem.value = '';
      if (impElem) impElem.value = '';
      if (contentElem) contentElem.value = '';
      setJournalMood('good', { skipAutoSave: true });
    }
  } catch (err) {
    console.error('loadJournal error:', err);
  }
}

function setJournalMood(mood, opts = {}) {
  lifeState.currentJournalMood = mood;
  const moods = ['great', 'good', 'neutral', 'tired', 'stressed'];
  moods.forEach(m => {
    const btn = document.getElementById(`moodBtn_${m}`);
    if (btn) {
      if (m === mood) {
        btn.classList.add('border-[#3E5247]', 'bg-[#EEF1ED]', 'text-[#3E5247]', 'font-bold');
      } else {
        btn.classList.remove('border-[#3E5247]', 'bg-[#EEF1ED]', 'text-[#3E5247]', 'font-bold');
      }
    }
  });
  if (!opts.skipAutoSave && document.getElementById('notebookJournalView')?.dataset.journalCalmInit === '1') {
    clearTimeout(_journalAutoSaveTimer);
    _journalAutoSaveTimer = setTimeout(() => saveCurrentJournal({ silent: true }), 950);
  }
}

async function saveCurrentJournal(opts = {}) {
  clearTimeout(_journalAutoSaveTimer);
  _journalAutoSaveTimer = null;
  const saveStatus = document.getElementById('journalSaveStatus');
  if (saveStatus) saveStatus.textContent = 'Saving...';

  const targetDate = opts.date || lifeState.currentJournalDate;
  const payload = {
    date: targetDate,
    title: document.getElementById('journalTitleInput')?.value.trim() || '',
    mood: lifeState.currentJournalMood,
    gratitude: document.getElementById('journalGratitudeInput')?.value.trim() || '',
    improvement: document.getElementById('journalImprovementInput')?.value.trim() || '',
    content: document.getElementById('journalContentInput')?.value.trim() || ''
  };

  try {
    const res = await (window.offlineAwareFetch || fetch)('/api/journal', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    if (!res.ok) throw new Error('Failed to save journal');
    if (!opts.silent) showToast('Journal saved!', 'success');

    if (saveStatus && lifeState.currentJournalDate === targetDate) {
      const now = new Date();
      saveStatus.textContent = `Saved ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
    }

    if (!opts.skipReload) {
      loadJournalHistory();

      const todayStr = getLocalTodayIso();
      if (targetDate === todayStr) {
        loadDashboard();
      }
    }
    if (window.scheduleAutoSync) window.scheduleAutoSync();
  } catch (err) {
    if (saveStatus) saveStatus.textContent = 'Save failed';
    showToast(err.message, 'error');
  }
}

function _renderJournalHistoryList() {
  const container = document.getElementById('journalHistoryList');
  if (!container) return;
  const q = _journalHistoryQuery;
  const filtered = (_journalHistoryEntries || []).filter((e) => {
    if (!q) return true;
    return `${e.date || ''} ${e.title || ''} ${e.content || ''} ${e.gratitude || ''}`.toLowerCase().includes(q);
  });
  if (filtered.length === 0) {
    container.innerHTML = '<p class="text-xs text-[#9BA59D] py-6 text-center">No matching entries</p>';
    return;
  }

  const moodLabels = {
    great: 'Great',
    good: 'Good',
    neutral: 'Okay',
    tired: 'Tired',
    stressed: 'Stressed'
  };

  container.className = 'apple-inset-group divide-y divide-[#BABDB2]/40 rounded-2xl border border-[#BABDB2]/70 bg-[#FFF9F6] dark:bg-[#1B1E1C] max-h-[600px] overflow-y-auto';
  container.innerHTML = filtered.map(e => `
    <div onclick="loadJournal('${e.date}')" class="apple-inset-row p-3 ${e.date === lifeState.currentJournalDate ? 'bg-[#EEF1ED]/80' : 'hover:bg-[#F2E4DC]/40'} transition cursor-pointer space-y-1">
      <div class="flex items-center justify-between text-xs tabular-nums">
        <span class="font-semibold text-[#352116]">${formatDisplayDate(e.date)}</span>
        <span class="apple-badge-calm px-2 py-0.5 rounded-full bg-[#F2E4DC]/70 text-[#6F7C6B] text-[11px] font-semibold">${moodLabels[e.mood] || 'Good'}</span>
      </div>
      <p class="font-semibold text-xs text-[#3E5247] truncate">${escapeHtml(e.title || 'Untitled')}</p>
      <p class="text-[11px] text-[#6F7C6B] line-clamp-1">${escapeHtml(e.content || e.gratitude || '')}</p>
    </div>
  `).join('');
}

async function loadJournalHistory() {
  _initJournalCalmUI();
  try {
    const res = await fetch('/api/journal?limit=20');
    const data = await res.json();
    _journalHistoryEntries = data.entries || [];
    _renderJournalHistoryList();
  } catch (err) {
    console.error('loadJournalHistory error:', err);
  }
}

// =========================================================================
// POMODORO FOCUS TIMER (Super Productivity) & RETRO AUDIO CHIME
// =========================================================================

let _globalAudioCtx = null;
function getAudioContext() {
  if (!_globalAudioCtx) {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (AudioCtx) _globalAudioCtx = new AudioCtx();
  }
  if (_globalAudioCtx && _globalAudioCtx.state === 'suspended') {
    _globalAudioCtx.resume();
  }
  return _globalAudioCtx;
}

function playPomodoroChime() {
  try {
    const ctx = getAudioContext();
    if (!ctx) return;
    const now = ctx.currentTime;

    // Dual-tone retro bell: Note 1 (D5: 587.33Hz) -> Note 2 (A5: 880Hz)
    const osc1 = ctx.createOscillator();
    const gain1 = ctx.createGain();
    osc1.type = 'sine';
    osc1.frequency.setValueAtTime(587.33, now);
    gain1.gain.setValueAtTime(0.28, now);
    gain1.gain.exponentialRampToValueAtTime(0.001, now + 0.85);
    osc1.connect(gain1);
    gain1.connect(ctx.destination);
    osc1.start(now);
    osc1.stop(now + 0.85);

    const osc2 = ctx.createOscillator();
    const gain2 = ctx.createGain();
    osc2.type = 'sine';
    osc2.frequency.setValueAtTime(880, now + 0.28);
    gain2.gain.setValueAtTime(0.32, now + 0.28);
    gain2.gain.exponentialRampToValueAtTime(0.001, now + 1.3);
    osc2.connect(gain2);
    gain2.connect(ctx.destination);
    osc2.start(now + 0.28);
    osc2.stop(now + 1.3);
  } catch (e) {
    console.log('Audio chime not supported', e);
  }
}

function playTickSound() {
  triggerHaptic(25);
  try {
    const ctx = getAudioContext();
    if (!ctx) return;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'triangle';
    osc.frequency.setValueAtTime(520, now);
    osc.frequency.exponentialRampToValueAtTime(320, now + 0.06);
    gain.gain.setValueAtTime(0.12, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.06);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.06);
  } catch (e) {}
}

function setPomoMode(mode) {
  lifeState.pomoMode = mode;
  if (lifeState.pomoIsRunning) {
    clearInterval(lifeState.pomoTimerId);
    lifeState.pomoIsRunning = false;
  }
  lifeState.pomoEndAt = null;

  const modeDurations = {
    focus: (Number(lifeState.pomoDurationMin) || 25) * 60,
    short: 5 * 60,
    long: 15 * 60
  };

  lifeState.pomoTimeLeft = modeDurations[mode] || 25 * 60;

  // Update mode selector buttons
  const modes = ['focus', 'short', 'long'];
  modes.forEach(m => {
    const btn = document.getElementById(`pomoMode_${m}`);
    if (btn) {
      if (m === mode) {
        btn.className = 'py-1 rounded-lg bg-[#3E5247] text-[#FFF9F6] shadow-2xs transition cursor-pointer font-bold';
      } else {
        btn.className = 'py-1 rounded-lg text-[#6F7C6B] hover:text-[#352116] hover:bg-[#F2E4DC] transition cursor-pointer font-semibold';
      }
    }
  });

  updatePomoUI();
}

function startPomoForTodo(id, title) {
  lifeState.pomoActiveTodo = { id, title };
  setPomoMode('focus');
  togglePomodoro();
  showToast(`Focus started: "${title}"`, 'info');
}

function clearActivePomoTask() {
  lifeState.pomoActiveTodo = null;
  updatePomoUI();
}

function togglePomodoro() {
  if (lifeState.pomoIsRunning) {
    clearInterval(lifeState.pomoTimerId);
    if (lifeState.pomoEndAt) {
      lifeState.pomoTimeLeft = Math.max(0, Math.ceil((lifeState.pomoEndAt - Date.now()) / 1000));
    }
    lifeState.pomoEndAt = null;
    lifeState.pomoIsRunning = false;
    updatePomoUI();
  } else {
    lifeState.pomoIsRunning = true;
    lifeState.pomoEndAt = Date.now() + Math.max(0, Number(lifeState.pomoTimeLeft) || 0) * 1000;
    lifeState.pomoTimerId = setInterval(tickPomodoro, 500);
    updatePomoUI();
  }
}

function resetPomodoro() {
  clearInterval(lifeState.pomoTimerId);
  lifeState.pomoIsRunning = false;
  lifeState.pomoEndAt = null;
  const modeDurations = { focus: (Number(lifeState.pomoDurationMin) || 25) * 60, short: 5 * 60, long: 15 * 60 };
  lifeState.pomoTimeLeft = modeDurations[lifeState.pomoMode] || 25 * 60;
  updatePomoUI();
}

if (typeof document !== 'undefined' && !window.__lhPomoVisBound) {
  window.__lhPomoVisBound = true;
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && lifeState.pomoIsRunning) {
      tickPomodoro();
    }
  });
}

async function tickPomodoro() {
  const remaining = lifeState.pomoEndAt
    ? Math.max(0, Math.ceil((lifeState.pomoEndAt - Date.now()) / 1000))
    : Math.max(0, (Number(lifeState.pomoTimeLeft) || 0) - 1);
  if (remaining > 0) {
    lifeState.pomoTimeLeft = remaining;
    updatePomoUI();
  } else {
    lifeState.pomoTimeLeft = 0;
    lifeState.pomoEndAt = null;
    clearInterval(lifeState.pomoTimerId);
    lifeState.pomoIsRunning = false;
    playPomodoroChime();

    if (lifeState.pomoMode === 'focus') {
      lifeState.pomoSessions++;
      const durMin = Number(lifeState.pomoDurationMin) || 25;
      fetch('/api/focus-sessions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: lifeState.pomoActiveTodo ? lifeState.pomoActiveTodo.title : 'Focus Session',
          todo_id: lifeState.pomoActiveTodo ? lifeState.pomoActiveTodo.id : null,
          duration_min: durMin,
          date: getLocalTodayIso(),
        }),
      }).catch(() => {});

      // If linked to an active task, automatically increment pomo count in DB!
      if (lifeState.pomoActiveTodo) {
        try {
          await fetch(`/api/todos/${lifeState.pomoActiveTodo.id}/pomodoro-done`, { method: 'POST' });
          showToast(`Completed 1 Pomodoro session for: "${lifeState.pomoActiveTodo.title}"! Take a 5-minute break.`, 'success');
          loadTodos();
          loadTodoStats();
          loadDashboard();
        } catch (e) {
          showToast(`Completed ${Number(lifeState.pomoDurationMin) || 25}-minute Pomodoro session! Take a 5-minute break.`, 'success');
        }
      } else {
        showToast(`Completed ${Number(lifeState.pomoDurationMin) || 25}-minute Pomodoro session! Take a 5-minute break.`, 'success');
      }

      setPomoMode('short');
    } else {
      showToast('Break time is over! Ready for the next focus session?', 'info');
      setPomoMode('focus');
    }

    updatePomoUI();
  }
}

function updatePomoUI() {
  const display = document.getElementById('pomoTimeDisplay');
  const icon = document.getElementById('pomoPlayIcon');
  const sessions = document.getElementById('pomoSessionCount');

  const mins = Math.floor(lifeState.pomoTimeLeft / 60);
  const secs = lifeState.pomoTimeLeft % 60;
  const timeStr = `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;

  if (display) {
    display.textContent = timeStr;
  }

  if (icon) {
    const targetIcon = lifeState.pomoIsRunning ? 'pause' : 'play';
    if (icon.getAttribute('data-lucide') !== targetIcon) {
      icon.setAttribute('data-lucide', targetIcon);
      if (window.lucide && icon.parentElement) lucide.createIcons({ root: icon.parentElement });
    }
  }

  if (sessions) {
    sessions.textContent = `${lifeState.pomoSessions} sessions`;
  }
}

// Helper formatting functions
function formatDisplayDate(dateStr) {
  if (!dateStr) return '';
  const parts = dateStr.split(' ')[0].split('-');
  if (parts.length === 3) return `${parts[2]}/${parts[1]}/${parts[0]}`;
  return dateStr;
}

if (typeof window.escapeHtml !== 'function') {
  window.escapeHtml = function escapeHtml(str) {
    if (!str) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  };
}

// Cloud Run 2-way Sync
async function loadSyncStatus() {
  try {
    const res = await fetch('/api/sync/status');
    if (res.ok) {
      const data = await res.json();
      const input = document.getElementById('settingsCloudUrl');
      const badge = document.getElementById('syncLastTimeBadge');
      if (input && data.cloud_run_url) input.value = data.cloud_run_url;
      if (badge && data.last_cloud_sync) badge.textContent = `Synced: ${data.last_cloud_sync}`;
    }
  } catch (err) {
    console.error('Error loading sync status:', err);
  }
}

async function triggerCloudSyncNow() {
  const btn = document.getElementById('btnTriggerSync');
  const icon = document.getElementById('syncSpinIcon');
  const badge = document.getElementById('syncLastTimeBadge');

  if (icon) icon.classList.add('animate-spin');
  if (btn) btn.disabled = true;

  try {
    const endpoint = isLocalEnvironment() ? '/api/sync/trigger' : '/api/sync/refresh-latest';
    const res = await fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({})
    });

    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Cloud sync failed');

    showToast(data.message || 'Synced latest Cloud Gist data!', 'success');
    if (badge && data.last_synced) badge.textContent = `Synced: ${data.last_synced}`;

    reloadActiveTabData(true);
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    if (icon) icon.classList.remove('animate-spin');
    if (btn) btn.disabled = false;
  }
}

// Auto-run on DOM ready
// (2-way sync & WebSocket realtime client live in static/js/realtime_sync.js)

function _bootLifeHubProtected() {
  if (window.__lifeHubBooted) return;
  window.__lifeHubBooted = true;

  // Handle direct tab deep-linking via hash or query param
  const urlParams = new URLSearchParams(window.location.search);
  const initialTab = urlParams.get('tab') || window.location.hash.replace('#', '');
  if (initialTab && ['dashboard', 'finance', 'subscriptions', 'calendar', 'todos', 'routes', 'health', 'study', 'english', 'habits', 'journal', 'notes', 'notebook'].includes(initialTab)) {
    setTimeout(() => { switchLifeTab(initialTab); }, 50);
  }

  // Initial sync immediately after UI boot (500ms)
  setTimeout(() => { autoCloudSync(true, true); }, 500);

  // Event-Driven Realtime Sync: Connected via WebSockets (No periodic intervals!)
  setTimeout(() => {
    initRealtimeSync();
  }, 200);

  // Load initial Dashboard data (uses /api/bootstrap first; Planner/Habits lazy-load on tab switch)
  loadDashboard();
  loadSyncStatus();
}

window.addEventListener('lh:themechange', () => {
  if (typeof window.applyThemeToChart !== 'function') return;
  if (typeof todoCharts !== 'undefined') {
    if (todoCharts.velocity) window.applyThemeToChart(todoCharts.velocity, { alphaGrid: true, subtleY: true });
  }
});

document.addEventListener('DOMContentLoaded', () => {
  initRippleEffects();
  initAllCustomSelects();
  setTimeout(() => updateSlidingPills(lifeState.currentTab || 'dashboard'), 100);

  if (window.__appPinUnlocked) {
    _bootLifeHubProtected();
  }
  window.addEventListener('app:unlocked', _bootLifeHubProtected);

  // Close habit month dropdown when clicking outside
  document.addEventListener('click', (e) => {
    const menu = document.getElementById('habitMonthDropdownMenu');
    const btn = document.getElementById('habitMonthDropdownBtn');
    if (menu && !menu.classList.contains('hidden')) {
      if (btn && !btn.contains(e.target) && !menu.contains(e.target)) {
        menu.classList.add('hidden');
      }
    }
  });

  // Global Keyboard Shortcuts (Escape & backdrop click for all 11 modals are handled in app.js)
  document.addEventListener('keydown', (e) => {
    // Ctrl+S or Cmd+S in Journal tab
    if ((e.ctrlKey || e.metaKey) && (e.key === 's' || e.key === 'S')) {
      if (lifeState.currentTab === 'journal') {
        e.preventDefault();
        saveCurrentJournal();
      }
    }
  });
});

// Universal modern vintage custom dropdown engine below


// =========================================================================
// UNIVERSAL MODERN VINTAGE CUSTOM DROPDOWN ENGINE (100% Rounded & Soft Elevation)
// =========================================================================
function enhanceSelectElement(selectEl) {
  if (!selectEl || selectEl.dataset.customEnhanced === 'true') return;
  if (selectEl.classList.contains('hidden') || selectEl.hasAttribute('hidden') || selectEl.dataset.noEnhance === 'true') return;
  if (!selectEl.parentNode) return;

  const isFullWidth = selectEl.classList.contains('w-full') || 
                      selectEl.style.width === '100%' || 
                      (selectEl.parentElement && selectEl.parentElement.classList.contains('w-full'));

  // Container
  const wrapper = document.createElement('div');
  wrapper.className = `custom-dropdown-container ${isFullWidth ? 'w-full' : ''}`;
  wrapper.dataset.targetId = selectEl.id || '';

  // Trigger
  const menuId = selectEl.id ? `${selectEl.id}_listbox` : `lh_listbox_${Math.random().toString(36).slice(2, 8)}`;
  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = `custom-dropdown-trigger ${isFullWidth ? 'w-full' : ''}`;
  trigger.setAttribute('aria-haspopup', 'listbox');
  trigger.setAttribute('aria-expanded', 'false');
  trigger.setAttribute('aria-controls', menuId);
  
  const labelSpan = document.createElement('span');
  labelSpan.className = 'custom-dropdown-label flex items-center gap-1.5 truncate text-left';
  
  const chevron = document.createElement('span');
  chevron.className = 'shrink-0 text-[#9BA59D] transition-transform duration-200 pointer-events-none';
  chevron.innerHTML = `<svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>`;

  trigger.appendChild(labelSpan);
  trigger.appendChild(chevron);

  // Popup Menu
  const menu = document.createElement('div');
  menu.id = menuId;
  menu.className = 'custom-dropdown-menu hidden';
  menu.setAttribute('role', 'listbox');
  menu.tabIndex = -1;
  if (isFullWidth) menu.style.minWidth = '100%';

  function getOptionFormattedHtml(opt) {
    const text = (opt.text || opt.textContent || '').trim();
    const val = opt.value;
    if (text.includes('🔴') || val === 'urgent') {
      return `<span class="flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full bg-[#D05D0A] shrink-0"></span> <span>${escapeHtml(text.replace(/[🔴🟢🟡🟠⚪🟣]/g, '').trim())}</span></span>`;
    } else if (text.includes('🟡') || text.includes('🟠') || val === 'high') {
      return `<span class="flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full bg-[#E7A366] shrink-0"></span> <span>${escapeHtml(text.replace(/[🔴🟢🟡🟠⚪🟣]/g, '').trim())}</span></span>`;
    } else if (text.includes('🟢') || val === 'normal') {
      return `<span class="flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full bg-[#6F7C6B] shrink-0"></span> <span>${escapeHtml(text.replace(/[🔴🟢🟡🟠⚪🟣]/g, '').trim())}</span></span>`;
    } else if (text.includes('⚪') || text.includes('🟣') || val === 'low') {
      return `<span class="flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full bg-[#9BA59D] shrink-0"></span> <span>${escapeHtml(text.replace(/[🔴🟢🟡🟠⚪🟣]/g, '').trim())}</span></span>`;
    } else if (typeof VINTAGE_CATEGORY_PALETTE !== 'undefined' && VINTAGE_CATEGORY_PALETTE[text]) {
      const meta = VINTAGE_CATEGORY_PALETTE[text];
      return `<span class="flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full shrink-0" style="background-color: ${meta.chartColor};"></span> <span>${escapeHtml(text)}</span></span>`;
    }
    return `<span>${escapeHtml(text)}</span>`;
  }

  function renderOptions() {
    menu.innerHTML = '';
    const options = Array.from(selectEl.options);
    const selectedVal = selectEl.value;
    let selectedOpt = null;

    options.forEach(opt => {
      const item = document.createElement('div');
      item.className = 'custom-dropdown-item';
      item.setAttribute('role', 'option');
      item.tabIndex = -1;
      const isSelected = opt.value === selectedVal || (!selectedVal && opt === options[0]);
      item.setAttribute('aria-selected', isSelected ? 'true' : 'false');
      if (isSelected) {
        item.classList.add('selected');
        selectedOpt = opt;
      }

      const formattedHtml = getOptionFormattedHtml(opt);
      item.innerHTML = `<span>${formattedHtml}</span>${isSelected ? '<span class="text-xs text-[#6F7C6B] font-bold">✓</span>' : ''}`;

      const chooseOption = () => {
        selectEl.value = opt.value;
        labelSpan.innerHTML = formattedHtml;
        closeAllCustomDropdowns();
        selectEl.dispatchEvent(new Event('change', { bubbles: true }));
        renderOptions();
        trigger.focus();
      };
      item._chooseOption = chooseOption;

      item.addEventListener('click', (e) => {
        e.stopPropagation();
        chooseOption();
      });

      menu.appendChild(item);
    });

    if (!selectedOpt && options.length > 0) {
      selectedOpt = options[0];
    }
    if (selectedOpt) {
      labelSpan.innerHTML = getOptionFormattedHtml(selectedOpt);
    }
  }

  wrapper._renderOptions = renderOptions;
  renderOptions();

  // Watch for dynamic changes to <option> elements inside selectEl
  try {
    const optObserver = new MutationObserver(() => {
      renderOptions();
    });
    optObserver.observe(selectEl, { childList: true, subtree: true, characterData: true });
  } catch (e) {}

  // Intercept selectEl.value setter so programmatic changes immediately update UI
  try {
    const valDescriptor = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
    if (valDescriptor && !selectEl._valueIntercepted) {
      selectEl._valueIntercepted = true;
      Object.defineProperty(selectEl, 'value', {
        get() {
          return valDescriptor.get.call(this);
        },
        set(newVal) {
          valDescriptor.set.call(this, newVal);
          renderOptions();
        },
        configurable: true
      });
    }
  } catch (e) {}

  const openMenu = (focusSelected = false) => {
    renderOptions();
    const rect = trigger.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom;
    if (spaceBelow < 220 && rect.top > 220) {
      menu.classList.add('open-up');
    } else {
      menu.classList.remove('open-up');
    }
    if (rect.left + 220 > window.innerWidth) {
      menu.classList.add('align-right');
    } else {
      menu.classList.remove('align-right');
    }
    menu.classList.remove('hidden');
    trigger.classList.add('active');
    trigger.setAttribute('aria-expanded', 'true');
    chevron.style.transform = 'rotate(180deg)';
    if (focusSelected) {
      const target = menu.querySelector('.custom-dropdown-item.selected') || menu.querySelector('.custom-dropdown-item');
      if (target) target.focus();
    }
  };

  trigger.addEventListener('click', (e) => {
    e.stopPropagation();
    const isHidden = menu.classList.contains('hidden');
    closeAllCustomDropdowns();
    if (isHidden) openMenu(false);
  });

  trigger.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      const isHidden = menu.classList.contains('hidden');
      if (isHidden) {
        closeAllCustomDropdowns();
        openMenu(true);
      }
    } else if (e.key === 'Escape') {
      closeAllCustomDropdowns();
    }
  });

  menu.addEventListener('keydown', (e) => {
    const items = Array.from(menu.querySelectorAll('.custom-dropdown-item'));
    if (!items.length) return;
    const idx = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      items[(idx + 1) % items.length].focus();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      items[(idx - 1 + items.length) % items.length].focus();
    } else if (e.key === 'Home') {
      e.preventDefault();
      items[0].focus();
    } else if (e.key === 'End') {
      e.preventDefault();
      items[items.length - 1].focus();
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      const active = items[idx >= 0 ? idx : 0];
      if (active && typeof active._chooseOption === 'function') active._chooseOption();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeAllCustomDropdowns();
      trigger.focus();
    }
  });

  // Insert wrapper before selectEl and move selectEl inside wrapper
  selectEl.parentNode.insertBefore(wrapper, selectEl);
  wrapper.appendChild(trigger);
  wrapper.appendChild(menu);
  wrapper.appendChild(selectEl);

  // Visually hide native select but preserve form & event functionality
  selectEl.style.position = 'absolute';
  selectEl.style.width = '0';
  selectEl.style.height = '0';
  selectEl.style.opacity = '0';
  selectEl.style.pointerEvents = 'none';
  selectEl.style.margin = '0';
  selectEl.style.padding = '0';
  selectEl.style.border = 'none';
  selectEl.tabIndex = -1;

  selectEl.dataset.customEnhanced = 'true';
}

function closeAllCustomDropdowns() {
  document.querySelectorAll('.custom-dropdown-menu').forEach(m => m.classList.add('hidden'));
  document.querySelectorAll('.custom-dropdown-trigger').forEach(t => {
    t.classList.remove('active');
    t.setAttribute('aria-expanded', 'false');
    const chev = t.querySelector('span:last-child');
    if (chev) chev.style.transform = 'rotate(0deg)';
  });
}

function syncCustomDropdown(selectIdOrEl) {
  const el = typeof selectIdOrEl === 'string' ? document.getElementById(selectIdOrEl) : selectIdOrEl;
  if (!el) return;
  if (el.classList.contains('hidden') || el.hasAttribute('hidden') || el.dataset.noEnhance === 'true') return;
  const wrapper = el.closest('.custom-dropdown-container');
  if (!wrapper) {
    enhanceSelectElement(el);
    return;
  }
  if (typeof wrapper._renderOptions === 'function') {
    wrapper._renderOptions();
  }
}

function syncAllCustomSelects() {
  document.querySelectorAll('select').forEach(s => {
    if (s.classList.contains('hidden') || s.hasAttribute('hidden') || s.dataset.noEnhance === 'true') return;
    if (s.dataset.customEnhanced === 'true') {
      syncCustomDropdown(s);
    } else {
      enhanceSelectElement(s);
    }
  });
}

function initAllCustomSelects() {
  document.querySelectorAll('select:not([data-custom-enhanced="true"])').forEach(s => enhanceSelectElement(s));
}

// Global dismiss on click outside or escape
document.addEventListener('click', (e) => {
  if (!e.target.closest('.custom-dropdown-container')) {
    closeAllCustomDropdowns();
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') closeAllCustomDropdowns();
});

// Auto-run custom dropdowns on immediate script load and DOM lifecycle
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initAllCustomSelects);
} else {
  initAllCustomSelects();
}
window.addEventListener('load', initAllCustomSelects);

// Observer for dynamically added selects (optimized: checks for select elements only)
try {
  let _selectObserverTimer = null;
  const _selectObserver = new MutationObserver((mutations) => {
    let hasNewSelect = false;
    for (const m of mutations) {
      if (m.addedNodes && m.addedNodes.length > 0) {
        for (const node of m.addedNodes) {
          if (node.nodeType === 1 && (node.tagName === 'SELECT' || (node.querySelector && node.querySelector('select')))) {
            hasNewSelect = true;
            break;
          }
        }
      }
      if (hasNewSelect) break;
    }
    if (!hasNewSelect) return;

    if (_selectObserverTimer) clearTimeout(_selectObserverTimer);
    _selectObserverTimer = setTimeout(() => {
      initAllCustomSelects();
    }, 150);
  });
  if (document.body) {
    _selectObserver.observe(document.body, { childList: true, subtree: true });
  } else {
    document.addEventListener('DOMContentLoaded', () => {
      _selectObserver.observe(document.body, { childList: true, subtree: true });
    });
  }
} catch (e) {
  // Graceful fallback
}

async function generateWeeklyAiReview() {
  const card = document.getElementById('dashWeeklyReviewCard');
  const btn = document.getElementById('dashWeeklyReviewBtn');
  if (!card) return;

  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<i data-lucide="loader-2" class="w-3.5 h-3.5 animate-spin text-[#E7A366]"></i><span>Reviewing...</span>';
    if (window.lucide) lucide.createIcons({ root: btn });
  }

  try {
    const res = await fetch('/api/dashboard/weekly-review', { method: 'POST' });
    if (!res.ok) throw new Error('Failed to generate weekly review');
    const data = await res.json();
    const r = data.review || {};

    card.innerHTML = `
      <div class="flex items-start justify-between gap-3">
        <div class="flex items-center gap-2">
          <span class="px-2.5 py-0.5 rounded-full bg-[#3E5247] text-[#FFF9F6] text-[11px] font-bold">✨ Weekly AI Review</span>
          <span class="text-[11px] text-[#6F7C6B] font-medium">${escapeHtml(data.metrics?.range || 'Last 7 days')}</span>
        </div>
        <button type="button" onclick="document.getElementById('dashWeeklyReviewCard').classList.add('hidden')" class="p-1 rounded-lg text-[#6F7C6B] hover:text-[#352116] hover:bg-[#F2E4DC] cursor-pointer" title="Close">
          <i data-lucide="x" class="w-4 h-4"></i>
        </button>
      </div>
      <p class="text-xs sm:text-sm font-bold text-[#352116] leading-snug">${escapeHtml(r.headline || '')}</p>
      <div class="grid grid-cols-1 md:grid-cols-3 gap-2.5 text-xs">
        <div class="bg-[#FFF0E9] rounded-xl p-3 border border-[#BABDB2]/70">
          <div class="font-bold text-[#D05D0A] mb-0.5">Finance</div>
          <p class="text-[#352116] leading-relaxed">${escapeHtml(r.finance || '')}</p>
        </div>
        <div class="bg-[#EEF1ED]/70 rounded-xl p-3 border border-[#CFD5CE]">
          <div class="font-bold text-[#3E5247] mb-0.5">Habits & Tasks</div>
          <p class="text-[#352116] leading-relaxed">${escapeHtml(r.habits || '')}</p>
        </div>
        <div class="bg-[#FFF0E9]/60 rounded-xl p-3 border border-[#BABDB2]/70">
          <div class="font-bold text-[#352116] mb-0.5">English Speaking</div>
          <p class="text-[#352116] leading-relaxed">${escapeHtml(r.speaking || '')}</p>
        </div>
      </div>
      ${r.next_week_tip ? `
        <div class="text-xs bg-[#EEF1ED] border border-[#CFD5CE] rounded-xl px-3 py-2 text-[#3E5247]">
          <strong>Next Week Tip:</strong> ${escapeHtml(r.next_week_tip)}
        </div>
      ` : ''}
    `;
    card.classList.remove('hidden');
    if (window.lucide) lucide.createIcons({ root: card });
  } catch (err) {
    showToast(err.message || 'Could not generate weekly review', 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<i data-lucide="sparkles" class="w-3.5 h-3.5 text-[#E7A366]"></i><span>Weekly AI Review</span>';
      if (window.lucide) lucide.createIcons({ root: btn });
    }
  }
}


// ================= SECTION: SUBSCRIPTIONS TRACKER =================
const subState = {
  items: [],
  summary: { active_count: 0, monthly_cost: 0, yearly_cost: 0, expiring_soon: 0 },
  filter: 'all',
};

function _formatSubDate(iso) {
  if (!iso) return '—';
  const parts = String(iso).slice(0, 10).split('-');
  return parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0]}` : iso;
}

function _addCycleToDate(startIso, cycle) {
  if (!startIso) return '';
  const d = new Date(startIso + 'T00:00:00');
  if (isNaN(d.getTime())) return '';
  if (cycle === 'yearly') d.setFullYear(d.getFullYear() + 1);
  else if (cycle === 'quarterly') d.setMonth(d.getMonth() + 3);
  else if (cycle === 'weekly') d.setDate(d.getDate() + 7);
  else d.setMonth(d.getMonth() + 1);
  return typeof window.formatLocalDateIso === 'function'
    ? window.formatLocalDateIso(d)
    : `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

async function loadSubscriptions() {
  try {
    const res = typeof window.apiFetch === 'function' ? await window.apiFetch('/api/subscriptions') : await fetch('/api/subscriptions');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    subState.items = data.items || [];
    subState.summary = data.summary || { active_count: 0, monthly_cost: 0, yearly_cost: 0, expiring_soon: 0 };
    renderSubscriptions();
  } catch (err) {
    console.error('Failed to load subscriptions', err);
    const listEl = document.getElementById('subscriptionsGrid');
    if (listEl && typeof window.renderErrorRetry === 'function') {
      window.renderErrorRetry(listEl, 'Could not load subscriptions.', loadSubscriptions);
    }
  }
}

function _initSubscriptionsCalmUI() {
  const firstBtn = document.getElementById('subFilter_all');
  if (firstBtn && firstBtn.parentElement && !firstBtn.parentElement.dataset.subSegInit) {
    firstBtn.parentElement.dataset.subSegInit = '1';
    firstBtn.parentElement.className = 'apple-segmented inline-flex flex-wrap items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70';
    if (!document.getElementById('subDetectRecurringBtn')) {
      const wrap = firstBtn.parentElement.parentElement;
      const addBtn = wrap ? wrap.querySelector('button[onclick*="openSubscriptionModal"]') : null;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.id = 'subDetectRecurringBtn';
      btn.className = 'px-3 py-2 rounded-xl bg-[#EEF1ED] hover:bg-[#DDE5DB] text-[#3E5247] text-xs font-semibold cursor-pointer';
      btn.textContent = 'Detect Recurring';
      btn.onclick = () => window.detectRecurringSubscriptions();
      if (addBtn && addBtn.parentElement === wrap) {
        const cluster = document.createElement('div');
        cluster.className = 'flex items-center gap-2 shrink-0';
        wrap.insertBefore(cluster, addBtn);
        cluster.appendChild(btn);
        cluster.appendChild(addBtn);
      } else if (wrap) {
        wrap.appendChild(btn);
      }
    }
  }
}

function setSubFilter(f) {
  _initSubscriptionsCalmUI();
  subState.filter = f;
  ['all', 'active', 'expiring', 'paused'].forEach(key => {
    const btn = document.getElementById(`subFilter_${key}`);
    if (btn) {
      btn.className = key === f
        ? 'apple-seg-btn is-active px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer'
        : 'apple-seg-btn px-3 py-1 rounded-lg text-xs font-medium cursor-pointer';
    }
  });
  renderSubscriptions();
}

function renderSubscriptions() {
  _initSubscriptionsCalmUI();
  const grid = document.getElementById('subscriptionsGrid');
  if (!grid) return;

  const kpiCount = document.getElementById('subKpiCount');
  const kpiMonthly = document.getElementById('subKpiMonthly');
  const kpiExp = document.getElementById('subKpiExpiring');
  if (kpiCount) kpiCount.textContent = String(subState.summary.active_count || 0);
  if (kpiMonthly) kpiMonthly.textContent = formatVND(subState.summary.monthly_cost || 0);
  if (kpiExp) kpiExp.textContent = String(subState.summary.expiring_soon || 0);

  const today = new Date();
  today.setHours(0, 0, 0, 0);

  const enriched = subState.items.map(s => {
    const startMs = new Date((s.start_date || '') + 'T00:00:00').getTime();
    const endMs = new Date((s.end_date || '') + 'T00:00:00').getTime();
    const nowMs = today.getTime();
    const totalDays = Math.max(1, Math.round((endMs - startMs) / 86400000));
    const daysLeft = Math.round((endMs - nowMs) / 86400000);
    const elapsedDays = Math.min(totalDays, Math.max(0, Math.round((nowMs - startMs) / 86400000)));
    const pct = Math.min(100, Math.max(0, Math.round((elapsedDays / totalDays) * 100)));
    return { ...s, totalDays, daysLeft, pct };
  });

  const filtered = enriched.filter(s => {
    if (subState.filter === 'active') return s.status === 'active';
    if (subState.filter === 'paused') return s.status === 'paused';
    if (subState.filter === 'expiring') return s.status === 'active' && s.daysLeft <= 7;
    return true;
  });

  if (!filtered.length) {
    grid.className = 'grid grid-cols-1 gap-4';
    grid.innerHTML = `
      <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-dashed border-[#BABDB2] dark:border-white/10 p-8 text-center space-y-2">
        <p class="text-sm font-semibold text-[#352116]">No subscriptions yet</p>
        <p class="text-xs text-[#6F7C6B]">Click "+ Add Subscription" to track recurring plans and renewal dates.</p>
      </div>
    `;
    return;
  }

  const cycleLabel = { monthly: 'Monthly', yearly: 'Yearly', quarterly: 'Quarterly', weekly: 'Weekly' };
  grid.className = 'grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4';

  grid.innerHTML = filtered.map(s => {
    const isPaused = s.status === 'paused';
    let barColor = 'bg-[#526F5D]';
    let badgeClass = 'bg-[#EEF1ED] text-[#3E5247]';
    let daysText = `${s.daysLeft}d left`;

    if (isPaused) {
      barColor = 'bg-[#9BA59D]';
      badgeClass = 'bg-[#F2E4DC] text-[#6F7C6B]';
      daysText = 'Paused';
    } else if (s.daysLeft < 0) {
      barColor = 'bg-[#C25E3A]';
      badgeClass = 'bg-[#FCEEED] text-[#C25E3A]';
      daysText = `Expired ${Math.abs(s.daysLeft)}d`;
    } else if (s.daysLeft === 0) {
      barColor = 'bg-[#C25E3A]';
      badgeClass = 'bg-[#FCEEED] text-[#C25E3A]';
      daysText = 'Due today';
    } else if (s.daysLeft <= 5) {
      barColor = 'bg-[#C25E3A]';
      badgeClass = 'bg-[#FCF0E3] text-[#C25E3A]';
    } else if (s.daysLeft <= 10) {
      barColor = 'bg-[#B07D35]';
      badgeClass = 'bg-[#FCF0E3] text-[#9E4405]';
    }

    const renewals = Array.isArray(s.renewals) ? s.renewals : [];
    const historyHtml = renewals.length
      ? `<div class="space-y-1 max-h-24 overflow-y-auto pr-0.5">
          ${renewals.map(r => `
            <div class="flex items-center justify-between text-[11px] px-2 py-1 rounded-lg bg-[#FFF0E9]/60 text-[#352116]">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="font-semibold tabular-nums">${_formatSubDate(r.renewed_date)}</span>
                ${r.source === 'sepay_confirmed' ? '<span class="apple-badge-calm px-1.5 py-0.2 rounded bg-[#EEF1ED] text-[#3E5247] text-[11px] font-bold">MB</span>' : ''}
                ${r.note ? `<span class="text-[#6F7C6B] truncate max-w-[120px]" title="${escapeHtml(r.note)}">${escapeHtml(r.note)}</span>` : ''}
              </div>
              <div class="flex items-center gap-1.5 shrink-0">
                <span class="font-semibold tabular-nums">${formatVND(r.amount)}</span>
                <button type="button" onclick="deleteSubscriptionRenewal(${r.id})" class="text-[#9BA59D] hover:text-[#C25E3A] font-bold cursor-pointer px-1" title="Delete renewal record">&times;</button>
              </div>
            </div>
          `).join('')}
        </div>`
      : '';

    return `
      <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-[#BABDB2]/80 p-4 flex flex-col justify-between gap-3.5 shadow-2xs hover:border-[#3E5247]/40 transition">
        <div class="space-y-3">
          <div class="flex items-start justify-between gap-2.5">
            <div class="min-w-0 flex-1">
              <h4 class="text-sm font-bold text-[#352116] truncate">${escapeHtml(s.name)}</h4>
              ${s.notes ? `<p class="text-[11px] text-[#6F7C6B] mt-0.5 truncate">${escapeHtml(s.notes)}</p>` : `<p class="text-[11px] text-[#9BA59D] mt-0.5">${cycleLabel[s.billing_cycle] || s.billing_cycle} plan</p>`}
            </div>
            <span class="apple-badge-calm shrink-0 px-2 py-0.5 rounded-full text-[11px] font-bold tabular-nums ${badgeClass}">${daysText}</span>
          </div>

          <div class="flex items-baseline justify-between gap-2">
            <span class="text-lg font-semibold text-[#352116] tracking-tight tabular-nums">${formatVND(s.amount)}</span>
            <span class="text-[11px] font-semibold text-[#6F7C6B] px-2 py-0.5 rounded-full bg-[#F2E4DC]/65">${cycleLabel[s.billing_cycle] || s.billing_cycle}</span>
          </div>

          <div class="space-y-1.5">
            <div class="w-full h-1.5 rounded-full bg-[#EFECE6] overflow-hidden border border-[#BABDB2]/30">
              <div class="h-full rounded-full transition-all duration-500 ${barColor}" style="width: ${s.pct}%"></div>
            </div>
            <div class="flex items-center justify-between text-[11px] font-medium text-[#6F7C6B] tabular-nums">
              <span>${_formatSubDate(s.start_date)}</span>
              <span>${s.pct}%</span>
              <span>${_formatSubDate(s.end_date)}</span>
            </div>
          </div>

          ${historyHtml ? `
            <details class="pt-2 border-t border-[#BABDB2]/35 group">
              <summary class="text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] uppercase tracking-wider cursor-pointer select-none flex items-center justify-between">
                <span>Renewals (${renewals.length})</span>
                <span class="transition-transform group-open:rotate-90">›</span>
              </summary>
              <div class="pt-1.5">${historyHtml}</div>
            </details>
          ` : ''}
        </div>

        <div class="flex items-center justify-end gap-1.5 pt-2 border-t border-[#BABDB2]/35 relative">
          <button type="button" onclick="openRenewSubscriptionModal(${s.id})" class="px-3 py-1.5 rounded-lg bg-[#EEF1ED] hover:bg-[#3E5247] hover:text-[#FFF9F6] text-[#3E5247] text-[11px] font-semibold transition cursor-pointer" title="Renew for next cycle">Renew</button>
          <details data-sub-menu class="relative" ontoggle="if(this.open){document.querySelectorAll('details[data-sub-menu]').forEach(d=>{if(d!==this)d.removeAttribute('open');});}">
            <summary class="list-none px-2.5 py-1.5 rounded-lg bg-[#F4F3EF] dark:bg-[#232724] hover:bg-[#E8E6DF] text-[#352116] dark:text-[#F4F5F3] text-[11px] font-semibold cursor-pointer select-none" aria-label="More actions">•••</summary>
            <div class="absolute right-0 bottom-full mb-1 z-20 min-w-[100px] rounded-xl bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2]/70 shadow-lg p-1 flex flex-col text-[11px]">
              <button type="button" onclick="this.closest('details')?.removeAttribute('open'); openSubscriptionModal(${s.id})" class="text-left px-2.5 py-1.5 rounded-lg hover:bg-[#F4F3EF] dark:bg-[#232724] text-[#352116] dark:text-[#F4F5F3] font-semibold cursor-pointer">Edit</button>
              <button type="button" onclick="this.closest('details')?.removeAttribute('open'); deleteSubscription(${s.id})" class="text-left px-2.5 py-1.5 rounded-lg hover:bg-[#FCEEED] text-[#C25E3A] font-semibold cursor-pointer">Delete</button>
            </div>
          </details>
        </div>
      </div>
    `;
  }).join('');
}

function autoCalcSubEndDate() {
  const start = document.getElementById('subStartInput')?.value;
  const cycle = document.getElementById('subCycleInput')?.value || 'monthly';
  const endEl = document.getElementById('subEndInput');
  if (start && endEl) {
    endEl.value = _addCycleToDate(start, cycle);
  }
}

function openSubscriptionModal(id = null) {
  const modal = document.getElementById('subscriptionModal');
  const title = document.getElementById('subModalTitle');
  if (!modal) return;

  const existing = id ? subState.items.find(x => x.id === id) : null;
  if (title) title.textContent = existing ? 'Edit Subscription' : 'Add Subscription';
  document.getElementById('subIdInput').value = existing ? existing.id : '';
  document.getElementById('subNameInput').value = existing ? existing.name : '';
  document.getElementById('subAmountInput').value = existing ? existing.amount : '';
  document.getElementById('subCycleInput').value = existing ? existing.billing_cycle : 'monthly';
  document.getElementById('subStatusInput').value = existing ? existing.status : 'active';
  document.getElementById('subNotesInput').value = existing ? (existing.notes || '') : '';

  const todayIso = getLocalTodayIso();
  document.getElementById('subStartInput').value = existing ? existing.start_date : todayIso;
  if (existing) {
    document.getElementById('subEndInput').value = existing.end_date;
  } else {
    autoCalcSubEndDate();
  }

  if (typeof window.openAppModal === 'function') window.openAppModal('subscriptionModal');
  else {
    modal.classList.remove('hidden');
    if (window.lucide) lucide.createIcons({ root: modal });
  }
}

function closeSubscriptionModal() {
  if (typeof window.closeAppModal === 'function') window.closeAppModal('subscriptionModal');
  else document.getElementById('subscriptionModal')?.classList.add('hidden');
}

let _savingSubscription = false;
async function saveSubscription(event) {
  event.preventDefault();
  if (_savingSubscription) return;
  const id = document.getElementById('subIdInput').value.trim();
  const name = document.getElementById('subNameInput').value.trim();
  const amount = Number(document.getElementById('subAmountInput').value || 0);
  const startDate = document.getElementById('subStartInput').value;
  const endDate = document.getElementById('subEndInput').value;
  if (!name) {
    showToast('Please enter a subscription name', 'error');
    return;
  }
  if (!Number.isFinite(amount) || amount < 0) {
    showToast('Amount must be 0 or greater', 'error');
    return;
  }
  if (startDate && endDate && endDate < startDate) {
    showToast('End date must be on or after start date', 'error');
    return;
  }
  const payload = {
    name,
    amount,
    billing_cycle: document.getElementById('subCycleInput').value,
    start_date: startDate,
    end_date: endDate,
    status: document.getElementById('subStatusInput').value,
    notes: document.getElementById('subNotesInput').value.trim(),
    category: 'Bills & Utilities',
  };
  const submitBtn = event.target?.querySelector?.('button[type="submit"]');
  _savingSubscription = true;
  if (submitBtn) submitBtn.disabled = true;
  try {
    const res = await fetch(id ? `/api/subscriptions/${id}` : '/api/subscriptions', {
      method: id ? 'PUT' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error('Failed to save subscription');
    closeSubscriptionModal();
    showToast(id ? 'Subscription updated!' : 'Subscription added!', 'success');
    await loadSubscriptions();
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    _savingSubscription = false;
    if (submitBtn) submitBtn.disabled = false;
  }
}

function openRenewSubscriptionModal(id) {
  const s = subState.items.find(x => x.id === id);
  if (!s) return;
  const modal = document.getElementById('subRenewModal');
  if (!modal) {
    renewSubscription(id);
    return;
  }
  document.getElementById('subRenewIdInput').value = s.id;
  document.getElementById('subRenewTitle').textContent = `Renew: ${s.name}`;
  document.getElementById('subRenewDateInput').value = s.end_date || getLocalTodayIso();
  document.getElementById('subRenewAmountInput').value = s.amount || 0;
  document.getElementById('subRenewNoteInput').value = '';
  if (typeof window.openAppModal === 'function') window.openAppModal('subRenewModal');
  else {
    modal.classList.remove('hidden');
    if (window.lucide) lucide.createIcons({ root: modal });
  }
}

function closeRenewSubscriptionModal() {
  if (typeof window.closeAppModal === 'function') window.closeAppModal('subRenewModal');
  else document.getElementById('subRenewModal')?.classList.add('hidden');
}

let _renewingSubscription = false;
async function submitRenewSubscription(event) {
  event.preventDefault();
  if (_renewingSubscription) return;
  const id = document.getElementById('subRenewIdInput')?.value;
  if (!id) return;
  const payload = {
    renewed_date: document.getElementById('subRenewDateInput')?.value,
    amount: Number(document.getElementById('subRenewAmountInput')?.value || 0),
    note: (document.getElementById('subRenewNoteInput')?.value || '').trim(),
  };
  const submitBtn = event.target?.querySelector?.('button[type="submit"]');
  _renewingSubscription = true;
  if (submitBtn) submitBtn.disabled = true;
  try {
    const res = await fetch(`/api/subscriptions/${id}/renew`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error('Failed to renew subscription');
    const data = await res.json();
    closeRenewSubscriptionModal();
    const r = data.renewal || {};
    showToast(`Renewed "${r.name || 'Plan'}" until ${_formatSubDate(r.end_date)}`, 'success');
    await loadSubscriptions();
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    _renewingSubscription = false;
    if (submitBtn) submitBtn.disabled = false;
  }
}

async function deleteSubscriptionRenewal(renewalId) {
  if (typeof window.openConfirmDialog === 'function') {
    const ok = await window.openConfirmDialog({
      title: 'Delete Renewal Record',
      message: 'Delete this subscription renewal record?',
      confirmText: 'Delete',
      danger: true,
    });
    if (!ok) return;
  }
  try {
    const res = await fetch(`/api/subscriptions/renewals/${renewalId}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete renewal record');
    showToast('Renewal record deleted', 'success');
    await loadSubscriptions();
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function renewSubscription(id) {
  openRenewSubscriptionModal(id);
}

async function deleteSubscription(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Subscription',
    message: 'Delete this subscription?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch(`/api/subscriptions/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete subscription');
    showToast('Subscription deleted', 'success');
    await loadSubscriptions();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

window.detectRecurringSubscriptions = async function () {
  const grid = document.getElementById('subscriptionsGrid');
  if (!grid) return;
  let host = document.getElementById('subRecurringHost');
  if (!host) {
    host = document.createElement('div');
    host.id = 'subRecurringHost';
    host.className = 'mb-3 bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-[#BABDB2] dark:border-white/10 p-3.5 space-y-2 text-xs';
    grid.insertAdjacentElement('beforebegin', host);
  }
  host.innerHTML = '<div class="space-y-1.5"><div class="h-8 rounded-xl skeleton skeleton-shimmer"></div><div class="h-8 rounded-xl skeleton skeleton-shimmer"></div></div>';
  try {
    const res = await fetch('/api/subscriptions/detect-recurring');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const items = Array.isArray(data.candidates || data.items) ? (data.candidates || data.items) : [];
    if (!items.length) {
      host.innerHTML = '<div class="flex items-center justify-between"><span class="text-[#6F7C6B]">No untracked recurring payments found.</span><button type="button" onclick="document.getElementById(\'subRecurringHost\')?.remove()" class="font-semibold text-[#352116] cursor-pointer">Dismiss</button></div>';
      return;
    }
    host.innerHTML = `
      <div class="flex items-center justify-between">
        <span class="font-semibold text-[#352116]">Detected Recurring Candidates (${items.length})</span>
        <button type="button" onclick="document.getElementById('subRecurringHost')?.remove()" class="text-[11px] font-semibold text-[#6F7C6B] cursor-pointer">Dismiss</button>
      </div>
      <div class="space-y-1.5">
        ${items.slice(0, 6).map((c) => `
          <div class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-xl bg-[#F4F3EF] dark:bg-[#232724]">
            <div class="min-w-0 truncate"><strong class="text-[#352116]">${escapeHtml(c.name || c.description || 'Recurring')}</strong> <span class="text-[#6F7C6B] tabular-nums">· ${formatVND(c.amount || 0)} (${c.occurrences || c.count || 2}x)</span></div>
            <button type="button" data-sub-name="${escapeHtml(c.name || c.description || '')}" data-sub-amount="${Number(c.amount || 0)}" onclick="quickAddDetectedSub(this.getAttribute('data-sub-name'), Number(this.getAttribute('data-sub-amount')))" class="px-2.5 py-1 rounded-lg bg-[#3E5247] text-white text-[11px] font-semibold shrink-0 cursor-pointer">+ Add</button>
          </div>
        `).join('')}
      </div>
    `;
  } catch (e) {
    host.innerHTML = `<div class="text-[#C25E3A]">Detection unavailable: ${escapeHtml(e.message)}</div>`;
  }
};

window.quickAddDetectedSub = async function (name, amount) {
  const today = getLocalTodayIso();
  const nm = new Date();
  nm.setDate(nm.getDate() + 30);
  const nextMonth = _localDateIso(nm);
  try {
    const res = await fetch('/api/subscriptions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, amount, billing_cycle: 'monthly', start_date: today, end_date: nextMonth, status: 'active' }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    showToast(`Added subscription "${name}"`, 'success');
    await loadSubscriptions();
  } catch (e) {
    showToast(e.message, 'error');
  }
};

async function toggleTodoSubtasks(todoId) {
  const box = document.getElementById(`todoSubtasks_${todoId}`);
  if (!box) return;
  const willOpen = box.classList.contains('hidden');
  box.classList.toggle('hidden', !willOpen);
  if (!willOpen) return;
  await _loadAndRenderSubtasks(todoId);
}

async function _loadAndRenderSubtasks(todoId) {
  const box = document.getElementById(`todoSubtasks_${todoId}`);
  if (!box) return;
  box.innerHTML = '<div class="text-[11px] text-[#6F7C6B]">Loading subtasks...</div>';
  try {
    const res = await fetch(`/api/todos/${todoId}/subtasks`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const subs = Array.isArray(data.subtasks || data.items) ? (data.subtasks || data.items) : [];
    box.innerHTML = `
      <div class="space-y-1">
        ${subs.map((s) => `
          <div class="flex items-center justify-between gap-2 text-[11px] text-[#352116] group/sub">
            <label class="flex items-center gap-2 cursor-pointer min-w-0 flex-1">
              <input type="checkbox" ${s.done || s.completed || s.status === 'completed' ? 'checked' : ''} onchange="toggleTodoSubtaskDone(${todoId}, ${Number(s.id)}, this.checked)" class="accent-[#3E5247]">
              <span class="${s.done || s.completed || s.status === 'completed' ? 'line-through text-[#6F7C6B]' : ''} truncate">${escapeHtml(s.title || '')}</span>
            </label>
            <button type="button" onclick="deleteTodoSubtask(${todoId}, ${Number(s.id)})" title="Delete subtask" aria-label="Delete subtask" class="px-1 text-[#9BA59D] hover:text-[#C25E3A] cursor-pointer shrink-0">×</button>
          </div>
        `).join('')}
      </div>
      <div class="flex items-center gap-1.5 pt-1">
        <input type="text" id="todoSubInput_${todoId}" placeholder="Add subtask..." class="flex-1 bg-[#FFF0E9] border border-[#BABDB2] rounded-lg px-2 py-1 text-[11px] text-[#352116] outline-none" onkeydown="if(event.key==='Enter'){event.preventDefault();addTodoSubtask(${todoId});}">
        <button type="button" onclick="addTodoSubtask(${todoId})" class="px-2.5 py-1 rounded-lg bg-[#3E5247] text-white text-[11px] font-semibold cursor-pointer">+</button>
      </div>
    `;
  } catch (e) {
    box.innerHTML = `<div class="text-[11px] text-[#6F7C6B]">Subtasks unavailable (${escapeHtml(e.message)})</div>`;
  }
}

async function addTodoSubtask(todoId) {
  const inp = document.getElementById(`todoSubInput_${todoId}`);
  const title = (inp?.value || '').trim();
  if (!title) return;
  try {
    const res = await fetch(`/api/todos/${todoId}/subtasks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await _loadAndRenderSubtasks(todoId);
  } catch (e) {
    showToast(e.message, 'error');
  }
}

async function toggleTodoSubtaskDone(todoId, subId, completed) {
  try {
    await fetch(`/api/todos/${todoId}/subtasks/${subId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ done: Boolean(completed) }),
    });
    await _loadAndRenderSubtasks(todoId);
    loadTodos();
    _emitPlannerMutated({ type: 'subtask_toggle', todoId });
  } catch (_) {}
}

async function deleteTodoSubtask(todoId, subId) {
  try {
    const res = await fetch(`/api/todos/${todoId}/subtasks/${subId}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await _loadAndRenderSubtasks(todoId);
    loadTodos();
    _emitPlannerMutated({ type: 'subtask_delete', todoId });
  } catch (e) {
    showToast(e.message || 'Could not delete subtask', 'error');
  }
}

async function freezeHabitToday(habitId, dateStr) {
  try {
    const res = await (window.offlineAwareFetch || fetch)(`/api/habits/${habitId}/toggle?date=${encodeURIComponent(dateStr)}&status=2`, {
      method: 'POST',
      credentials: 'same-origin',
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    showToast('Streak frozen for today', 'info');
    loadHabits();
    loadDashboard();
    _emitPlannerMutated({ type: 'habit_freeze', habitId });
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
  } catch (e) {
    showToast(e.message || 'Could not freeze habit', 'error');
  }
}

// Unified Planner Focus Timer bar delegating directly to lifeState.pomo*
function _syncFocusMiniTimerUi() {
  const secs = Number.isFinite(lifeState.pomoTimeLeft) ? lifeState.pomoTimeLeft : 25 * 60;
  const m = Math.floor(secs / 60);
  const s = secs % 60;
  const fmt = `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  const disp = document.getElementById('plannerFocusDisplay');
  const btn = document.getElementById('plannerFocusToggleBtn');
  if (disp) disp.textContent = fmt;
  if (btn) btn.textContent = lifeState.pomoIsRunning ? 'Pause' : 'Start';

  const uBar = document.getElementById('ucalFocusMiniBar');
  const uTime = document.getElementById('ucalFocusMiniTime');
  const uLbl = document.getElementById('ucalFocusMiniLabel');
  const uBtn = document.getElementById('ucalFocusMiniToggleBtn');
  if (uBar) {
    const active = Boolean(lifeState.pomoIsRunning || lifeState.pomoActiveTodo);
    uBar.classList.toggle('hidden', !active);
    if (uTime) uTime.textContent = fmt;
    if (uLbl) uLbl.textContent = lifeState.pomoActiveTodo ? `Focus: ${lifeState.pomoActiveTodo.title}` : 'Focus session';
    if (uBtn) uBtn.textContent = lifeState.pomoIsRunning ? 'Pause' : 'Resume';
  }
}

function setPlannerFocusPreset(mins) {
  if (lifeState.pomoIsRunning) {
    clearInterval(lifeState.pomoTimerId);
    lifeState.pomoIsRunning = false;
  }
  lifeState.pomoEndAt = null;
  lifeState.pomoMode = 'focus';
  lifeState.pomoDurationMin = Number(mins) || 25;
  lifeState.pomoTimeLeft = lifeState.pomoDurationMin * 60;
  if (typeof updatePomoUI === 'function') updatePomoUI();
  _syncFocusMiniTimerUi();
}

document.addEventListener('click', (ev) => {
  if (!ev.target.closest('details[data-sub-menu]')) {
    document.querySelectorAll('details[data-sub-menu][open]').forEach((d) => d.removeAttribute('open'));
  }
});

function togglePlannerFocusTimer() {
  if (typeof togglePomodoro === 'function') togglePomodoro();
  _syncFocusMiniTimerUi();
}

document.addEventListener('DOMContentLoaded', () => {
  const origUpdatePomo = typeof updatePomoUI === 'function' ? updatePomoUI : null;
  if (origUpdatePomo && !origUpdatePomo._lhWrapped) {
    window.updatePomoUI = function () {
      origUpdatePomo();
      _syncFocusMiniTimerUi();
    };
    window.updatePomoUI._lhWrapped = true;
  }
  const todoBox = document.getElementById('todoListItems');
  if (todoBox && !document.getElementById('plannerFocusMiniTimer')) {
    const bar = document.createElement('div');
    bar.id = 'plannerFocusMiniTimer';
    bar.className = 'mb-3 flex items-center justify-between gap-2 bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2]/70 rounded-2xl px-3.5 py-2 text-xs';
    bar.innerHTML = `
      <div class="flex items-center gap-2">
        <span class="font-semibold text-[#352116]">Focus</span>
        <span id="plannerFocusDisplay" class="font-mono font-semibold text-[#3E5247] tabular-nums">25:00</span>
      </div>
      <div class="flex items-center gap-1.5">
        <button type="button" onclick="setPlannerFocusPreset(25)" class="px-2 py-1 rounded-lg bg-[#F4F3EF] dark:bg-[#232724] text-[#352116] dark:text-[#F4F5F3] text-[11px] font-semibold cursor-pointer">25m</button>
        <button type="button" onclick="setPlannerFocusPreset(50)" class="px-2 py-1 rounded-lg bg-[#F4F3EF] dark:bg-[#232724] text-[#352116] dark:text-[#F4F5F3] text-[11px] font-semibold cursor-pointer">50m</button>
        <button type="button" id="plannerFocusToggleBtn" onclick="togglePlannerFocusTimer()" class="px-3 py-1 rounded-lg bg-[#3E5247] text-white text-[11px] font-semibold cursor-pointer">Start</button>
      </div>
    `;
    todoBox.insertAdjacentElement('beforebegin', bar);
    _syncFocusMiniTimerUi();
  }
});
