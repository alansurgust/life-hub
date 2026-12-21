
/**
 * Finance - Client-side Application Logic v2.0
 * Features:
 * - Interactive Daily Calendar + Single Transaction Table
 * - SePay 2-Layer Sync + User Rules + PIN Security
 */

// Global State
let state = {
  selectedMonth: null, // Auto-selects latest uploaded month on load
  selectedDate: null, // YYYY-MM-DD when clicking a calendar day, or null for whole month
  dailyStats: {},
  availableMonths: [],
  selectedCategory: 'all',
  selectedType: 'all',
  searchQuery: '',
  columnSearchQuery: '',
  viewMode: 'table', // Single table + calendar layout
  currentPage: 1,
  pageSize: 25,
  totalTransactions: 0,
  sortBy: 'date',
  sortDir: 'desc',
  lastItems: [],
  categories: [],
  selectedFile: null,
  activeChartTab: 'weekly',
  financeChartsPending: false,
  financeLoaded: false,
  financeBootPromise: null,
  columnsData: {
    categorized: [],
    unclassified: [],
    other: [],
    stats: {}
  }
};

// Shared local YYYY-MM-DD helpers (prevents UTC midnight-06:59 VN off-by-one)
window.formatLocalDateIso = function (d) {
  const dt = d instanceof Date ? d : new Date();
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
};
window.getLocalTodayIso = function () {
  return window.formatLocalDateIso(new Date());
};

// Shared API fetch wrapper: handles 401 session-expiry and !res.ok error parsing
window.apiFetch = async function (url, opts = {}) {
  const res = await fetch(url, { credentials: 'same-origin', ...opts });
  if (res.status === 401 && typeof checkPinAuth === 'function') {
    checkPinAuth();
  }
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errBody = await res.clone().json();
      if (errBody && errBody.detail) detail = String(errBody.detail);
    } catch (_) {}
    throw new Error(detail);
  }
  return res;
};

// Chart.js Instances
let charts = {
  pie: null,
  weekly: null,
  monthly: null
};
const _chartControllers = { weekly: null, monthly: null, pie: null };
const _chartSeq = { weekly: 0, monthly: 0, pie: 0 };

// Shared Chart.js Theme Tokens for Soft UI Light & Studio Dark Mode
window.getChartThemeTokens = function () {
  const isDark = document.documentElement.classList.contains('warm-dark');
  if (isDark) {
    return {
      isDark: true,
      text: '#F4F5F3',
      muted: '#9CA39E',
      subtle: '#6E7470',
      grid: 'rgba(244, 245, 243, 0.08)',
      gridAlpha: 'rgba(244, 245, 243, 0.08)',
      border: 'rgba(244, 245, 243, 0.14)',
      surface: '#181B19',
      tooltipBg: '#222624',
      tooltipTitle: '#F4F5F3',
      tooltipBody: '#E4E7E4',
      tooltipBorder: 'rgba(244, 245, 243, 0.12)',
      doughnutBorder: '#181B19',
      avgPillBg: '#222624',
      accentPrimary: '#639278',
      accentSecondary: '#E07D5A',
      accentCobalt: '#6BA3D6',
      accentWarm: '#E07D5A',
      accentMuted: '#6E7470',
      emptyBar: 'rgba(244, 245, 243, 0.08)',
      catMint: '#639278',
      catCoral: '#E07D5A',
      catBlue: '#6BA3D6',
      catAmber: '#D8A85B',
      catLavender: '#9C8ED9',
      catOlive: '#89A86C',
      catRose: '#C97E99',
      catTeal: '#5CA8AE'
    };
  window.state = state;
  }
  return {
    isDark: false,
    text: '#111312',
    muted: '#6E726E',
    subtle: '#9BA09B',
    grid: 'rgba(17, 19, 18, 0.06)',
    gridAlpha: 'rgba(17, 19, 18, 0.06)',
    border: 'rgba(17, 19, 18, 0.12)',
    surface: '#FFFFFF',
    tooltipBg: '#121413',
    tooltipTitle: '#FFFFFF',
    tooltipBody: '#E4E7E4',
    tooltipBorder: 'rgba(244, 245, 243, 0.1)',
    doughnutBorder: '#FFFFFF',
    avgPillBg: '#FFFFFF',
    accentPrimary: '#526F5D',
    accentSecondary: '#C25E3A',
    accentCobalt: '#3B6B9B',
    accentWarm: '#C25E3A',
    accentMuted: '#9BA09B',
    emptyBar: 'rgba(17, 19, 18, 0.07)',
    catMint: '#526F5D',
    catCoral: '#C25E3A',
    catBlue: '#3B6B9B',
    catAmber: '#B07D35',
    catLavender: '#6D5BA3',
    catOlive: '#5C7346',
    catRose: '#9B536D',
    catTeal: '#2E7A80'
  };
  window.state = state;
};

// Video-Matched Distinct 8-Hue Category Color Mapping
window.getCategorySoftColor = function (categoryName, idx = 0) {
  const isDark = document.documentElement.classList.contains('warm-dark');
  const lightSteps = ['#526F5D', '#B07D35', '#3B6B9B', '#C25E3A', '#6D5BA3', '#9B536D', '#2E7A80', '#5C7346', '#1E4E68'];
  const darkSteps  = ['#639278', '#D8A85B', '#6BA3D6', '#E07D5A', '#9C8ED9', '#C97E99', '#5CA8AE', '#89A86C', '#4A8DA8'];
  const mapLight = {
    'Health': '#526F5D',
    'Food': '#B07D35',
    'Bills & Utilities': '#3B6B9B',
    'Shopping': '#C25E3A',
    'Beverage': '#9B536D',
    'Transport': '#2E7A80',
    'Invest & Savings': '#5C7346',
    'Entertainment': '#6D5BA3',
    'Robotics': '#1E4E68',
    'Salary & Income': '#2D6A4F',
    'Other': '#6E726E',
    'Refund / Excluded': '#9CA39E'
  };
  window.state = state;
  const mapDark = {
    'Health': '#639278',
    'Food': '#D8A85B',
    'Bills & Utilities': '#6BA3D6',
    'Shopping': '#E07D5A',
    'Beverage': '#C97E99',
    'Transport': '#5CA8AE',
    'Invest & Savings': '#89A86C',
    'Entertainment': '#9C8ED9',
    'Robotics': '#4A8DA8',
    'Salary & Income': '#639278',
    'Other': '#9CA39E',
    'Refund / Excluded': '#6E7470'
  };
  window.state = state;
  const map = isDark ? mapDark : mapLight;
  if (categoryName && map[categoryName]) return map[categoryName];
  const steps = isDark ? darkSteps : lightSteps;
  return steps[Math.abs(idx) % steps.length];
};

window.applyThemeToChart = function (chart, opts = {}) {
  if (!chart || !chart.options) return;
  const t = window.getChartThemeTokens();
  const scales = chart.options.scales || {};
  if (scales.x) {
    if (scales.x.ticks) scales.x.ticks.color = t.muted;
    if (scales.x.border && scales.x.border.color) scales.x.border.color = t.border;
  }
  if (scales.y) {
    if (scales.y.ticks) scales.y.ticks.color = opts.subtleY ? t.subtle : t.muted;
    if (scales.y.grid && scales.y.grid.color) {
      scales.y.grid.color = opts.alphaGrid ? t.gridAlpha : t.grid;
    }
  }
  const plugins = chart.options.plugins || {};
  if (plugins.legend && plugins.legend.labels) {
    plugins.legend.labels.color = opts.legendMuted ? t.muted : t.text;
  }
  if (plugins.tooltip) {
    plugins.tooltip.backgroundColor = t.tooltipBg;
    plugins.tooltip.titleColor = t.tooltipTitle;
    plugins.tooltip.bodyColor = t.tooltipBody;
    plugins.tooltip.borderColor = t.tooltipBorder;
  }
  if (chart.config && (chart.config.type === 'doughnut' || chart.config.type === 'pie')) {
    (chart.data.datasets || []).forEach(ds => {
      ds.borderColor = t.doughnutBorder;
    });
  }
  if (opts.pointSurface && chart.data && Array.isArray(chart.data.datasets)) {
    chart.data.datasets.forEach(ds => {
      if (ds.pointBackgroundColor) ds.pointBackgroundColor = t.surface;
      if (ds.pointHoverBorderColor) ds.pointHoverBorderColor = t.surface;
    });
  }
  if (chart.config && chart.config.type === 'bar' && chart.data && Array.isArray(chart.data.datasets)) {
    chart.data.datasets.forEach((ds) => {
      const lbl = String(ds.label || '').toLowerCase();
      if (lbl.includes('expense') || lbl.includes('chi')) {
        ds.backgroundColor = t.isDark ? '#E07D5A' : '#C25E3A';
      } else if (lbl.includes('income') || lbl.includes('thu')) {
        ds.backgroundColor = t.isDark ? '#639278' : '#526F5D';
      }
    });
  }
  chart.update('none');
};

window.addEventListener('lh:themechange', () => {
  if (typeof renderCategoryPieChart === 'function') {
    const sec = document.getElementById('section-finance');
    if (!sec || !sec.classList.contains('hidden')) renderCategoryPieChart();
  }
  if (charts.weekly) window.applyThemeToChart(charts.weekly);
  if (charts.monthly) window.applyThemeToChart(charts.monthly);
});

// ----------------- UTILITY FUNCTIONS -----------------

const CATEGORY_DISPLAY_MAP = {
  'Ăn uống': 'Food',
  'Food & Dining': 'Food',
  'Mua sắm': 'Shopping',
  'Di chuyển': 'Transport',
  'Hóa đơn & Tiện ích': 'Bills & Utilities',
  'Nhà ở & Sinh hoạt': 'Other',
  'Housing': 'Other',
  'Sức khỏe & Y tế': 'Health',
  'Health & Medical': 'Health',
  'Giáo dục & Học tập': 'Other',
  'Education': 'Other',
  'Giải trí & Du lịch': 'Entertainment',
  'Gia đình & Cá nhân': 'Other',
  'Family & Personal': 'Other',
  'Đầu tư & Tiết kiệm': 'Invest & Savings',
  'Lương & Thu nhập': 'Salary & Income',
  'Thưởng & Hoa hồng': 'Salary & Income',
  'Bonus & Commission': 'Salary & Income',
  'Thu nhập khác': 'Other',
  'Other Income': 'Other',
  'Chuyển khoản nội bộ': 'Other',
  'Internal Transfer': 'Other',
  'Khác': 'Other',
  'Chưa phân loại': 'Other',
  'Uncategorized': 'Other',
};

function displayCategoryName(name) {
  return CATEGORY_DISPLAY_MAP[name] || name || 'Uncategorized';
}

function formatMoney(val) {
  if (val === null || val === undefined || isNaN(val)) return '0';
  return Math.round(Number(val)).toLocaleString('vi-VN');
}

function formatCurrency(val) {
  return `${formatMoney(val)} ₫`;
}

function formatDate(isoStr) {
  if (!isoStr) return '';
  const parts = isoStr.split('-');
  if (parts.length === 3) {
    return `${parts[2]}/${parts[1]}/${parts[0]}`;
  }
  return isoStr;
}

function escapeHtml(text) {
  if (text === null || text === undefined) return '';
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}
window.escapeHtml = escapeHtml;

function showToast(message, type = 'info') {
  if (typeof window.__scShowToast === 'function') {
    window.__scShowToast(message, type);
    return;
  }
  const container = document.getElementById('toastContainer');
  if (!container) return;

  const toast = document.createElement('div');
  let bgClass = 'bg-[#352116] text-[#FFF9F6] border border-[#2F4037] shadow-lg';
  let iconName = 'info';

  if (type === 'success') {
    bgClass = 'bg-[#6F7C6B] text-[#FFF9F6] border border-[#3E5247] shadow-lg';
    iconName = 'check-circle-2';
  } else if (type === 'error') {
    bgClass = 'bg-[#D05D0A] text-[#FFF9F6] border border-[#B34E06] shadow-lg';
    iconName = 'alert-triangle';
  }

  toast.className = `pointer-events-auto flex items-center gap-2.5 px-4 py-3 rounded-2xl text-xs font-semibold ${bgClass} toast-enter transition duration-300`;
  const iconEl = document.createElement('i');
  iconEl.setAttribute('data-lucide', iconName);
  iconEl.className = 'w-4 h-4 shrink-0';
  const msgEl = document.createElement('span');
  msgEl.textContent = String(message ?? '');
  toast.appendChild(iconEl);
  toast.appendChild(msgEl);
  container.appendChild(toast);
  if (window.lucide) lucide.createIcons({ root: toast });

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateY(10px)';
    setTimeout(() => toast.remove(), 300);
  }, 3500);
}

// ----------------- INITIALIZATION -----------------

document.addEventListener('DOMContentLoaded', async () => {
  if (window.lucide) lucide.createIcons({ root: document.body });

  // Unified Modal Accessibility, Escape & Backdrop Manager (all 11 modals)
  const ALL_APP_MODAL_IDS = [
    'todoModal', 'habitModal', 'noteModal', 'mobileConnectModal', 'uploadModal',
    'settingsModal', 'addTransactionModal',
    'englishSessionModal', 'englishVocabModal', 'subscriptionModal',
    'subRenewModal', 'calendarEventModal', 'aiMemoryModal', 'hustCourseModal'
  ];
  const _modalFocusStack = new Map();

  const _trapModalTab = (e) => {
    if (e.key !== 'Tab') return;
    const openId = ALL_APP_MODAL_IDS.find((id) => {
      const m = document.getElementById(id);
      return m && !m.classList.contains('hidden');
    });
    if (!openId) return;
    const modal = document.getElementById(openId);
    const focusables = Array.from(modal.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])'))
      .filter((el) => el.offsetParent !== null);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };
  window.state = state;
  document.addEventListener('keydown', _trapModalTab);

  window.openAppModal = function (id) {
    const el = document.getElementById(id);
    if (!el) return;
    _modalFocusStack.set(id, document.activeElement);
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-modal', 'true');
    if (typeof openAnimatedModal === 'function') {
      openAnimatedModal(id);
    } else {
      el.classList.remove('hidden');
      el.classList.add('modal-visible');
    }
    if (typeof window.syncAllCustomSelects === 'function') window.syncAllCustomSelects();
    if (window.lucide) lucide.createIcons({ root: el });
    setTimeout(() => {
      const firstInput = el.querySelector('input:not([type="hidden"]):not([disabled]),select:not([disabled]),textarea:not([disabled]),button:not([disabled])');
      if (firstInput && typeof firstInput.focus === 'function') firstInput.focus();
    }, 30);
  };
  window.state = state;

  window.closeAppModal = function (id) {
    const el = document.getElementById(id);
    if (!el) return;
    if (el.classList.contains('hidden') && !el.classList.contains('modal-visible')) return;
    if (typeof closeAnimatedModal === 'function') {
      closeAnimatedModal(id);
    } else {
      el.classList.remove('modal-visible');
      el.classList.add('hidden');
    }
    const prev = _modalFocusStack.get(id);
    _modalFocusStack.delete(id);
    if (prev && typeof prev.focus === 'function' && document.contains(prev)) {
      setTimeout(() => { try { prev.focus(); } catch (_) {} }, 50);
    }
  };
  window.state = state;

  ALL_APP_MODAL_IDS.forEach((id) => {
    const modal = document.getElementById(id);
    if (!modal || modal.dataset.backdropBound) return;
    modal.dataset.backdropBound = '1';
    modal.addEventListener('click', (e) => {
      if (e.target === modal) window.closeAppModal(id);
    });
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    const dynamicOverlay = document.getElementById('lhDynamicDialogOverlay');
    if (dynamicOverlay) {
      dynamicOverlay.dispatchEvent(new CustomEvent('lh:cancel'));
      return;
    }
    const txInspector = document.getElementById('txInspectorModal');
    if (txInspector) {
      closeTransactionInspector();
      return;
    }
    // Defer to shadcn_ui's Escape handler when available so a single Escape never closes two stacked overlays
    if (typeof window.closeCommandPalette === 'function' || typeof window.closeMobileMoreSheet === 'function') {
      return;
    }
    for (let i = ALL_APP_MODAL_IDS.length - 1; i >= 0; i--) {
      const id = ALL_APP_MODAL_IDS[i];
      const el = document.getElementById(id);
      if (el && !el.classList.contains('hidden')) {
        window.closeAppModal(id);
        return;
      }
    }
  });

  // Shared iPad / Dark-Mode-friendly Confirm & Form Dialog Helpers
  window.openConfirmDialog = function (opts) {
    const cfg = typeof opts === 'string' ? { message: opts } : (opts || {});
    const title = cfg.title || 'Confirm Action';
    const message = cfg.message || 'Are you sure?';
    const confirmText = cfg.confirmText || 'Confirm';
    const cancelText = cfg.cancelText || 'Cancel';
    const danger = cfg.danger !== false;

    return new Promise((resolve) => {
      const existing = document.getElementById('lhDynamicDialogOverlay');
      if (existing) existing.remove();
      const prevFocus = document.activeElement;

      const overlay = document.createElement('div');
      overlay.id = 'lhDynamicDialogOverlay';
      overlay.setAttribute('role', 'dialog');
      overlay.setAttribute('aria-modal', 'true');
      overlay.className = 'fixed inset-0 z-[100] flex items-end sm:items-center justify-center bg-black/45 backdrop-blur-xs p-0 sm:p-4 modal-overlay-animate';

      const underlying = Array.from(document.querySelectorAll('.modal-overlay-animate.modal-visible'));
      underlying.forEach((m) => m.classList.add('modal-backdrop-dimmed'));

      const card = document.createElement('div');
      card.className = 'w-full sm:max-w-sm bg-[#FFF9F6] border border-[#BABDB2] rounded-t-3xl sm:rounded-2xl p-5 sm:p-6 shadow-2xl space-y-4 modal-dialog-content modal-content-animate';

      const h3 = document.createElement('h3');
      h3.className = 'text-base font-extrabold text-[#352116]';
      h3.textContent = title;

      const p = document.createElement('p');
      p.className = 'text-xs text-[#6F7C6B] leading-relaxed';
      p.textContent = message;

      const actions = document.createElement('div');
      actions.className = 'flex justify-end gap-2 pt-2';

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'px-4 py-2 rounded-xl bg-[#F2E4DC] hover:bg-[#E7D6CC] text-[#352116] text-xs font-bold cursor-pointer transition';
      cancelBtn.textContent = cancelText;

      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = danger
        ? 'px-4 py-2 rounded-xl bg-[#D05D0A] hover:bg-[#B34E06] text-[#FFF9F6] text-xs font-bold cursor-pointer transition'
        : 'px-4 py-2 rounded-xl bg-[#3E5247] hover:bg-[#2F4037] text-[#FFF9F6] text-xs font-bold cursor-pointer transition';
      okBtn.textContent = confirmText;

      actions.appendChild(cancelBtn);
      actions.appendChild(okBtn);
      card.appendChild(h3);
      card.appendChild(p);
      card.appendChild(actions);
      overlay.appendChild(card);
      document.body.appendChild(overlay);
      requestAnimationFrame(() => overlay.classList.add('modal-visible'));

      const finish = (val) => {
        underlying.forEach((m) => m.classList.remove('modal-backdrop-dimmed'));
        overlay.classList.remove('modal-visible');
        setTimeout(() => overlay.remove(), 180);
        if (prevFocus && typeof prevFocus.focus === 'function' && document.contains(prevFocus)) {
          try { prevFocus.focus(); } catch (_) {}
        }
        resolve(val);
      };
  window.state = state;

      cancelBtn.addEventListener('click', () => finish(false));
      okBtn.addEventListener('click', () => finish(true));
      overlay.addEventListener('click', (e) => { if (e.target === overlay) finish(false); });
      overlay.addEventListener('lh:cancel', () => finish(false));
      setTimeout(() => okBtn.focus(), 30);
    });
  };
  window.state = state;

  window.openFormModal = function (opts = {}) {
    const title = opts.title || 'Enter Details';
    const subtitle = opts.subtitle || '';
    const submitText = opts.submitText || 'Save';
    const cancelText = opts.cancelText || 'Cancel';
    const fields = Array.isArray(opts.fields) ? opts.fields : [];

    return new Promise((resolve) => {
      const existing = document.getElementById('lhDynamicDialogOverlay');
      if (existing) existing.remove();
      const prevFocus = document.activeElement;

      const overlay = document.createElement('div');
      overlay.id = 'lhDynamicDialogOverlay';
      overlay.setAttribute('role', 'dialog');
      overlay.setAttribute('aria-modal', 'true');
      overlay.className = 'fixed inset-0 z-[100] flex items-end sm:items-center justify-center bg-black/45 backdrop-blur-xs p-0 sm:p-4 modal-overlay-animate';

      const underlying = Array.from(document.querySelectorAll('.modal-overlay-animate.modal-visible'));
      underlying.forEach((m) => m.classList.add('modal-backdrop-dimmed'));

      const card = document.createElement('div');
      card.className = 'w-full sm:max-w-md bg-[#FFF9F6] border border-[#BABDB2] rounded-t-3xl sm:rounded-2xl p-5 sm:p-6 shadow-2xl space-y-4 modal-dialog-content modal-content-animate';

      const header = document.createElement('div');
      const h3 = document.createElement('h3');
      h3.className = 'text-base font-extrabold text-[#352116]';
      h3.textContent = title;
      header.appendChild(h3);
      if (subtitle) {
        const sub = document.createElement('p');
        sub.className = 'text-xs text-[#6F7C6B] mt-1';
        sub.textContent = subtitle;
        header.appendChild(sub);
      }

      const form = document.createElement('form');
      form.className = 'space-y-3 text-xs';
      const controls = {};

      fields.forEach((f) => {
        const wrap = document.createElement('div');
        const label = document.createElement('label');
        label.className = 'block font-bold text-[#6F7C6B] mb-1';
        label.textContent = f.label || f.name;
        wrap.appendChild(label);

        let el;
        if (f.type === 'select') {
          el = document.createElement('select');
          (f.options || []).forEach((opt) => {
            const o = document.createElement('option');
            o.value = opt.value;
            o.textContent = opt.label;
            if (String(opt.value) === String(f.value ?? '')) o.selected = true;
            el.appendChild(o);
          });
        } else {
          el = document.createElement('input');
          el.type = f.type || 'text';
          if (f.inputmode) el.setAttribute('inputmode', f.inputmode);
          if (f.min !== undefined) el.min = String(f.min);
          if (f.max !== undefined) el.max = String(f.max);
          if (f.step !== undefined) el.step = String(f.step);
          if (f.placeholder) el.placeholder = f.placeholder;
          el.value = f.value !== undefined && f.value !== null ? String(f.value) : '';
        }
        if (f.required) el.required = true;
        el.className = 'w-full px-3 py-2 rounded-xl bg-[#FFF0E9] border border-[#BABDB2] text-[#352116] font-semibold outline-none focus:border-[#6F7C6B]';
        wrap.appendChild(el);
        form.appendChild(wrap);
        controls[f.name] = el;
      });

      const actions = document.createElement('div');
      actions.className = 'flex justify-end gap-2 pt-2';

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'px-4 py-2 rounded-xl bg-[#F2E4DC] hover:bg-[#E7D6CC] text-[#352116] text-xs font-bold cursor-pointer transition';
      cancelBtn.textContent = cancelText;

      const submitBtn = document.createElement('button');
      submitBtn.type = 'submit';
      submitBtn.className = opts.danger
        ? 'px-4 py-2 rounded-xl bg-[#D05D0A] hover:bg-[#B34E06] text-[#FFF9F6] text-xs font-bold cursor-pointer transition'
        : 'px-4 py-2 rounded-xl bg-[#3E5247] hover:bg-[#2F4037] text-[#FFF9F6] text-xs font-bold cursor-pointer transition';
      submitBtn.textContent = submitText;

      actions.appendChild(cancelBtn);
      actions.appendChild(submitBtn);
      form.appendChild(actions);
      card.appendChild(header);
      card.appendChild(form);
      overlay.appendChild(card);
      document.body.appendChild(overlay);
      requestAnimationFrame(() => overlay.classList.add('modal-visible'));

      const finish = (val) => {
        underlying.forEach((m) => m.classList.remove('modal-backdrop-dimmed'));
        overlay.classList.remove('modal-visible');
        setTimeout(() => overlay.remove(), 180);
        if (prevFocus && typeof prevFocus.focus === 'function' && document.contains(prevFocus)) {
          try { prevFocus.focus(); } catch (_) {}
        }
        resolve(val);
      };
  window.state = state;

      cancelBtn.addEventListener('click', () => finish(null));
      overlay.addEventListener('click', (e) => { if (e.target === overlay) finish(null); });
      overlay.addEventListener('lh:cancel', () => finish(null));
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const result = {};
        Object.keys(controls).forEach((k) => { result[k] = controls[k].value; });
        finish(result);
      });

      const firstKey = fields[0] && fields[0].name;
      if (firstKey && controls[firstKey]) {
        setTimeout(() => { try { controls[firstKey].focus(); } catch (_) {} }, 30);
      }
    });
  };
  window.state = state;

  window.renderErrorRetry = function (container, msg, retryFn) {
    const el = typeof container === 'string' ? document.getElementById(container) : container;
    if (!el) return;
    el.innerHTML = '';
    const box = document.createElement('div');
    box.className = 'flex flex-col items-center justify-center gap-2 py-6 px-4 rounded-xl bg-[#FCEEED]/60 border border-[#D05D0A]/30 text-center';
    const text = document.createElement('p');
    text.className = 'text-xs font-semibold text-[#D05D0A]';
    text.textContent = msg || 'Failed to load data. Please try again.';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'px-3.5 py-1.5 rounded-xl bg-[#3E5247] hover:bg-[#2F4037] text-[#FFF9F6] text-xs font-bold cursor-pointer transition';
    btn.textContent = 'Retry';
    if (typeof retryFn === 'function') {
      btn.addEventListener('click', () => retryFn());
    }
    box.appendChild(text);
    box.appendChild(btn);
    el.appendChild(box);
  };
  window.state = state;

  // Close dropdowns on outside click
  document.addEventListener('click', (e) => {
    // Action menu
    const btn = document.getElementById('actionMenuBtn');
    const menu = document.getElementById('actionMenuDropdown');
    if (menu && !menu.classList.contains('hidden') && btn && !btn.contains(e.target) && !menu.contains(e.target)) {
      menu.classList.add('hidden');
    }

    // Month menu
    const mBtn = document.getElementById('monthDropdownBtn');
    const mMenu = document.getElementById('monthDropdownMenu');
    if (mMenu && !mMenu.classList.contains('hidden') && mBtn && !mBtn.contains(e.target) && !mMenu.contains(e.target)) {
      mMenu.classList.add('hidden');
    }

    // Global Floating Category Picker
    const catPicker = document.getElementById('globalCategoryPicker');
    if (catPicker && !catPicker.classList.contains('hidden') && !catPicker.contains(e.target)) {
      closeCardCategoryPicker();
    }
  });

  // Close floating picker on scroll so it stays anchored cleanly
  window.addEventListener('scroll', (e) => {
    const catPicker = document.getElementById('globalCategoryPicker');
    if (!catPicker || catPicker.classList.contains('hidden')) return;
    if (e.target === catPicker || catPicker.contains(e.target) || catPicker.matches(':hover')) {
      return;
    }
    closeCardCategoryPicker();
  }, true);

  window.__appPinLocked = false;
  window.__appPinUnlocked = false;
  const unlocked = await checkPinAuth();
  if (unlocked) {
    window.__appPinUnlocked = true;
    window.dispatchEvent(new Event('app:unlocked'));
    if (_getInitialActiveTab() === 'finance') {
      window.ensureFinanceLoaded();
    } else {
      setTimeout(() => {
        if (!state.financeLoaded && !state.financeBootPromise) window.ensureFinanceLoaded();
      }, 900);
    }
  }
});

window.addEventListener('app:unlocked', () => {
  setTimeout(() => {
    if (!state.financeLoaded && !state.financeBootPromise && _getInitialActiveTab() !== 'finance') {
      window.ensureFinanceLoaded();
    }
  }, 900);
});

function _getInitialActiveTab() {
  const urlParams = new URLSearchParams(window.location.search);
  const fromUrl = urlParams.get('tab') || window.location.hash.replace('#', '');
  if (fromUrl) return fromUrl;
  if (typeof lifeState !== 'undefined' && lifeState.currentTab) return lifeState.currentTab;
  return 'dashboard';
}

window.ensureFinanceLoaded = async function (force = false) {
  if (!force && state.financeLoaded) return true;
  if (!force && state.financeBootPromise) return state.financeBootPromise;
  state.financeBootPromise = (async () => {
    try {
      const results = await Promise.allSettled([
        loadCategories(),
        loadSettings(),
        refreshDashboard()
      ]);
      const overviewOk = results[2] && results[2].status === 'fulfilled' && Boolean(results[2].value);
      state.financeLoaded = overviewOk;
      const finSec = document.getElementById('section-finance');
      if (state.financeChartsPending && finSec && !finSec.classList.contains('hidden')) {
        state.financeChartsPending = false;
        requestAnimationFrame(() => {
          if (typeof renderCategoryPieChart === 'function') renderCategoryPieChart();
          if (typeof renderActiveTrendChart === 'function') renderActiveTrendChart();
        });
      }
      return overviewOk;
    } finally {
      state.financeBootPromise = null;
    }
  })();
  return state.financeBootPromise;
};

async function checkPinAuth() {
  try {
    const res = await fetch('/api/auth/status');
    const data = await res.json();
    try { localStorage.setItem('lh_pin_enabled', data.pin_enabled ? '1' : '0'); } catch (_) {}
    const sideLock = document.getElementById('sidebarLockBtn');
    const setLock = document.getElementById('settingsLockBtn');
    if (data.pin_enabled) {
      if (sideLock) sideLock.classList.remove('hidden');
      if (setLock) setLock.classList.remove('hidden');
    }
    if (data.pin_enabled && !data.authenticated) {
      document.documentElement.classList.add('pin-prelocked');
      window.__appPinLocked = true;
      const overlay = document.getElementById('pinLockOverlay');
      if (overlay) {
        if (window.PinOtpUI) {
          window.PinOtpUI.init((code) => submitPinLogin(null, code));
          if (!window.PinOtpUI.getValue()) window.PinOtpUI.reset();
        }
        overlay.classList.remove('hidden');
        setTimeout(() => {
          if (window.PinOtpUI) window.PinOtpUI.focus();
          else document.getElementById('pinLoginInput')?.focus();
        }, 40);
      }
      return false;
    }
    document.documentElement.classList.remove('pin-prelocked');
    window.__appPinLocked = false;
    if (typeof window.loadFinanceAccountsAndGoals === 'function') {
      window.loadFinanceAccountsAndGoals();
    }
    return true;
  } catch (e) {
    document.documentElement.classList.remove('pin-prelocked');
    window.__appPinLocked = false;
    if (typeof window.loadFinanceAccountsAndGoals === 'function') {
      window.loadFinanceAccountsAndGoals();
    }
    return true;
  }
}

async function submitPinLogin(e, explicitPin) {
  if (e) e.preventDefault();
  const input = document.getElementById('pinLoginInput');
  const pin = String(
    explicitPin !== undefined && explicitPin !== null
      ? explicitPin
      : (window.PinOtpUI ? window.PinOtpUI.getValue() : (input ? input.value : ''))
  ).trim();
  if (!pin) return;

  if (window.PinOtpUI) window.PinOtpUI.markChecking();

  try {
    const res = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pin })
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || 'Incorrect PIN');
    }

    const finalizeUnlock = async () => {
      document.documentElement.classList.remove('pin-prelocked');
      window.__appPinLocked = false;
      window.__appPinUnlocked = true;
      const overlay = document.getElementById('pinLockOverlay');
      if (overlay) {
        const reduced = typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (!reduced) {
          overlay.classList.add('pin-unlock-morph');
          setTimeout(() => {
            overlay.classList.add('hidden');
            overlay.classList.remove('pin-unlock-morph');
          }, 420);
        } else {
          overlay.classList.add('hidden');
        }
      }
      if (input) input.value = '';

      const activeSec = document.getElementById(`section-${_getInitialActiveTab()}`);
      if (activeSec && typeof window.triggerSectionStagger === 'function') {
        setTimeout(() => window.triggerSectionStagger(activeSec), 60);
      }

      window.dispatchEvent(new Event('app:unlocked'));
      if (_getInitialActiveTab() === 'finance') {
        await window.ensureFinanceLoaded(true);
      }
    };
  window.state = state;

    if (window.PinOtpUI) {
      window.PinOtpUI.markAccepted(finalizeUnlock);
    } else {
      await finalizeUnlock();
    }
  } catch (err) {
    if (window.PinOtpUI) {
      window.PinOtpUI.markRejected();
    } else if (input) {
      input.value = '';
      input.focus();
    }
  }
}

async function lockAppNow() {
  try {
    await fetch('/api/auth/logout', { method: 'POST' });
    location.reload();
  } catch (err) {
    showToast('Cannot lock app', 'error');
  }
}

// One-click Reload function for Header button
async function reloadAllData(silent = false) {
  const icon = document.getElementById('reloadIcon');
  if (icon && !silent) icon.classList.add('animate-spin');

  try {
    await refreshDashboard();
    if (!silent) {
      showToast('Data refreshed successfully!', 'success');
    }
  } catch (err) {
    if (!silent) {
      showToast('Refresh error: ' + err.message, 'error');
    }
  } finally {
    setTimeout(() => {
      if (icon && !silent) icon.classList.remove('animate-spin');
    }, 500);
  }
}

async function refreshDashboard() {
  const overviewOk = await loadOverview();
  await Promise.allSettled([
    renderCategoryPieChart(),
    renderActiveTrendChart(),
    loadDailyStats(),
    loadTransactions(),
    typeof loadMonthlyBudgets === 'function' ? loadMonthlyBudgets() : Promise.resolve(),
    typeof loadDebts === 'function' ? loadDebts() : Promise.resolve()
  ]);
  return overviewOk;
}

// ----------------- ACTION MENU & TABS -----------------

function toggleActionMenu() {
  closeCardCategoryPicker();
  const mMenu = document.getElementById('monthDropdownMenu');
  if (mMenu) mMenu.classList.add('hidden');

  const menu = document.getElementById('actionMenuDropdown');
  if (menu) {
    menu.classList.toggle('hidden');
    if (!menu.classList.contains('hidden')) {
      lucide.createIcons({ root: menu });
    }
  }
}

function switchChartTab(tab) {
  state.activeChartTab = tab;
  const btnWeekly = document.getElementById('tabWeeklyBtn');
  const btnMonthly = document.getElementById('tabMonthlyBtn');
  const cWeekly = document.getElementById('weeklyChartContainer');
  const cMonthly = document.getElementById('monthlyChartContainer');
  const title = document.getElementById('trendChartHeaderTitle');
  const subtitle = document.getElementById('trendChartHeaderSubtitle');

  if (btnWeekly && btnWeekly.parentElement) {
    btnWeekly.parentElement.classList.add('apple-segmented');
  }

  if (tab === 'weekly') {
    if (btnWeekly) btnWeekly.className = 'apple-seg-btn is-active px-2.5 py-1 rounded-lg font-semibold bg-[#FFF9F6] text-[#352116] shadow-2xs transition cursor-pointer';
    if (btnMonthly) btnMonthly.className = 'apple-seg-btn px-2.5 py-1 rounded-lg font-medium text-[#6F7C6B] hover:text-[#352116] transition cursor-pointer';
    if (cWeekly) cWeekly.classList.remove('hidden');
    if (cMonthly) cMonthly.classList.add('hidden');
    if (title) title.textContent = 'Cashflow';
    if (subtitle) subtitle.textContent = 'Daily income & expense across the month';
    renderWeeklyChart();
  } else {
    if (btnWeekly) btnWeekly.className = 'apple-seg-btn px-2.5 py-1 rounded-lg font-medium text-[#6F7C6B] hover:text-[#352116] transition cursor-pointer';
    if (btnMonthly) btnMonthly.className = 'apple-seg-btn is-active px-2.5 py-1 rounded-lg font-semibold bg-[#FFF9F6] text-[#352116] shadow-2xs transition cursor-pointer';
    if (cWeekly) cWeekly.classList.add('hidden');
    if (cMonthly) cMonthly.classList.remove('hidden');
    if (title) title.textContent = 'Cashflow';
    if (subtitle) subtitle.textContent = 'Monthly income & expense across the year';
    renderMonthlyChart();
  }
}

async function renderActiveTrendChart() {
  if (state.activeChartTab === 'weekly') {
    await renderWeeklyChart();
  } else {
    await renderMonthlyChart();
  }
}

// ----------------- MONTH NAVIGATION & SOFT DROPDOWN -----------------

function updateMonthDropdownUI() {
  const label = document.getElementById('monthDropdownLabel');
  if (label) {
    if (!state.selectedMonth || state.selectedMonth === 'all') {
      label.textContent = state.selectedMonth === 'all' ? 'All Time' : 'Loading...';
    } else {
      const parts = state.selectedMonth.split('-');
      if (parts.length === 2) {
        label.textContent = `${parts[1]}/${parts[0]}`;
      } else {
        label.textContent = state.selectedMonth;
      }
    }
  }

  const menu = document.getElementById('monthDropdownMenu');
  if (!menu) return;

  const isAll = state.selectedMonth === 'all';
  let html = `
    <button onclick="selectMonth('all')" class="w-full flex items-center justify-between px-3 py-2 rounded-xl text-left transition font-medium ${isAll ? 'bg-[#F2E4DC] text-[#352116] font-bold' : 'text-[#352116] hover:bg-[#F2E4DC]'}">
      <span>All Time</span>
      ${isAll ? '<i data-lucide="check" class="w-3.5 h-3.5 text-[#352116]"></i>' : ''}
    </button>
  `;

  (state.availableMonths || []).forEach(m => {
    const [yr, mo] = m.split('-');
    const isSelected = state.selectedMonth === m;
    html += `
      <button onclick="selectMonth('${m}')" class="w-full flex items-center justify-between px-3 py-2 rounded-xl text-left transition font-medium ${isSelected ? 'bg-[#F2E4DC] text-[#352116] font-bold' : 'text-[#352116] hover:bg-[#F2E4DC]'}">
        <span>${mo}/${yr}</span>
        ${isSelected ? '<i data-lucide="check" class="w-3.5 h-3.5 text-[#352116]"></i>' : ''}
      </button>
    `;
  });

  menu.innerHTML = html;
  lucide.createIcons({ root: menu });
}

function toggleMonthDropdown(e) {
  if (e) e.stopPropagation();
  closeCardCategoryPicker();
  const aMenu = document.getElementById('actionMenuDropdown');
  if (aMenu) aMenu.classList.add('hidden');

  const menu = document.getElementById('monthDropdownMenu');
  if (menu) {
    menu.classList.toggle('hidden');
    if (!menu.classList.contains('hidden')) {
      lucide.createIcons({ root: menu });
    }
  }
}

function selectMonth(val) {
  state.selectedMonth = val;
  state.selectedDate = null;
  state.currentPage = 1;
  const menu = document.getElementById('monthDropdownMenu');
  if (menu) menu.classList.add('hidden');
  updateMonthDropdownUI();
  refreshDashboard();
}

function stepMonth(dir) {
  const months = state.availableMonths;
  if (!months || months.length === 0) return;
  state.selectedDate = null;

  if (!state.selectedMonth || state.selectedMonth === 'all') {
    if (dir < 0) {
      state.selectedMonth = months[0];
    } else {
      state.selectedMonth = months[months.length - 1];
    }
  } else {
    const idx = months.indexOf(state.selectedMonth);
    if (idx !== -1) {
      const nextIdx = idx - dir; // months sorted DESC (newest at index 0)
      if (nextIdx >= 0 && nextIdx < months.length) {
        state.selectedMonth = months[nextIdx];
      } else if (nextIdx < 0) {
        state.selectedMonth = 'all';
      }
    }
  }

  updateMonthDropdownUI();
  refreshDashboard();
}

function onMonthChange() {
  updateMonthDropdownUI();
  refreshDashboard();
}

// ----------------- GLOBAL FLOATING CATEGORY PICKER -----------------
let activePickerTransId = null;

function openCardCategoryPicker(event, transId, columnType) {
  if (event) event.stopPropagation();

  // Close other popups
  const mMenu = document.getElementById('monthDropdownMenu');
  if (mMenu) mMenu.classList.add('hidden');
  const aMenu = document.getElementById('actionMenuDropdown');
  if (aMenu) aMenu.classList.add('hidden');

  const picker = document.getElementById('globalCategoryPicker');
  if (!picker) return;

  if (activePickerTransId === transId && !picker.classList.contains('hidden')) {
    closeCardCategoryPicker();
    return;
  }

  activePickerTransId = transId;
  const btn = event.currentTarget;
  const rect = btn.getBoundingClientRect();

  // Find transaction's current category
  let currentCategory = '';
  if (columnType === 'table') {
    const btnSpan = btn.querySelector('span:nth-child(2)');
    if (btnSpan) currentCategory = btnSpan.textContent.trim();
  } else if (columnType === 'categorized' || columnType === 'unclassified' || columnType === 'other') {
    const list = state.columnsData[columnType] || [];
    const item = list.find(x => x.id === transId);
    if (item) currentCategory = item.category;
  }

  const pickerWidth = Math.max(rect.width, 220);
  picker.style.width = `${pickerWidth}px`;

  let left = rect.left;
  if (left + pickerWidth > window.innerWidth - 12) {
    left = window.innerWidth - pickerWidth - 12;
  }
  if (left < 12) left = 12;
  picker.style.left = `${left}px`;

  const bottomNavHeight = window.innerWidth < 768 ? 72 : 0;
  const spaceBelow = window.innerHeight - rect.bottom - bottomNavHeight;
  const spaceAbove = rect.top;
  if (spaceBelow < 260 && spaceAbove > 260) {
    picker.style.top = 'auto';
    picker.style.bottom = `${window.innerHeight - rect.top + 6}px`;
  } else {
    picker.style.top = `${rect.bottom + 6}px`;
    picker.style.bottom = 'auto';
  }

  const filteredCats = state.categories.filter(c => c.name !== 'Uncategorized' && c.name !== 'Chưa phân loại');
  picker.innerHTML = filteredCats.map((c, idx) => {
    const isSelected = (c.name === currentCategory && columnType !== 'unclassified');
    const dotColor = window.getCategorySoftColor ? window.getCategorySoftColor(c.name, idx) : '#18181B';
    return `
      <button type="button" data-cat-pick="${escapeHtml(c.name)}" data-col-type="${escapeHtml(columnType)}" class="w-full flex items-center justify-between gap-2 px-3 py-2 rounded-xl text-left transition font-medium ${isSelected ? 'bg-[#F2E4DC] text-[#352116] font-bold' : 'text-[#352116] hover:bg-[#F2E4DC]'}">
        <div class="flex items-center gap-2.5 truncate">
          <span class="w-2.5 h-2.5 rounded-full shrink-0" style="background-color: ${dotColor}"></span>
          <span class="truncate">${escapeHtml(c.name)}</span>
        </div>
        ${isSelected ? '<i data-lucide="check" class="w-3.5 h-3.5 text-[#352116] shrink-0"></i>' : ''}
      </button>
    `;
  }).join('');
  picker.querySelectorAll('button[data-cat-pick]').forEach((btn, idx) => {
    const pickedCat = filteredCats[idx] ? filteredCats[idx].name : btn.dataset.catPick;
    btn.addEventListener('click', () => onSelectCardCategory(transId, pickedCat, columnType));
  });

  picker.classList.remove('hidden');
  lucide.createIcons({ root: picker });
}

function closeCardCategoryPicker() {
  const picker = document.getElementById('globalCategoryPicker');
  if (picker) picker.classList.add('hidden');
  activePickerTransId = null;
}

async function onSelectCardCategory(transId, newCat, _columnType) {
  closeCardCategoryPicker();
  await handleInlineCategoryChange(transId, newCat);
}

// ----------------- CATEGORIES -----------------

async function loadCategories() {
  try {
    const res = await fetch('/api/categories');
    state.categories = await res.json();

    const catFilter = document.getElementById('categoryFilter');
    const modalCat = document.getElementById('transCategory');
    if (catFilter) {
      catFilter.innerHTML = '<option value="all">All categories</option>';
      state.categories.forEach(cat => {
        const opt = document.createElement('option');
        opt.value = cat.name;
        opt.textContent = cat.name;
        catFilter.appendChild(opt);
      });
    }

    if (modalCat) {
      modalCat.innerHTML = '';
      state.categories.forEach(cat => {
        const opt = document.createElement('option');
        opt.value = cat.name;
        opt.textContent = cat.name;
        modalCat.appendChild(opt);
      });
    }
    if (typeof syncAllCustomSelects === 'function') syncAllCustomSelects();
  } catch (err) {
    console.error('Failed to load categories', err);
  }
}

// ----------------- OVERVIEW STATS -----------------

async function loadOverview() {
  try {
    const monthParam = (state.selectedMonth && state.selectedMonth !== 'all') 
      ? `?month=${encodeURIComponent(state.selectedMonth)}` 
      : (state.selectedMonth === 'all' ? '?month=all' : '');
    const url = `/api/stats/overview${monthParam}`;
    const res = await fetch(url, { credentials: 'same-origin' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    state.availableMonths = data.available_months || [];
    state.overviewTotalIncome = Number(data.total_income) || 0;
    state.overviewTotalExpense = Number(data.total_expense) || 0;

    // If selectedMonth not set yet, default to the latest month of the uploaded statement
    if (!state.selectedMonth) {
      if (data.selected_month && data.selected_month !== 'all') {
        state.selectedMonth = data.selected_month;
      } else if (state.availableMonths.length > 0) {
        state.selectedMonth = state.availableMonths[0];
      } else {
        state.selectedMonth = 'all';
      }
    }

    // Update Soft Month Dropdown UI
    updateMonthDropdownUI();

    // BoardUI DeltaPill renderer (arrow direction + semantic lime/rose/neutral color)
    const renderBuiDeltaPill = (el, pct, opts = {}) => {
      if (!el) return;
      const invertGood = Boolean(opts.invertGood);
      const val = pct === null || pct === undefined || Number.isNaN(Number(pct)) ? null : Number(pct);
      let colorCls = 'bui-delta-neutral';
      let dir = 'flat';
      let text = opts.fallbackText || '—';

      if (val !== null) {
        const absStr = `${Math.abs(val).toFixed(1).replace(/\.0$/, '')}%`;
        text = absStr;
        if (val > 0) {
          dir = 'up';
          colorCls = invertGood ? 'bui-delta-rose' : 'bui-delta-lime';
        } else if (val < 0) {
          dir = 'down';
          colorCls = invertGood ? 'bui-delta-lime' : 'bui-delta-rose';
        } else {
          dir = 'flat';
          colorCls = 'bui-delta-neutral';
        }
      }

      const glyph = dir === 'up'
        ? '<svg class="w-4 h-4 shrink-0" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2C17.52 2 22 6.48 22 12C22 17.52 17.52 22 12 22C6.48 22 2 17.52 2 12C2 6.48 6.48 2 12 2ZM13 12H16L12 8L8 12H11V16H13V12Z"></path></svg>'
        : (dir === 'down'
          ? '<svg class="w-4 h-4 shrink-0" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2C17.52 2 22 6.48 22 12C22 17.52 17.52 22 12 22C6.48 22 2 17.52 2 12C2 6.48 6.48 2 12 2ZM13 12V8H11V12H8L12 16L16 12H13Z"></path></svg>'
          : '<svg class="w-4 h-4 shrink-0" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2C17.52 2 22 6.48 22 12C22 17.52 17.52 22 12 22C6.48 22 2 17.52 2 12C2 6.48 6.48 2 12 2ZM7 11V13H17V11H7Z"></path></svg>');

      el.className = `bui-stat-delta ${colorCls}`;
      el.innerHTML = `${glyph}<span>${text}</span>`;
    };
  window.state = state;

    const formatSignedVnd = (val, signPrefix = '') => {
      const n = Number(val) || 0;
      const sign = signPrefix || (n >= 0 ? '+' : '-');
      return `${sign}${formatCurrency(Math.abs(n))}`;
    };
  window.state = state;

    // Update KPI Card Numbers with Animate-UI Rolling Numbers (calm font-semibold weight)
    const expEl = document.getElementById('cardTotalExpense');
    if (expEl) {
      expEl.className = 'text-2xl sm:text-3xl font-semibold text-[#352116] tabular-nums tracking-tight whitespace-nowrap leading-tight';
      if (typeof animateNumberValue === 'function') animateNumberValue(expEl, data.total_expense, 650, v => formatCurrency(v));
      else expEl.textContent = formatCurrency(data.total_expense);
    }
    const hasExpMom = data.expense_mom_pct !== null && data.expense_mom_pct !== undefined;
    const forecastEl = document.getElementById('cardExpenseForecast');
    if (forecastEl) {
      forecastEl.className = 'truncate text-xs text-[#6F7C6B] font-medium tabular-nums';
      forecastEl.textContent = data.forecast_expense !== null && data.forecast_expense !== undefined
        ? `Est. ${formatCompactMoney(data.forecast_expense)}`
        : (hasExpMom ? 'vs prev month' : (state.selectedMonth === 'all' ? 'All-time spend' : `${data.total_transactions || 0} txns`));
    }
    renderBuiDeltaPill(document.getElementById('cardExpenseDeltaPill'), data.expense_mom_pct, { invertGood: true, fallbackText: '—' });

    const incEl = document.getElementById('cardTotalIncome');
    if (incEl) {
      incEl.className = 'text-2xl sm:text-3xl font-semibold text-[#352116] tabular-nums tracking-tight whitespace-nowrap leading-tight';
      if (typeof animateNumberValue === 'function') animateNumberValue(incEl, data.total_income, 650, v => formatCurrency(v));
      else incEl.textContent = formatCurrency(data.total_income);
    }
    const hasIncMom = data.income_mom_pct !== null && data.income_mom_pct !== undefined;
    const incCaptionEl = document.getElementById('cardIncomeCount');
    if (incCaptionEl) {
      incCaptionEl.className = 'truncate text-xs text-[#6F7C6B] font-medium tabular-nums';
      incCaptionEl.textContent = hasIncMom
        ? 'vs prev month'
        : (state.selectedMonth === 'all' ? 'All-time inflow' : `${data.total_transactions || 0} txns`);
    }
    renderBuiDeltaPill(document.getElementById('cardIncomeDeltaPill'), data.income_mom_pct, { invertGood: false, fallbackText: '—' });

    const netElem = document.getElementById('cardNetBalance');
    if (netElem) {
      if (typeof animateNumberValue === 'function') animateNumberValue(netElem, data.net_balance, 650, v => formatCurrency(v));
      else netElem.textContent = formatCurrency(data.net_balance);
      netElem.className = data.net_balance >= 0
        ? 'text-2xl sm:text-3xl font-semibold text-[#352116] tabular-nums tracking-tight whitespace-nowrap leading-tight'
        : 'text-2xl sm:text-3xl font-semibold text-[#C25E3A] tabular-nums tracking-tight whitespace-nowrap leading-tight';
    }

    const rate = Math.max(-999, Math.min(100, Math.round(data.savings_rate || 0)));
    const balCaptionEl = document.getElementById('cardBalanceCaption');
    const balDeltaPill = document.getElementById('cardSavingsDeltaPill');
    const hasBalMom = data.balance_mom_pct !== null && data.balance_mom_pct !== undefined;
    if (balCaptionEl) {
      balCaptionEl.className = 'truncate text-xs text-[#6F7C6B] font-medium tabular-nums';
      balCaptionEl.textContent = hasBalMom ? `Savings rate ${rate}%` : 'Savings rate';
    }
    if (hasBalMom) {
      renderBuiDeltaPill(balDeltaPill, data.balance_mom_pct, { invertGood: false, fallbackText: `${rate}%` });
    } else if (balDeltaPill) {
      const rateCls = rate > 0 ? 'bui-delta-lime' : (rate < 0 ? 'bui-delta-rose' : 'bui-delta-neutral');
      balDeltaPill.className = `bui-stat-delta ${rateCls}`;
      balDeltaPill.innerHTML = `<span class="tabular-nums">${rate}%</span>`;
    }
    if (!window._buiHintOutsideBound) {
      window._buiHintOutsideBound = true;
      document.addEventListener('pointerdown', (ev) => {
        document.querySelectorAll('.bui-stat-hint-wrap.is-open').forEach((w) => {
          if (!w.contains(ev.target)) w.classList.remove('is-open');
        });
      });
    }

    const pieLabel = document.getElementById('pieChartMonthLabel');
    if (pieLabel) {
      if (state.selectedMonth === 'all') {
        pieLabel.textContent = 'All Time';
      } else {
        const [yr, mo] = state.selectedMonth.split('-');
        const mNames = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
        pieLabel.textContent = `${mNames[Math.max(0, (parseInt(mo, 10) || 1) - 1)]} ${yr}`;
      }
    }

    if (typeof window.loadFinanceAccountsAndGoals === 'function') {
      window.loadFinanceAccountsAndGoals();
    }
    return true;
  } catch (err) {
    console.error('Failed to load overview', err);
    const label = document.getElementById('monthDropdownLabel');
    if (label && (!state.selectedMonth || label.textContent === 'Loading...')) {
      label.textContent = 'Retry';
    }
    return false;
  }
}

// ----------------- CHARTS -----------------

// 1. Bencho Context Meter: Category Expense Breakdown
async function renderCategoryPieChart() {
  const sec = document.getElementById('section-finance');
  if (sec && sec.classList.contains('hidden')) {
    state.financeChartsPending = true;
    return;
  }
  const meterEl = document.getElementById('financeCategoryMeter');
  if (!meterEl) return;
  const noDataEl = document.getElementById('pieNoData');
  const legendEl = document.getElementById('categoryLegendList');
  if (legendEl) legendEl.innerHTML = '';

  try {
    const monthVal = state.selectedMonth || 'all';
    const url = `/api/stats/categories?month=${encodeURIComponent(monthVal)}&type=expense`;
    const res = typeof window.apiFetch === 'function' ? await window.apiFetch(url) : await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const breakdown = Array.isArray(data) ? data : (data.breakdown || []);

    if (!breakdown || breakdown.length === 0) {
      if (noDataEl) noDataEl.classList.remove('hidden');
      meterEl.innerHTML = '';
      if (charts.pie) { charts.pie.destroy(); charts.pie = null; }
      return;
    }

    if (noDataEl) noDataEl.classList.add('hidden');
    if (charts.pie) { charts.pie.destroy(); charts.pie = null; }

    const filterByCat = (catKey) => {
      const catFilter = document.getElementById('categoryFilter');
      if (catFilter) catFilter.value = catKey;
      state.selectedCategory = catKey;
      state.currentPage = 1;
      loadTransactions();
    };
  window.state = state;

    const sortedBreakdown = [...breakdown].sort((a, b) => (Number(b.amount) || 0) - (Number(a.amount) || 0));
    const totalSpent = sortedBreakdown.reduce((s, it) => s + (Number(it.amount) || 0), 0);
    const totalCount = sortedBreakdown.reduce((s, it) => s + (Number(it.count) || 0), 0);

    if (legendEl) {
      legendEl.className = 'border-t border-[#BABDB2]/40 pt-3 space-y-1';
    }

    const visibleLimit = state.legendExpanded ? sortedBreakdown.length : 5;
    const meterItems = sortedBreakdown.map((item, idx) => {
      const dotColor = window.getCategorySoftColor(item.category, idx);
      const dispName = displayCategoryName(item.category);

      if (legendEl && idx < visibleLimit) {
        const row = document.createElement('div');
        row.className = 'flex items-center justify-between text-xs py-1.5 px-2 rounded-xl hover:bg-[#FFF0E9]/60 cursor-pointer transition';
        row.onclick = () => filterByCat(item.category);
        row.onpointerenter = () => {
          if (window.ContextMeterUI) window.ContextMeterUI.highlight(meterEl, item.category);
        };
        row.onpointerleave = () => {
          if (window.ContextMeterUI) window.ContextMeterUI.highlight(meterEl, null);
        };
        row.innerHTML = `
          <div class="flex items-center gap-2 truncate">
            <span class="w-2 h-2 rounded-full shrink-0" style="background-color: ${dotColor}"></span>
            <span class="font-semibold text-[#352116] truncate">${dispName}</span>
            <span class="text-[11px] text-[#9BA59D] tabular-nums">(${item.count})</span>
          </div>
          <div class="flex items-center gap-2 shrink-0 tabular-nums">
            <span class="font-semibold text-[#352116]">${formatCurrency(item.amount)}</span>
            <span class="text-[11px] font-medium text-[#6F7C6B] w-9 text-right">${item.percentage}%</span>
          </div>
        `;
        legendEl.appendChild(row);
      }

      return {
        id: item.category,
        label: dispName,
        value: Number(item.amount) || 0,
        color: dotColor,
        subLabel: `${item.percentage}%`,
      };
    });

    if (legendEl && sortedBreakdown.length > 5) {
      const toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.className = 'w-full text-center py-1.5 text-[11px] font-semibold text-[#3E5247] hover:underline cursor-pointer';
      toggleBtn.textContent = state.legendExpanded
        ? 'Show top 5'
        : `Show all (${sortedBreakdown.length})`;
      toggleBtn.onclick = () => {
        state.legendExpanded = !state.legendExpanded;
        renderCategoryPieChart();
      };
      legendEl.appendChild(toggleBtn);
    }

    if (window.ContextMeterUI) {
      const incomeWindow = Number(state.overviewTotalIncome) || 0;
      const showIncomeRoom = monthVal !== 'all' && incomeWindow > totalSpent && totalSpent > 0;
      const fmtMoney = window.ContextMeterUI.formatCompactCurrency;
      window.ContextMeterUI.render(meterEl, {
        items: meterItems,
        windowTotal: showIncomeRoom ? incomeWindow : totalSpent,
        restSubtitle: showIncomeRoom ? `of ${fmtMoney(incomeWindow)} income` : `total · ${totalCount} items`,
        formatValue: fmtMoney,
        forceMode: 'bar',
        emptyText: 'No expense data',
        onItemClick: filterByCat,
      });
    }
  } catch (err) {
    console.error('Failed to render breakdown context meter', err);
  }
}

// 2. Bencho-Style Diverging Stacked Bars Helper (Income Up / Expense Down)
function renderCashflowStackedBars(hostEl, items, axisLabels) {
  if (!hostEl) return;
  hostEl.innerHTML = '';

  const maxVal = Math.max(
    1,
    ...items.map((it) => Math.max(Number(it.income || 0), Number(it.expense || 0)))
  );

  const wrap = document.createElement('div');
  wrap.className = 'bencho-sb-wrap';

  const plot = document.createElement('div');
  plot.className = 'bencho-sb-plot';

  const zeroLine = document.createElement('div');
  zeroLine.className = 'bencho-sb-zero-line';
  plot.appendChild(zeroLine);

  const tooltip = document.createElement('div');
  tooltip.className = 'bencho-sb-tooltip';
  wrap.appendChild(tooltip);

  const buildSegments = (val, kind) => {
    const num = Number(val || 0);
    if (num <= 0) {
      return [];
    }
    const ratio = Math.min(1, num / maxVal);
    const heightPct = Math.max(6, Math.round(ratio * 96));
    const seg = document.createElement('div');
    seg.className = `bencho-sb-seg ${kind === 'inc' ? 'bencho-sb-seg-inc' : 'bencho-sb-seg-exp'}`;
    seg.style.height = `${heightPct}%`;
    return [seg];
  };
  window.state = state;

  items.forEach((item, idx) => {
    const col = document.createElement('div');
    col.className = 'bencho-sb-col';
    col.setAttribute('data-idx', String(idx));

    const topHalf = document.createElement('div');
    topHalf.className = 'bencho-sb-half bencho-sb-half-top';
    buildSegments(item.income, 'inc').forEach((n) => topHalf.appendChild(n));

    const botHalf = document.createElement('div');
    botHalf.className = 'bencho-sb-half bencho-sb-half-bot';
    buildSegments(item.expense, 'exp').forEach((n) => botHalf.appendChild(n));

    col.appendChild(topHalf);
    col.appendChild(botHalf);

    const showTip = () => {
      plot.classList.add('has-hover');
      plot.querySelectorAll('.bencho-sb-col.is-active').forEach((el) => el.classList.remove('is-active'));
      col.classList.add('is-active');

      const inc = Number(item.income || 0);
      const exp = Number(item.expense || 0);
      const net = inc - exp;
      const netStr = (net >= 0 ? '+' : '-') + formatCurrency(Math.abs(net));
      tooltip.innerHTML = `
        <div class="font-bold text-white mb-1">${escapeHtml(item.fullLabel || item.label)}</div>
        <div class="flex items-center justify-between gap-3 text-[11px]">
          <span class="inline-flex items-center gap-1.5 text-[#D8EBE4]"><span class="w-1.5 h-1.5 rounded-full bg-[#7EA38C]"></span>Income</span>
          <span class="font-bold tabular-nums">${formatCurrency(inc)}</span>
        </div>
        <div class="flex items-center justify-between gap-3 text-[11px] mt-0.5">
          <span class="inline-flex items-center gap-1.5 text-[#F6DDD4]"><span class="w-1.5 h-1.5 rounded-full bg-[#D69878]"></span>Expense</span>
          <span class="font-bold tabular-nums">${formatCurrency(exp)}</span>
        </div>
        <div class="border-t border-white/15 mt-1 pt-1 flex items-center justify-between gap-3 text-[11px]">
          <span class="text-white/70">Net</span>
          <span class="font-extrabold tabular-nums">${netStr}</span>
        </div>
      `;

      const colRect = col.getBoundingClientRect();
      const wrapRect = wrap.getBoundingClientRect();
      const centerX = colRect.left - wrapRect.left + colRect.width / 2;
      const tipW = 166;
      const leftPx = centerX + tipW + 14 > wrapRect.width
        ? Math.max(4, centerX - tipW - 10)
        : Math.min(wrapRect.width - tipW - 4, centerX + 10);
      tooltip.style.left = `${Math.round(leftPx)}px`;
      tooltip.classList.add('is-visible');
    };
  window.state = state;

    col.addEventListener('mouseenter', showTip);
    col.addEventListener('click', showTip);
    plot.appendChild(col);
  });

  plot.addEventListener('mouseleave', () => {
    plot.classList.remove('has-hover');
    plot.querySelectorAll('.bencho-sb-col.is-active').forEach((el) => el.classList.remove('is-active'));
    tooltip.classList.remove('is-visible');
  });

  const axis = document.createElement('div');
  axis.className = 'bencho-sb-axis';
  (axisLabels || []).forEach((lbl) => {
    const span = document.createElement('span');
    span.textContent = lbl;
    axis.appendChild(span);
  });

  wrap.appendChild(plot);
  wrap.appendChild(axis);
  hostEl.appendChild(wrap);
}

function _renderCashflowSkeleton(hostEl, count = 14) {
  if (!hostEl) return;
  const heights = [38, 62, 48, 76, 54, 84, 44, 68, 52, 72, 40, 60, 56, 46];
  hostEl.innerHTML = `
    <div class="h-full w-full flex items-end gap-1.5 pt-6 pb-4 px-2">
      ${Array.from({ length: count }).map((_, i) => `<div class="flex-1 rounded-t-md skeleton skeleton-shimmer" style="height:${heights[i % heights.length]}%"></div>`).join('')}
    </div>
  `;
}

// 2. Month Cashflow (All Days in Selected Month)
async function renderWeeklyChart() {
  const sec = document.getElementById('section-finance');
  if (sec && sec.classList.contains('hidden')) {
    state.financeChartsPending = true;
    return;
  }
  const hostEl = document.getElementById('cashflowMonthStackedHost');
  if (!hostEl) return;
  const noDataEl = document.getElementById('weeklyNoData');
  if (noDataEl) noDataEl.classList.add('hidden');
  if (!hostEl.querySelector('.bencho-sb-wrap')) _renderCashflowSkeleton(hostEl, 16);

  try {
    if (_chartControllers.weekly) _chartControllers.weekly.abort();
    const ctrl = new AbortController();
    _chartControllers.weekly = ctrl;
    const seq = ++_chartSeq.weekly;
    const monthVal = state.selectedMonth && state.selectedMonth !== 'all'
      ? state.selectedMonth
      : window.getLocalTodayIso().slice(0, 7);
    const res = await window.apiFetch(`/api/stats/daily?month=${encodeURIComponent(monthVal)}`, { signal: ctrl.signal });
    const data = await res.json();
    if (seq !== _chartSeq.weekly) return;

    const targetMonth = data.month || monthVal;
    const [yrStr, moStr] = targetMonth.split('-');
    const yr = parseInt(yrStr, 10) || new Date().getFullYear();
    const mo = parseInt(moStr, 10) || (new Date().getMonth() + 1);
    const daysInMonth = new Date(yr, mo, 0).getDate();
    const daysMap = data.days || {};

    const items = [];
    for (let d = 1; d <= daysInMonth; d++) {
      const dd = String(d).padStart(2, '0');
      const iso = `${yr}-${String(mo).padStart(2, '0')}-${dd}`;
      const entry = daysMap[iso] || {};
      items.push({
        label: String(d),
        fullLabel: `${dd}/${String(mo).padStart(2, '0')}/${yr}`,
        income: Number(entry.income || 0),
        expense: Number(entry.expense || 0),
      });
    }

    if (noDataEl) noDataEl.classList.add('hidden');
    if (charts.weekly) { charts.weekly.destroy(); charts.weekly = null; }
    renderCashflowStackedBars(hostEl, items, [
      `01/${String(mo).padStart(2, '0')}`,
      `10/${String(mo).padStart(2, '0')}`,
      `20/${String(mo).padStart(2, '0')}`,
      `${daysInMonth}/${String(mo).padStart(2, '0')}`,
    ]);
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    console.error('Failed to render month cashflow', err);
  }
}

// 3. Year Cashflow (12 Months of Selected Year)
async function renderMonthlyChart() {
  const sec = document.getElementById('section-finance');
  if (sec && sec.classList.contains('hidden')) {
    state.financeChartsPending = true;
    return;
  }
  const hostEl = document.getElementById('cashflowYearStackedHost');
  if (!hostEl) return;
  const noDataEl = document.getElementById('monthlyNoData');
  const summaryEl = document.getElementById('monthlySummaryText');
  if (noDataEl) noDataEl.classList.add('hidden');
  if (!hostEl.querySelector('.bencho-sb-wrap')) _renderCashflowSkeleton(hostEl, 12);

  try {
    if (_chartControllers.monthly) _chartControllers.monthly.abort();
    const ctrl = new AbortController();
    _chartControllers.monthly = ctrl;
    const seq = ++_chartSeq.monthly;
    const res = await window.apiFetch('/api/stats/monthly', { signal: ctrl.signal });
    const data = await res.json();
    if (seq !== _chartSeq.monthly) return;
    const months = Array.isArray(data) ? data : (data.months || []);

    if (!months || months.length === 0) {
      if (noDataEl) noDataEl.classList.remove('hidden');
      hostEl.innerHTML = '';
      return;
    }

    if (noDataEl) noDataEl.classList.add('hidden');

    const mNames = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const selectedYearMatch = String(state.selectedMonth || '').match(/^(\d{4})-/);
    const latestMonthEntry = months[months.length - 1] || {};
    const fallbackYearMatch = String(latestMonthEntry.month || '').match(/^(\d{4})-/);
    const targetYear = selectedYearMatch ? selectedYearMatch[1] : (fallbackYearMatch ? fallbackYearMatch[1] : String(new Date().getFullYear()));

    const monthMap = {};
    months.forEach((m) => {
      if (m && m.month) monthMap[String(m.month)] = m;
    });

    const fullMonths = [];
    let totalNet = 0;
    for (let m = 1; m <= 12; m++) {
      const key = `${targetYear}-${String(m).padStart(2, '0')}`;
      const existing = monthMap[key];
      const inc = existing ? Number(existing.income || 0) : 0;
      const exp = existing ? Number(existing.expense || 0) : 0;
      totalNet += (inc - exp);
      fullMonths.push({
        label: mNames[m - 1],
        fullLabel: `${mNames[m - 1]} ${targetYear}`,
        income: inc,
        expense: exp,
      });
    }

    if (summaryEl) {
      summaryEl.className = 'font-semibold text-[#352116] text-xs tabular-nums';
      summaryEl.textContent = `Net balance (${targetYear}): ${formatCurrency(totalNet)}`;
    }

    if (charts.monthly) { charts.monthly.destroy(); charts.monthly = null; }
    renderCashflowStackedBars(hostEl, fullMonths, ['Jan', 'Apr', 'Jul', 'Oct', 'Dec']);
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    console.error('Failed to render year cashflow', err);
  }
}

// ----------------- INTERACTIVE DAILY CALENDAR & TRANSACTIONS TABLE -----------------

function formatCompactMoney(val) {
  const n = Math.round(Number(val) || 0);
  if (n >= 1000000) return (n / 1000000).toFixed(1).replace(/\.0$/, '') + 'M';
  if (n >= 1000) return Math.round(n / 1000) + 'k';
  return String(n);
}

async function loadDailyStats() {
  try {
    let url = '/api/stats/daily';
    if (state.selectedMonth && state.selectedMonth !== 'all') {
      url += `?month=${encodeURIComponent(state.selectedMonth)}`;
    }
    const res = await fetch(url);
    const data = await res.json();
    state.dailyStats = data.days || {};
    renderFinanceCalendar(data.month);
  } catch (err) {
    console.error('Failed to load daily stats', err);
  }
}

function renderFinanceCalendar(monthStr) {
  const grid = document.getElementById('financeCalendarGrid');
  const label = document.getElementById('calendarMonthLabel');
  const allBtn = document.getElementById('btnCalendarAllMonth');
  const sumEl = document.getElementById('calendarSelectedSummary');
  const dateBadge = document.getElementById('selectedDateBadge');
  if (!grid) return;

  const targetMonth = monthStr && monthStr !== 'all' ? monthStr : window.getLocalTodayIso().slice(0, 7);
  const [yStr, mStr] = targetMonth.split('-');
  const year = parseInt(yStr, 10);
  const month = parseInt(mStr, 10);

  if (label) label.textContent = `${mStr}/${yStr}`;
  if (allBtn) {
    allBtn.className = !state.selectedDate
      ? 'px-2.5 py-1 text-[11px] font-bold rounded-xl bg-[#3E5247] text-[#FFF9F6] shadow-2xs transition cursor-pointer'
      : 'px-2.5 py-1 text-[11px] font-bold rounded-xl bg-[#FFF0E9] text-[#352116] border border-[#BABDB2] hover:bg-[#F2E4DC] transition cursor-pointer';
  }
  if (dateBadge) {
    dateBadge.textContent = state.selectedDate ? formatDate(state.selectedDate) : 'Whole month';
  }

  const firstDay = new Date(year, month - 1, 1);
  // Convert Sunday=0..Saturday=6 into Monday=0..Sunday=6
  const startOffset = (firstDay.getDay() + 6) % 7;
  const daysInMonth = new Date(year, month, 0).getDate();
  const todayStr = window.getLocalTodayIso();
  const HEATMAP_MAX_EXPENSE = 500000;

  let html = '';
  for (let i = 0; i < startOffset; i++) {
    html += '<div class="aspect-square rounded-lg bg-transparent"></div>';
  }

  for (let d = 1; d <= daysInMonth; d++) {
    const dd = String(d).padStart(2, '0');
    const dateKey = `${yStr}-${mStr}-${dd}`;
    const info = state.dailyStats[dateKey];
    const isSelected = state.selectedDate === dateKey;
    const isToday = todayStr === dateKey;
    const dayExp = Number(info && info.expense ? info.expense : 0);
    const dayInc = Number(info && info.income ? info.income : 0);

    let cellClass = 'bg-transparent border-transparent text-[#352116] hover:bg-[#F2E4DC]/60';
    if (isToday) {
      cellClass = 'bg-[#EEF1ED] border-[#526F5D]/60 text-[#3E5247] font-bold';
    } else if (info && info.count > 0) {
      cellClass = 'bg-[#FFF0E9]/50 border-[#BABDB2]/40 text-[#352116] hover:bg-[#F2E4DC]/80';
    }
    if (isSelected) {
      cellClass = 'bg-[#3E5247] border-[#3E5247] text-[#FFF9F6] font-bold shadow-2xs';
    }

    const ratio = dayExp > 0 ? Math.min(1, Math.max(0.25, dayExp / HEATMAP_MAX_EXPENSE)) : 0;
    const expDot = dayExp > 0
      ? `<span class="w-1.5 h-1.5 rounded-full ${isSelected ? 'bg-[#FFF9F6]' : 'bg-[#C25E3A]'}" style="opacity:${ratio.toFixed(2)}"></span>`
      : '';
    const incDot = dayInc > 0
      ? `<span class="w-1.5 h-1.5 rounded-full ${isSelected ? 'bg-[#D8EBE4]' : 'bg-[#526F5D]'}"></span>`
      : '';

    const titleTxt = dayExp > 0 || dayInc > 0
      ? `${dateKey}: -${formatCurrency(dayExp)}${dayInc > 0 ? ` / +${formatCurrency(dayInc)}` : ''}`
      : dateKey;

    html += `
      <button type="button" data-cal-day="${dateKey}" title="${escapeHtml(titleTxt)}" onclick="selectFinanceDate('${dateKey}')" onmouseenter="previewFinanceCalDay('${dateKey}')" class="w-full aspect-square rounded-xl border p-1 flex flex-col items-center justify-center gap-1 transition cursor-pointer tabular-nums ${cellClass}">
        <span class="text-[11px] leading-none">${d}</span>
        <span class="h-1.5 flex items-center justify-center gap-0.5">${expDot}${incDot}</span>
      </button>
    `;
  }
  grid.innerHTML = html;

  const calCard = document.getElementById('financeCalendarCard');
  if (calCard) {
    let foot = document.getElementById('financeCalDaySummary');
    if (!foot) {
      foot = document.createElement('div');
      foot.id = 'financeCalDaySummary';
      foot.className = 'pt-2 border-t border-[#BABDB2]/40 flex items-center justify-between text-[11px] text-[#6F7C6B] tabular-nums';
      calCard.appendChild(foot);
    }
    previewFinanceCalDay(state.selectedDate || null);
  }
}

function previewFinanceCalDay(dateKey) {
  const foot = document.getElementById('financeCalDaySummary');
  if (!foot) return;
  const target = dateKey || state.selectedDate;
  if (!target) {
    foot.innerHTML = '<span>Tap a day to filter</span><span class="font-semibold text-[#352116]">Whole month</span>';
    return;
  }
  const info = (state.dailyStats && state.dailyStats[target]) || {};
  const exp = Number(info.expense || 0);
  const inc = Number(info.income || 0);
  foot.innerHTML = `
    <span class="font-semibold text-[#352116]">${formatDate(target)}</span>
    <span>${exp > 0 ? `<span class="text-[#C25E3A] font-semibold">-${formatCompactMoney(exp)}</span>` : '0₫'}${inc > 0 ? ` · <span class="text-[#526F5D] font-semibold">+${formatCompactMoney(inc)}</span>` : ''}</span>
  `;
}

function selectFinanceDate(dateStr) {
  if (dateStr && state.selectedDate === dateStr) {
    state.selectedDate = null;
  } else {
    state.selectedDate = dateStr;
  }
  state.currentPage = 1;
  renderFinanceCalendar(state.selectedMonth);
  loadTransactions();
}

async function loadTransactions() {
  const tbody = document.getElementById('transactionTableBody');
  const countBadge = document.getElementById('tableCountBadge');
  const paginationInfo = document.getElementById('paginationInfo');

  const offset = (state.currentPage - 1) * state.pageSize;
  let url = `/api/transactions?offset=${offset}&limit=${state.pageSize}`;
  if (state.selectedDate) {
    url += `&date=${encodeURIComponent(state.selectedDate)}`;
  } else if (state.selectedMonth && state.selectedMonth !== 'all') {
    url += `&month=${encodeURIComponent(state.selectedMonth)}`;
  }
  if (state.selectedType && state.selectedType !== 'all') {
    url += `&type=${encodeURIComponent(state.selectedType)}`;
  }
  if (state.selectedCategory && state.selectedCategory !== 'all') {
    url += `&category=${encodeURIComponent(state.selectedCategory)}`;
  }
  if (state.searchQuery) {
    url += `&search=${encodeURIComponent(state.searchQuery)}`;
  }
  if (state.sortBy) {
    url += `&sort_by=${encodeURIComponent(state.sortBy)}&sort_dir=${encodeURIComponent(state.sortDir || 'desc')}`;
  }
  _syncTxSortIndicators();
  _syncTxToolbarState();

  try {
    const res = await window.apiFetch(url);
    const data = await res.json();
    const items = data.items || data.transactions || [];
    state.lastItems = items;

    state.totalTransactions = data.total || items.length;
    if (countBadge) countBadge.textContent = `${state.totalTransactions} items`;

    if (items.length === 0) {
      if (tbody) {
        tbody.innerHTML = `
          <tr>
            <td colspan="5" class="py-10 px-4 text-center">
              <div class="w-11 h-11 rounded-full pastel-mint flex items-center justify-center mx-auto mb-2.5">
                <i data-lucide="wallet" class="w-5 h-5"></i>
              </div>
              <p class="text-xs font-bold text-[#352116] dark:text-[#F4F5F3] mb-3">No transactions${state.selectedDate ? ' · ' + formatDate(state.selectedDate) : ''}</p>
              <div class="flex items-center justify-center gap-2">
                ${state.selectedDate ? `<button type="button" onclick="selectFinanceDate(null)" class="px-3 py-1.5 rounded-xl bg-[#F4F3EF] dark:bg-white/[0.08] text-[#352116] dark:text-[#F4F5F3] text-xs font-bold hover:bg-[#EAE8E2] dark:hover:bg-white/[0.14] transition cursor-pointer">Whole month</button>` : ''}
                <button type="button" onclick="openAddTransactionModal()" class="soft-cta-btn px-3 py-1.5 rounded-xl text-xs font-bold transition cursor-pointer">+ Add Tx</button>
              </div>
            </td>
          </tr>
        `;
        lucide.createIcons({ root: tbody });
      }
      if (paginationInfo) paginationInfo.textContent = '0 - 0 of 0';
      updatePaginationControls();
      return;
    }

    const startIdx = (state.currentPage - 1) * state.pageSize + 1;
    const endIdx = Math.min(state.currentPage * state.pageSize, state.totalTransactions);
    if (paginationInfo) paginationInfo.textContent = `${startIdx} - ${endIdx} of ${state.totalTransactions}`;

    const tbl = tbody ? tbody.closest('table') : null;
    const amtTh = tbl ? tbl.querySelector('thead th:nth-child(4)') : null;
    if (amtTh) {
      amtTh.classList.remove('w-[100px]');
      amtTh.classList.add('w-[118px]', 'sm:w-[132px]');
    }
    if (tbody) {
      tbody.innerHTML = '';
      items.forEach(t => {
        const isExp = t.type === 'expense';
        const isTransfer = t.type === 'transfer';
        const amountSign = isTransfer ? '⇄ ' : (isExp ? '-' : '+');
        const amountClass = isTransfer
          ? 'text-[#3E5247] font-semibold tabular-nums'
          : (isExp ? 'text-[#C25E3A] font-semibold tabular-nums' : 'text-[#526F5D] font-semibold tabular-nums');

        const catColor = window.getCategorySoftColor ? window.getCategorySoftColor(t.category) : '#18181B';

        let timeStr = '';
        if (t.created_at) {
          const tsPart = t.created_at.includes(' ')
            ? t.created_at.split(' ')[1]
            : (t.created_at.includes('T') ? t.created_at.split('T')[1] : '');
          if (tsPart) timeStr = tsPart.slice(0, 5);
        }

        const safeNote = t.note ? escapeHtml(t.note) : '';
        const tr = document.createElement('tr');
        tr.className = 'hover:bg-[#F2E4DC]/40 transition group cursor-pointer';
        tr.setAttribute('data-tx-row', String(t.id));
        tr.onclick = (ev) => {
          if (ev.target && ev.target.closest('button')) return;
          openTransactionInspector(t.id);
        };
        tr.innerHTML = `
          <td class="py-3 px-2 sm:px-3 font-medium text-[#6F7C6B] whitespace-nowrap align-top tabular-nums">
            <div>${formatDate(t.date)}</div>
            ${timeStr ? `<div class="text-[11px] text-[#9BA59D] font-normal">${timeStr}</div>` : ''}
          </td>
          <td class="py-3 px-2 sm:px-3 align-top min-w-0">
            <div class="font-semibold text-[#352116] text-xs whitespace-normal break-words leading-snug line-clamp-1" title="${escapeHtml(t.raw_description || t.description)}">
              ${escapeHtml(t.description || t.raw_description)}
            </div>
            <div class="mt-0.5 flex items-center gap-1.5 text-[11px] text-[#6F7C6B] truncate">
              <span class="sm:hidden inline-flex items-center gap-1 shrink-0">
                <span class="w-1.5 h-1.5 rounded-full" style="background-color: ${catColor}"></span>
                <span>${escapeHtml(displayCategoryName(t.category))}</span>
              </span>
              ${safeNote ? `<span class="truncate text-[#3E5247] font-medium">${safeNote}</span>` : ''}
            </div>
          </td>
          <td class="py-3 px-2 align-top hidden sm:table-cell">
            <span class="apple-badge-calm inline-flex items-center gap-1.5 max-w-full bg-[#FFF0E9]/70 border border-[#BABDB2]/60 rounded-full px-2.5 py-0.5 text-[11px] font-medium text-[#352116]">
              <span class="w-2 h-2 rounded-full shrink-0" style="background-color: ${catColor}"></span>
              <span class="truncate">${escapeHtml(displayCategoryName(t.category))}</span>
            </span>
          </td>
          <td class="py-3 px-2 sm:px-3 text-right whitespace-nowrap align-top">
            <span class="${amountClass} text-xs inline-block max-w-full">
              ${amountSign}${formatMoney(t.amount)} ₫
            </span>
          </td>
          <td class="py-3 px-1 text-center whitespace-nowrap align-top">
            <button type="button" onclick="openTransactionInspector(${t.id})" title="Inspect transaction" class="p-1 rounded-lg text-[#9BA59D] group-hover:text-[#352116] transition cursor-pointer">
              <i data-lucide="chevron-right" class="w-3.5 h-3.5"></i>
            </button>
          </td>
        `;
        tbody.appendChild(tr);
      });

      lucide.createIcons({ root: tbody });
    }
    updatePaginationControls();

  } catch (err) {
    console.error('Failed to load transactions', err);
    if (tbody) {
      tbody.innerHTML = '<tr><td colspan="5" class="py-6 text-center text-xs text-[#D05D0A]">Could not load transactions. <button type="button" onclick="loadTransactions()" class="ml-2 px-2.5 py-1 rounded-lg bg-[#3E5247] text-[#FFF9F6] font-bold cursor-pointer">Retry</button></td></tr>';
    }
  }
}

function updatePaginationControls() {
  const totalPages = Math.ceil(state.totalTransactions / state.pageSize) || 1;
  const prevBtn = document.getElementById('prevPageBtn');
  const nextBtn = document.getElementById('nextPageBtn');
  const pageContainer = document.getElementById('pageNumbersContainer');

  if (prevBtn) prevBtn.disabled = state.currentPage <= 1;
  if (nextBtn) nextBtn.disabled = state.currentPage >= totalPages;

  if (pageContainer) {
    pageContainer.innerHTML = `Page ${state.currentPage} / ${totalPages}`;
  }
}

async function toggleRefundTransaction(transId, isCurrentlyRefund) {
  const newCategory = isCurrentlyRefund ? 'Other' : 'Refund / Excluded';
  try {
    const res = await fetch(`/api/transactions/${transId}/category`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category: newCategory })
    });
    if (!res.ok) throw new Error('Failed to update transaction');
    showToast(isCurrentlyRefund ? 'Restored to Total Income' : 'Marked as Refund (excluded from Income, keep in Net Balance)', 'success');
    await refreshDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function closeTransactionInspector() {
  const modal = document.getElementById('txInspectorModal');
  if (modal) modal.remove();
}

function _openReceiptPreviewWindow(receiptUrl) {
  if (!receiptUrl) return;
  const s = String(receiptUrl);
  if (!s.startsWith('data:')) {
    window.open(s, '_blank', 'noopener,noreferrer');
    return;
  }
  const match = s.match(/^data:([^;]+);base64,(.+)$/i);
  if (!match) return;
  try {
    const mime = match[1];
    const bin = atob(match[2]);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const blobUrl = URL.createObjectURL(new Blob([bytes], { type: mime }));
    window.open(blobUrl, '_blank', 'noopener,noreferrer');
    setTimeout(() => URL.revokeObjectURL(blobUrl), 60000);
  } catch (_) {
    showToast('Unable to open receipt preview', 'error');
  }
}

function openTransactionInspector(transId) {
  const t = (state.lastItems || []).find((x) => Number(x.id) === Number(transId));
  if (!t) return;
  closeTransactionInspector();

  const isExp = t.type === 'expense';
  const isTransfer = t.type === 'transfer';
  const sign = isTransfer ? '⇄ ' : (isExp ? '-' : '+');
  const amtCls = isTransfer ? 'text-[#3E5247]' : (isExp ? 'text-[#C25E3A]' : 'text-[#526F5D]');
  const cats = (state.categories || []).filter((c) => c.name !== 'Uncategorized' && c.name !== 'Chưa phân loại');
  const catOptions = cats.map((c) => `<option value="${escapeHtml(c.name)}" ${c.name === t.category ? 'selected' : ''}>${escapeHtml(displayCategoryName(c.name))}</option>`).join('');
  const canRefund = t.type === 'income' || t.category === 'Refund / Excluded';

  const receiptStr = String(t.receipt_url || '');
  const hasReceipt = Boolean(receiptStr || t.has_receipt);
  const _buildReceiptPreviewHtml = (url) => {
    const s = String(url || '');
    const isImg = Boolean(s && (/^data:image\//i.test(s) || /\.(png|jpe?g|webp|gif)(\?|$)/i.test(s)));
    if (!s) return hasReceipt ? '<span class="text-[11px] text-[#6F7C6B]">Loading receipt...</span>' : '<span></span>';
    return `<div class="flex items-center gap-3 min-w-0">
         ${isImg ? `<button type="button" data-tx-receipt-open="1" class="shrink-0 cursor-pointer"><img src="${escapeHtml(s)}" alt="Receipt thumbnail" class="w-11 h-11 rounded-xl object-cover border border-[#BABDB2]/50 dark:border-white/[0.12]"></button>` : ''}
         <button type="button" data-tx-receipt-open="1" class="text-xs font-semibold text-[#3E5247] dark:text-[#A7D7B8] hover:underline truncate cursor-pointer">View Receipt ↗</button>
       </div>`;
  };
  const receiptPreviewHtml = _buildReceiptPreviewHtml(receiptStr);

  const overlay = document.createElement('div');
  overlay.id = 'txInspectorModal';
  overlay.setAttribute('role', 'dialog');
  overlay.setAttribute('aria-modal', 'true');
  overlay.className = 'apple-modal-backdrop fixed inset-0 z-[1100] flex items-end sm:items-center justify-center bg-[#0F1110]/35 backdrop-blur-sm p-0 sm:p-4';
  overlay.onclick = (ev) => { if (ev.target === overlay) closeTransactionInspector(); };
  overlay.innerHTML = `
    <div class="modal-dialog-bottomsheet bg-[#FFF9F6] border border-[#BABDB2]/70 dark:border-white/[0.1] rounded-t-[24px] sm:rounded-3xl w-full max-w-md p-5 sm:p-6 shadow-2xl space-y-4">
      <div class="sheet-handle md:hidden"></div>
      <div class="flex items-start justify-between gap-3 border-b border-[#BABDB2]/40 dark:border-white/[0.08] pb-3">
        <div class="min-w-0">
          <div class="text-[11px] font-semibold text-[#6F7C6B] tabular-nums">${formatDate(t.date)}${t.created_at ? ' · ' + escapeHtml(String(t.created_at).slice(11, 16)) : ''}</div>
          <h3 class="text-base font-bold text-[#352116] dark:text-[#F4F5F3] break-words mt-0.5">${escapeHtml(t.description || t.raw_description || 'Transaction')}</h3>
        </div>
        <button type="button" onclick="closeTransactionInspector()" class="w-7 h-7 rounded-full bg-[#F2E4DC] dark:bg-white/[0.08] text-[#352116] dark:text-[#F4F5F3] flex items-center justify-center hover:opacity-80 cursor-pointer shrink-0">
          <i data-lucide="x" class="w-4 h-4"></i>
        </button>
      </div>
      <div class="text-2xl font-semibold tabular-nums tracking-tight ${amtCls}">${sign}${formatMoney(t.amount)} ₫</div>
      <div class="apple-inset-group rounded-2xl border border-[#BABDB2]/50 bg-[#FFF0E9]/30 overflow-hidden text-xs">
        <div class="apple-inset-row px-3 py-2.5 flex items-center justify-between gap-3">
          <label for="txInspectorCatSelect" class="font-semibold text-[#6F7C6B] shrink-0">Category</label>
          <select id="txInspectorCatSelect" class="bg-transparent text-right text-xs font-semibold text-[#352116] dark:text-[#F4F5F3] outline-none cursor-pointer max-w-[65%]">
            ${catOptions}
          </select>
        </div>
        <div class="apple-inset-row flex-col !items-stretch gap-1 px-3 py-2.5">
          <label for="txInspectorNoteInput" class="block font-semibold text-[#6F7C6B]">Note</label>
          <input id="txInspectorNoteInput" type="text" value="${escapeHtml(t.note || '')}" placeholder="Add a note..." class="w-full bg-transparent text-xs text-[#352116] dark:text-[#F4F5F3] outline-none placeholder-[#9BA59D]">
        </div>
        <div class="apple-inset-row px-3 py-2.5 flex items-center justify-between gap-2">
          <div id="txInspectorReceiptPreview" class="min-w-0">${receiptPreviewHtml}</div>
          <label class="px-2.5 py-1 rounded-lg bg-[#F4F3EF] dark:bg-white/[0.08] hover:bg-[#EAE8E2] dark:hover:bg-white/[0.14] text-[#352116] dark:text-[#F4F5F3] text-[11px] font-semibold cursor-pointer shrink-0">
            <span>${hasReceipt ? 'Replace Receipt' : 'Attach Receipt'}</span>
            <input id="txInspectorReceiptInput" type="file" accept="image/*,.pdf" class="hidden">
          </label>
        </div>
      </div>
      <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[#BABDB2]/40 dark:border-white/[0.08]">
        <div class="flex items-center gap-2">
          ${canRefund ? `<button type="button" onclick="closeTransactionInspector(); toggleRefundTransaction(${t.id}, ${t.category === 'Refund / Excluded'})" class="px-3 py-1.5 rounded-xl bg-[#F2E4DC] dark:bg-white/[0.08] text-[#352116] dark:text-[#F4F5F3] text-xs font-semibold hover:opacity-90 cursor-pointer">${t.category === 'Refund / Excluded' ? 'Restore Income' : 'Mark Refund'}</button>` : ''}
          <button type="button" onclick="closeTransactionInspector(); deleteTransaction(${t.id})" class="px-3 py-1.5 rounded-xl bg-[#FCEEED] text-[#C25E3A] text-xs font-semibold hover:opacity-90 cursor-pointer">Delete</button>
        </div>
        <button type="button" id="txInspectorSaveBtn" class="px-4 py-1.5 rounded-xl bg-[#3E5247] text-[#FFF9F6] text-xs font-semibold hover:bg-[#2F4037] cursor-pointer">Save</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
  if (window.lucide) lucide.createIcons({ root: overlay });

  const bindReceiptOpen = (url) => {
    overlay.querySelectorAll('[data-tx-receipt-open="1"]').forEach((btn) => {
      btn.addEventListener('click', () => _openReceiptPreviewWindow(url));
    });
  };
  if (receiptStr) {
    bindReceiptOpen(receiptStr);
  } else if (t.has_receipt) {
    fetch(`/api/transactions/${t.id}/receipt`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        const loadedUrl = data && data.receipt_url ? String(data.receipt_url) : '';
        const host = document.getElementById('txInspectorReceiptPreview');
        if (!host || !overlay.isConnected) return;
        if (loadedUrl) {
          host.innerHTML = _buildReceiptPreviewHtml(loadedUrl);
          bindReceiptOpen(loadedUrl);
        } else {
          host.innerHTML = '';
        }
      })
      .catch(() => {
        const host = document.getElementById('txInspectorReceiptPreview');
        if (host) host.innerHTML = '';
      });
  }

  const receiptInput = document.getElementById('txInspectorReceiptInput');
  if (receiptInput) {
    receiptInput.onchange = async () => {
      const f = receiptInput.files && receiptInput.files[0];
      if (!f) return;
      const fd = new FormData();
      fd.append('file', f);
      try {
        const upRes = await fetch(`/api/transactions/${t.id}/receipt`, { method: 'POST', body: fd });
        const upData = await upRes.json().catch(() => ({}));
        if (!upRes.ok) throw new Error(upData.detail || `HTTP ${upRes.status}`);
        showToast('Receipt attached', 'success');
        closeTransactionInspector();
        await loadTransactions();
      } catch (err) {
        showToast(err.message || 'Receipt upload failed', 'error');
      }
    };
  }

  const saveBtn = document.getElementById('txInspectorSaveBtn');
  if (saveBtn) {
    saveBtn.onclick = async () => {
      const nextCat = document.getElementById('txInspectorCatSelect')?.value;
      const nextNote = document.getElementById('txInspectorNoteInput')?.value || '';
      saveBtn.disabled = true;
      try {
        if (nextNote.trim() !== String(t.note || '').trim()) {
          const nr = await fetch(`/api/transactions/${t.id}/note`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ note: nextNote.trim() })
          });
          if (!nr.ok) throw new Error('Failed to save note');
        }
        if (nextCat && nextCat !== t.category) {
          await handleInlineCategoryChange(t.id, nextCat);
        } else {
          await loadTransactions();
        }
        closeTransactionInspector();
      } catch (err) {
        showToast(err.message || 'Could not update transaction', 'error');
        saveBtn.disabled = false;
      }
    };
  }
}

function editTransactionNoteFromEl(el) {
  if (!el) return;
  const transId = Number(el.getAttribute('data-tx-id'));
  const currentNote = el.getAttribute('data-tx-note') || '';
  return editTransactionNote(transId, currentNote);
}

async function editTransactionNote(transId, currentNote = '') {
  let nextNote = null;
  if (typeof window.openFormModal === 'function') {
    const formRes = await window.openFormModal({
      title: 'Transaction Note',
      submitText: 'Save Note',
      fields: [
        {
          name: 'note',
          label: 'Note (e.g. Uống ở An, trả tiền nhóm...)',
          type: 'text',
          value: currentNote || '',
          placeholder: 'Enter note...'
        }
      ]
    });
    if (!formRes) return;
    nextNote = formRes.note ?? '';
  } else {
    const val = window.prompt('Enter transaction note:', currentNote || '');
    if (val === null) return;
    nextNote = val;
  }
  try {
    const res = await fetch(`/api/transactions/${transId}/note`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note: String(nextNote || '').trim() })
    });
    if (!res.ok) throw new Error('Failed to save note');
    showToast('Transaction note saved', 'success');
    await loadTransactions();
  } catch (err) {
    showToast(err.message || 'Could not save note', 'error');
  }
}

function changePage(delta) {
  const totalPages = Math.ceil(state.totalTransactions / state.pageSize) || 1;
  const newPage = state.currentPage + delta;
  if (newPage >= 1 && newPage <= totalPages) {
    state.currentPage = newPage;
    loadTransactions();
  }
}

function onPageSizeChange() {
  const sel = document.getElementById('pageSizeSelect');
  if (sel) state.pageSize = parseInt(sel.value, 10);
  state.currentPage = 1;
  loadTransactions();
}

function onFilterChange() {
  const typeFilter = document.getElementById('typeFilter');
  const catFilter = document.getElementById('categoryFilter');
  if (typeFilter) state.selectedType = typeFilter.value;
  if (catFilter) state.selectedCategory = catFilter.value;
  _syncTxToolbarState();
  state.currentPage = 1;
  loadTransactions();
}

function setQuickTypeFilter(type) {
  state.selectedType = type || 'all';
  const typeFilter = document.getElementById('typeFilter');
  if (typeFilter) typeFilter.value = state.selectedType;
  _syncTxToolbarState();
  state.currentPage = 1;
  loadTransactions();
}

function setTransactionSort(col) {
  if (state.sortBy === col) {
    state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
  } else {
    state.sortBy = col;
    state.sortDir = (col === 'amount' || col === 'date') ? 'desc' : 'asc';
  }
  state.currentPage = 1;
  loadTransactions();
}

function resetTransactionFilters() {
  state.selectedType = 'all';
  state.selectedCategory = 'all';
  state.searchQuery = '';
  state.selectedDate = null;
  state.sortBy = 'date';
  state.sortDir = 'desc';
  const tf = document.getElementById('typeFilter');
  const cf = document.getElementById('categoryFilter');
  const si = document.getElementById('searchInput');
  if (tf) tf.value = 'all';
  if (cf) cf.value = 'all';
  if (si) si.value = '';
  renderFinanceCalendar(state.selectedMonth);
  _syncTxToolbarState();
  state.currentPage = 1;
  loadTransactions();
}

function _syncTxSortIndicators() {
  document.querySelectorAll('[data-tx-sort]').forEach((btn) => {
    const col = btn.getAttribute('data-tx-sort');
    const active = col === state.sortBy;
    btn.classList.toggle('is-sorted', active);
    const arrow = btn.querySelector('[data-sort-arrow]');
    if (arrow) {
      arrow.textContent = active ? (state.sortDir === 'asc' ? '↑' : '↓') : '';
    }
  });
}

function _syncTxToolbarState() {
  document.querySelectorAll('[data-tx-type-pill]').forEach((btn) => {
    btn.classList.toggle('is-active', btn.getAttribute('data-tx-type-pill') === (state.selectedType || 'all'));
  });
  const resetBtn = document.getElementById('txResetFiltersBtn');
  if (resetBtn) {
    const hasFilter = Boolean(
      (state.selectedType && state.selectedType !== 'all') ||
      (state.selectedCategory && state.selectedCategory !== 'all') ||
      (state.searchQuery && state.searchQuery.trim()) ||
      state.selectedDate ||
      state.sortBy !== 'date' ||
      state.sortDir !== 'desc'
    );
    resetBtn.classList.toggle('hidden', !hasFilter);
  }
}

let searchDebounce = null;
function onSearchChange() {
  clearTimeout(searchDebounce);
  searchDebounce = setTimeout(() => {
    const searchInput = document.getElementById('searchInput');
    if (searchInput) state.searchQuery = searchInput.value.trim();
    state.currentPage = 1;
    loadTransactions();
  }, 250);
}

// Inline Category Change in Table view
async function handleInlineCategoryChange(transactionId, newCategory) {
  try {
    const res = await fetch(`/api/transactions/${transactionId}/category`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category: newCategory })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Failed to update category');

    showToast(`Updated to "${displayCategoryName(newCategory)}" & rule learned!`, 'success');
    await refreshDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync(300);
  } catch (err) {
    showToast(err.message || 'Failed to update category', 'error');
  }
}

async function deleteTransaction(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Transaction',
    message: 'Are you sure you want to delete this transaction?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;

  try {
    const res = await fetch(`/api/transactions/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete transaction');

    showToast('Transaction deleted!', 'info');
    await refreshDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

// ----------------- BULK ACTIONS -----------------

async function triggerAICategorize() {
  try {
    showToast('AI is scanning and re-categorizing transactions...', 'info');
    const res = await fetch('/api/ai/categorize-pending', { method: 'POST' });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'AI categorization failed');
    showToast(`AI categorized ${data.updated_count || 0} transactions!`, 'success');
    await refreshDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function resetAllData() {
  const resForm = await window.openFormModal({
    title: 'Reset All Transactions',
    subtitle: 'WARNING: This will permanently delete all transactions in the database.',
    submitText: 'Delete All',
    danger: true,
    fields: [
      { name: 'confirmText', label: 'Type "DELETE" to confirm', placeholder: 'DELETE', required: true }
    ]
  });
  if (!resForm || resForm.confirmText.trim() !== 'DELETE') {
    if (resForm !== null) showToast('Data deletion cancelled', 'info');
    return;
  }

  try {
    const res = await fetch('/api/reset-all', { method: 'POST' });
    const data = await res.json();
    showToast(data.message || 'Data refreshed!', 'info');
    state.selectedMonth = null;
    closeSettingsModal();
    await refreshDashboard();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function exportCSV() {
  const m = state.selectedMonth || 'all';
  const url = `/api/export/excel?month=${encodeURIComponent(m)}`;
  const a = document.createElement('a');
  a.href = url;
  a.download = `lifehub_finance_${m}.xlsx`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  showToast('Downloading multi-sheet Excel report (.xlsx)...', 'success');
}

// ----------------- MANUAL TRANSACTION MODAL -----------------

function _syncAddTransactionTypeSegmented(typeVal) {
  const sel = document.getElementById('transType');
  const val = ['expense', 'income', 'transfer'].includes(typeVal) ? typeVal : (sel ? sel.value : 'expense');
  if (sel && sel.value !== val) sel.value = val;
  if (typeof window.syncManualTransTypeUI === 'function') {
    window.syncManualTransTypeUI();
  }
  document.querySelectorAll('[data-trans-type], [data-trans-type-btn]').forEach((btn) => {
    const btnType = btn.getAttribute('data-trans-type') || btn.getAttribute('data-trans-type-btn');
    const active = btnType === val;
    btn.classList.toggle('is-active', active);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    btn.setAttribute('aria-selected', active ? 'true' : 'false');
  });
}

window.setAddTransactionType = function (typeVal) {
  if (typeof window.selectManualTransType === 'function') {
    window.selectManualTransType(typeVal);
  } else {
    _syncAddTransactionTypeSegmented(typeVal);
  }
};

function openAddTransactionModal() {
  if (!state.categories || state.categories.length === 0) {
    loadCategories();
  }
  const sel = document.getElementById('transType');
  if (sel && !sel.dataset.segSynced) {
    sel.dataset.segSynced = '1';
    sel.addEventListener('change', () => _syncAddTransactionTypeSegmented(sel.value));
    // Only inject fallback segmented control if HTML lacks #transTypeSegBar / [data-trans-type]
    if (!document.getElementById('transTypeSegBar') && !document.querySelector('[data-trans-type], [data-trans-type-btn]') && sel.parentElement) {
      const seg = document.createElement('div');
      seg.id = 'transTypeSegBar';
      seg.className = 'apple-segmented w-full grid grid-cols-3';
      seg.setAttribute('role', 'group');
      seg.setAttribute('aria-label', 'Transaction type');
      seg.innerHTML = [
        { v: 'expense', l: 'Expense' },
        { v: 'income', l: 'Income' },
        { v: 'transfer', l: 'Transfer' },
      ].map((o) => `<button type="button" data-trans-type="${o.v}" onclick="setAddTransactionType('${o.v}')" class="apple-seg-btn cursor-pointer">${o.l}</button>`).join('');
      sel.classList.add('hidden');
      sel.parentElement.insertBefore(seg, sel);
    }
  }
  _syncAddTransactionTypeSegmented((sel && sel.value) || 'expense');

  if (typeof openAnimatedModal === 'function') openAnimatedModal('addTransactionModal');
  else {
    const modal = document.getElementById('addTransactionModal');
    if (modal) modal.classList.remove('hidden');
  }
  const dateInput = document.getElementById('transDate');
  if (dateInput) dateInput.value = window.getLocalTodayIso();
  const descInput = document.getElementById('transDesc');
  if (descInput) descInput.value = '';
  const amountInput = document.getElementById('transAmount');
  if (amountInput) amountInput.value = '';
  const noteInput = document.getElementById('transNote');
  if (noteInput) noteInput.value = '';
}

function closeAddTransactionModal() {
  if (typeof closeAnimatedModal === 'function') closeAnimatedModal('addTransactionModal');
  else {
    const modal = document.getElementById('addTransactionModal');
    if (modal) modal.classList.add('hidden');
  }
}

async function saveManualTransaction() {
  const date = document.getElementById('transDate').value;
  const desc = document.getElementById('transDesc').value.trim();
  const amount = parseFloat(document.getElementById('transAmount').value);
  const type = document.getElementById('transType').value;
  const category = document.getElementById('transCategory').value;
  const note = document.getElementById('transNote')?.value.trim() || '';

  if (!date || !desc || isNaN(amount) || amount <= 0) {
    showToast('Please enter valid transaction details', 'error');
    return;
  }

  try {
    const payload = {
      date: date,
      description: desc,
      amount: amount,
      type: type,
      category: category
    };
    if (note) payload.note = note;
    const res = await fetch('/api/transactions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });

    if (!res.ok) throw new Error('Failed to add transaction');

    showToast('Transaction added!', 'success');
    closeAddTransactionModal();
    await refreshDashboard();
    if (window.scheduleAutoSync) window.scheduleAutoSync();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

// ----------------- SETTINGS MODAL, SEPAY & USER RULES -----------------

function openSettingsModal() {
  if (typeof openAnimatedModal === 'function') openAnimatedModal('settingsModal');
  else {
    const modal = document.getElementById('settingsModal');
    if (modal) modal.classList.remove('hidden');
  }
  loadSettings();
  loadUserRulesInSettings();
}

function closeSettingsModal() {
  if (typeof closeAnimatedModal === 'function') closeAnimatedModal('settingsModal');
  else {
    const modal = document.getElementById('settingsModal');
    if (modal) modal.classList.add('hidden');
  }
}

function copySepayWebhookUrl() {
  const input = document.getElementById('sepayWebhookUrlDisplay');
  const val = input ? input.value : 'https://surgust.io.vn/api/webhook/sepay';
  navigator.clipboard?.writeText(val).then(() => {
    showToast('SePay Webhook URL copied!', 'success');
  }).catch(() => {
    if (input) {
      input.select();
      document.execCommand('copy');
      showToast('SePay Webhook URL copied!', 'success');
    }
  });
}

async function syncSePayNow() {
  showToast('Pulling latest transactions from SePay...', 'info');
  try {
    const res = await fetch('/api/sepay/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ limit: 50 })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Failed to sync SePay');

    const lbl = document.getElementById('sepayLastSyncLabel');
    if (lbl && data.last_sync) lbl.textContent = `Last sync: ${data.last_sync}`;

    if (data.inserted > 0) {
      showToast(`Synced +${data.inserted} new transactions from SePay!`, 'success');
      await refreshDashboard();
      if (typeof loadDashboard === 'function') loadDashboard();
    } else {
      showToast(`Checked ${data.fetched || 0} transactions — no new items.`, 'info');
    }
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function loadUserRulesInSettings() {
  const container = document.getElementById('settingsRulesList');
  const countBadge = document.getElementById('rulesCountBadge');
  const catSelect = document.getElementById('newRuleCategory');
  if (catSelect && state.categories && state.categories.length > 0) {
    const currentVal = catSelect.value;
    catSelect.innerHTML = state.categories.map(c => `<option value="${escapeHtml(c.name)}">${escapeHtml(c.name)}</option>`).join('');
    if (currentVal) catSelect.value = currentVal;
  }
  if (!container) return;

  try {
    const res = await fetch('/api/rules');
    const rules = await res.json();
    if (countBadge) countBadge.textContent = `${rules.length} rules`;

    if (!rules.length) {
      container.innerHTML = '<p class="text-[11px] text-[#9BA59D] text-center py-2">No rules yet. When you change a transaction category, the app automatically learns it here.</p>';
      return;
    }

    container.innerHTML = rules.map(r => `
      <div class="flex items-center justify-between gap-2 bg-[#FFF9F6] border border-[#BABDB2]/80 rounded-xl px-2.5 py-1.5 text-[11px]">
        <div class="min-w-0 flex-1 flex items-center gap-1.5">
          <span class="font-mono font-bold text-[#352116] truncate">${escapeHtml(r.pattern)}</span>
          <span class="text-[#9BA59D]">→</span>
          <span class="font-bold text-[#3E5247] shrink-0">${escapeHtml(displayCategoryName(r.category))}</span>
        </div>
        <button type="button" onclick="deleteUserRuleFromSettings(${r.id})" class="p-1 text-[#9BA59D] hover:text-[#D05D0A] rounded-lg transition cursor-pointer shrink-0" title="Delete rule">
          <i data-lucide="x" class="w-3.5 h-3.5"></i>
        </button>
      </div>
    `).join('');
    if (window.lucide) lucide.createIcons({ root: container });
  } catch (err) {
    console.error('Failed to load rules', err);
  }
}

async function addUserRuleFromSettings() {
  const patEl = document.getElementById('newRulePattern');
  const catEl = document.getElementById('newRuleCategory');
  const pattern = patEl ? patEl.value.trim() : '';
  const category = catEl ? catEl.value : '';
  if (!pattern || !category) {
    showToast('Please enter a keyword and select a category', 'error');
    return;
  }
  try {
    const res = await fetch('/api/rules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pattern, category })
    });
    if (!res.ok) throw new Error('Failed to add rule');
    if (patEl) patEl.value = '';
    showToast(`Saved rule "${pattern}" → ${displayCategoryName(category)}`, 'success');
    await loadUserRulesInSettings();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function deleteUserRuleFromSettings(ruleId) {
  try {
    const res = await fetch(`/api/rules/${ruleId}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete rule');
    await loadUserRulesInSettings();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function loadSettings() {
  try {
    const res = await fetch('/api/settings');
    if (!res.ok) return;
    const data = await res.json();

    const sepayBadge = document.getElementById('sepayStatusBadge');
    if (sepayBadge) {
      if (data.sepay_webhook_configured && data.sepay_api_configured) {
        sepayBadge.textContent = 'Webhook + API Ready';
        sepayBadge.className = 'text-[11px] px-2 py-0.5 rounded-full font-bold bg-[#3E5247] text-[#FFF9F6]';
      } else if (data.sepay_webhook_configured || data.sepay_api_configured) {
        sepayBadge.textContent = data.sepay_webhook_configured ? 'Webhook Active' : 'API Active';
        sepayBadge.className = 'text-[11px] px-2 py-0.5 rounded-full font-bold bg-[#FCF0E3] text-[#9E4405] border border-[#E7A366]';
      } else {
        sepayBadge.textContent = 'Not configured';
        sepayBadge.className = 'text-[11px] px-2 py-0.5 rounded-full font-bold bg-[#FFF9F6] text-[#6F7C6B] border border-[#BABDB2]';
      }
    }

    const accInput = document.getElementById('settingsSepayAccount');
    if (accInput && data.sepay_account_number) accInput.value = data.sepay_account_number;

    const lastSyncEl = document.getElementById('sepayLastSyncLabel');
    if (lastSyncEl && data.sepay_last_sync) lastSyncEl.textContent = `Last sync: ${data.sepay_last_sync}`;

    const apiKeyInput = document.getElementById('settingsApiKey');
    if (apiKeyInput && data.gemini_api_key_masked) apiKeyInput.placeholder = `Saved (${data.gemini_api_key_masked})`;

    const sepayTokenInput = document.getElementById('settingsSepayToken');
    if (sepayTokenInput && data.sepay_api_configured) sepayTokenInput.placeholder = data.sepay_api_source === 'env' ? 'Set via Render ENV' : 'Token saved';

    const pinInput = document.getElementById('settingsAppPin');
    const pinBadge = document.getElementById('pinStatusBadge');
    if (pinBadge) {
      pinBadge.textContent = data.pin_enabled ? (data.pin_source === 'env' ? 'Enabled (ENV)' : 'Enabled') : 'Disabled';
      pinBadge.className = data.pin_enabled ? 'text-[11px] font-bold text-[#3E5247]' : 'text-[11px] font-bold text-[#6F7C6B]';
    }
    if (pinInput && data.pin_enabled) pinInput.placeholder = data.pin_source === 'env' ? 'Set via Render ENV' : 'PIN set (enter new to change)';
  } catch (err) {
    console.error('Failed to load settings', err);
  }
}

async function saveSettings() {
  const apiKey = document.getElementById('settingsApiKey')?.value.trim() || '';
  const sepayToken = document.getElementById('settingsSepayToken')?.value.trim() || '';
  const sepayAccount = document.getElementById('settingsSepayAccount')?.value.trim() || '';
  const appPin = document.getElementById('settingsAppPin')?.value.trim() || '';

  try {
    const payload = { ai_provider: 'gemini' };
    if (apiKey) payload.gemini_api_key = apiKey;
    if (sepayToken) payload.sepay_api_token = sepayToken;
    if (sepayAccount) payload.sepay_account_number = sepayAccount;
    if (appPin) payload.app_pin = appPin;

    const res = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });

    if (!res.ok) throw new Error('Failed to save settings');

    showToast('Settings saved!', 'success');
    closeSettingsModal();
    await loadSettings();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

window.exportFinanceReport = function (fmt = 'csv') {
  const m = state.selectedMonth || 'all';
  const format = fmt === 'html' ? 'html' : 'csv';
  window.open(`/api/finance/export-report?month=${encodeURIComponent(m)}&format=${format}`, '_blank', 'noopener');
};

function _ensureFinanceExportControls() {
  const addBtn = document.querySelector('#tableViewContainer button[onclick*="openAddTransactionModal"]');
  if (!addBtn || !addBtn.parentElement || document.getElementById('financeExportMenuWrap')) return;
  const wrap = document.createElement('div');
  wrap.id = 'financeExportMenuWrap';
  wrap.className = 'relative inline-flex items-center';
  wrap.innerHTML = `
    <button type="button" id="financeExportTriggerBtn" class="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-semibold rounded-xl bg-[#F4F3EF] dark:bg-white/[0.08] hover:bg-[#EAE8E2] dark:hover:bg-white/[0.14] text-[#352116] dark:text-[#F4F5F3] border border-[#BABDB2]/50 dark:border-white/[0.1] transition cursor-pointer" title="Export finance report">
      <i data-lucide="download" class="w-3.5 h-3.5"></i>
      <span class="hidden sm:inline">Export</span>
    </button>
    <div id="financeExportDropdown" class="hidden absolute right-0 top-full mt-1.5 w-36 material-chrome rounded-xl border border-[#BABDB2]/70 dark:border-white/[0.12] shadow-lg p-1 z-40 text-xs">
      <button type="button" id="financeExportCsvBtn" onclick="document.getElementById('financeExportDropdown')?.classList.add('hidden'); exportFinanceReport('csv')" class="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[#F2E4DC]/70 dark:hover:bg-white/[0.08] font-semibold text-[#352116] dark:text-[#F4F5F3] cursor-pointer">Export CSV</button>
      <button type="button" id="financeExportHtmlBtn" onclick="document.getElementById('financeExportDropdown')?.classList.add('hidden'); exportFinanceReport('html')" class="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[#F2E4DC]/70 dark:hover:bg-white/[0.08] font-semibold text-[#352116] dark:text-[#F4F5F3] cursor-pointer">Print Report</button>
    </div>
  `;
  addBtn.parentElement.insertBefore(wrap, addBtn);
  const trigger = document.getElementById('financeExportTriggerBtn');
  const menu = document.getElementById('financeExportDropdown');
  if (trigger && menu) {
    trigger.onclick = (ev) => {
      ev.stopPropagation();
      menu.classList.toggle('hidden');
    };
    if (!window._finExportDocBound) {
      window._finExportDocBound = true;
      document.addEventListener('pointerdown', (ev) => {
        const w = document.getElementById('financeExportMenuWrap');
        const m = document.getElementById('financeExportDropdown');
        if (m && w && !w.contains(ev.target)) m.classList.add('hidden');
      });
    }
  }
  if (window.lucide) lucide.createIcons({ root: wrap });
}

window.loadFinanceAccountsAndGoals = async function () {
  _ensureFinanceExportControls();
  const kpiWrap = document.getElementById('financeBalanceKpiWrap');
  if (!kpiWrap || !kpiWrap.parentElement) return;

  let host = document.getElementById('financeAccountsGoalsHost');
  if (!host) {
    host = document.createElement('div');
    host.id = 'financeAccountsGoalsHost';
    host.className = 'hidden flex flex-wrap items-center gap-2 bg-[#FFF9F6] rounded-2xl border border-[#BABDB2]/70 px-4 py-2.5 text-xs';
    kpiWrap.insertAdjacentElement('afterend', host);
  }

  try {
    const [accRes, goalRes] = await Promise.allSettled([
      fetch('/api/accounts'),
      fetch('/api/savings-goals'),
    ]);
    const accData = (accRes.status === 'fulfilled' && accRes.value.ok) ? await accRes.value.json().catch(() => ({})) : {};
    const goalData = (goalRes.status === 'fulfilled' && goalRes.value.ok) ? await goalRes.value.json().catch(() => ({})) : {};
    const accounts = Array.isArray(accData.accounts || accData.items) ? (accData.accounts || accData.items) : [];
    const goals = Array.isArray(goalData.goals || goalData.items) ? (goalData.goals || goalData.items) : [];

    if (!accounts.length && !goals.length) {
      host.classList.add('hidden');
      host.innerHTML = '';
      return;
    }

    const accHtml = accounts.slice(0, 4).map((a) => `
      <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl bg-[#F4F3EF] dark:bg-white/[0.08] border border-[#BABDB2]/40 dark:border-white/[0.1] font-semibold text-[#352116] dark:text-[#F4F5F3] tabular-nums">
        <span>${escapeHtml(a.name || 'Account')}</span>
        <span class="text-[#526F5D] dark:text-[#86B89A]">${formatCurrency(a.balance || 0)}</span>
      </span>
    `).join('');

    const goalsHtml = goals.slice(0, 3).map((g) => {
      const cur = Number(g.current_amount || 0);
      const tgt = Math.max(1, Number(g.target_amount || 1));
      const pct = Math.min(100, Math.round((cur / tgt) * 100));
      return `
        <span class="inline-flex items-center gap-2 px-2.5 py-1 rounded-xl bg-[#EEF1ED] dark:bg-[#526F5D]/20 text-[#3E5247] dark:text-[#D8EBE4] font-semibold tabular-nums">
          <span>${escapeHtml(g.title || g.name || 'Goal')}</span>
          <span class="w-10 h-1 rounded-full bg-[#3E5247]/20 dark:bg-white/20 overflow-hidden"><span class="block h-full bg-[#3E5247] dark:bg-[#86B89A]" style="width:${pct}%"></span></span>
          <span>${pct}%</span>
        </span>
      `;
    }).join('');

    host.classList.remove('hidden');
    host.innerHTML = `
      <span class="text-[11px] font-semibold uppercase tracking-wider text-[#6F7C6B] mr-1">Wallets</span>
      ${accHtml}
      ${goalsHtml}
    `;
  } catch (_) {
    // Keep silent if backend is initializing
  }
};
