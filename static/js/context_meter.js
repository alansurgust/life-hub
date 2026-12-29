// Bencho-inspired Context Meter (Vanilla HTML/CSS + Web Animations API)
// Used for Finance Expense Breakdown and Tasks Categories Breakdown.
(function () {
  const _states = new WeakMap();
  const TOTAL_DOTS = 200; // 20 cols x 10 rows (Bencho Field density)

  function _esc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatCompactCurrency(val) {
    const num = Number(val) || 0;
    const abs = Math.abs(num);
    if (abs >= 1e9) return `${(num / 1e9).toFixed(2).replace(/\.00$/, '')}B`;
    if (abs >= 1e6) return `${(num / 1e6).toFixed(2).replace(/\.?0+$/, '')}M`;
    if (abs >= 1e3) return `${(num / 1e3).toFixed(1).replace(/\.0$/, '')}K`;
    return `${Math.round(num)}đ`;
  }

  function formatCompactCount(val) {
    const num = Math.round(Number(val) || 0);
    if (Math.abs(num) >= 1000) return `${(num / 1000).toFixed(1).replace(/\.0$/, '')}K`;
    return String(num);
  }

  function _renderRoll(el, text, up) {
    if (!el) return;
    const prev = el.dataset.rollPrev || '';
    const chars = String(text || '').split('');
    const prevChars = prev.split('');
    const changedPlaces = [];

    el.innerHTML = '';
    const frag = document.createDocumentFragment();
    chars.forEach((c, i) => {
      const place = chars.length - 1 - i;
      const prevIdx = prevChars.length - 1 - place;
      const prevChar = prevIdx >= 0 ? prevChars[prevIdx] : '';
      if (!/[0-9]/.test(c)) {
        const sym = document.createElement('span');
        sym.className = 'ctx-sym';
        sym.textContent = c;
        frag.appendChild(sym);
        return;
      }
      const wheel = document.createElement('span');
      wheel.className = 'ctx-wheel';
      const digit = document.createElement('span');
      digit.className = 'ctx-digit';
      digit.textContent = c;
      wheel.appendChild(digit);
      frag.appendChild(wheel);
      if (prev && prevChar !== c) {
        changedPlaces.push({ el: digit, order: i });
      }
    });
    el.appendChild(frag);
    el.dataset.rollPrev = text;

    // Right-to-left place stability + 55ms left-to-right stagger pop-in
    const reducedMotion = typeof window.isReducedMotionPreferred === 'function' && window.isReducedMotionPreferred();
    if (!reducedMotion && changedPlaces.length && typeof el.animate === 'function') {
      const offsetY = up ? '0.18em' : '-0.18em';
      changedPlaces.forEach(({ el: digitEl, order }) => {
        if (typeof digitEl.animate !== 'function') return;
        digitEl.animate(
          [
            { transform: `translateY(${offsetY})`, opacity: 0, filter: 'blur(2px)' },
            { transform: 'translateY(0em)', opacity: 1, filter: 'blur(0px)' },
          ],
          {
            duration: 460,
            delay: Math.min(order * 55, 330),
            easing: 'cubic-bezier(0.34, 1.45, 0.64, 1)',
            fill: 'both',
          }
        );
      });
    }
  }

  function _allocateDots(items, windowTotal) {
    const out = [];
    const safeWindow = Math.max(windowTotal, items.reduce((s, it) => s + Math.max(0, it.value), 0), 1);
    const totalUsed = items.reduce((s, it) => s + Math.max(0, it.value), 0);
    const targetUsedDots = Math.min(TOTAL_DOTS, Math.max(items.length > 0 ? 1 : 0, Math.round((totalUsed / safeWindow) * TOTAL_DOTS)));

    // Proportional largest-remainder rounding across categories so small categories get >= 1 dot when used > 0
    const rawCounts = items.map((it) => (totalUsed > 0 ? (Math.max(0, it.value) / totalUsed) * targetUsedDots : 0));
    const counts = rawCounts.map((r, idx) => (items[idx].value > 0 ? Math.max(1, Math.floor(r)) : 0));
    let currentSum = counts.reduce((s, n) => s + n, 0);

    while (currentSum > targetUsedDots) {
      let maxIdx = -1;
      for (let i = 0; i < counts.length; i++) {
        if (counts[i] > 1 && (maxIdx === -1 || counts[i] > counts[maxIdx])) maxIdx = i;
      }
      if (maxIdx === -1) break;
      counts[maxIdx]--;
      currentSum--;
    }
    while (currentSum < targetUsedDots && items.length > 0) {
      let bestIdx = 0;
      let bestRem = -1;
      for (let i = 0; i < items.length; i++) {
        const rem = rawCounts[i] - counts[i];
        if (rem > bestRem) {
          bestRem = rem;
          bestIdx = i;
        }
      }
      counts[bestIdx]++;
      currentSum++;
    }

    items.forEach((it, idx) => {
      for (let j = 0; j < counts[idx] && out.length < TOTAL_DOTS; j++) {
        out.push(it.id);
      }
    });
    while (out.length < TOTAL_DOTS) out.push(null);
    return out;
  }

  function _applyHotState(state, hotId) {
    if (!state || !state.root) return;
    const prevTarget = state.lastTarget ?? state.restValue;
    const activeItem = hotId ? state.items.find((it) => it.id === hotId) : null;
    const targetVal = activeItem ? activeItem.value : state.restValue;
    const up = targetVal >= prevTarget;
    state.lastTarget = targetVal;
    state.hotId = activeItem ? activeItem.id : null;

    if (state.hotId) state.root.setAttribute('data-hot', state.hotId);
    else state.root.removeAttribute('data-hot');

    const numText = state.formatValue(targetVal);
    if (state.srEl) state.srEl.textContent = numText;
    _renderRoll(state.rollEl, numText, up);

    if (state.ofEl) {
      if (activeItem) {
        const pct = state.restValue > 0 ? ((activeItem.value / state.restValue) * 100).toFixed(1).replace(/\.0$/, '') : '0';
        const suffix = activeItem.subLabel ? ` · ${activeItem.subLabel}` : ` · ${pct}%`;
        state.ofEl.textContent = `${activeItem.label}${suffix}`;
      } else {
        state.ofEl.textContent = state.restSubtitle;
      }
    }

    state.segEls.forEach((el) => {
      const k = el.dataset.kind || '';
      const isRoom = el.classList.contains('ctx-seg-room');
      if (state.hotId && (isRoom || k !== state.hotId)) el.setAttribute('data-dim', 'true');
      else el.removeAttribute('data-dim');
    });

    state.dotEls.forEach((el) => {
      const k = el.dataset.kind || '';
      if (state.hotId && (!k || k !== state.hotId)) el.setAttribute('data-dim', 'true');
      else el.removeAttribute('data-dim');
    });

    state.chipEls.forEach((el) => {
      const k = el.dataset.kind || '';
      if (state.hotId && k === state.hotId) el.setAttribute('data-on', 'true');
      else el.removeAttribute('data-on');
    });

    if (typeof state.onHoverChange === 'function') {
      state.onHoverChange(state.hotId);
    }
  }

  function _renderTrackAndChips(state, triggerWave) {
    const { root, items, windowTotal, roomValue, mode, formatValue, onItemClick, emptyText } = state;
    if (!root) return;

    if (!items || items.length === 0) {
      root.innerHTML = `
        <div class="ctx-empty-state">
          <span>${_esc(emptyText || 'No data')}</span>
        </div>`;
      return;
    }

    const totalUsed = items.reduce((s, it) => s + Math.max(0, it.value), 0);
    const hasRoom = roomValue > 0.0001;
    const waveAttr = triggerWave ? ` data-wave="${state.waveParity ? 'a' : 'b'}"` : '';

    let trackHtml = '';
    if (mode === 'field') {
      const dotOwners = _allocateDots(items, windowTotal);
      const colorById = Object.fromEntries(items.map((it) => [it.id, it.color]));
      const labelById = Object.fromEntries(items.map((it) => [it.id, it.label]));
      trackHtml = `<div class="ctx-grid"${waveAttr} aria-hidden="true">`;
      const reducedMotion = typeof window.isReducedMotionPreferred === 'function' && window.isReducedMotionPreferred();
      dotOwners.forEach((ownerId, idx) => {
        if (ownerId) {
          const animateDot = triggerWave && !reducedMotion;
          const delay = animateDot ? Math.round((idx / TOTAL_DOTS) * 180) : 0;
          const styleStr = `--dot-color:${colorById[ownerId]};${delay ? `animation-delay:${delay}ms;` : ''}`;
          trackHtml += `<i class="ctx-dot${animateDot ? ' ctx-dot-pop' : ''}" data-kind="${_esc(ownerId)}" title="${_esc(labelById[ownerId])}" style="${styleStr}"></i>`;
        } else {
          trackHtml += `<i class="ctx-dot"></i>`;
        }
      });
      trackHtml += `</div>`;
    } else {
      trackHtml = `<div class="ctx-bar"${waveAttr} aria-hidden="true">`;
      items.forEach((it, idx) => {
        const isFirst = idx === 0;
        const isLast = !hasRoom && idx === items.length - 1;
        const rL = isFirst ? '6px' : '2px';
        const rR = isLast ? '6px' : '2px';
        const flexVal = Math.max(it.value, totalUsed * 0.008, 0.001);
        trackHtml += `<i class="ctx-seg" data-kind="${_esc(it.id)}" title="${_esc(it.label)}: ${_esc(formatValue(it.value))}" style="flex-grow:${flexVal};background:${it.color};border-radius:${rL} ${rR} ${rR} ${rL};--ctx-wave:${idx * 45}ms;--ctx-give:${idx === 0 ? 0.86 : 0.94};"></i>`;
      });
      if (hasRoom) {
        trackHtml += `<i class="ctx-seg ctx-seg-room" style="flex-grow:${roomValue};border-radius:2px 6px 6px 2px;"></i>`;
      }
      trackHtml += `</div>`;
    }

    const chipsHtml = `
      <div class="ctx-chips">
        ${items
          .map(
            (it) => `
          <button type="button" class="ctx-chip" data-kind="${_esc(it.id)}" title="${_esc(it.label)}: ${_esc(formatValue(it.value))}">
            <i class="ctx-swatch" style="background:${it.color}"></i>
            <span class="ctx-chip-label">${_esc(it.label)}</span>
          </button>`
          )
          .join('')}
      </div>`;

    root.innerHTML = `
      <div class="ctx-figure" aria-live="polite">
        <span class="ctx-num">
          <span class="ctx-sr">${_esc(formatValue(state.restValue))}</span>
          <span class="ctx-roll"></span>
        </span>
        <span class="ctx-of">${_esc(state.restSubtitle)}</span>
      </div>
      ${trackHtml}
      ${chipsHtml}
    `;

    state.srEl = root.querySelector('.ctx-sr');
    state.rollEl = root.querySelector('.ctx-roll');
    state.ofEl = root.querySelector('.ctx-of');
    state.segEls = Array.from(root.querySelectorAll('.ctx-seg'));
    state.dotEls = Array.from(root.querySelectorAll('.ctx-dot'));
    state.chipEls = Array.from(root.querySelectorAll('.ctx-chip'));
    state.lastTarget = state.restValue;

    _renderRoll(state.rollEl, formatValue(state.restValue), true);

    root.onpointerleave = () => _applyHotState(state, null);

    const trackEl = root.querySelector('.ctx-bar, .ctx-grid');
    if (trackEl) {
      trackEl.onpointerleave = () => _applyHotState(state, null);
    }

    state.segEls.forEach((seg) => {
      const k = seg.dataset.kind || null;
      const isRoom = seg.classList.contains('ctx-seg-room');
      seg.addEventListener('pointerenter', () => _applyHotState(state, isRoom ? null : k));
      if (!isRoom && k && typeof onItemClick === 'function') {
        seg.style.cursor = 'pointer';
        seg.addEventListener('click', () => onItemClick(k));
      }
    });

    state.dotEls.forEach((dot) => {
      const k = dot.dataset.kind || null;
      dot.addEventListener('pointerenter', () => _applyHotState(state, k));
      if (k && typeof onItemClick === 'function') {
        dot.style.cursor = 'pointer';
        dot.addEventListener('click', () => onItemClick(k));
      }
    });

    const chipsWrap = root.querySelector('.ctx-chips');
    if (chipsWrap) chipsWrap.onpointerleave = () => _applyHotState(state, null);

    state.chipEls.forEach((chip) => {
      const k = chip.dataset.kind;
      chip.addEventListener('pointerenter', () => _applyHotState(state, k));
      chip.addEventListener('focus', () => _applyHotState(state, k));
      chip.addEventListener('blur', () => _applyHotState(state, null));
      if (typeof onItemClick === 'function') {
        chip.style.cursor = 'pointer';
        chip.addEventListener('click', () => onItemClick(k));
      }
    });
  }

  function _updateToggleButton(btn, mode) {
    if (!btn) return;
    const isField = mode === 'field';
    btn.textContent = isField ? 'Bar' : 'Field';
    if (isField) btn.setAttribute('data-quiet', 'true');
    else btn.removeAttribute('data-quiet');
    btn.setAttribute('aria-pressed', isField ? 'true' : 'false');
    btn.title = isField ? 'Switch to Bar view' : 'Switch to 200-dot Field view';
  }

  window.ContextMeterUI = {
    formatCompactCurrency,
    formatCompactCount,

    render(container, config) {
      const el = typeof container === 'string' ? document.getElementById(container) : container;
      if (!el) return null;

      let state = _states.get(el);
      const storageKey = config.storageKey || '';
      let defaultMode = 'bar';
      if (storageKey) {
        try {
          const saved = localStorage.getItem(storageKey);
          if (saved === 'bar' || saved === 'field') defaultMode = saved;
        } catch (_) {}
      }

      const sortedItems = [...(config.items || [])]
        .filter((it) => Number(it.value) > 0)
        .sort((a, b) => Number(b.value) - Number(a.value));

      const restValue = sortedItems.reduce((s, it) => s + Number(it.value), 0);
      const windowTotal = Math.max(Number(config.windowTotal) || 0, restValue);
      const roomValue = windowTotal > restValue ? windowTotal - restValue : 0;

      if (!state) {
        state = {
          root: el,
          mode: config.forceMode || config.initialMode || defaultMode,
          waveParity: false,
          hotId: null,
        };
        _states.set(el, state);
      } else if (config.forceMode) {
        state.mode = config.forceMode;
      }

      state.items = sortedItems;
      state.restValue = restValue;
      state.windowTotal = windowTotal;
      state.roomValue = roomValue;
      state.restSubtitle = config.restSubtitle || '';
      state.emptyText = config.emptyText || 'No data';
      state.formatValue = config.formatValue || formatCompactCount;
      state.onItemClick = config.onItemClick || null;
      state.onHoverChange = config.onHoverChange || null;

      const toggleBtn = config.toggleButtonId ? document.getElementById(config.toggleButtonId) : null;
      if (toggleBtn) {
        _updateToggleButton(toggleBtn, state.mode);
        toggleBtn.onclick = () => {
          state.mode = state.mode === 'bar' ? 'field' : 'bar';
          state.waveParity = !state.waveParity;
          if (storageKey) {
            try { localStorage.setItem(storageKey, state.mode); } catch (_) {}
          }
          _updateToggleButton(toggleBtn, state.mode);
          _renderTrackAndChips(state, true);
        };
      }

      _renderTrackAndChips(state, false);
      return state;
    },

    highlight(container, id) {
      const el = typeof container === 'string' ? document.getElementById(container) : container;
      const state = el ? _states.get(el) : null;
      if (state) _applyHotState(state, id || null);
    },
  };
})();
