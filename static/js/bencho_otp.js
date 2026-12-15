// Bencho One-time Code (6-Box Liquid Goo PIN Screen)
// Pure vanilla implementation matching bencho.dev/blocks/one-time-code physics & transitions.
(function () {
  const N = 6;
  const W = 36;
  const H = 44;
  const G = 7;
  const CAP = 128;
  const CORNER = 12;
  const ROW_W = N * W + (N - 1) * G; // 251px
  const POP_MS = 260;
  const SHAKE_MS = 620;
  const MERGE_K = 0.075;
  const MERGE_ZETA = 0.42;
  const MERGE_D = 1 - 2 * MERGE_ZETA * Math.sqrt(MERGE_K);

  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const mix = (a, b, t) => a + (b - a) * t;
  const smooth = (a, b, v) => {
    const u = clamp((v - a) / (b - a), 0, 1);
    return u * u * (3 - 2 * u);
  };
  const isReducedMotion = () =>
    typeof window !== 'undefined' &&
    !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

  let _inst = null;

  function _mount() {
    const host = document.getElementById('pinOtpRoot');
    if (!host) return null;
    if (_inst && _inst.host === host) return _inst;

    const filterId = 'pinOtpGooFilter';
    host.innerHTML = `
      <div class="otp" data-phase="type">
        <div class="otp-scale">
          <div class="otp-row" style="width:${ROW_W}px;height:${H}px;">
            <div class="otp-goo" aria-hidden="true"></div>
            <div class="otp-slots" aria-hidden="true"></div>
            <i class="otp-caret" data-on="false"></i>
            <span class="otp-ok" style="opacity:0;" aria-hidden="true">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>
            </span>
            <input
              id="pinLoginInput"
              class="otp-field"
              type="tel"
              inputmode="numeric"
              autocomplete="one-time-code"
              data-1p-ignore
              data-lpignore="true"
              data-bwignore
              data-form-type="other"
              maxlength="${N}"
              aria-label="6-digit PIN"
              spellcheck="false"
            />
          </div>
        </div>
        <svg class="liq-defs" aria-hidden="true" focusable="false">
          <defs>
            <filter id="${filterId}" x="-50%" y="-50%" width="200%" height="200%" color-interpolation-filters="sRGB">
              <feGaussianBlur in="SourceGraphic" stdDeviation="3" result="smear" />
              <feColorMatrix in="smear" type="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 24 -12" />
            </filter>
          </defs>
        </svg>
      </div>
    `;

    const otpEl = host.querySelector('.otp');
    const gooEl = host.querySelector('.otp-goo');
    const slotsEl = host.querySelector('.otp-slots');
    const caretEl = host.querySelector('.otp-caret');
    const okEl = host.querySelector('.otp-ok');
    const inputEl = host.querySelector('#pinLoginInput');

    if (!isReducedMotion()) {
      gooEl.style.filter = `url(#${filterId})`;
    }

    const cellEls = [];
    const slotEls = [];
    const digitEls = new Array(N).fill(null);

    for (let i = 0; i < N; i++) {
      const cell = document.createElement('span');
      cell.className = 'otp-cell';
      cell.style.width = `${W}px`;
      cell.style.borderRadius = `${CORNER}px`;
      gooEl.appendChild(cell);
      cellEls.push(cell);

      const slot = document.createElement('span');
      slot.className = 'otp-slot';
      slot.style.width = `${W}px`;
      slotsEl.appendChild(slot);
      slotEls.push(slot);
    }

    const capEl = document.createElement('span');
    capEl.className = 'otp-cell';
    capEl.style.display = 'none';
    gooEl.appendChild(capEl);

    const state = {
      host,
      otpEl,
      gooEl,
      cellEls,
      capEl,
      slotEls,
      digitEls,
      caretEl,
      okEl,
      inputEl,
      code: '',
      phase: 'type',
      focus: false,
      caret: { x: W / 2, v: 0 },
      merge: { m: 0, v: 0, to: 0 },
      popAt: [],
      shookAt: 0,
      rafId: 0,
      timers: [],
      onComplete: null,
    };

    const setPhase = (ph) => {
      state.phase = ph;
      state.otpEl.setAttribute('data-phase', ph);
    };

    const syncDigits = () => {
      for (let i = 0; i < N; i++) {
        const ch = state.code[i] || '';
        const slot = state.slotEls[i];
        const prev = state.digitEls[i];
        if (!ch) {
          if (prev) {
            slot.innerHTML = '';
            state.digitEls[i] = null;
          }
          continue;
        }
        if (!prev || prev.dataset.char !== ch) {
          const span = document.createElement('span');
          span.className = 'otp-digit';
          span.dataset.char = ch;
          span.textContent = ch;
          slot.innerHTML = '';
          slot.appendChild(span);
          state.digitEls[i] = span;
        }
      }
    };

    const renderFrame = (now) => {
      const still = isReducedMotion();
      const raw = state.merge.m;
      const m = clamp(raw, 0, 1);
      const mid = (ROW_W - W) / 2;
      const since = now - state.shookAt;
      const shaking = state.phase === 'no' && since < SHAKE_MS && !still;
      const cellR = mix(CORNER, H / 2, smooth(0.15, 0.7, m));

      for (let i = 0; i < N; i++) {
        const homeX = i * (W + G);
        const shakeX = shaking
          ? 5 * Math.exp(-since / 190) * Math.sin((since / 1000) * Math.PI * 2 * 10 + i * 0.55)
          : 0;
        const x = mix(homeX, mid, m) + shakeX;

        let scale = 1;
        if (!still) {
          if (state.phase === 'check') {
            const u = ((now % 900) / 900) * (N + 2) - i;
            if (u > 0 && u < 2) scale = 1 - 0.07 * Math.sin((u / 2) * Math.PI);
          } else {
            const at = state.popAt[i];
            if (at !== undefined) {
              const u = (now - at) / POP_MS;
              if (u > 0 && u < 1) scale = 1 + 0.04 * Math.sin(Math.PI * u);
            }
          }
        }

        const cell = state.cellEls[i];
        cell.style.borderRadius = `${cellR.toFixed(2)}px`;
        cell.style.transform = `translateX(${x.toFixed(2)}px) scale(${scale.toFixed(3)})`;

        const slot = state.slotEls[i];
        slot.style.transform = `translateX(${x.toFixed(2)}px)`;
        slot.style.opacity = String(1 - smooth(0, 0.45, m));

        const digit = state.digitEls[i];
        if (digit) {
          const out =
            state.phase === 'no' && !still
              ? smooth(0, 1, (since - 300 - (N - 1 - i) * 45) / 220)
              : 0;
          digit.style.translate = `0 ${(out * 8).toFixed(2)}px`;
          digit.style.opacity = String(1 - out);
        }
      }

      const over = raw - 1;
      const capW = CAP * smooth(0.3, 1, m) * (1 + Math.max(-0.12, over) * 0.9);
      const capSy = 1 - Math.max(-0.12, over) * 0.55;
      if (capW > 0.5) {
        state.capEl.style.display = 'block';
        state.capEl.style.width = `${capW.toFixed(2)}px`;
        state.capEl.style.borderRadius = `${H / 2}px`;
        state.capEl.style.transform = `translateX(${((ROW_W - capW) / 2).toFixed(2)}px) scaleY(${capSy.toFixed(3)})`;
      } else {
        state.capEl.style.display = 'none';
      }

      const showCaret = state.phase === 'type' && state.focus && state.code.length < N && m < 0.08;
      state.caretEl.setAttribute('data-on', showCaret ? 'true' : 'false');
      state.caretEl.style.transform = `translateX(${(state.caret.x - 1).toFixed(2)}px) scaleX(${(1 + Math.min(5, Math.abs(state.caret.v) * 0.9)).toFixed(3)})`;

      const okAlpha = smooth(0.72, 1, m);
      state.okEl.style.opacity = String(okAlpha);
      state.okEl.style.scale = String(mix(0.92, 1, okAlpha));
    };

    const wake = () => {
      if (state.rafId) return;
      let prev = 0;
      const tick = (t) => {
        const dt = prev ? clamp((t - prev) / 16.67, 0, 2.5) : 1;
        prev = t;
        const still = isReducedMotion();
        let busy = false;

        const targetX = Math.min(state.code.length, N - 1) * (W + G) + W / 2;
        const k = state.caret;
        if (still) {
          k.x = targetX;
          k.v = 0;
        } else {
          k.v += (targetX - k.x) * 0.2 * dt;
          k.v *= Math.pow(0.62, dt);
          k.x += k.v * dt;
          if (Math.abs(targetX - k.x) < 0.05 && Math.abs(k.v) < 0.05) {
            k.x = targetX;
            k.v = 0;
          } else {
            busy = true;
          }
        }

        const mg = state.merge;
        if (mg.m !== mg.to || mg.v !== 0) {
          if (still) {
            mg.m = mg.to;
            mg.v = 0;
          } else {
            mg.v += (mg.to - mg.m) * MERGE_K * dt;
            mg.v *= Math.pow(MERGE_D, dt);
            mg.m += mg.v * dt;
            if (Math.abs(mg.to - mg.m) < 0.0008 && Math.abs(mg.v) < 0.0008) {
              mg.m = mg.to;
              mg.v = 0;
            } else {
              busy = true;
            }
          }
        }

        if (!still && state.phase === 'check') busy = true;
        if (!still && state.phase === 'no' && t - state.shookAt < SHAKE_MS + 200) busy = true;
        if (!still && state.popAt.some((at) => at !== undefined && t - at < POP_MS)) busy = true;

        renderFrame(t);
        state.rafId = busy ? requestAnimationFrame(tick) : 0;
      };
      state.rafId = requestAnimationFrame(tick);
    };

    const clearTimers = () => {
      state.timers.forEach((id) => window.clearTimeout(id));
      state.timers = [];
    };

    const submitCurrent = (val) => {
      setPhase('check');
      wake();
      if (typeof state.onComplete === 'function') {
        state.onComplete(val);
      } else if (typeof window.submitPinLogin === 'function') {
        window.submitPinLogin(null, val);
      }
    };

    inputEl.addEventListener('input', () => {
      if (state.phase !== 'type') {
        inputEl.value = state.code;
        return;
      }
      const next = (inputEl.value || '').replace(/\D/g, '').slice(0, N);
      if (inputEl.value !== next) inputEl.value = next;

      if (!isReducedMotion() && next.length > state.code.length) {
        const t0 = performance.now();
        for (let i = state.code.length; i < next.length; i++) {
          state.popAt[i] = t0 + (i - state.code.length) * 45;
        }
      }
      state.code = next;
      syncDigits();
      wake();

      if (next.length >= N) {
        const delay = isReducedMotion() ? 0 : 280;
        const tid = window.setTimeout(() => submitCurrent(next), delay);
        state.timers.push(tid);
      }
    });

    inputEl.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && state.phase === 'type' && state.code.length >= 4) {
        e.preventDefault();
        submitCurrent(state.code);
      }
    });

    inputEl.addEventListener('focus', () => {
      state.focus = true;
      wake();
    });

    inputEl.addEventListener('blur', () => {
      state.focus = false;
      wake();
    });

    const overlay = document.getElementById('pinLockOverlay');
    if (overlay) {
      overlay.addEventListener('pointerdown', (e) => {
        if (e.target !== inputEl && state.phase === 'type') {
          setTimeout(() => inputEl.focus(), 0);
        }
      });
    }

    state.setPhase = setPhase;
    state.syncDigits = syncDigits;
    state.wake = wake;
    state.clearTimers = clearTimers;
    _inst = state;
    renderFrame(performance.now());
    return state;
  }

  window.PinOtpUI = {
    init(onComplete) {
      const s = _mount();
      if (s && typeof onComplete === 'function') s.onComplete = onComplete;
      return s;
    },
    getValue() {
      const s = _mount();
      return s ? s.code : '';
    },
    focus() {
      const s = _mount();
      if (s && s.inputEl) s.inputEl.focus();
    },
    reset() {
      const s = _mount();
      if (!s) return;
      s.clearTimers();
      s.code = '';
      s.inputEl.value = '';
      s.popAt = [];
      s.merge = { m: 0, v: 0, to: 0 };
      s.caret = { x: W / 2, v: 0 };
      s.setPhase('type');
      s.syncDigits();
      s.wake();
    },
    markChecking() {
      const s = _mount();
      if (!s) return;
      s.setPhase('check');
      s.wake();
    },
    markAccepted(onSettled) {
      const s = _mount();
      if (!s) {
        if (onSettled) onSettled();
        return;
      }
      s.clearTimers();
      s.setPhase('ok');
      s.merge.to = 1;
      if (s.inputEl) s.inputEl.blur();
      s.wake();
      const delay = isReducedMotion() ? 60 : 560;
      const tid = window.setTimeout(() => {
        if (typeof onSettled === 'function') onSettled();
      }, delay);
      s.timers.push(tid);
    },
    markRejected() {
      const s = _mount();
      if (!s) return;
      s.clearTimers();
      s.setPhase('no');
      s.shookAt = performance.now();
      s.wake();
      const resetDelay = isReducedMotion() ? 350 : SHAKE_MS + N * 45 + 160;
      const tid = window.setTimeout(() => {
        s.code = '';
        s.inputEl.value = '';
        s.popAt = [];
        s.setPhase('type');
        s.syncDigits();
        s.focus = true;
        if (s.inputEl) s.inputEl.focus();
        s.wake();
      }, resetDelay);
      s.timers.push(tid);
    },
  };
})();
