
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
  const duration = 320;

  function step(now) {
    const t = Math.min(1, (now - startTime) / duration);
    const ease = 1 - Math.pow(1 - t, 3);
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
    if (!target) return;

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
  return `<span class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-lg text-[10px] font-bold border transition shadow-2xs" style="color: ${meta.color}; background-color: ${meta.bg}; border-color: ${meta.border};">
    <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background-color: ${meta.chartColor};"></span>
    <span>${escapeHtml(displayTodoCategory(catName || 'Công việc'))}</span>
  </span>`;
}

let lifeState = {
  currentTab: 'dashboard', // dashboard, finance, todos, journal
  plannerSubTab: 'todos', // todos or habits inside Kế hoạch tab
  notebookSubTab: 'journal',
  dashboardData: null,
  todos: [],
  todoFilter: 'all', // all, today, week, urgent, completed
  todoCategory: 'all',
  todoView: 'list', // list or kanban
  todoStats: null,
  habits: [],
  lastHabitData: null,
  habitSelectedMonth: new Date().toISOString().slice(0, 7), // YYYY-MM
  currentJournalDate: new Date().toISOString().split('T')[0],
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
      const weekBtn = card.querySelector(`[data-habit-week-btn="${habitId}_${dateStr}"]`);
      if (weekBtn) {
        weekBtn.className = `flex flex-col items-center justify-center py-1 px-0.5 rounded-xl ${nextDone ? 'bg-[#6F7C6B] text-white shadow-2xs' : 'border-2 border-[#6F7C6B] bg-[#FFF9F6] text-[#6F7C6B]'} cursor-pointer transition select-none hover:scale-105 active:scale-95`;
        const iconEl = weekBtn.querySelector('svg, i[data-lucide]');
        if (iconEl) iconEl.outerHTML = `<i data-lucide="${nextDone ? 'check' : 'plus'}" class="w-3 h-3 mt-0.5 stroke-[2.5]"></i>`;
      }
      const monthBtn = card.querySelector(`[data-habit-month-btn="${habitId}_${dateStr}"]`);
      if (monthBtn) {
        monthBtn.className = `flex items-center justify-center rounded-lg ${nextDone ? 'bg-[#6F7C6B] text-white shadow-2xs' : 'border border-[#6F7C6B] bg-[#FFF9F6] text-[#6F7C6B] hover:border-[#3E5247]'} cursor-pointer select-none h-6 text-[10px] font-bold transition`;
        const iconEl = monthBtn.querySelector('svg, i[data-lucide]');
        if (iconEl) iconEl.outerHTML = nextDone ? '<i data-lucide="check" class="w-2.5 h-2.5 ml-0.5 stroke-[3]"></i>' : '<i data-lucide="plus" class="w-2.5 h-2.5 ml-0.5 opacity-70"></i>';
      }
      if (window.lucide) lucide.createIcons({ root: card });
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
    <div class="p-4 sm:p-5 rounded-2xl bg-[#FFF9F6] border border-[#BABDB2]/70 shadow-xs flex flex-col md:flex-row gap-4 items-stretch justify-between">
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

function renderNotesSkeletons() {
  const container = document.getElementById('notesGridContainer');
  if (!container) return;
  container.innerHTML = [1, 2, 3, 4].map(() => `
    <div class="p-4 rounded-2xl bg-[#FFF9F6] border border-[#BABDB2]/70 shadow-xs space-y-3">
      <div class="flex items-center justify-between">
        <div class="h-3.5 w-16 rounded-full skeleton"></div>
        <div class="h-3.5 w-12 rounded-md skeleton"></div>
      </div>
      <div class="h-4 w-3/4 rounded-md skeleton"></div>
      <div class="space-y-1.5">
        <div class="h-3 w-full rounded skeleton"></div>
        <div class="h-3 w-5/6 rounded skeleton"></div>
      </div>
      <div class="pt-2 border-t border-[#BABDB2]/40 flex justify-between">
        <div class="h-2.5 w-20 rounded skeleton"></div>
        <div class="h-2.5 w-14 rounded skeleton"></div>
      </div>
    </div>
  `).join('');
}

function renderTodoSkeletons() {
  const container = document.getElementById('todoListItems') || document.getElementById('todoListContainer');
  if (!container) return;
  container.innerHTML = [1, 2, 3, 4].map(() => `
    <div class="p-3.5 rounded-2xl bg-[#FFF9F6] border border-[#BABDB2]/70 shadow-xs flex items-start gap-3">
      <div class="w-5 h-5 rounded-full skeleton shrink-0 mt-0.5"></div>
      <div class="space-y-2 flex-1">
        <div class="h-4 w-2/3 rounded-md skeleton"></div>
        <div class="h-3 w-1/3 rounded-full skeleton"></div>
      </div>
    </div>
  `).join('');
}

let tabSwitchTransitionId = 0;


function switchNotebookSubTab(sub) {
  lifeState.notebookSubTab = sub;
  const jView = document.getElementById('notebookJournalView');
  const nView = document.getElementById('notebookNotesView');
  const jBtn = document.getElementById('subtabBtnJournal');
  const nBtn = document.getElementById('subtabBtnNotes');

  if (sub === 'journal') {
    if (jView) jView.classList.remove('hidden');
    if (nView) nView.classList.add('hidden');
    if (jBtn) jBtn.className = 'flex items-center gap-1.5 px-4 py-1.5 rounded-xl text-xs font-bold transition cursor-pointer bg-[#FFF9F6] text-[#3E5247] shadow-2xs border border-[#BABDB2]/80';
    if (nBtn) nBtn.className = 'flex items-center gap-1.5 px-4 py-1.5 rounded-xl text-xs font-medium transition cursor-pointer text-[#6F7C6B] hover:text-[#352116]';
    loadJournal(lifeState.currentJournalDate);
    loadJournalHistory();
  } else {
    if (jView) jView.classList.add('hidden');
    if (nView) nView.classList.remove('hidden');
    if (nBtn) nBtn.className = 'flex items-center gap-1.5 px-4 py-1.5 rounded-xl text-xs font-bold transition cursor-pointer bg-[#FFF9F6] text-[#3E5247] shadow-2xs border border-[#BABDB2]/80';
    if (jBtn) jBtn.className = 'flex items-center gap-1.5 px-4 py-1.5 rounded-xl text-xs font-medium transition cursor-pointer text-[#6F7C6B] hover:text-[#352116]';
    loadNotes();
  }
  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

function switchPlannerSubTab(sub) {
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
    if (tBtn) tBtn.className = 'flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-bold transition cursor-pointer bg-[#FFF9F6] text-[#3E5247] shadow-2xs border border-[#BABDB2]/80';
    if (hBtn) hBtn.className = 'flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium transition cursor-pointer text-[#6F7C6B] hover:text-[#352116]';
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
    if (hKpis) hKpis.classList.remove('hidden');
    if (hBtn) hBtn.className = 'flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-bold transition cursor-pointer bg-[#FFF9F6] text-[#3E5247] shadow-2xs border border-[#BABDB2]/80';
    if (tBtn) tBtn.className = 'flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium transition cursor-pointer text-[#6F7C6B] hover:text-[#352116]';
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
  if (tabName === 'habits') {
    lifeState.plannerSubTab = 'habits';
    tabName = 'todos';
  } else if (tabName === 'notebook' || tabName === 'notes') {
    tabName = 'journal';
  }

  const prevTab = lifeState.currentTab;

  // Reset scroll to top immediately on container and window
  const scrollArea = document.getElementById('mainScrollArea');
  if (scrollArea) scrollArea.scrollTop = 0;
  document.body.classList.toggle('calendar-locked-view', tabName === 'calendar');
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
      loadCalendarMonth();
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
    loadCalendarMonth();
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
      if (tabName === 'calendar') {
        document.body.classList.add('calendar-locked-view');
        sa.classList.add('md:overflow-y-hidden', 'lg:overflow-y-hidden');
      } else {
        document.body.classList.remove('calendar-locked-view');
        sa.classList.remove('md:overflow-y-hidden', 'lg:overflow-y-hidden');
      }
    }
    window.scrollTo(0, 0);

    // Switch active tab and play staggered Soft UI card entrance
    tabs.forEach(t => {
      const s = document.getElementById(`section-${t}`);
      if (s) {
        if (t === tabName) {
          s.classList.remove('hidden');
          triggerSectionStagger(s);
        } else {
          s.classList.add('hidden');
        }
      }
    });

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
  listEl.innerHTML = enriched.slice(0, 5).map((ex) => {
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

  // 2. Pulse metric cards
  const pulseBalance = document.getElementById('dashPulseBalance');
  const pulseExpenseSub = document.getElementById('dashPulseExpenseSub');
  const overviewIncome = document.getElementById('dashOverviewIncome');
  const overviewExpense = document.getElementById('dashOverviewExpense');
  if (pulseBalance && data.finance) {
    animateNumberValue(pulseBalance, data.finance.balance, 700, v => formatVND(v));
    pulseBalance.className = `text-sm sm:text-base font-extrabold mt-2 whitespace-nowrap tabular-nums ${data.finance.balance >= 0 ? 'text-[#6F7C6B]' : 'text-[#D05D0A]'}`;
  }
  if (overviewIncome && data.finance) {
    overviewIncome.textContent = `+${formatVND(Math.abs(data.finance.total_income || 0))}`;
  }
  if (overviewExpense && data.finance) {
    overviewExpense.textContent = `-${formatVND(Math.abs(data.finance.total_expense || 0))}`;
  }
  if (pulseExpenseSub && data.finance) {
    pulseExpenseSub.textContent = `Spent ${formatVND(data.finance.total_expense)} (${data.finance.month_label})`;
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
                <span class="inline-flex items-center gap-1 text-[10px] text-[#D05D0A] font-bold mt-0.5">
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

  // 5. Finance Card
  if (data.finance) {
    const finMonthLabel = document.getElementById('dashFinanceMonthLabel');
    const finIncome = document.getElementById('dashFinIncome');
    const finExpense = document.getElementById('dashFinExpense');
    const finBalance = document.getElementById('dashFinBalance');
    if (finMonthLabel) finMonthLabel.textContent = data.finance.month_label;
    if (finIncome) finIncome.textContent = formatVND(data.finance.total_income);
    if (finExpense) finExpense.textContent = formatVND(data.finance.total_expense);
    if (finBalance) {
      finBalance.textContent = formatVND(data.finance.balance);
      finBalance.className = `text-xs sm:text-sm font-extrabold truncate ${data.finance.balance >= 0 ? 'text-[#3E5247]' : 'text-[#D05D0A]'}`;
    }

    const recentList = document.getElementById('dashRecentTransList');
    if (recentList) {
      if (!data.finance.recent_transactions || data.finance.recent_transactions.length === 0) {
        recentList.innerHTML = '<p class="text-xs text-[#6F7C6B] text-center py-3">No recent transactions</p>';
      } else {
        const allRecentTx = data.finance.recent_transactions || [];
        const displayTx = allRecentTx.slice(0, 3);
        const remainingTxCount = allRecentTx.length - displayTx.length;

        recentList.innerHTML = displayTx.map(tx => {
          const isIncome = tx.type === 'income';
          return `
            <div class="flex items-center justify-between p-2 rounded-xl bg-[#FFF0E9]/60 border border-[#BABDB2]/40 hover:bg-[#FFF0E9] transition text-xs">
              <div class="flex items-center gap-2 min-w-0">
                <div class="w-6 h-6 rounded-lg ${isIncome ? 'bg-[#EEF1ED] text-[#6F7C6B]' : 'bg-[#FCEEED] text-[#D05D0A]'} flex items-center justify-center shrink-0">
                  <i data-lucide="${isIncome ? 'arrow-down-left' : 'arrow-up-right'}" class="w-3.5 h-3.5"></i>
                </div>
                <div class="min-w-0">
                  <div class="font-bold text-[#352116] truncate text-[11px]">${escapeHtml(tx.description)}</div>
                  <div class="text-[10px] text-[#6F7C6B]">${escapeHtml(typeof displayCategoryName === 'function' ? displayCategoryName(tx.category) : tx.category)} • ${formatDisplayDate(tx.date)}</div>
                </div>
              </div>
              <span class="font-extrabold tabular-nums shrink-0 ml-2 text-xs ${isIncome ? 'text-[#6F7C6B]' : 'text-[#D05D0A]'}">
                ${isIncome ? '+' : '-'}${formatVND(tx.amount)}
              </span>
            </div>
          `;
        }).join('') + (remainingTxCount > 0 ? `
          <button onclick="switchLifeTab('finance')" class="w-full text-center py-1.5 text-xs font-bold text-[#6F7C6B] hover:text-[#3E5247] hover:bg-[#FFF0E9] rounded-xl transition cursor-pointer border border-dashed border-[#BABDB2]/80">
            View all transactions →
          </button>
        ` : '');
      }
    }
  }

  // 6. Journal Card
  const journalContainer = document.getElementById('dashJournalContainer');
  if (journalContainer) {
    if (!data.journal) {
      journalContainer.innerHTML = `
        <div class="text-center py-4 px-3 bg-[#FFF0E9] rounded-xl border border-[#BABDB2]/60">
          <p class="text-xs font-bold text-[#352116]">No journal entry today</p>
          <p class="text-[11px] text-[#6F7C6B] mt-0.5 mb-2">Take 2 minutes to jot down gratitude & thoughts</p>
          <button onclick="switchLifeTab('journal')" class="px-3 py-1.5 rounded-xl bg-[#6F7C6B] text-white text-xs font-bold hover:bg-[#3E5247] transition cursor-pointer">
            Write journal now
          </button>
        </div>
      `;
    } else {
      journalContainer.innerHTML = `
        <div class="p-3 bg-[#FCF0E3]/70 rounded-xl border border-[#F5D7B8] space-y-1.5">
          <div class="flex items-center gap-1.5 text-[11px] font-bold text-[#9E4405]">
            <i data-lucide="heart" class="w-3.5 h-3.5 text-[#D05D0A]"></i>
            <span>Today's gratitude</span>
          </div>
          <p class="text-xs text-[#352116] italic leading-relaxed">"${escapeHtml(data.journal.gratitude || 'Not written yet')}"</p>
        </div>

        ${data.journal.improvement ? `
          <div class="p-3 bg-[#FFF0E9] rounded-xl border border-[#BABDB2]/60 space-y-1">
            <div class="flex items-center gap-1.5 text-[11px] font-bold text-[#3E5247]">
              <i data-lucide="target" class="w-3.5 h-3.5 text-[#6F7C6B]"></i>
              <span>Lessons / Improvements</span>
            </div>
            <p class="text-xs text-[#352116] leading-relaxed">${escapeHtml(data.journal.improvement)}</p>
          </div>
        ` : ''}
      `;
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
    due_date: new Date().toISOString().split('T')[0],
    pomodoro_est: 1
  };

  try {
    const res = await fetch('/api/todos', {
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
      fetch(`/api/todos/${id}/toggle`, { method: 'PATCH' }),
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
      fetch(`/api/habits/${habitId}/toggle?date=${date}`, { method: 'POST' }),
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

function renderTodoList() {
  const container = document.getElementById('todoListItems');
  if (!container) return;

  if (lifeState.todos.length === 0) {
    container.innerHTML = `
      <div class="col-span-full text-center py-12 text-[#9BA59D]">
        <i data-lucide="check-circle" class="w-12 h-12 mx-auto mb-2 opacity-40"></i>
        <p class="font-bold text-sm text-[#6F7C6B]">No tasks in this category</p>
        <p class="text-xs">Add a new task or change the filter above!</p>
      </div>
    `;
    if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
    return;
  }

  const priorityMeta = {
    urgent: { label: 'Urgent', bg: 'bg-[#FCEEED]', text: 'text-[#D05D0A]', border: 'border-[#BABDB2]' },
    high: { label: 'High', bg: 'bg-[#FCF0E3]', text: 'text-[#E7A366]', border: 'border-[#BABDB2]' },
    normal: { label: 'Normal', bg: 'bg-[#EEF1ED]', text: 'text-[#6F7C6B]', border: 'border-[#BABDB2]' },
    low: { label: 'Low', bg: 'bg-[#F2E4DC]', text: 'text-[#6F7C6B]', border: 'border-[#BABDB2]' }
  };

  const todayStr = getLocalTodayIso();

  container.innerHTML = lifeState.todos.map(t => {
    const isDone = t.status === 'completed';
    const pri = priorityMeta[t.priority] || priorityMeta.normal;
    const isOverdue = !isDone && t.due_date && t.due_date < todayStr;

    return `
      <div ontouchstart="handleTodoTouchStart(event, ${t.id})" ontouchend="handleTodoTouchEnd(event, ${t.id})" 
           class="p-3 sm:p-3.5 rounded-2xl bg-[#FFF9F6] border border-[#BABDB2] hover:border-[#6F7C6B] transition shadow-2xs group space-y-2">
        <!-- Top Row: Checkbox, Title (full width), Edit & Delete Actions -->
        <div class="flex items-start justify-between gap-2.5">
          <div class="flex items-start gap-2.5 min-w-0 flex-1">
            <div class="min-w-[32px] min-h-[32px] flex items-center justify-center shrink-0">
              ${renderUiverseCheckboxHtml({ checked: isDone, onchange: `toggleTodoWithFeedback(event, ${t.id})`, title: isDone ? 'Mark incomplete' : 'Mark complete', size: '1.25em' })}
            </div>
            <div class="min-w-0 flex-1">
              <h4 class="font-bold text-xs sm:text-sm leading-snug ${isDone ? 'line-through text-[#6F7C6B] opacity-80' : 'text-[#352116]'} break-words">${escapeHtml(t.title)}</h4>
              ${t.description ? `<p class="text-[11px] sm:text-xs text-[#6F7C6B] mt-0.5 line-clamp-2 leading-relaxed break-words">${escapeHtml(t.description)}</p>` : ''}
            </div>
          </div>

          <!-- Quick Action Buttons: Accessible on mobile -->
          <div class="flex items-center gap-1 shrink-0">
            <button onclick="openTodoModal(${t.id})" class="p-1.5 rounded-lg text-[#6F7C6B] hover:text-[#6F7C6B] hover:bg-[#EEF1ED] transition cursor-pointer" title="Edit task">
              <i data-lucide="edit-3" class="w-3.5 h-3.5"></i>
            </button>
            <button onclick="deleteTodo(${t.id})" class="p-1.5 rounded-lg text-[#9BA59D] hover:text-[#D05D0A] hover:bg-[#FCEEED] transition cursor-pointer" title="Delete task">
              <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
            </button>
          </div>
        </div>

        <!-- Bottom Row: Clean Minimalist Typographic Line -->
        <div class="flex items-center justify-between gap-2 flex-wrap pt-0.5 text-xs">
          <div class="flex items-center gap-1.5 flex-wrap text-[11px] text-[#6F7C6B]">
            ${getCategoryBadgeHtml(t.category)}
            <span class="text-[#BABDB2]">•</span>
            <span class="${isOverdue ? 'text-[#D05D0A] font-bold' : 'text-[#6F7C6B]'}">${t.due_date ? formatDisplayDate(t.due_date) : 'No due date'}</span>
            ${t.priority === 'urgent' ? '<span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#FCEEED] text-[#D05D0A] border border-[#BABDB2]/60 ml-1">Urgent</span>' : (t.priority === 'high' ? '<span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#FCF0E3] text-[#E7A366] border border-[#BABDB2]/60 ml-1">High</span>' : '')}
            ${isOverdue ? '<span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#FCEEED] text-[#D05D0A] border border-[#F7D9C4] ml-1">Overdue</span>' : ''}
          </div>
        </div>
      </div>
    `;
  }).join('');
  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

function renderTodoKanban() {
  const pendingCol = document.getElementById('kanbanColPending');
  const inProgCol = document.getElementById('kanbanColInProgress');
  const doneCol = document.getElementById('kanbanColCompleted');
  if (!pendingCol || !inProgCol || !doneCol) return;

  const priorityMeta = {
    urgent: { label: 'Urgent', bg: 'bg-[#FCEEED]', text: 'text-[#D05D0A]', border: 'border-[#BABDB2]' },
    high: { label: 'High', bg: 'bg-[#FCF0E3]', text: 'text-[#E7A366]', border: 'border-[#BABDB2]' },
    normal: { label: 'Normal', bg: 'bg-[#EEF1ED]', text: 'text-[#6F7C6B]', border: 'border-[#BABDB2]' },
    low: { label: 'Low', bg: 'bg-[#F2E4DC]', text: 'text-[#6F7C6B]', border: 'border-[#BABDB2]' }
  };

  const cols = { pending: [], in_progress: [], completed: [] };
  lifeState.todos.forEach(t => {
    if (cols[t.status]) cols[t.status].push(t);
    else cols.pending.push(t);
  });

  const renderCard = (t) => {
    const isDone = t.status === 'completed';
    const pri = priorityMeta[t.priority] || priorityMeta.normal;
    return `
      <div class="p-3.5 bg-[#FFF9F6] border border-[#BABDB2] rounded-2xl shadow-2xs space-y-2.5 hover:border-[#6F7C6B] transition group">
        <div class="flex items-start justify-between gap-2">
          <span class="font-bold text-xs text-[#352116] ${isDone ? 'line-through text-[#6F7C6B] opacity-80' : ''}">${escapeHtml(t.title)}</span>
          <div class="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition">
            <button onclick="openTodoModal(${t.id})" class="p-1 text-[#6F7C6B] hover:text-[#6F7C6B] rounded-lg transition" title="Edit"><i data-lucide="edit-3" class="w-3 h-3"></i></button>
            <button onclick="deleteTodo(${t.id})" class="p-1 text-[#9BA59D] hover:text-[#D05D0A] rounded-lg transition" title="Delete"><i data-lucide="trash-2" class="w-3 h-3"></i></button>
          </div>
        </div>
        ${t.description ? `<p class="text-[11px] text-[#6F7C6B] line-clamp-2 leading-relaxed">${escapeHtml(t.description)}</p>` : ''}
        <div class="flex items-center justify-between text-[10px] text-[#6F7C6B]">
          <div class="flex items-center gap-1.5">
            ${getCategoryBadgeHtml(t.category)} <span class="px-2 py-0.5 rounded-full border ${pri.bg} ${pri.text} ${pri.border} font-bold">${pri.label}</span>
            ${!isDone && t.due_date && t.due_date < new Date().toISOString().split('T')[0] ? '<span class="px-1.5 py-0.2 rounded border font-semibold bg-[#FCEEED] text-[#D05D0A] border-[#F7D9C4]">Overdue</span>' : ''}
          </div>
          <span>${formatDisplayDate(t.due_date)}</span>
        </div>
        <div class="flex items-center justify-end pt-2 border-t border-[#BABDB2]/40 text-[11px]">
          <div class="flex items-center gap-1">
            ${t.status === 'pending' ? `
              <button onclick="updateTodoStatus(${t.id}, 'in_progress')" class="text-[10px] font-bold text-[#E7A366] hover:bg-[#FCF0E3] px-2 py-1 rounded-lg transition cursor-pointer">▶ Start</button>
              <button onclick="updateTodoStatus(${t.id}, 'completed')" class="text-[10px] font-bold text-[#6F7C6B] hover:bg-[#EEF1ED] px-2 py-1 rounded-lg transition cursor-pointer">✓ Xong</button>
            ` : ''}
            ${t.status === 'in_progress' ? `
              <button onclick="updateTodoStatus(${t.id}, 'pending')" class="text-[10px] font-semibold text-[#6F7C6B] hover:bg-[#F2E4DC] px-2 py-1 rounded-lg transition cursor-pointer">⏸ Pause</button>
              <button onclick="updateTodoStatus(${t.id}, 'completed')" class="text-[10px] font-bold text-[#6F7C6B] hover:bg-[#EEF1ED] px-2 py-1 rounded-lg transition cursor-pointer">✓ Xong</button>
            ` : ''}
            ${t.status === 'completed' ? `
              <button onclick="updateTodoStatus(${t.id}, 'pending')" class="text-[10px] font-bold text-[#6F7C6B] hover:underline cursor-pointer">↺ Reopen</button>
            ` : ''}
          </div>
        </div>
      </div>
    `;
  };

  pendingCol.innerHTML = cols.pending.map(renderCard).join('') || '<p class="text-xs text-[#9BA59D] text-center py-4">Empty</p>';
  inProgCol.innerHTML = cols.in_progress.map(renderCard).join('') || '<p class="text-xs text-[#9BA59D] text-center py-4">Empty</p>';
  doneCol.innerHTML = cols.completed.map(renderCard).join('') || '<p class="text-xs text-[#9BA59D] text-center py-4">Empty</p>';

  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

function setTodoFilter(filter) {
  lifeState.todoFilter = filter;
  const filters = ['all', 'today', 'week', 'urgent', 'completed'];
  filters.forEach(f => {
    const btn = document.getElementById(`todoFilterBtn_${f}`);
    if (btn) {
      if (f === filter) {
        btn.className = 'px-3 py-1 text-xs font-bold rounded-xl bg-[#3E5247] text-[#FFF9F6] shadow-2xs cursor-pointer';
      } else {
        btn.className = 'px-3 py-1 text-xs font-semibold rounded-xl bg-[#FFF9F6] text-[#6F7C6B] hover:text-[#352116] border border-[#BABDB2] cursor-pointer';
      }
    }
  });
  loadTodos();
}

function setTodoView(mode) {
  lifeState.todoView = mode;
  const listBtn = document.getElementById('todoViewListBtn');
  const kanbanBtn = document.getElementById('todoViewKanbanBtn');
  const listContainer = document.getElementById('todoListItems');
  const kanbanContainer = document.getElementById('todoKanbanContainer');

  if (mode === 'kanban') {
    if (listBtn) listBtn.className = 'px-2.5 py-1 text-xs font-semibold text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
    if (kanbanBtn) kanbanBtn.className = 'px-2.5 py-1 text-xs font-bold rounded-lg bg-[#FFF9F6] text-[#352116] shadow-2xs cursor-pointer';
    if (listContainer) listContainer.classList.add('hidden');
    if (kanbanContainer) kanbanContainer.classList.remove('hidden');
  } else {
    if (listBtn) listBtn.className = 'px-2.5 py-1 text-xs font-bold rounded-lg bg-[#FFF9F6] text-[#352116] shadow-2xs cursor-pointer';
    if (kanbanBtn) kanbanBtn.className = 'px-2.5 py-1 text-xs font-semibold text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
    if (listContainer) listContainer.classList.remove('hidden');
    if (kanbanContainer) kanbanContainer.classList.add('hidden');
  }
  renderTodos();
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
    const res = await fetch('/api/todos', {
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
    const res = await fetch(`/api/todos/${id}/toggle`, { method: 'PATCH' });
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
    due_date: due || new Date().toISOString().split('T')[0],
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
  const todayStr = data.today_str || new Date().toISOString().split('T')[0];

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
  // Render BoardUI Contributions Card
  if (data.chart) {
    const todoSec = document.getElementById('section-todos');
    const habView = document.getElementById('plannerHabitsView');
    if (todoSec && !todoSec.classList.contains('hidden') && habView && !habView.classList.contains('hidden')) {
      renderHabitAreaChart(data.chart, data);
    }
  }

  const badge = document.getElementById('sidebarHabitsBadge');
  if (badge) badge.textContent = habits.length;

  container.innerHTML = habits.map(h => {
    // 1. Generate empty padding cells for 1st day offset in full month
    let paddingCells = '';
    for (let p = 0; p < firstWeekday; p++) {
      paddingCells += '<div class="h-6"></div>';
    }

    // 2. Generate Full Month Calendar Day Cells
    const daysCells = (h.month_days || []).map(ws => {
      const isDone = ws.completed;
      const isToday = ws.is_today;
      const isPast = ws.is_past;

      if (isToday) {
        return `
          <button data-habit-month-btn="${h.id}_${ws.date}" onclick="toggleHabitLogWithFeedback(event, ${h.id}, '${ws.date}')" class="flex items-center justify-center rounded-lg ${isDone ? 'bg-[#6F7C6B] text-white shadow-2xs' : 'border border-[#6F7C6B] bg-[#FFF9F6] text-[#6F7C6B] hover:border-[#3E5247]'} cursor-pointer select-none h-6 text-[10px] font-bold transition" title="Today (${ws.day}): Click to ${isDone ? 'undo' : 'check in'}">
            <span>${ws.day}</span>
            ${isDone ? '<i data-lucide="check" class="w-2.5 h-2.5 ml-0.5 stroke-[3]"></i>' : '<i data-lucide="plus" class="w-2.5 h-2.5 ml-0.5 opacity-70"></i>'}
          </button>
        `;
      } else if (isPast) {
        if (isDone) {
          return `
            <div class="flex items-center justify-center rounded-lg bg-[#6F7C6B] text-white shadow-2xs select-none transition h-6 text-[10px] font-bold" title="Day ${ws.day}: Completed">
              <span>${ws.day}</span>
            </div>
          `;
        } else {
          return `
            <div class="flex items-center justify-center rounded-lg bg-[#FFF0E9]/60 text-[#9BA59D] select-none h-6 text-[10px] font-medium" title="Day ${ws.day}: Incomplete">
              <span>${ws.day}</span>
            </div>
          `;
        }
      } else {
        return `
          <div class="flex items-center justify-center rounded-lg bg-transparent text-[#BABDB2]/60 select-none h-6 text-[10px]">
            <span>${ws.day}</span>
          </div>
        `;
      }
    }).join('');

    // 3. Generate 7-Day Rolling Mini-Grid (Monday to Sunday of active week, or rolling 7 days)
    const monthDaysList = h.month_days || [];
    let weekDays = [];
    const todayIdx = monthDaysList.findIndex(d => d.is_today);
    if (todayIdx !== -1) {
      const todayObj = monthDaysList[todayIdx];
      const wd = typeof todayObj.weekday === 'number' ? todayObj.weekday : 0;
      const startIdx = todayIdx - wd;
      if (startIdx >= 0 && startIdx + 7 <= monthDaysList.length) {
        weekDays = monthDaysList.slice(startIdx, startIdx + 7);
      } else if (startIdx < 0) {
        weekDays = monthDaysList.slice(0, Math.min(7, monthDaysList.length));
      } else {
        weekDays = monthDaysList.slice(Math.max(0, monthDaysList.length - 7));
      }
    } else {
      weekDays = monthDaysList.slice(0, Math.min(7, monthDaysList.length));
    }

    const weekdayNames = ['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN'];
    const miniWeekStrip = weekDays.map((ws, wIdx) => {
      const isDone = ws.completed;
      const isToday = ws.is_today;
      const isPast = ws.is_past;
      const wdName = weekdayNames[ws.weekday !== undefined ? ws.weekday : (wIdx % 7)];

      if (isToday) {
        return `
          <button data-habit-week-btn="${h.id}_${ws.date}" onclick="toggleHabitLogWithFeedback(event, ${h.id}, '${ws.date}')" 
               class="flex flex-col items-center justify-center py-1 px-0.5 rounded-xl ${isDone ? 'bg-[#6F7C6B] text-white shadow-2xs' : 'border-2 border-[#6F7C6B] bg-[#FFF9F6] text-[#6F7C6B]'} cursor-pointer transition select-none hover:scale-105 active:scale-95" 
               title="Today (${ws.day}): Click to ${isDone ? 'undo' : 'check in'}">
            <span class="text-[10px] uppercase font-bold opacity-80">${wdName}</span>
            <span class="text-xs font-extrabold mt-0.5">${ws.day}</span>
            <i data-lucide="${isDone ? 'check' : 'plus'}" class="w-3 h-3 mt-0.5 stroke-[2.5]"></i>
          </button>
        `;
      } else if (isPast) {
        if (isDone) {
          return `
            <div class="flex flex-col items-center justify-center py-1 px-0.5 rounded-xl bg-[#6F7C6B] text-white shadow-2xs select-none transition" 
                 title="Day ${ws.day}: Done">
              <span class="text-[10px] uppercase font-bold opacity-80">${wdName}</span>
              <span class="text-xs font-bold mt-0.5">${ws.day}</span>
              <i data-lucide="check" class="w-3 h-3 mt-0.5 stroke-[2.5]"></i>
            </div>
          `;
        } else {
          return `
            <div class="flex flex-col items-center justify-center py-1 px-0.5 rounded-xl bg-[#FFF0E9] text-[#6F7C6B] select-none border border-[#BABDB2]/60" 
                 title="Day ${ws.day}: Not done">
              <span class="text-[10px] uppercase font-semibold">${wdName}</span>
              <span class="text-xs font-semibold mt-0.5">${ws.day}</span>
              <span class="w-1.5 h-1.5 rounded-full bg-[#BABDB2] mt-1"></span>
            </div>
          `;
        }
      } else {
        return `
          <div class="flex flex-col items-center justify-center py-1 px-0.5 rounded-xl bg-transparent text-[#BABDB2] select-none" 
               title="Day ${ws.day}">
            <span class="text-[10px] uppercase font-medium">${wdName}</span>
            <span class="text-xs font-medium mt-0.5">${ws.day}</span>
            <span class="w-1 h-1 rounded-full bg-[#BABDB2]/40 mt-1"></span>
          </div>
        `;
      }
    }).join('');

    const completedRate = Math.round(((h.month_completed_count || 0) / daysInMonth) * 100);
    const resolvedIcon = _resolveHabitIcon(h);

    return `
      <div id="habitCard_${h.id}" class="p-4 sm:p-5 rounded-2xl bg-[#FFF9F6] border border-[#BABDB2] hover:border-[#6F7C6B] transition shadow-xs flex flex-col md:flex-row md:items-start justify-between gap-4 sm:gap-6">
        <!-- Habit Metadata & Details: Generous room for titles -->
        <div class="flex items-start gap-3.5 sm:gap-4 flex-1 min-w-0">
          <div class="w-10 h-10 sm:w-11 sm:h-11 rounded-2xl flex items-center justify-center bg-[#FCEEED] border border-[#BABDB2] text-[#D05D0A] shrink-0 mt-0.5">
            <i data-lucide="${resolvedIcon}" class="w-5 h-5"></i>
          </div>
          <div class="space-y-2 flex-1 min-w-0">
            <div class="flex items-start justify-between gap-2">
              <h4 onclick="editHabit(${h.id})" class="font-bold text-base sm:text-lg text-[#352116] hover:text-[#6F7C6B] cursor-pointer transition break-words leading-snug" title="Click to rename habit">${escapeHtml(h.name)}</h4>
              <div class="flex items-center gap-1 shrink-0 pt-0.5">
                <button onclick="editHabit(${h.id})" class="p-1 text-[#9BA59D] hover:text-[#6F7C6B] hover:bg-[#EEF1ED] rounded-lg transition cursor-pointer" title="Edit habit">
                  <i data-lucide="edit-3" class="w-3.5 h-3.5"></i>
                </button>
                <button onclick="deleteHabit(${h.id})" class="p-1 text-[#9BA59D] hover:text-[#D05D0A] hover:bg-[#FCEEED] rounded-lg transition cursor-pointer" title="Delete habit">
                  <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                </button>
              </div>
            </div>

            <!-- Streak & Record Badges -->
            <div class="flex items-center gap-2 flex-wrap">
              <span data-habit-streak="${h.id}" class="inline-flex items-center gap-1 text-xs font-bold text-[#D05D0A] bg-[#FCF0E3] px-2.5 py-0.5 rounded-full border border-[#BABDB2]">
                <i data-lucide="flame" class="w-3.5 h-3.5 fill-[#D05D0A]"></i> ${h.streak} day streak
              </span>
              <span data-habit-best="${h.id}" class="text-xs text-[#6F7C6B]">Best: ${h.best_streak} days</span>
            </div>

            <!-- Progress Bar -->
            <div class="space-y-1 pt-0.5 max-w-sm">
              <div class="flex items-center justify-between text-xs font-semibold text-[#6F7C6B]">
                <span class="flex items-center gap-1.5"><i data-lucide="calendar-check" class="w-3.5 h-3.5"></i> Progress: <strong data-habit-progress-count="${h.id}">${h.month_completed_count || 0} / ${daysInMonth}</strong> days</span>
                <span data-habit-progress-pct="${h.id}">${completedRate}%</span>
              </div>
              <div class="h-1.5 w-full bg-[#F2E4DC] rounded-full overflow-hidden border border-[#BABDB2]/60">
                <div data-habit-progress-bar="${h.id}" class="h-full bg-[#6F7C6B] rounded-full transition-all duration-300" style="width: ${completedRate}%;"></div>
              </div>
            </div>

            <!-- Quick Today Check-in Checkbox -->
            <div class="pt-0.5 flex items-center gap-2">
              ${renderUiverseCheckboxHtml({
                checked: Boolean(h.completed_today),
                onchange: `toggleHabitLogWithFeedback(event, ${h.id}, '${todayStr}')`,
                size: '1.2em',
                labelText: h.completed_today ? 'Done today' : 'Check in',
                wrapClass: `text-xs font-bold ${h.completed_today ? 'text-[#3E5247]' : 'text-[#6F7C6B]'}`
              })}
            </div>
          </div>
        </div>

        <!-- 7-Day Rolling Mini-Grid & Collapsible Monthly Calendar -->
        <div class="w-full md:w-[280px] lg:w-[300px] shrink-0 flex flex-col justify-between gap-2 self-start">
          <!-- Mini Grid Header -->
          <div class="flex items-center justify-between pb-0.5">
            <span class="text-[11px] font-bold text-[#3E5247] flex items-center gap-1">
              <i data-lucide="calendar" class="w-3.5 h-3.5 text-[#6F7C6B]"></i> Last 7 days
            </span>
            <button onclick="toggleHabitMonthView(${h.id})" class="inline-flex items-center gap-1 text-[11px] font-bold text-[#6F7C6B] hover:text-[#3E5247] bg-[#F2E4DC] hover:bg-[#BABDB2] px-2 py-0.5 rounded-lg border border-[#BABDB2] transition cursor-pointer">
              <span id="habitMonthToggleText_${h.id}">Month Grid</span>
              <i data-lucide="chevron-down" id="habitMonthChevron_${h.id}" class="w-3 h-3 transition-transform"></i>
            </button>
          </div>

          <!-- 7-Day Mini-Grid (Compact 1-row) -->
          <div class="grid grid-cols-7 gap-1 bg-[#FFF0E9] p-1.5 rounded-xl border border-[#BABDB2]">
            ${miniWeekStrip}
          </div>

          <!-- Expandable Full Month Calendar Grid (Hidden by default) -->
          <div id="habitMonthGrid_${h.id}" class="hidden bg-[#FFF0E9] p-2.5 rounded-xl border border-[#BABDB2] shadow-2xs space-y-1.5 mt-1">
            <div class="flex items-center justify-between text-[10px] font-bold text-[#3E5247] pb-1 border-b border-[#BABDB2]/60">
              <span>Full month ${data.month_label}</span>
              <span data-habit-month-summary="${h.id}" class="text-[#6F7C6B]">${h.month_completed_count || 0}/${daysInMonth} days</span>
            </div>
            <div class="grid grid-cols-7 gap-1 text-center text-[9px] font-bold text-[#6F7C6B] uppercase tracking-wider">
              <span>T2</span><span>T3</span><span>T4</span><span>T5</span><span>T6</span><span>T7</span><span>CN</span>
            </div>
            <div class="grid grid-cols-7 gap-1">
              ${paddingCells}
              ${daysCells}
            </div>
          </div>
        </div>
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

  const todoSec = document.getElementById('section-todos');
  const habView = document.getElementById('plannerHabitsView');
  if ((todoSec && todoSec.classList.contains('hidden')) || (habView && habView.classList.contains('hidden'))) {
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
    return `<button type="button" onclick="setHabitContribPeriod(${w})" class="px-2.5 py-1 rounded-md text-xs transition cursor-pointer ${active ? 'font-bold text-[#352116] bg-[#FFF9F6] shadow-2xs' : 'font-medium text-[#6F7C6B] hover:text-[#352116]'}">${lbl}</button>`;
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
    return `<button type="button" class="bui-contrib-cell${c.isFuture ? ' is-future' : ''}" data-tier="${tier}" data-tip="${safeTip}" aria-label="${safeTip}"></button>`;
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
  });
}

async function toggleHabitLog(habitId, date, opts = {}) {
  const isLocal = isLocalEnvironment();
  const habitObj = (lifeState.habits || []).find(h => h.id === habitId);
  const habitName = habitObj ? habitObj.name : '';

  try {
    const res = await fetch(`/api/habits/${habitId}/toggle?date=${date}`, { method: 'POST', credentials: 'same-origin' });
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

function stepJournalDate(delta) {
  const parts = lifeState.currentJournalDate.split('-');
  const d = new Date(parseInt(parts[0]), parseInt(parts[1]) - 1, parseInt(parts[2]));
  d.setDate(d.getDate() + delta);
  const nextDateStr = d.toISOString().split('T')[0];
  loadJournal(nextDateStr);
}

function jumpJournalToday() {
  const todayStr = getLocalTodayIso();
  loadJournal(todayStr);
}

async function loadJournal(date) {
  lifeState.currentJournalDate = date || new Date().toISOString().split('T')[0];
  const dateInput = document.getElementById('journalDateInput');
  if (dateInput) dateInput.value = lifeState.currentJournalDate;

  const saveStatus = document.getElementById('journalSaveStatus');
  if (saveStatus) saveStatus.textContent = '';

  if (typeof window.loadJournalActivityLogs === 'function') {
    window.loadJournalActivityLogs(lifeState.currentJournalDate);
  }

  try {
    const res = await fetch(`/api/journal?date=${lifeState.currentJournalDate}`);
    const data = await res.json();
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
      setJournalMood(entry.mood || 'good');
    } else {
      if (titleElem) titleElem.value = '';
      if (gratElem) gratElem.value = '';
      if (impElem) impElem.value = '';
      if (contentElem) contentElem.value = '';
      setJournalMood('good');
    }
  } catch (err) {
    console.error('loadJournal error:', err);
  }
}

function setJournalMood(mood) {
  lifeState.currentJournalMood = mood;
  const moods = ['great', 'good', 'neutral', 'tired', 'stressed'];
  moods.forEach(m => {
    const btn = document.getElementById(`moodBtn_${m}`);
    if (btn) {
      if (m === mood) {
        btn.classList.add('border-[#6F7C6B]', 'bg-[#EEF1ED]', 'scale-105', 'font-extrabold');
      } else {
        btn.classList.remove('border-[#6F7C6B]', 'bg-[#EEF1ED]', 'scale-105', 'font-extrabold');
      }
    }
  });
}

async function saveCurrentJournal() {
  const payload = {
    date: lifeState.currentJournalDate,
    title: document.getElementById('journalTitleInput')?.value.trim() || '',
    mood: lifeState.currentJournalMood,
    gratitude: document.getElementById('journalGratitudeInput')?.value.trim() || '',
    improvement: document.getElementById('journalImprovementInput')?.value.trim() || '',
    content: document.getElementById('journalContentInput')?.value.trim() || ''
  };

  try {
    const res = await fetch('/api/journal', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    if (!res.ok) throw new Error('Failed to save journal');
    showToast('Journal saved!', 'success');

    const saveStatus = document.getElementById('journalSaveStatus');
    if (saveStatus) {
      const now = new Date();
      saveStatus.textContent = `✓ Saved at ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
    }

    loadJournalHistory();

    const todayStr = getLocalTodayIso();
    if (lifeState.currentJournalDate === todayStr) {
      loadDashboard();
    }
    if (window.scheduleAutoSync) window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function loadJournalHistory() {
  try {
    const res = await fetch('/api/journal?limit=10');
    const data = await res.json();
    const container = document.getElementById('journalHistoryList');
    if (!container) return;

    const entries = data.entries || [];
    if (entries.length === 0) {
      container.innerHTML = '<p class="text-xs text-[#9BA59D] py-4 text-center">No entries yet</p>';
      return;
    }

    const moodIcons = {
      great: '😄 Great',
      good: '😊 Good',
      neutral: '😐 Okay',
      tired: '🥱 Tired',
      stressed: '😰 Stressed'
    };

    container.innerHTML = entries.map(e => `
      <div onclick="loadJournal('${e.date}')" class="p-3 rounded-2xl border ${e.date === lifeState.currentJournalDate ? 'border-[#6F7C6B] bg-[#EEF1ED]' : 'border-[#BABDB2] bg-[#FFF9F6]'} hover:border-[#6F7C6B] transition cursor-pointer shadow-2xs space-y-1">
        <div class="flex items-center justify-between text-xs">
          <span class="font-extrabold text-[#352116]">${formatDisplayDate(e.date)}</span>
          <span class="text-[10px] font-bold">${moodIcons[e.mood] || '😊'}</span>
        </div>
        <p class="font-semibold text-xs text-[#3E5247] truncate">${escapeHtml(e.title || 'Untitled')}</p>
        <p class="text-[11px] text-[#6F7C6B] line-clamp-2">${escapeHtml(e.content || e.gratitude || '')}</p>
      </div>
    `).join('');
  } catch (err) {
    console.error('loadJournalHistory error:', err);
  }
}

// =========================================================================
// SECTION 5: NOTES & SECOND BRAIN (AppFlowy & Vikunja)
// =========================================================================

async function loadNotes() {
  try {
    let url = `/api/notes?category=${encodeURIComponent(lifeState.notesCategory)}`;
    if (lifeState.notesSearch) url += `&q=${encodeURIComponent(lifeState.notesSearch)}`;
    const res = await fetch(url);
    if (!res.ok) throw new Error('Failed to load notes');
    lifeState.notes = await res.json();
    renderNotes();
  } catch (err) {
    console.error('loadNotes error:', err);
  }
}

function renderNotes() {
  const container = document.getElementById('notesGridContainer');
  if (!container) return;

  const badge = document.getElementById('sidebarNotebookBadge') || document.getElementById('sidebarNotesBadge');
  if (badge) badge.textContent = lifeState.notes.length;

  if (lifeState.notes.length === 0) {
    container.innerHTML = `
      <div class="col-span-full text-center py-16 text-[#9BA59D]">
        <i data-lucide="sticky-note" class="w-12 h-12 mx-auto mb-2 opacity-40"></i>
        <p class="font-bold text-sm text-[#6F7C6B]">No notes found</p>
        <p class="text-xs">Click "+ New Note" to capture your ideas!</p>
      </div>
    `;
    if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
    return;
  }

  container.innerHTML = lifeState.notes.map(n => `
    <div class="p-3.5 sm:p-4 rounded-2xl bg-[#FFF9F6] border ${n.is_pinned ? 'border-[#E7A366]' : 'border-[#BABDB2]'} hover:border-[#6F7C6B] transition shadow-xs flex flex-col justify-between space-y-2.5 sm:space-y-3 group">
      <div class="space-y-2">
        <div class="flex items-center justify-between">
          <span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#F2E4DC] text-[#3E5247] border border-[#BABDB2]">${escapeHtml(n.category)}</span>
          <div class="flex items-center gap-1">
            <button onclick="copyNoteContent(${n.id})" class="p-1.5 rounded-lg text-[#6F7C6B] hover:text-[#6F7C6B] hover:bg-[#EEF1ED] transition cursor-pointer" title="Copy content">
              <i data-lucide="copy" class="w-3.5 h-3.5"></i>
            </button>
            <button onclick="togglePinNote(${n.id})" class="p-1.5 rounded-lg text-[#6F7C6B] hover:text-[#E7A366] hover:bg-[#FCF0E3] transition cursor-pointer" title="${n.is_pinned ? 'Unpin' : 'Pin to top'}">
              <i data-lucide="pin" class="w-3.5 h-3.5 ${n.is_pinned ? 'fill-[#E7A366] text-[#E7A366]' : ''}"></i>
            </button>
            <button onclick="deleteNote(${n.id})" class="p-1.5 rounded-lg text-[#9BA59D] hover:text-[#D05D0A] hover:bg-[#FCEEED] transition md:opacity-0 md:group-hover:opacity-100 cursor-pointer" title="Delete note">
              <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
            </button>
          </div>
        </div>
        <h4 class="font-bold text-sm sm:text-base text-[#352116] tracking-tight hover:text-[#6F7C6B] cursor-pointer" onclick="openNoteModal(${n.id})">${escapeHtml(n.title)}</h4>
        <p class="text-xs text-[#6F7C6B] whitespace-pre-line line-clamp-3 leading-relaxed">${escapeHtml(n.content)}</p>
      </div>

      <div class="pt-2 border-t border-[#BABDB2]/40 flex items-center justify-between text-[11px] text-[#9BA59D]">
        <span>${formatDisplayDate(n.updated_at || n.created_at)}</span>
        <button onclick="openNoteModal(${n.id})" class="font-semibold text-[#6F7C6B] hover:text-[#3E5247] hover:underline cursor-pointer">Open note →</button>
      </div>
    </div>
  `).join('');
  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

function openNoteModal(noteId = null) {
  const modal = document.getElementById('noteModal');
  const idInput = document.getElementById('noteModalId');
  const header = document.getElementById('noteModalHeader');
  const title = document.getElementById('noteModalTitle');
  const cat = document.getElementById('noteModalCategory');
  const pinned = document.getElementById('noteModalIsPinned');
  const content = document.getElementById('noteModalContent');

  if (!modal) return;

  if (noteId) {
    const note = lifeState.notes.find(n => n.id === noteId);
    if (!note) return;
    if (idInput) idInput.value = note.id;
    if (header) header.textContent = 'Edit Note';
    if (title) title.value = note.title;
    if (cat) cat.value = note.category || 'Ý tưởng';
    if (pinned) pinned.checked = !!note.is_pinned;
    if (content) content.value = note.content || '';
  } else {
    if (idInput) idInput.value = '';
    if (header) header.textContent = 'New Note';
    if (title) title.value = '';
    if (cat) cat.value = 'Ý tưởng';
    if (pinned) pinned.checked = false;
    if (content) content.value = '';
  }

  openAnimatedModal('noteModal');
  setTimeout(() => title?.focus(), 80);
}

function closeNoteModal() {
  closeAnimatedModal('noteModal');
}

async function saveNoteModalAction() {
  const idInput = document.getElementById('noteModalId');
  const title = document.getElementById('noteModalTitle')?.value.trim();
  const category = document.getElementById('noteModalCategory')?.value || 'Ý tưởng';
  const is_pinned = document.getElementById('noteModalIsPinned')?.checked ? 1 : 0;
  const content = document.getElementById('noteModalContent')?.value.trim() || '';

  if (!title) {
    showToast('Please enter a note title!', 'error');
    return;
  }

  const isEdit = idInput && idInput.value;
  const payload = { title, category, is_pinned, content };

  try {
    let res;
    if (isEdit) {
      res = await fetch(`/api/notes/${idInput.value}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    } else {
      res = await fetch('/api/notes', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    }

    if (!res.ok) throw new Error('Failed to save note');
    closeNoteModal();
    showToast(isEdit ? 'Note updated!' : 'Note created!', 'success');
    loadNotes();
    loadDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function copyNoteContent(id) {
  const note = lifeState.notes.find(n => n.id === id);
  if (!note) return;
  const text = `${note.title}\n\n${note.content || ''}`;
  navigator.clipboard.writeText(text).then(() => {
    showToast('Note copied to clipboard!', 'success');
  }).catch(() => {
    showToast('Failed to copy to clipboard', 'error');
  });
}

async function quickAddNote() {
  openNoteModal();
}

async function editNotePrompt(id) {
  openNoteModal(id);
}

async function togglePinNote(id) {
  try {
    const res = await fetch(`/api/notes/${id}/pin`, { method: 'PATCH' });
    if (!res.ok) throw new Error('Failed to pin note');
    loadNotes();
    loadDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function deleteNote(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Note',
    message: 'Delete this note?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch(`/api/notes/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete note');
    showToast('Note deleted', 'success');
    loadNotes();
    loadDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function setNoteFilter(cat) {
  lifeState.notesCategory = cat;
  const cats = ['all', 'Ý tưởng', 'Công việc', 'Học tập', 'Tài chính'];
  cats.forEach(c => {
    const btn = document.getElementById(`noteFilterBtn_${c}`);
    if (btn) {
      if (c === cat) {
        btn.className = 'px-2.5 py-1 text-xs font-bold rounded-lg bg-[#3E5247] text-[#FFF9F6] shadow-2xs transition cursor-pointer';
      } else {
        btn.className = 'px-2.5 py-1 text-xs font-semibold text-[#6F7C6B] hover:text-[#352116] hover:bg-[#FFF9F6] transition cursor-pointer';
      }
    }
  });
  loadNotes();
}

function searchNotes(q) {
  lifeState.notesSearch = q.trim();
  loadNotes();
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

  const modeDurations = {
    focus: 25 * 60,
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
  showToast(`🎯 Focus started: "${title}"`, 'info');
}

function clearActivePomoTask() {
  lifeState.pomoActiveTodo = null;
  updatePomoUI();
}

function togglePomodoro() {
  if (lifeState.pomoIsRunning) {
    clearInterval(lifeState.pomoTimerId);
    lifeState.pomoIsRunning = false;
    updatePomoUI();
  } else {
    lifeState.pomoIsRunning = true;
    lifeState.pomoTimerId = setInterval(tickPomodoro, 1000);
    updatePomoUI();
  }
}

function resetPomodoro() {
  clearInterval(lifeState.pomoTimerId);
  lifeState.pomoIsRunning = false;
  const modeDurations = { focus: 25 * 60, short: 5 * 60, long: 15 * 60 };
  lifeState.pomoTimeLeft = modeDurations[lifeState.pomoMode] || 25 * 60;
  updatePomoUI();
}

async function tickPomodoro() {
  if (lifeState.pomoTimeLeft > 0) {
    lifeState.pomoTimeLeft--;
    updatePomoUI();
  } else {
    clearInterval(lifeState.pomoTimerId);
    lifeState.pomoIsRunning = false;
    playPomodoroChime();

    if (lifeState.pomoMode === 'focus') {
      lifeState.pomoSessions++;

      // If linked to an active task, automatically increment pomo count in DB!
      if (lifeState.pomoActiveTodo) {
        try {
          await fetch(`/api/todos/${lifeState.pomoActiveTodo.id}/pomodoro-done`, { method: 'POST' });
          showToast(`🎉 Completed 1 Pomodoro session for: "${lifeState.pomoActiveTodo.title}"! Take a 5-minute break!`, 'success');
          loadTodos();
          loadTodoStats();
          loadDashboard();
        } catch (e) {
          showToast('🎉 Completed 25-minute Pomodoro session! Take a 5-minute break!', 'success');
        }
      } else {
        showToast('🎉 Completed 25-minute Pomodoro session! Take a 5-minute break!', 'success');
      }

      setPomoMode('short');
    } else {
      showToast('⏰ Break time is over! Ready for the next focus session?', 'info');
      setPomoMode('focus');
    }

    updatePomoUI();
  }
}

function updatePomoUI() {
  const display = document.getElementById('pomoTimeDisplay');
  const icon = document.getElementById('pomoPlayIcon');
  const sessions = document.getElementById('pomoSessionCount');
  const banner = document.getElementById('pomoActiveTaskBanner');
  const activeTitle = document.getElementById('pomoActiveTaskTitle');
  const mobilePomoTime = document.getElementById('mobilePomoHeaderTime');
  const mobilePomoBtn = document.getElementById('mobilePomoHeaderBtn');

  const mins = Math.floor(lifeState.pomoTimeLeft / 60);
  const secs = lifeState.pomoTimeLeft % 60;
  const timeStr = `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;

  if (display) {
    display.textContent = timeStr;
  }

  if (mobilePomoTime) {
    mobilePomoTime.textContent = timeStr;
  }

  if (mobilePomoBtn) {
    if (lifeState.pomoIsRunning) {
      mobilePomoBtn.classList.add('bg-[#EEF1ED]', 'border-[#6F7C6B]', 'text-[#3E5247]');
    } else {
      mobilePomoBtn.classList.remove('bg-[#EEF1ED]', 'border-[#6F7C6B]', 'text-[#3E5247]');
    }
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

  if (banner && activeTitle) {
    if (lifeState.pomoActiveTodo) {
      activeTitle.textContent = lifeState.pomoActiveTodo.title;
      banner.classList.remove('hidden');
    } else {
      banner.classList.add('hidden');
    }
  }
}

function toggleMobilePomodoro() {
  togglePomo();
}

// Helper formatting functions
function formatDisplayDate(dateStr) {
  if (!dateStr) return '';
  const parts = dateStr.split(' ')[0].split('-');
  if (parts.length === 3) return `${parts[2]}/${parts[1]}/${parts[0]}`;
  return dateStr;
}

function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

// Mobile Connection & QR Code Modal
async function openMobileConnectModal() {
  const modal = document.getElementById('mobileConnectModal');
  if (!modal) return;
  openAnimatedModal('mobileConnectModal');

  try {
    const res = await fetch('/api/system/network-info');
    if (res.ok) {
      const data = await res.json();
      const input = document.getElementById('mobileConnectUrlInput');
      const img = document.getElementById('mobileQrImg');
      if (input) input.value = data.url;
      if (img) {
        img.src = `https://api.qrserver.com/v1/create-qr-code/?size=200x200&format=svg&data=${encodeURIComponent(data.url)}`;
      }
    }
  } catch (e) {
    console.error('Error fetching network info:', e);
  }
  if (window.lucide) lucide.createIcons({ root: document.getElementById(`section-${lifeState.currentTab || 'dashboard'}`) || document.body });
}

function closeMobileConnectModal() {
  closeAnimatedModal('mobileConnectModal');
}

function copyMobileUrl() {
  const input = document.getElementById('mobileConnectUrlInput');
  const btn = document.getElementById('mobileCopyBtn');
  if (!input) return;
  navigator.clipboard.writeText(input.value).then(() => {
    if (btn) {
      const oldText = btn.textContent;
      btn.textContent = 'Copied! ✓';
      btn.classList.add('bg-[#6F7C6B]');
      setTimeout(() => {
        btn.textContent = oldText;
        btn.classList.remove('bg-[#6F7C6B]');
      }, 2000);
    }
    showToast('Copied URL: ' + input.value, 'success');
  }).catch(() => {
    input.select();
    document.execCommand('copy');
    showToast('URL copied!', 'success');
  });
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
  if (initialTab && ['dashboard', 'finance', 'todos', 'english', 'habits', 'journal', 'notes', 'notebook'].includes(initialTab)) {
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

// =========================================================================
// HEADER SYNC ACTIONS: TẢI LÊN & TẢI VỀ (Mobile & Desktop)
// =========================================================================

// 1. Tải lên (Push to Cloud / Import Backup)
async function headerPushData() {
  const btn = document.getElementById('btnHeaderPush');
  const icon = document.getElementById('headerPushIcon');
  const isLocal = isLocalEnvironment();

  if (icon) icon.classList.add('animate-spin');
  if (btn) btn.disabled = true;

  try {
    if (isLocal) {
      showToast('Uploading data to Cloud...', 'info');
      const res = await fetch('/api/sync/push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})
      });
      let data = {};
      try {
        data = await res.json();
      } catch (_) {
        data = { detail: `HTTP ${res.status}: ${res.statusText || 'Server error'}` };
      }
      if (!res.ok) throw new Error(data.detail || 'Cloud upload failed');

      const badge = document.getElementById('syncLastTimeBadge');
      if (badge && data.last_synced) badge.textContent = `Synced: ${data.last_synced}`;

      showToast(data.message || '✅ Uploaded to Cloud!', 'success');
    } else {
      const proceed = await window.openConfirmDialog({
        title: 'Upload Backup',
        message: 'Upload a backup (.json) file to restore data?',
        confirmText: 'Choose File',
        danger: false
      });
      if (proceed) {
        const fileInput = document.getElementById('headerBackupFileInput');
        if (fileInput) fileInput.click();
      }
    }
  } catch (err) {
    showToast(`Error: ${err.message}`, 'error');
  } finally {
    if (icon) icon.classList.remove('animate-spin');
    if (btn) btn.disabled = false;
  }
}

// 2. Tải về (Pull from Cloud / Export Backup)
async function headerPullData() {
  const btn = document.getElementById('btnHeaderPull');
  const icon = document.getElementById('headerPullIcon');
  const isLocal = isLocalEnvironment();

  if (icon) icon.classList.add('animate-spin');
  if (btn) btn.disabled = true;

  try {
    if (isLocal) {
      showToast('Downloading data from Cloud...', 'info');
      const res = await fetch('/api/sync/pull', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})
      });
      let data = {};
      try {
        data = await res.json();
      } catch (_) {
        data = { detail: `HTTP ${res.status}: ${res.statusText || 'Server error'}` };
      }
      if (!res.ok) throw new Error(data.detail || 'Cloud download failed');

      const badge = document.getElementById('syncLastTimeBadge');
      if (badge && data.last_synced) badge.textContent = `Synced: ${data.last_synced}`;

      showToast(data.message || '✅ Downloaded from Cloud!', 'success');
      reloadActiveTabData(true);
    } else {
      showToast('Exporting backup file...', 'info');
      const res = await fetch('/api/sync/export-data');
      if (!res.ok) throw new Error('Failed to export data');
      const data = await res.json();

      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      const now = new Date();
      const dateStr = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
      a.href = url;
      a.download = `life_hub_backup_${dateStr}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);

      reloadActiveTabData(true);
      showToast('✅ Backup exported!', 'success');
    }
  } catch (err) {
    showToast(`Error: ${err.message}`, 'error');
  } finally {
    if (icon) icon.classList.remove('animate-spin');
    if (btn) btn.disabled = false;
  }
}

// 3. Handle upload of backup JSON file
async function handleHeaderBackupUpload(event) {
  const file = event.target.files?.[0];
  if (!file) return;

  const btn = document.getElementById('btnHeaderPush');
  const icon = document.getElementById('headerPushIcon');
  if (icon) icon.classList.add('animate-spin');
  if (btn) btn.disabled = true;

  try {
    showToast('Reading and importing backup file...', 'info');
    const text = await file.text();
    const payload = JSON.parse(text);

    const res = await fetch('/api/sync/import-data', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });

    let data = {};
    try {
      data = await res.json();
    } catch (_) {
      data = { detail: `HTTP ${res.status}: ${res.statusText || 'Import error'}` };
    }
    if (!res.ok) throw new Error(data.detail || 'Import failed');

    showToast('✅ Backup imported!', 'success');
    reloadActiveTabData(true);
  } catch (err) {
    showToast(`Import error: ${err.message}`, 'error');
  } finally {
    if (icon) icon.classList.remove('animate-spin');
    if (btn) btn.disabled = false;
    event.target.value = '';
  }
}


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
  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = `custom-dropdown-trigger ${isFullWidth ? 'w-full' : ''}`;
  
  const labelSpan = document.createElement('span');
  labelSpan.className = 'custom-dropdown-label flex items-center gap-1.5 truncate text-left';
  
  const chevron = document.createElement('span');
  chevron.className = 'shrink-0 text-[#9BA59D] transition-transform duration-200 pointer-events-none';
  chevron.innerHTML = `<svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>`;

  trigger.appendChild(labelSpan);
  trigger.appendChild(chevron);

  // Popup Menu
  const menu = document.createElement('div');
  menu.className = 'custom-dropdown-menu hidden';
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
      const isSelected = opt.value === selectedVal || (!selectedVal && opt === options[0]);
      if (isSelected) {
        item.classList.add('selected');
        selectedOpt = opt;
      }

      const formattedHtml = getOptionFormattedHtml(opt);
      item.innerHTML = `<span>${formattedHtml}</span>${isSelected ? '<span class="text-xs text-[#6F7C6B] font-bold">✓</span>' : ''}`;

      item.addEventListener('click', (e) => {
        e.stopPropagation();
        selectEl.value = opt.value;
        labelSpan.innerHTML = formattedHtml;
        closeAllCustomDropdowns();
        selectEl.dispatchEvent(new Event('change', { bubbles: true }));
        if (typeof selectEl.onchange === 'function') {
          selectEl.onchange();
        }
        renderOptions();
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

  trigger.addEventListener('click', (e) => {
    e.stopPropagation();
    const isHidden = menu.classList.contains('hidden');
    closeAllCustomDropdowns();
    if (isHidden) {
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
      chevron.style.transform = 'rotate(180deg)';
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
    const listEl = document.getElementById('subListContainer');
    if (listEl && typeof window.renderErrorRetry === 'function') {
      window.renderErrorRetry(listEl, 'Could not load subscriptions.', loadSubscriptions);
    }
  }
}

function setSubFilter(f) {
  subState.filter = f;
  ['all', 'active', 'expiring', 'paused'].forEach(key => {
    const btn = document.getElementById(`subFilter_${key}`);
    if (btn) {
      btn.className = key === f
        ? 'px-3 py-1.5 rounded-xl text-xs font-bold bg-[#3E5247] text-[#FFF9F6] cursor-pointer'
        : 'px-3 py-1.5 rounded-xl text-xs font-semibold bg-[#FFF9F6] text-[#6F7C6B] border border-[#BABDB2] cursor-pointer';
    }
  });
  renderSubscriptions();
}

function renderSubscriptions() {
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
    grid.innerHTML = `
      <div class="col-span-full bg-[#FFF9F6] rounded-2xl border border-dashed border-[#BABDB2] p-8 text-center space-y-2">
        <p class="text-sm font-bold text-[#352116]">No subscriptions yet</p>
        <p class="text-xs text-[#6F7C6B]">Click "+ Add Subscription" to track your recurring plans, amounts, and renewal dates.</p>
      </div>
    `;
    return;
  }

  const cycleLabel = { monthly: 'Monthly', yearly: 'Yearly', quarterly: 'Quarterly', weekly: 'Weekly' };

  grid.innerHTML = filtered.map(s => {
    const isPaused = s.status === 'paused';
    let barColor = 'bg-[#3E5247]';
    let badgeClass = 'bg-[#EEF1ED] text-[#3E5247] border-[#CFD5CE]';
    let daysText = `${s.daysLeft} days left`;

    if (isPaused) {
      barColor = 'bg-[#9BA59D]';
      badgeClass = 'bg-[#F2E4DC] text-[#6F7C6B] border-[#BABDB2]';
      daysText = 'Paused';
    } else if (s.daysLeft < 0) {
      barColor = 'bg-[#D05D0A]';
      badgeClass = 'bg-[#FCEEED] text-[#D05D0A] border-[#F7D9C4]';
      daysText = `Expired ${Math.abs(s.daysLeft)}d ago`;
    } else if (s.daysLeft === 0) {
      barColor = 'bg-[#D05D0A]';
      badgeClass = 'bg-[#FCEEED] text-[#D05D0A] border-[#F7D9C4]';
      daysText = 'Due today';
    } else if (s.daysLeft <= 5) {
      barColor = 'bg-[#D05D0A]';
      badgeClass = 'bg-[#FCF0E3] text-[#D05D0A] border-[#E7A366]';
    } else if (s.daysLeft <= 10) {
      barColor = 'bg-[#E7A366]';
      badgeClass = 'bg-[#FCF0E3] text-[#9E4405] border-[#E7A366]';
    }

    const renewals = Array.isArray(s.renewals) ? s.renewals : [];
    const historyHtml = renewals.length
      ? `<div class="space-y-1 max-h-24 overflow-y-auto pr-0.5">
          ${renewals.map(r => `
            <div class="flex items-center justify-between text-[11px] px-2 py-1 rounded-lg bg-[#FFF0E9]/70 text-[#352116]">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="font-semibold tabular-nums">${_formatSubDate(r.renewed_date)}</span>
                ${r.source === 'sepay_confirmed' ? '<span class="px-1.5 py-0.2 rounded bg-[#EEF1ED] text-[#3E5247] text-[9px] font-bold">MB</span>' : ''}
                ${r.note ? `<span class="text-[#6F7C6B] truncate max-w-[120px]" title="${escapeHtml(r.note)}">${escapeHtml(r.note)}</span>` : ''}
              </div>
              <div class="flex items-center gap-1.5 shrink-0">
                <span class="font-bold tabular-nums">${formatVND(r.amount)}</span>
                <button type="button" onclick="deleteSubscriptionRenewal(${r.id})" class="text-[#9BA59D] hover:text-[#D05D0A] font-bold cursor-pointer px-1" title="Delete renewal record">&times;</button>
              </div>
            </div>
          `).join('')}
        </div>`
      : `<div class="text-[10px] text-[#9BA59D]">No renewal history yet</div>`;

    return `
      <div class="bg-[#FFF9F6] rounded-2xl border border-[#BABDB2] p-4 sm:p-5 shadow-2xs space-y-3">
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <div class="flex items-center gap-2 flex-wrap">
              <h4 class="text-sm font-extrabold text-[#352116] truncate">${escapeHtml(s.name)}</h4>
              <span class="px-2 py-0.5 rounded-full bg-[#FFF0E9] border border-[#BABDB2] text-[10px] font-bold text-[#6F7C6B]">${cycleLabel[s.billing_cycle] || s.billing_cycle}</span>
            </div>
            ${s.notes ? `<p class="text-[11px] text-[#6F7C6B] mt-0.5 truncate">${escapeHtml(s.notes)}</p>` : ''}
          </div>
          <div class="text-right shrink-0">
            <div class="text-base font-black text-[#352116] tabular-nums">${formatVND(s.amount)}</div>
            <span class="inline-block mt-0.5 px-2 py-0.5 rounded-full border text-[10px] font-bold ${badgeClass}">${daysText}</span>
          </div>
        </div>

        <div class="space-y-1.5">
          <div class="w-full h-2.5 rounded-full bg-[#F2E4DC] overflow-hidden">
            <div class="h-full rounded-full transition-all duration-500 ${barColor}" style="width: ${s.pct}%"></div>
          </div>
          <div class="flex items-center justify-between text-[11px] font-semibold text-[#6F7C6B] tabular-nums">
            <span>Start: ${_formatSubDate(s.start_date)}</span>
            <span>${s.pct}% elapsed</span>
            <span>End: ${_formatSubDate(s.end_date)}</span>
          </div>
        </div>

        <div class="pt-1.5 border-t border-[#BABDB2]/40 space-y-1">
          <div class="text-[10px] font-bold text-[#6F7C6B] uppercase tracking-wider">Renewal History (${renewals.length})</div>
          ${historyHtml}
        </div>

        <div class="flex items-center justify-end gap-1.5 pt-1 border-t border-[#BABDB2]/50">
          <button type="button" onclick="openRenewSubscriptionModal(${s.id})" class="px-2.5 py-1 rounded-lg bg-[#EEF1ED] hover:bg-[#3E5247] hover:text-[#FFF9F6] text-[#3E5247] text-[11px] font-bold transition cursor-pointer" title="Renew for next cycle">↻ Renew</button>
          <button type="button" onclick="openSubscriptionModal(${s.id})" class="px-2.5 py-1 rounded-lg bg-[#FFF0E9] hover:bg-[#F2E4DC] text-[#352116] text-[11px] font-bold transition cursor-pointer">Edit</button>
          <button type="button" onclick="deleteSubscription(${s.id})" class="px-2.5 py-1 rounded-lg text-[#6F7C6B] hover:text-[#D05D0A] hover:bg-[#FCEEED] text-[11px] font-bold transition cursor-pointer">Delete</button>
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

async function saveSubscription(event) {
  event.preventDefault();
  const id = document.getElementById('subIdInput').value.trim();
  const payload = {
    name: document.getElementById('subNameInput').value.trim(),
    amount: Number(document.getElementById('subAmountInput').value || 0),
    billing_cycle: document.getElementById('subCycleInput').value,
    start_date: document.getElementById('subStartInput').value,
    end_date: document.getElementById('subEndInput').value,
    status: document.getElementById('subStatusInput').value,
    notes: document.getElementById('subNotesInput').value.trim(),
    category: 'Bills & Utilities',
  };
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
  } catch (err) {
    showToast(err.message, 'error');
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

async function submitRenewSubscription(event) {
  event.preventDefault();
  const id = document.getElementById('subRenewIdInput')?.value;
  if (!id) return;
  const payload = {
    renewed_date: document.getElementById('subRenewDateInput')?.value,
    amount: Number(document.getElementById('subRenewAmountInput')?.value || 0),
    note: (document.getElementById('subRenewNoteInput')?.value || '').trim(),
  };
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
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function deleteSubscriptionRenewal(renewalId) {
  try {
    const res = await fetch(`/api/subscriptions/renewals/${renewalId}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete renewal record');
    showToast('Renewal record deleted', 'success');
    await loadSubscriptions();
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
