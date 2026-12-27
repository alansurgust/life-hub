// ==========================================================================
// SHADCN/UI PRIMITIVES FOR LIFE HUB OS (Zero-Build Vanilla Port)
// 1) Command Palette (Ctrl+K / Cmd+K)
// 2) Sonner Stacked Toasts
// 3) Shadcn Chart.js Defaults & Tooltip Polisher
// ==========================================================================

(function () {
  function _esc(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // ---------------- 1. SONNER / DYNAMIC ISLAND TOASTS ----------------
  function showSonnerToast(message, type = 'info') {
    const container = document.getElementById('toastContainer');
    if (!container) return;

    while (container.children.length >= 4) {
      container.firstElementChild?.remove();
    }

    const kind = (type === 'success' || type === 'error') ? type : 'info';
    const toast = document.createElement('div');
    toast.className = `sc-toast sc-toast-${kind} pointer-events-auto`;
    toast.setAttribute('role', 'status');

    const left = document.createElement('div');
    left.className = 'flex items-center gap-2.5 min-w-0';

    const dot = document.createElement('span');
    dot.className = 'sc-toast-dot';

    const text = document.createElement('span');
    text.className = 'leading-snug break-words';
    text.textContent = String(message ?? '');

    left.appendChild(dot);
    left.appendChild(text);

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'w-5 h-5 rounded-full flex items-center justify-center opacity-60 hover:opacity-100 hover:bg-black/5 dark:hover:bg-white/10 transition cursor-pointer shrink-0';
    closeBtn.setAttribute('aria-label', 'Dismiss');
    closeBtn.innerHTML = '<i data-lucide="x" class="w-3 h-3"></i>';

    let dismissTimer = null;
    let dismissed = false;
    const dismiss = () => {
      if (dismissed) return;
      dismissed = true;
      if (dismissTimer) clearTimeout(dismissTimer);
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(-6px) scale(0.97)';
      setTimeout(() => toast.remove(), 180);
    };
    const armTimer = (ms = 3600) => {
      if (dismissTimer) clearTimeout(dismissTimer);
      dismissTimer = setTimeout(dismiss, ms);
    };

    closeBtn.addEventListener('click', dismiss);
    toast.addEventListener('mouseenter', () => {
      if (dismissTimer) clearTimeout(dismissTimer);
    });
    toast.addEventListener('mouseleave', () => armTimer(1800));

    toast.appendChild(left);
    toast.appendChild(closeBtn);
    container.appendChild(toast);
    if (window.lucide) window.lucide.createIcons({ root: closeBtn });
    else closeBtn.textContent = '×';

    armTimer(3600);
  }

  window.__scShowToast = showSonnerToast;
  window.showToast = showSonnerToast;

  // ---------------- 2. SHADCN CHART.JS DEFAULTS ----------------
  function applyShadcnChartDefaults() {
    if (typeof Chart === 'undefined' || !Chart.defaults) return;
    const t = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;

    if (window.APP_FONT_FAMILY) {
      Chart.defaults.font.family = window.APP_FONT_FAMILY;
    }
    Chart.defaults.font.size = 11;
    if (t) Chart.defaults.color = t.muted;

    const tip = Chart.defaults.plugins?.tooltip;
    if (tip) {
      tip.cornerRadius = 10;
      tip.padding = 10;
      tip.borderWidth = 1;
      tip.displayColors = true;
      tip.usePointStyle = true;
      tip.boxWidth = 8;
      tip.boxHeight = 8;
      tip.titleMarginBottom = 4;
      tip.titleFont = { family: window.APP_FONT_FAMILY || 'Inter, sans-serif', size: 12, weight: '700' };
      tip.bodyFont = { family: window.APP_FONT_FAMILY || 'Inter, sans-serif', size: 11.5, weight: '500' };
      if (t) {
        tip.backgroundColor = t.tooltipBg;
        tip.titleColor = t.tooltipTitle;
        tip.bodyColor = t.tooltipBody;
        tip.borderColor = t.tooltipBorder;
      }
    }

    if (Chart.defaults.elements?.bar) {
      Chart.defaults.elements.bar.borderRadius = 6;
    }

    // Re-apply tooltip styling to active Chart instances on theme toggle
    if (Chart.instances && t) {
      const list = typeof Chart.instances.values === 'function'
        ? Array.from(Chart.instances.values())
        : Object.values(Chart.instances);
      list.forEach((chart) => {
        if (!chart?.options) return;
        if (typeof window.applyThemeToChart === 'function') {
          window.applyThemeToChart(chart);
        }
      });
    }
  }

  window.initShadcnChartDefaults = applyShadcnChartDefaults;
  window.addEventListener('lh:themechange', applyShadcnChartDefaults);

  // ---------------- 3. COMMAND PALETTE (CTRL+K / CMD+K) ----------------
  const _cmdState = {
    open: false,
    query: '',
    activeIndex: 0,
    items: [],
  };

  function _isPinLocked() {
    if (document.documentElement.classList.contains('pin-prelocked')) return true;
    const pinOv = document.getElementById('pinLockOverlay');
    return Boolean(pinOv && !pinOv.classList.contains('hidden'));
  }

  function _safeSwitchTab(tab, opts) {
    if (typeof window.switchLifeTab === 'function') {
      window.switchLifeTab(tab);
    } else if (typeof window.switchTab === 'function') {
      window.switchTab(tab);
    }
    if (opts?.subPlanner && typeof window.switchPlannerSubTab === 'function') {
      setTimeout(() => window.switchPlannerSubTab(opts.subPlanner), 40);
    }
  }

  function _buildStaticCommands() {
    const isDark = document.documentElement.classList.contains('warm-dark');
    return [
      // Quick Actions
      {
        id: 'act-tx',
        group: 'Quick Actions',
        icon: 'plus-circle',
        label: 'Add Transaction',
        hint: 'Finance',
        keywords: 'add expense income chi tieu thu nhap giao dich',
        run: () => {
          _safeSwitchTab('finance');
          if (typeof window.openAddTransactionModal === 'function') window.openAddTransactionModal();
        },
      },
      {
        id: 'act-event',
        group: 'Quick Actions',
        icon: 'calendar-plus',
        label: 'Add Calendar Event',
        hint: 'Calendar',
        keywords: 'add event schedule lich hen google calendar',
        run: () => {
          _safeSwitchTab('calendar');
          if (typeof window.openCalendarEventModal === 'function') {
            window.openCalendarEventModal(window.calState?.selectedDate);
          }
        },
      },
      {
        id: 'act-task',
        group: 'Quick Actions',
        icon: 'check-square',
        label: 'Quick Add Task',
        hint: 'Planner',
        keywords: 'add todo task viec can lam planner',
        run: () => {
          _safeSwitchTab('todos', { subPlanner: 'todos' });
          setTimeout(() => document.getElementById('todoQuickTitle')?.focus(), 80);
        },
      },
      {
        id: 'act-english',
        group: 'Quick Actions',
        icon: 'mic',
        label: 'Log Speaking Session',
        hint: 'English',
        keywords: 'log english speaking practice noi tieng anh',
        run: () => {
          _safeSwitchTab('english');
          if (typeof window.openEnglishSessionModal === 'function') window.openEnglishSessionModal();
        },
      },
      {
        id: 'act-theme',
        group: 'Quick Actions',
        icon: isDark ? 'sun' : 'moon',
        label: isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode',
        hint: 'Theme',
        keywords: 'dark light mode theme giao dien sang toi',
        run: () => {
          if (typeof window.toggleWarmDarkMode === 'function') window.toggleWarmDarkMode();
        },
      },
      {
        id: 'act-sync-gcal',
        group: 'Quick Actions',
        icon: 'refresh-cw',
        label: 'Sync Google Calendar',
        hint: 'Sync',
        keywords: 'sync google calendar dong bo lich',
        run: () => {
          if (typeof window.syncCalendarNow === 'function') window.syncCalendarNow();
        },
      },
      {
        id: 'act-settings',
        group: 'Quick Actions',
        icon: 'settings',
        label: 'Open Settings',
        hint: 'System',
        keywords: 'settings pin api backup cau hinh',
        run: () => {
          if (typeof window.openSettingsModal === 'function') window.openSettingsModal();
        },
      },
      // Navigation
      { id: 'nav-dash', group: 'Navigate', icon: 'home', label: 'Overview Dashboard', hint: 'Tab', keywords: 'overview home dashboard tong quan', run: () => _safeSwitchTab('dashboard') },
      { id: 'nav-fin', group: 'Navigate', icon: 'wallet', label: 'Finance & Cashflow', hint: 'Tab', keywords: 'finance money budget debt tai chinh chi tieu', run: () => _safeSwitchTab('finance') },
      { id: 'nav-subs', group: 'Navigate', icon: 'repeat', label: 'Subscriptions', hint: 'Tab', keywords: 'subscriptions recurring bills goi dang ky', run: () => _safeSwitchTab('subscriptions') },
      { id: 'nav-cal', group: 'Navigate', icon: 'calendar-days', label: 'XCalendar (Schedule / Week / Month)', hint: 'Tab', keywords: 'calendar schedule day 3day week month lich', run: () => _safeSwitchTab('calendar') },
      { id: 'nav-todos', group: 'Navigate', icon: 'list-todo', label: 'Planner — Tasks', hint: 'Tab', keywords: 'planner tasks todo viec can lam', run: () => _safeSwitchTab('todos', { subPlanner: 'todos' }) },
      { id: 'nav-habits', group: 'Navigate', icon: 'flame', label: 'Planner — Habits', hint: 'Tab', keywords: 'planner habits streak thoi quen', run: () => _safeSwitchTab('todos', { subPlanner: 'habits' }) },
      { id: 'nav-routes', group: 'Navigate', icon: 'navigation', label: 'Routes & Commute', hint: 'Tab', keywords: 'routes bus commute map di chuyen tuyen duong', run: () => _safeSwitchTab('routes') },
      { id: 'nav-health', group: 'Navigate', icon: 'heart-pulse', label: 'Health & Sleep', hint: 'Tab', keywords: 'health sleep heart steps mi band suc khoe giac ngu', run: () => _safeSwitchTab('health') },
      { id: 'nav-study', group: 'Navigate', icon: 'graduation-cap', label: 'HUST Academic & Exams', hint: 'Tab', keywords: 'hust study gpa exams lich thi hoc tap', run: () => _safeSwitchTab('study') },
      { id: 'nav-eng', group: 'Navigate', icon: 'languages', label: 'English Speaking Tracker', hint: 'Tab', keywords: 'english vocab flashcards speaking tieng anh', run: () => _safeSwitchTab('english') },
      { id: 'nav-journal', group: 'Navigate', icon: 'book-open', label: 'Daily Journal Timeline', hint: 'Tab', keywords: 'journal diary notes nhat ky', run: () => _safeSwitchTab('journal') },
    ];
  }

  function _buildDynamicSearchHits(q) {
    const hits = [];
    const ql = q.toLowerCase();

    // 1) Loaded Transactions
    const txs = (window.state && Array.isArray(window.state.lastItems)) ? window.state.lastItems : [];
    txs.forEach((t) => {
      const hay = `${t.description || ''} ${t.raw_description || ''} ${t.note || ''} ${t.category || ''}`.toLowerCase();
      if (hay.includes(ql)) {
        hits.push({
          id: `tx-${t.id}`,
          group: 'Transactions',
          icon: 'receipt',
          label: t.description || t.raw_description || 'Transaction',
          hint: `${t.date || ''} • ${Math.round(Number(t.amount || 0)).toLocaleString('vi-VN')} ₫`,
          run: () => {
            _safeSwitchTab('finance');
            const inp = document.getElementById('searchInput');
            if (inp) {
              inp.value = t.description || t.raw_description || '';
              if (typeof window.onSearchChange === 'function') window.onSearchChange();
            }
          },
        });
      }
    });

    // 2) Loaded Tasks
    const todos = (window.lifeState && Array.isArray(window.lifeState.todos)) ? window.lifeState.todos : [];
    todos.forEach((td) => {
      if (`${td.title || ''} ${td.category || ''}`.toLowerCase().includes(ql)) {
        hits.push({
          id: `todo-${td.id}`,
          group: 'Tasks',
          icon: 'check-circle-2',
          label: td.title || 'Task',
          hint: td.due_date || td.category || 'Task',
          run: () => _safeSwitchTab('todos', { subPlanner: 'todos' }),
        });
      }
    });

    // 3) Loaded Calendar Events
    const calEvs = (window.calState && Array.isArray(window.calState.events)) ? window.calState.events : [];
    calEvs.forEach((ev) => {
      if (`${ev.title || ''} ${ev.location || ''}`.toLowerCase().includes(ql)) {
        hits.push({
          id: `cal-${ev.id}`,
          group: 'Calendar Events',
          icon: 'calendar',
          label: ev.title || 'Event',
          hint: `${ev.date || ''} ${ev.time ? '• ' + ev.time : ''}`,
          run: () => {
            _safeSwitchTab('calendar');
            if (typeof window.jumpToSearchResult === 'function') {
              setTimeout(() => window.jumpToSearchResult(ev.id, ev.date), 80);
            }
          },
        });
      }
    });

    return hits.slice(0, 8);
  }

  const RECENT_TABS_KEY = 'lh_cmd_recent_tabs';
  const DEFAULT_RECENT_TAB_IDS = ['nav-dash', 'nav-fin', 'nav-todos', 'nav-cal'];

  function _getRecentTabIds() {
    try {
      const raw = JSON.parse(localStorage.getItem(RECENT_TABS_KEY) || 'null');
      if (Array.isArray(raw) && raw.length) return raw.slice(0, 4);
    } catch (_) {}
    return DEFAULT_RECENT_TAB_IDS;
  }

  function _recordRecentTabId(cmdId) {
    if (!cmdId || !String(cmdId).startsWith('nav-')) return;
    try {
      const next = [cmdId, ..._getRecentTabIds().filter((id) => id !== cmdId)].slice(0, 4);
      localStorage.setItem(RECENT_TABS_KEY, JSON.stringify(next));
    } catch (_) {}
  }

  function _filterCommands(q) {
    const trimmed = String(q || '').trim().toLowerCase();
    const base = _buildStaticCommands();
    if (!trimmed) {
      const quick = base.filter((it) => it.group === 'Quick Actions');
      const recentIds = _getRecentTabIds();
      const byId = new Map(base.filter((it) => it.group === 'Navigate').map((it) => [it.id, it]));
      const recentNav = recentIds.map((id) => byId.get(id)).filter(Boolean);
      return [...quick, ...recentNav];
    }

    const staticMatches = base.filter((item) => {
      const hay = `${item.label} ${item.hint || ''} ${item.keywords || ''}`.toLowerCase();
      return hay.includes(trimmed);
    });
    const dynamicMatches = _buildDynamicSearchHits(trimmed);
    return [...staticMatches, ...dynamicMatches];
  }

  function _ensureCommandDom() {
    let overlay = document.getElementById('scCommandOverlay');
    if (overlay) return overlay;

    overlay = document.createElement('div');
    overlay.id = 'scCommandOverlay';
    overlay.className = 'sc-cmd-overlay hidden';
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', 'Command Palette');
    overlay.innerHTML = `
      <div class="sc-cmd-panel material-chrome transition-all duration-150 ease-out origin-top opacity-0 scale-[0.98]" onclick="event.stopPropagation()">
        <div class="sc-cmd-input-wrap">
          <i data-lucide="search" class="w-4 h-4 text-[var(--muted-foreground)] shrink-0"></i>
          <input id="scCommandInput" type="text" class="sc-cmd-input text-[15px]" placeholder="Search tabs, tasks, events or run a command..." autocomplete="off">
          <button type="button" id="scCommandClearBtn" aria-label="Clear search" class="hidden w-5 h-5 rounded-full items-center justify-center text-[var(--muted-foreground)] hover:text-[var(--foreground)] hover:bg-black/5 dark:hover:bg-white/10 transition cursor-pointer shrink-0">
            <i data-lucide="x" class="w-3 h-3"></i>
          </button>
          <span class="sc-kbd">ESC</span>
        </div>
        <div id="scCommandList" class="sc-cmd-list"></div>
        <div class="sc-cmd-footer hidden sm:flex">
          <div class="flex items-center gap-2">
            <span class="sc-kbd">↑↓</span><span>Navigate</span>
            <span class="sc-kbd">↵</span><span>Open</span>
          </div>
          <span class="text-[11px] opacity-70">Type to search all tabs</span>
        </div>
      </div>
    `;
    overlay.addEventListener('click', () => window.closeCommandPalette());
    document.body.appendChild(overlay);

    const input = document.getElementById('scCommandInput');
    const clearBtn = document.getElementById('scCommandClearBtn');
    const syncClearBtn = () => {
      if (!clearBtn || !input) return;
      if (input.value.trim()) {
        clearBtn.classList.remove('hidden');
        clearBtn.classList.add('inline-flex');
      } else {
        clearBtn.classList.add('hidden');
        clearBtn.classList.remove('inline-flex');
      }
    };
    if (clearBtn && input) {
      clearBtn.addEventListener('click', () => {
        input.value = '';
        _cmdState.query = '';
        _cmdState.activeIndex = 0;
        syncClearBtn();
        _renderCommandList();
        input.focus();
      });
    }
    if (input) {
      input.addEventListener('input', (e) => {
        _cmdState.query = e.target.value;
        _cmdState.activeIndex = 0;
        syncClearBtn();
        _renderCommandList();
      });
      input.addEventListener('keydown', (e) => {
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          if (_cmdState.items.length) {
            _cmdState.activeIndex = (_cmdState.activeIndex + 1) % _cmdState.items.length;
            _syncCommandActive();
          }
        } else if (e.key === 'ArrowUp') {
          e.preventDefault();
          if (_cmdState.items.length) {
            _cmdState.activeIndex = (_cmdState.activeIndex - 1 + _cmdState.items.length) % _cmdState.items.length;
            _syncCommandActive();
          }
        } else if (e.key === 'Enter') {
          e.preventDefault();
          const chosen = _cmdState.items[_cmdState.activeIndex];
          if (chosen) _executeCommandItem(chosen);
        } else if (e.key === 'Escape') {
          e.preventDefault();
          window.closeCommandPalette();
        }
      });
    }
    return overlay;
  }

  function _syncCommandActive() {
    const listEl = document.getElementById('scCommandList');
    if (!listEl) return;
    const btns = listEl.querySelectorAll('[data-cmd-idx]');
    btns.forEach((b) => {
      const idx = Number(b.getAttribute('data-cmd-idx'));
      const active = idx === _cmdState.activeIndex;
      b.setAttribute('data-active', active ? 'true' : 'false');
      if (active) b.scrollIntoView({ block: 'nearest' });
    });
  }

  function _executeCommandItem(item) {
    if (item && item.id) _recordRecentTabId(item.id);
    window.closeCommandPalette();
    if (item && typeof item.run === 'function') {
      item.run();
    }
  }

  function _renderCommandList() {
    const listEl = document.getElementById('scCommandList');
    if (!listEl) return;
    const items = _filterCommands(_cmdState.query);
    _cmdState.items = items;
    if (_cmdState.activeIndex >= items.length) _cmdState.activeIndex = 0;

    if (!items.length) {
      listEl.innerHTML = `<div class="py-8 text-center text-xs text-[var(--muted-foreground)]">No results found for "${_esc(_cmdState.query)}".</div>`;
      return;
    }

    const grouped = new Map();
    items.forEach((it, idx) => {
      if (!grouped.has(it.group)) grouped.set(it.group, []);
      grouped.get(it.group).push({ it, idx });
    });

    let html = '';
    let groupIdx = 0;
    for (const [groupName, entries] of grouped.entries()) {
      if (groupIdx > 0) {
        html += '<div class="my-1 border-t border-black/[0.06] dark:border-white/[0.08]"></div>';
      }
      groupIdx += 1;
      html += `<div class="sc-cmd-group-label">${_esc(groupName)}</div>`;
      html += entries.map(({ it, idx }) => `
        <button type="button" data-no-ripple="true" data-cmd-idx="${idx}" data-active="${idx === _cmdState.activeIndex ? 'true' : 'false'}" class="sc-cmd-item">
          <span class="flex items-center gap-2.5 min-w-0">
            <i data-lucide="${_esc(it.icon || 'chevron-right')}" class="w-4 h-4 text-[var(--muted-foreground)] shrink-0"></i>
            <span class="truncate">${_esc(it.label)}</span>
          </span>
          ${it.hint ? `<span class="sc-cmd-item-sub shrink-0">${_esc(it.hint)}</span>` : ''}
        </button>
      `).join('');
    }
    listEl.innerHTML = html;

    listEl.querySelectorAll('[data-cmd-idx]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-cmd-idx'));
        _executeCommandItem(_cmdState.items[idx]);
      });
    });

    if (window.lucide) window.lucide.createIcons({ root: listEl });
  }

  window.openCommandPalette = function () {
    if (_isPinLocked()) return;
    const overlay = _ensureCommandDom();
    _cmdState.open = true;
    _cmdState.query = '';
    _cmdState.activeIndex = 0;
    overlay.classList.remove('hidden');
    const panel = overlay.querySelector('.sc-cmd-panel');
    if (panel) {
      requestAnimationFrame(() => {
        panel.classList.remove('opacity-0', 'scale-[0.98]');
        panel.classList.add('opacity-100', 'scale-100');
      });
    }
    const clearBtn = document.getElementById('scCommandClearBtn');
    if (clearBtn) {
      clearBtn.classList.add('hidden');
      clearBtn.classList.remove('inline-flex');
    }
    const inp = document.getElementById('scCommandInput');
    if (inp) {
      inp.value = '';
      setTimeout(() => inp.focus(), 10);
    }
    _renderCommandList();
    if (window.lucide) window.lucide.createIcons({ root: overlay });
  };

  window.closeCommandPalette = function () {
    const overlay = document.getElementById('scCommandOverlay');
    if (overlay) {
      const panel = overlay.querySelector('.sc-cmd-panel');
      if (panel) {
        panel.classList.add('opacity-0', 'scale-[0.98]');
        panel.classList.remove('opacity-100', 'scale-100');
      }
      overlay.classList.add('hidden');
    }
    _cmdState.open = false;
  };

  // ---------------- 4. MOBILE MORE SHEET & SETTINGS SEGMENTS ----------------
  const MORE_TABS = new Set(['subscriptions', 'routes', 'health', 'study', 'english', 'journal']);

  let _moreSheetCloseTimer = null;

  window.closeMobileMoreSheet = function () {
    const sheet = document.getElementById('mobileMoreNavSheet');
    if (sheet) {
      sheet.classList.remove('modal-visible');
      if (_moreSheetCloseTimer) clearTimeout(_moreSheetCloseTimer);
      _moreSheetCloseTimer = setTimeout(() => {
        if (!sheet.classList.contains('modal-visible')) {
          sheet.classList.add('hidden');
        }
        _moreSheetCloseTimer = null;
      }, 180);
    }
    const moreBtn = document.getElementById('mobileNav_more');
    if (moreBtn) moreBtn.setAttribute('aria-expanded', 'false');
  };

  window.toggleMobileMoreSheet = function (forceState) {
    const sheet = document.getElementById('mobileMoreNavSheet');
    if (!sheet) return;
    const openNow = !sheet.classList.contains('hidden');
    const nextOpen = typeof forceState === 'boolean' ? forceState : !openNow;
    if (nextOpen) {
      if (_moreSheetCloseTimer) {
        clearTimeout(_moreSheetCloseTimer);
        _moreSheetCloseTimer = null;
      }
      sheet.classList.remove('hidden');
      requestAnimationFrame(() => sheet.classList.add('modal-visible'));
      if (window.lucide) window.lucide.createIcons({ root: sheet });
      const moreBtn = document.getElementById('mobileNav_more');
      if (moreBtn) moreBtn.setAttribute('aria-expanded', 'true');
    } else {
      window.closeMobileMoreSheet();
    }
  };

  window.syncManualTransTypeUI = function () {
    const sel = document.getElementById('transType');
    const bar = document.getElementById('transTypeSegBar');
    if (!sel || !bar) return;
    const val = String(sel.value || 'expense');
    bar.querySelectorAll('[data-trans-type]').forEach((btn) => {
      const active = btn.getAttribute('data-trans-type') === val;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  };

  window.selectManualTransType = function (val) {
    const sel = document.getElementById('transType');
    if (!sel) return;
    sel.value = String(val || 'expense');
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    window.syncManualTransTypeUI();
  };

  function _syncMobileMoreButtonHighlight() {
    const moreBtn = document.getElementById('mobileNav_more');
    if (!moreBtn) return;
    const cur = (typeof window.lifeState !== 'undefined' && window.lifeState.currentTab) ? String(window.lifeState.currentTab) : '';
    moreBtn.setAttribute('aria-selected', MORE_TABS.has(cur) ? 'true' : 'false');
  }

  function _syncSegmentedIndicator(container) {
    if (!container || container.nodeType !== 1) return;
    if (container.offsetWidth === 0 || container.getClientRects().length === 0) return;

    let indicator = container.querySelector(':scope > .apple-seg-indicator');
    if (!indicator) {
      indicator = document.createElement('span');
      indicator.className = 'apple-seg-indicator';
      indicator.setAttribute('aria-hidden', 'true');
      container.prepend(indicator);
    }

    const activeBtn = container.querySelector('.apple-seg-btn.is-active')
      || container.querySelector('.apple-seg-btn[aria-selected="true"]')
      || container.querySelector('.apple-seg-btn[aria-pressed="true"]');

    if (!activeBtn || activeBtn.offsetWidth === 0) {
      indicator.style.opacity = '0';
      container.classList.remove('has-sliding-indicator');
      return;
    }

    container.querySelectorAll(':scope > .apple-seg-btn').forEach((btn) => {
      if (btn.classList.contains('bg-[#FFF9F6]') || btn.classList.contains('shadow-2xs')) {
        btn.classList.remove('bg-[#FFF9F6]', 'shadow-2xs');
      }
    });

    const contRect = container.getBoundingClientRect();
    const btnRect = activeBtn.getBoundingClientRect();
    if (contRect.width <= 0 || btnRect.width <= 0) {
      indicator.style.opacity = '0';
      container.classList.remove('has-sliding-indicator');
      return;
    }

    const left = btnRect.left - contRect.left + (container.scrollLeft || 0) - (container.clientLeft || 0);
    const top = btnRect.top - contRect.top + (container.scrollTop || 0) - (container.clientTop || 0);
    const snapImmediate = !indicator.style.width || indicator.style.opacity === '0';

    container.classList.add('has-sliding-indicator');
    if (snapImmediate) indicator.style.transition = 'none';
    indicator.style.opacity = '1';
    indicator.style.width = `${Math.round(btnRect.width * 100) / 100}px`;
    indicator.style.height = `${Math.round(btnRect.height * 100) / 100}px`;
    indicator.style.transform = `translate3d(${Math.round(left * 100) / 100}px, ${Math.round(top * 100) / 100}px, 0)`;
    if (snapImmediate) {
      void indicator.offsetWidth;
      indicator.style.transition = '';
    }
  }

  let _segSyncRaf = 0;
  let _segMo = null;
  let _segRo = null;
  const _observedSegs = new WeakSet();

  function _observeSegmentedContainers() {
    document.querySelectorAll('.apple-segmented').forEach((el) => {
      if (_observedSegs.has(el)) return;
      _observedSegs.add(el);
      if (_segMo) {
        _segMo.observe(el, {
          attributes: true,
          attributeFilter: ['class', 'aria-selected', 'aria-pressed'],
          subtree: true,
        });
      }
      if (_segRo) _segRo.observe(el);
    });
  }

  window.syncAllSlidingSegmentedIndicators = function () {
    if (_segSyncRaf) cancelAnimationFrame(_segSyncRaf);
    _segSyncRaf = requestAnimationFrame(() => {
      _segSyncRaf = 0;
      _observeSegmentedContainers();
      document.querySelectorAll('.apple-segmented').forEach(_syncSegmentedIndicator);
    });
  };

  function _initSegmentedObservers() {
    if (window._lhSegObserversBound) return;
    window._lhSegObserversBound = true;

    _segMo = new MutationObserver((mutations) => {
      for (let i = 0; i < mutations.length; i++) {
        const m = mutations[i];
        if (m.target && m.target.classList && m.target.classList.contains('apple-seg-indicator')) continue;
        window.syncAllSlidingSegmentedIndicators();
        break;
      }
    });

    if (typeof ResizeObserver !== 'undefined') {
      _segRo = new ResizeObserver(() => window.syncAllSlidingSegmentedIndicators());
    }
    _observeSegmentedContainers();
    window.addEventListener('resize', () => window.syncAllSlidingSegmentedIndicators());
    window.addEventListener('lh:themechange', () => window.syncAllSlidingSegmentedIndicators());
    window.syncAllSlidingSegmentedIndicators();
  }

  window.switchSettingsTab = function (segKey) {
    const key = String(segKey || 'bank');
    document.querySelectorAll('#settingsSegmentedBar .apple-seg-btn').forEach((btn) => {
      const active = btn.getAttribute('data-settings-seg') === key;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    document.querySelectorAll('#settingsModal [data-settings-pane]').forEach((pane) => {
      pane.classList.toggle('hidden', pane.getAttribute('data-settings-pane') !== key);
    });
    window.syncAllSlidingSegmentedIndicators();
  };

  function _syncPlatformShortcutHint() {
    const isMac = /(Mac|iPhone|iPad|iPod)/i.test((navigator.platform || navigator.userAgent || ''));
    const label = isMac ? '⌘K' : 'Ctrl K';
    document.querySelectorAll('#headerCmdKbd, .sc-cmd-trigger .sc-kbd').forEach((el) => {
      el.textContent = label;
    });
  }

  window.isReducedMotionPreferred = function () {
    return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  };

  window.replayTabStagger = function (sectionEl) {
    if (!sectionEl || sectionEl.nodeType !== 1) return;
    if (window.isReducedMotionPreferred()) return;

    const cards = [];
    const seen = new Set();
    const pushCard = (el) => {
      if (!el || el.nodeType !== 1 || seen.has(el)) return;
      if (el.classList.contains('hidden') || el.tagName === 'SCRIPT' || el.tagName === 'STYLE') return;
      if (el.getAttribute('role') === 'dialog') return;
      seen.add(el);
      cards.push(el);
    };

    Array.from(sectionEl.children).forEach((child) => {
      if (child.classList.contains('hidden') || child.tagName === 'SCRIPT' || child.tagName === 'STYLE') return;
      const isGrid = /\bgrid\b/.test(child.className || '');
      if (isGrid && child.children.length > 1 && child.children.length <= 12) {
        Array.from(child.children).forEach(pushCard);
      } else {
        pushCard(child);
      }
    });

    const targets = cards.slice(0, 8);
    if (!targets.length) return;

    targets.forEach((el) => el.classList.remove('v14-stagger'));
    void sectionEl.offsetWidth;
    targets.forEach((el, idx) => {
      el.style.setProperty('--stagger', String(idx));
      el.classList.add('v14-stagger');
    });
  };

  function _closeTopmostDialogOnEscape() {
    if (_cmdState.open) {
      window.closeCommandPalette();
      return true;
    }
    const more = document.getElementById('mobileMoreNavSheet');
    if (more && !more.classList.contains('hidden')) {
      window.closeMobileMoreSheet();
      return true;
    }
    const insp = document.getElementById('txInspectorModal');
    if (insp) {
      if (typeof window.closeTransactionInspector === 'function') window.closeTransactionInspector();
      else insp.remove();
      return true;
    }
    const dialogs = Array.from(document.querySelectorAll('[role="dialog"][aria-modal="true"]:not(.hidden)'))
      .filter((el) => el.id !== 'pinLockOverlay');
    const topDialog = dialogs[dialogs.length - 1];
    if (topDialog) {
      if (typeof window.closeAppModal === 'function') window.closeAppModal(topDialog.id);
      else {
        topDialog.classList.remove('modal-visible');
        topDialog.classList.add('hidden');
      }
      return true;
    }
    return false;
  }

  function _handleShortcutUrlParams() {
    try {
      const sp = new URLSearchParams(window.location.search || '');
      const tab = sp.get('tab');
      const sub = sp.get('sub');
      const action = sp.get('action');
      const drawer = sp.get('drawer');
      if (tab) {
        setTimeout(() => {
          _safeSwitchTab(tab, sub ? { subPlanner: sub } : undefined);
          if (action === 'add' && tab === 'finance' && typeof window.openAddTransactionModal === 'function') {
            setTimeout(() => window.openAddTransactionModal(), 120);
          }
        }, 120);
      }
      if (drawer === 'ai' && typeof window.toggleAiChatDrawer === 'function') {
        setTimeout(() => window.toggleAiChatDrawer(true), 160);
      }
    } catch (_) {}
  }

  document.addEventListener('click', (e) => {
    const el = e.target && e.target.closest ? e.target.closest('[data-action]') : null;
    if (!el) return;
    const action = el.getAttribute('data-action') || '';
    if (action === 'switch-tab') {
      const tab = el.getAttribute('data-tab');
      if (tab && typeof window.switchLifeTab === 'function') window.switchLifeTab(tab);
    } else if (action === 'open-settings') {
      if (typeof window.openSettingsModal === 'function') window.openSettingsModal();
    } else if (action === 'lock-app') {
      if (typeof window.lockAppNow === 'function') window.lockAppNow();
    } else if (action === 'sync-now') {
      if (typeof window.autoCloudSync === 'function') window.autoCloudSync(false);
    } else if (action === 'sw-reload') {
      if (typeof window.applySwUpdate === 'function') window.applySwUpdate();
      else window.location.reload();
    } else if (action === 'sw-dismiss') {
      if (typeof window.hideSwUpdateBanner === 'function') window.hideSwUpdateBanner();
      else document.getElementById('swUpdateBanner')?.classList.add('hidden');
    } else if (action === 'close-modal') {
      const targetId = el.getAttribute('data-target');
      if (targetId) {
        if (typeof window.closeAppModal === 'function') window.closeAppModal(targetId);
        else document.getElementById(targetId)?.classList.add('hidden');
      }
    }
  });

  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (_cmdState.open) window.closeCommandPalette();
      else window.openCommandPalette();
    } else if (e.key === 'Escape' && !e.defaultPrevented) {
      if (_closeTopmostDialogOnEscape()) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    }
  });

  document.addEventListener('DOMContentLoaded', () => {
    applyShadcnChartDefaults();
    _syncPlatformShortcutHint();
    _handleShortcutUrlParams();
    _initSegmentedObservers();
    if (window.isReducedMotionPreferred()) {
      document.documentElement.classList.add('reduced-motion');
    }
    if (typeof window.switchLifeTab === 'function' && !window.switchLifeTab.__lhMoreWrapped) {
      const origSwitch = window.switchLifeTab;
      const wrapped = function (tabName) {
        const res = origSwitch.apply(this, arguments);
        window.closeMobileMoreSheet();
        _syncMobileMoreButtonHighlight();
        window.syncAllSlidingSegmentedIndicators();
        return res;
      };
      wrapped.__lhMoreWrapped = true;
      window.switchLifeTab = wrapped;
    }
    _syncMobileMoreButtonHighlight();
    if (typeof window.openAddTransactionModal === 'function' && !window.openAddTransactionModal.__lhTransSegWrapped) {
      const origOpenTx = window.openAddTransactionModal;
      const wrappedOpenTx = function () {
        const res = origOpenTx.apply(this, arguments);
        window.syncManualTransTypeUI();
        window.syncAllSlidingSegmentedIndicators();
        return res;
      };
      wrappedOpenTx.__lhTransSegWrapped = true;
      window.openAddTransactionModal = wrappedOpenTx;
    }
  });
})();
