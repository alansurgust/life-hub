// Right-Side Floating AI Assistant Chat Drawer (Connected to Life Hub AI Backend)
(function () {
  let _drawerOpen = false;
  let _historyLoaded = false;
  let _sending = false;

  const SUGGESTIONS = [
    'Hôm nay tôi chi bao nhiêu?',
    'Lịch thi sắp tới còn bao lâu?',
    'Tóm tắt sức khỏe tuần này',
    'Việc nào ưu tiên cần làm hôm nay?',
  ];

  function _esc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function _scrollBottom() {
    const box = document.getElementById('aiChatMessages');
    if (box) {
      requestAnimationFrame(() => {
        box.scrollTop = box.scrollHeight;
      });
    }
  }

  function _renderEmptyWelcome() {
    const box = document.getElementById('aiChatMessages');
    if (!box) return;
    const chips = SUGGESTIONS.map((q) => {
      const safeQ = _esc(q).replace(/'/g, '&#39;');
      return `<button type="button" onclick="sendAiQuickPrompt('${safeQ}')" class="w-full text-left px-3.5 py-2.5 rounded-2xl bg-[#F4F3EF] hover:bg-[#EAE8E2] text-xs font-semibold text-[#111312] transition cursor-pointer flex items-center justify-between gap-2">
        <span class="truncate">${_esc(q)}</span>
        <span class="text-[#526F5D] shrink-0">↗</span>
      </button>`;
    }).join('');

    box.innerHTML = `
      <div class="flex flex-col items-center text-center pt-5 pb-3 px-2 space-y-2.5">
        <div class="w-11 h-11 rounded-2xl hero-forest-card flex items-center justify-center shadow-xs">
          <i data-lucide="sparkles" class="w-5 h-5"></i>
        </div>
        <div>
          <h4 class="text-sm font-extrabold text-[#352116]">Life Hub AI</h4>
          <p class="text-[11px] text-[#6F7C6B] mt-0.5">Hỏi tài chính, lịch học, sức khỏe hoặc nhắn ghi chú nhanh.</p>
        </div>
      </div>
      <div class="space-y-1.5 px-1 pt-1">${chips}</div>
    `;
    if (window.lucide) window.lucide.createIcons({ root: box });
  }

  function _appendBubble(role, text, mutated = false) {
    const box = document.getElementById('aiChatMessages');
    if (!box) return;
    const placeholder = box.querySelector('[data-ai-welcome="true"]');
    if (placeholder) placeholder.remove();
    if (!box.querySelector('.ai-msg-row')) {
      box.innerHTML = '';
    }

    const row = document.createElement('div');
    row.className = `ai-msg-row flex flex-col ${role === 'user' ? 'items-end' : 'items-start'} gap-1`;

    const bubble = document.createElement('div');
    if (role === 'user') {
      bubble.className = 'max-w-[85%] px-3.5 py-2.5 rounded-2xl rounded-tr-sm text-xs font-medium leading-relaxed whitespace-pre-wrap break-words soft-cta-btn shadow-2xs';
    } else {
      bubble.className = 'max-w-[90%] px-3.5 py-2.5 rounded-2xl rounded-tl-sm bg-[#F4F3EF] text-[#352116] text-xs font-medium leading-relaxed whitespace-pre-wrap break-words';
    }
    bubble.textContent = String(text || '');
    row.appendChild(bubble);

    if (role === 'assistant' && mutated) {
      const badge = document.createElement('span');
      badge.className = 'inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full pastel-mint';
      badge.textContent = '✓ Đã cập nhật dữ liệu';
      row.appendChild(badge);
    }

    box.appendChild(row);
    _scrollBottom();
  }

  function _showTypingIndicator() {
    const box = document.getElementById('aiChatMessages');
    if (!box) return null;
    if (!box.querySelector('.ai-msg-row')) {
      box.innerHTML = '';
    }
    const existing = document.getElementById('aiChatTypingRow');
    if (existing) existing.remove();

    const row = document.createElement('div');
    row.id = 'aiChatTypingRow';
    row.className = 'ai-msg-row flex items-start';
    row.innerHTML = `
      <div class="px-3.5 py-2.5 rounded-2xl rounded-tl-sm bg-[#F4F3EF] text-[#6F7C6B] text-xs font-bold flex items-center gap-1.5">
        <span class="w-1.5 h-1.5 rounded-full bg-[#526F5D] animate-bounce" style="animation-delay:0ms"></span>
        <span class="w-1.5 h-1.5 rounded-full bg-[#526F5D] animate-bounce" style="animation-delay:140ms"></span>
        <span class="w-1.5 h-1.5 rounded-full bg-[#526F5D] animate-bounce" style="animation-delay:280ms"></span>
      </div>
    `;
    box.appendChild(row);
    _scrollBottom();
    return row;
  }

  async function _loadHistory() {
    const box = document.getElementById('aiChatMessages');
    if (!box) return;
    try {
      const res = await fetch('/api/ai/chat/history?limit=30');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const msgs = Array.isArray(data.messages) ? data.messages : [];
      _historyLoaded = true;
      box.innerHTML = '';
      if (!msgs.length) {
        _renderEmptyWelcome();
        return;
      }
      msgs.forEach((m) => {
        if (m.user_text) _appendBubble('user', m.user_text, false);
        if (m.bot_reply) _appendBubble('assistant', m.bot_reply, false);
      });
      _scrollBottom();
    } catch (e) {
      if (!_historyLoaded) _renderEmptyWelcome();
      console.warn('[AI Chat] History load error:', e);
    }
  }

  function _syncChartsAfterResize() {
    setTimeout(() => {
      try {
        window.dispatchEvent(new Event('resize'));
      } catch (_) {}
    }, 280);
  }

  window.toggleAiChatDrawer = function (forceState) {
    const drawer = document.getElementById('aiChatDrawer');
    const btn = document.getElementById('aiChatToggleBtn');
    if (!drawer) return;
    const nextOpen = typeof forceState === 'boolean' ? forceState : !_drawerOpen;
    _drawerOpen = nextOpen;

    drawer.classList.toggle('is-open', nextOpen);
    document.body.classList.toggle('ai-drawer-open', nextOpen);
    if (btn) btn.classList.toggle('ai-toggle-active', nextOpen);

    if (nextOpen) {
      if (!_historyLoaded) _loadHistory();
      else _scrollBottom();
      setTimeout(() => {
        const inp = document.getElementById('aiChatInput');
        if (inp) inp.focus();
      }, 220);
    }
    _syncChartsAfterResize();
  };

  window.clearAiChatHistory = async function () {
    try {
      await fetch('/api/ai/chat/history', { method: 'DELETE' });
      _renderEmptyWelcome();
    } catch (e) {
      console.warn('[AI Chat] Clear error:', e);
    }
  };

  window.sendAiQuickPrompt = function (text) {
    const inp = document.getElementById('aiChatInput');
    if (inp) inp.value = text;
    window.sendAiChatMessage();
  };

  window.sendAiChatMessage = async function () {
    if (_sending) return;
    const inp = document.getElementById('aiChatInput');
    const sendBtn = document.getElementById('aiChatSendBtn');
    if (!inp) return;
    const msg = inp.value.trim();
    if (!msg) return;

    inp.value = '';
    inp.style.height = 'auto';
    _appendBubble('user', msg, false);
    const typingEl = _showTypingIndicator();

    _sending = true;
    if (sendBtn) sendBtn.disabled = true;

    try {
      const res = await fetch('/api/ai/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: msg }),
      });
      const data = await res.json().catch(() => ({}));
      if (typingEl) typingEl.remove();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      _appendBubble('assistant', data.reply || 'Đã xử lý.', Boolean(data.mutated));
      if (data.mutated && typeof reloadActiveTabData === 'function') {
        reloadActiveTabData(true);
      }
    } catch (err) {
      if (typingEl) typingEl.remove();
      _appendBubble('assistant', `Không thể phản hồi lúc này: ${err.message}`, false);
    } finally {
      _sending = false;
      if (sendBtn) sendBtn.disabled = false;
      inp.focus();
    }
  };

  function _initAiEyeTracker() {
    const btn = document.getElementById('aiChatToggleBtn');
    const gL = document.getElementById('aiEyeLeft');
    const gR = document.getElementById('aiEyeRight');
    if (!btn || !gL || !gR) return;

    const rL = gL.firstElementChild;
    const rR = gR.firstElementChild;
    if (!rL || !rR) return;

    const R = 50;
    const EYE = { w: 13.5, h: 22.5, r: 6.75 };
    const GAP = 0.23;
    const TILT = 64;
    const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
    const reduced = () =>
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    const t = { x: 0, y: 0, vx: 0, vy: 0, tx: 0, ty: 0 };
    let raf = 0;
    let prev = 0;
    let blink = 0;
    let nextBlink = performance.now() + 2200;
    let seen = true;

    const draw = (now) => {
      let lid = 1;
      if (!reduced()) {
        if (now > nextBlink) {
          blink = now;
          nextBlink = now + 2600 + Math.random() * 3200;
        }
        const since = now - blink;
        if (since < 160) lid = 1 - 0.9 * Math.sin((since / 160) * Math.PI);
      }

      const yaw = Math.asin(clamp(t.x, -0.92, 0.92));
      const pitch = -Math.asin(clamp(t.y, -0.92, 0.92));
      const cy = Math.cos(yaw);
      const sy = Math.sin(yaw);
      const cp = Math.cos(pitch);
      const sp = Math.sin(pitch);
      const tilt = TILT * t.x * t.y;

      [
        { g: gL, rect: rL, x0: -GAP },
        { g: gR, rect: rR, x0: GAP },
      ].forEach(({ g, rect, x0 }) => {
        const z0 = Math.sqrt(1 - x0 * x0);
        const x1 = x0 * cy + z0 * sy;
        const z1 = -x0 * sy + z0 * cy;
        const y2 = -z1 * sp;
        const z2 = z1 * cp;

        const near = clamp(z2, 0, 1);
        const k = 0.45 + 0.55 * near;
        const sx = k * (0.7 + 0.3 * near);

        const w = EYE.w * sx;
        const h = Math.max(0.8, EYE.h * k * lid);
        rect.setAttribute('x', (-w / 2).toFixed(2));
        rect.setAttribute('y', (-h / 2).toFixed(2));
        rect.setAttribute('width', w.toFixed(2));
        rect.setAttribute('height', h.toFixed(2));
        rect.setAttribute('rx', Math.min(EYE.r, w / 2, h / 2).toFixed(2));
        g.setAttribute(
          'transform',
          `translate(${(50 + x1 * R).toFixed(2)} ${(50 + y2 * R).toFixed(2)}) rotate(${tilt.toFixed(2)})`
        );
        g.style.opacity = z2 < 0.05 ? '0' : '1';
      });
    };

    const tick = (now) => {
      if (!seen || document.hidden) {
        raf = 0;
        prev = 0;
        return;
      }
      const dt = prev ? Math.min(2.5, (now - prev) / 16.67) : 1;
      prev = now;
      if (reduced()) {
        t.x = t.tx;
        t.y = t.ty;
      } else {
        const k = 0.06;
        const d = 0.274; // Bounce = 30
        t.vx += ((t.tx - t.x) * k - t.vx * d) * dt;
        t.vy += ((t.ty - t.y) * k - t.vy * d) * dt;
        t.x += t.vx * dt;
        t.y += t.vy * dt;
      }
      draw(now);
      raf = requestAnimationFrame(tick);
    };

    const resume = () => {
      if (!raf && seen && !document.hidden) raf = requestAnimationFrame(tick);
    };

    if (typeof IntersectionObserver !== 'undefined') {
      const io = new IntersectionObserver(([entry]) => {
        seen = Boolean(entry && entry.isIntersecting);
        resume();
      });
      io.observe(btn);
    }
    document.addEventListener('visibilitychange', resume);

    window.addEventListener(
      'pointermove',
      (e) => {
        const rect = btn.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        const dx = e.clientX - (rect.left + rect.width / 2);
        const dy = e.clientY - (rect.top + rect.height / 2);
        const d = Math.hypot(dx, dy) || 1;
        const reach = Math.max(120, Math.min(window.innerWidth, window.innerHeight) * 0.28);
        const far = Math.min(0.85, Math.tanh(d / reach) * 0.9);
        t.tx = (dx / d) * far;
        t.ty = (dy / d) * far;
      },
      { passive: true }
    );

    const rest = () => {
      t.tx = 0;
      t.ty = 0;
    };
    document.documentElement.addEventListener('pointerleave', rest);
    window.addEventListener('blur', rest);

    raf = requestAnimationFrame(tick);
  }

  document.addEventListener('DOMContentLoaded', () => {
    _initAiEyeTracker();
    const inp = document.getElementById('aiChatInput');
    if (inp) {
      inp.addEventListener('input', () => {
        inp.style.height = 'auto';
        inp.style.height = `${Math.min(inp.scrollHeight, 120)}px`;
      });
      inp.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault();
          window.sendAiChatMessage();
        }
      });
    }
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && _drawerOpen) {
        window.toggleAiChatDrawer(false);
      }
    });
  });
})();
