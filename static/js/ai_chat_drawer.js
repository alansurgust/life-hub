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
      <div class="flex flex-col items-center text-center pt-5 pb-3 px-2 space-y-2.5" data-ai-welcome="true">
        <div class="w-12 h-12 rounded-2xl border border-[#BABDB2] bg-[#FFFFFF] flex items-center justify-center shadow-xs overflow-hidden ai-static-eye-cube" aria-hidden="true">
          <svg class="w-full h-full block" viewBox="0 0 100 100">
            <rect x="0" y="0" width="100" height="100" rx="24" ry="24" fill="currentColor" class="text-[#FFFFFF]" />
            <rect x="31.75" y="38.75" width="13.5" height="22.5" rx="6.75" class="ai-static-eye-pupil" />
            <rect x="54.75" y="38.75" width="13.5" height="22.5" rx="6.75" class="ai-static-eye-pupil" />
          </svg>
        </div>
        <div>
          <h4 class="text-sm font-extrabold text-[#352116]">Tiểu Cường</h4>
          <p class="text-[11px] text-[#6F7C6B] mt-0.5">Hỏi tài chính, lịch học, sức khỏe hoặc nhắn ghi chú nhanh.</p>
        </div>
      </div>
      <div class="space-y-1.5 px-1 pt-1">${chips}</div>
    `;
    if (window.lucide) window.lucide.createIcons({ root: box });
  }

  function _renderRichText(raw) {
    const str = String(raw ?? '');
    const urlRe = /https?:\/\/[^\s<>"'`]+/g;
    let out = '';
    let last = 0;
    for (const match of str.matchAll(urlRe)) {
      const idx = match.index ?? 0;
      let url = match[0];
      // Trim trailing sentence punctuation commonly attached to prose links
      const trailing = url.match(/[.,!?;:)]+$/);
      if (trailing && !url.endsWith('/')) {
        url = url.slice(0, -trailing[0].length);
      }
      out += _esc(str.slice(last, idx));
      const safeUrl = _esc(url);
      out += `<a href="${safeUrl}" target="_blank" rel="noopener noreferrer" class="underline text-[#3E5247] hover:text-[#2F4037] break-all">${safeUrl}</a>`;
      last = idx + url.length;
    }
    out += _esc(str.slice(last));
    return out;
  }

  async function _triggerAiAction(kind, token, choiceId, containerEl) {
    const btns = containerEl ? Array.from(containerEl.querySelectorAll('button')) : [];
    btns.forEach((b) => { b.disabled = true; b.classList.add('opacity-50'); });
    try {
      const res = await fetch('/api/ai/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, token, choice_id: choiceId || null }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      if (containerEl) containerEl.remove();
      _appendBubble(
        'assistant',
        data.reply || 'Đã xử lý.',
        Boolean(data.mutated),
        Boolean(data.can_undo)
      );
      if (data.mutated && typeof reloadActiveTabData === 'function') {
        reloadActiveTabData(true);
      }
    } catch (err) {
      btns.forEach((b) => { b.disabled = false; b.classList.remove('opacity-50'); });
      _appendBubble('assistant', `Không thể thực hiện thao tác: ${err.message}`, false);
    }
  }

  function _appendBubble(role, text, mutated = false, canUndo = false, opts = null) {
    const box = document.getElementById('aiChatMessages');
    if (!box) return;
    const placeholder = box.querySelector('[data-ai-welcome="true"]');
    if (placeholder) placeholder.remove();
    if (!box.querySelector('.ai-msg-row')) {
      box.innerHTML = '';
    }

    const extra = opts && typeof opts === 'object' ? opts : {};
    const row = document.createElement('div');
    row.className = `ai-msg-row flex flex-col ${role === 'user' ? 'items-end' : 'items-start'} gap-1`;

    const bubble = document.createElement('div');
    if (role === 'user') {
      bubble.className = 'max-w-[85%] px-3.5 py-2.5 rounded-2xl rounded-tr-sm text-xs font-medium leading-relaxed whitespace-pre-wrap break-words soft-cta-btn shadow-2xs';
      bubble.textContent = String(text || '');
    } else {
      bubble.className = 'max-w-[90%] px-3.5 py-2.5 rounded-2xl rounded-tl-sm bg-[#F4F3EF] text-[#352116] text-xs font-medium leading-relaxed whitespace-pre-wrap break-words';
      bubble.innerHTML = _renderRichText(text || '');
    }
    row.appendChild(bubble);

    if (role === 'assistant' && extra.pendingConfirmToken) {
      const card = document.createElement('div');
      card.className = 'max-w-[90%] flex flex-col gap-1.5 bg-[#FFF8F1] border border-[#E7A366]/70 rounded-xl px-2.5 py-2';
      if (Array.isArray(extra.confirmSummaries) && extra.confirmSummaries.length) {
        const list = document.createElement('div');
        list.className = 'text-[11px] font-medium text-[#7A3B0C] space-y-0.5';
        extra.confirmSummaries.forEach((s) => {
          const item = document.createElement('div');
          item.textContent = `• ${s}`;
          list.appendChild(item);
        });
        card.appendChild(list);
      }
      const btnRow = document.createElement('div');
      btnRow.className = 'flex items-center gap-1.5 flex-wrap';
      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'text-[11px] font-bold px-2.5 py-1 rounded-lg bg-[#2E7D32] text-white hover:bg-[#256628] transition cursor-pointer';
      okBtn.textContent = '✅ Xác nhận';
      okBtn.onclick = () => _triggerAiAction('confirmop', extra.pendingConfirmToken, null, card);
      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'text-[11px] font-bold px-2.5 py-1 rounded-lg bg-[#E8E6DF] text-[#352116] hover:bg-[#DCD9CF] transition cursor-pointer';
      cancelBtn.textContent = '❌ Hủy';
      cancelBtn.onclick = () => _triggerAiAction('cancelop', extra.pendingConfirmToken, null, card);
      btnRow.appendChild(okBtn);
      btnRow.appendChild(cancelBtn);
      card.appendChild(btnRow);
      row.appendChild(card);
    }

    if (role === 'assistant' && extra.pendingChoiceToken && Array.isArray(extra.choices) && extra.choices.length) {
      const card = document.createElement('div');
      card.className = 'max-w-[90%] flex items-center gap-1.5 flex-wrap pt-0.5';
      extra.choices.forEach((c) => {
        const pill = document.createElement('button');
        pill.type = 'button';
        pill.className = 'text-[11px] font-semibold px-2.5 py-1 rounded-xl bg-white border border-[#BABDB2] text-[#352116] hover:border-[#352116] hover:bg-[#F4F3EF] transition cursor-pointer';
        pill.textContent = String(c.label || c.id || '');
        pill.onclick = () => _triggerAiAction('disambig', extra.pendingChoiceToken, String(c.id || ''), card);
        card.appendChild(pill);
      });
      row.appendChild(card);
    }

    if (role === 'assistant' && extra.pendingOcrToken) {
      const card = document.createElement('div');
      card.className = 'max-w-[90%] flex items-center gap-1.5 flex-wrap pt-0.5';
      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.className = 'text-[11px] font-bold px-2.5 py-1 rounded-lg bg-[#2E7D32] text-white hover:bg-[#256628] transition cursor-pointer';
      saveBtn.textContent = '✅ Lưu 1 khoản';
      saveBtn.onclick = () => _triggerAiAction('ocrsave', extra.pendingOcrToken, null, card);
      card.appendChild(saveBtn);

      if (Array.isArray(extra.ocrItems) && extra.ocrItems.length >= 2) {
        const splitBtn = document.createElement('button');
        splitBtn.type = 'button';
        splitBtn.className = 'text-[11px] font-bold px-2.5 py-1 rounded-lg bg-[#FFF0E9] text-[#D05D0A] border border-[#E7A366] hover:bg-[#FDE2D2] transition cursor-pointer';
        splitBtn.textContent = `✂️ Tách ${extra.ocrItems.length} mục`;
        splitBtn.onclick = () => _triggerAiAction('ocrsplit', extra.pendingOcrToken, null, card);
        card.appendChild(splitBtn);
      }

      const skipBtn = document.createElement('button');
      skipBtn.type = 'button';
      skipBtn.className = 'text-[11px] font-bold px-2.5 py-1 rounded-lg bg-[#E8E6DF] text-[#352116] hover:bg-[#DCD9CF] transition cursor-pointer';
      skipBtn.textContent = '❌ Bỏ qua';
      skipBtn.onclick = () => _triggerAiAction('ocrcancel', extra.pendingOcrToken, null, card);
      card.appendChild(skipBtn);
      row.appendChild(card);
    }

    if (role === 'assistant' && mutated) {
      const metaRow = document.createElement('div');
      metaRow.className = 'flex items-center gap-1.5 flex-wrap';
      const badge = document.createElement('span');
      badge.className = 'inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full pastel-mint';
      badge.textContent = '✓ Đã cập nhật dữ liệu';
      metaRow.appendChild(badge);
      if (canUndo) {
        const undoBtn = document.createElement('button');
        undoBtn.type = 'button';
        undoBtn.className = 'inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#FFF0E9] text-[#D05D0A] border border-[#E7A366] hover:bg-[#FDE2D2] transition cursor-pointer';
        undoBtn.textContent = '↩️ Hoàn tác';
        undoBtn.onclick = async () => {
          undoBtn.disabled = true;
          try {
            const uRes = await fetch('/api/ai/undo', { method: 'POST' });
            const uData = await uRes.json().catch(() => ({}));
            _appendBubble('assistant', uData.reply || 'Đã hoàn tác.', Boolean(uData.ok), false);
            if (uData.ok && typeof reloadActiveTabData === 'function') reloadActiveTabData(true);
            undoBtn.remove();
          } catch (e) {
            undoBtn.disabled = false;
          }
        };
        metaRow.appendChild(undoBtn);
      }
      row.appendChild(metaRow);
    }

    box.appendChild(row);
    _scrollBottom();
  }

  let _thinkingCleanup = null;

  function _mountAgentThinking(variant = 'wave', label = 'Thinking') {
    const bar = document.getElementById('aiAgentThinkingBar');
    if (!bar) return null;
    if (typeof _thinkingCleanup === 'function') {
      _thinkingCleanup();
      _thinkingCleanup = null;
    }

    const DOTS_GRID = 3;
    const DOTS_SIZE = 4;
    const DOTS_GAP = 2;
    const DOTS_TICK_MS = 80;
    const DOTS_FADE_MS = 220;
    const DOTS_TRAIL = 0.3;
    const DOTS_MIN_OPACITY = 0.12;
    const DOTS_PHASE_STEP = 1 / 8;
    const DOTS_SEED = [0.55, 0.3, 0.15, 0.85, 0.55, 0.3, 1, 0.85, 0.55];

    const dotScalar = (mode, col, row) => {
      const m = DOTS_GRID - 1;
      if (mode === 'wave') {
        return ((col + row) / (2 * m)) * (DOTS_GRID / (DOTS_GRID + 1));
      }
      const center = m / 2;
      return (Math.atan2(row - center, col - center) / (Math.PI * 2) + 1) % 1;
    };

    const dotOpacities = (mode, phase) =>
      Array.from({ length: DOTS_GRID * DOTS_GRID }, (_, i) => {
        const s = dotScalar(mode, i % DOTS_GRID, Math.floor(i / DOTS_GRID));
        const behind = (phase - s + 1) % 1;
        const lit = Math.pow(Math.max(0, 1 - behind / DOTS_TRAIL), 1.5);
        return DOTS_MIN_OPACITY + (1 - DOTS_MIN_OPACITY) * lit;
      });

    const reduced =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let indicatorHtml = '';
    if (variant === 'stars') {
      const STAR_PERIOD_S = 1.4;
      const STAR_SIZE = 14;
      const STAR_COUNT = 5;
      const STAR_LAYOUT = [
        { x: 50, y: 46, scale: 1 },
        { x: 18, y: 22, scale: 0.55 },
        { x: 82, y: 26, scale: 0.45 },
        { x: 78, y: 76, scale: 0.55 },
        { x: 22, y: 78, scale: 0.4 },
      ];
      const STAR_PATH = 'M12 0C13 7 17 11 24 12C17 13 13 17 12 24C11 17 7 13 0 12C7 11 11 7 12 0Z';
      const box = STAR_SIZE * 1.5;
      const svgs = STAR_LAYOUT.slice(0, STAR_COUNT)
        .map((star, i) => {
          const size = STAR_SIZE * star.scale;
          const delay = ((i * STAR_PERIOD_S * 0.7) / STAR_COUNT).toFixed(3);
          return `<svg viewBox="0 0 24 24" class="bui-agent-thinking-star" style="width:${size}px;height:${size}px;left:${star.x}%;top:${star.y}%;margin-left:${-size / 2}px;margin-top:${-size / 2}px;animation-duration:${STAR_PERIOD_S}s;animation-delay:${delay}s;"><path d="${STAR_PATH}" fill="currentColor" /></svg>`;
        })
        .join('');
      indicatorHtml = `<span aria-hidden="true" class="bui-agent-thinking-stars" style="width:${box}px;height:${box}px;">${svgs}</span>`;
    } else if (variant === 'infinity') {
      const INF_W = 32;
      const INF_TRAIL = 11;
      const INF_STROKE = 2.75;
      const INF_DUR = 1.2;
      const INF_PATH = 'M28 14C33 5 47 5 47 14C47 23 33 23 28 14C23 5 9 5 9 14C9 23 23 23 28 14Z';
      indicatorHtml = `
        <svg aria-hidden="true" viewBox="0 0 56 28" class="shrink-0" style="width:${INF_W}px;height:${INF_W / 2}px;margin:0 -4px;">
          <path d="${INF_PATH}" fill="none" stroke="currentColor" stroke-width="${INF_STROKE}" opacity="0.15" />
          <path d="${INF_PATH}" pathLength="100" fill="none" stroke="currentColor" stroke-width="${INF_STROKE}" stroke-linecap="round" stroke-dasharray="${INF_TRAIL} ${100 - INF_TRAIL}" class="bui-agent-thinking-comet" style="animation-duration:${INF_DUR}s;" />
        </svg>`;
    } else {
      const cells = DOTS_SEED.map(
        (op) =>
          `<span class="bui-agent-thinking-dot" style="width:${DOTS_SIZE}px;height:${DOTS_SIZE}px;opacity:${op};transition:opacity ${DOTS_FADE_MS}ms ease;"></span>`
      ).join('');
      indicatorHtml = `<span aria-hidden="true" class="bui-agent-thinking-dots" style="grid-template-columns:repeat(${DOTS_GRID},${DOTS_SIZE}px);gap:${DOTS_GAP}px;">${cells}</span>`;
    }

    bar.innerHTML = `
      <div class="bui-agent-thinking">
        ${indicatorHtml}
        <span class="bui-agent-thinking-label">${_esc(label)}</span>
        <span class="bui-agent-thinking-timer">0.0s</span>
      </div>
    `;
    bar.classList.remove('hidden');

    let dotsTimer = 0;
    if ((variant === 'wave' || variant === 'spin') && !reduced) {
      const dotEls = Array.from(bar.querySelectorAll('.bui-agent-thinking-dot'));
      let phase = 0;
      dotsTimer = window.setInterval(() => {
        phase = (phase + DOTS_PHASE_STEP) % 1;
        const ops = dotOpacities(variant, phase);
        dotEls.forEach((d, idx) => {
          d.style.opacity = String(ops[idx]);
        });
      }, DOTS_TICK_MS);
    }

    const timerEl = bar.querySelector('.bui-agent-thinking-timer');
    const started = performance.now();
    const secTimer = window.setInterval(() => {
      if (timerEl) {
        timerEl.textContent = `${((performance.now() - started) / 1000).toFixed(1)}s`;
      }
    }, 100);

    const stop = () => {
      if (dotsTimer) window.clearInterval(dotsTimer);
      if (secTimer) window.clearInterval(secTimer);
      bar.classList.add('hidden');
      bar.innerHTML = '';
      if (_thinkingCleanup === stop) _thinkingCleanup = null;
    };
    _thinkingCleanup = stop;
    return { remove: stop };
  }

  function _showTypingIndicator() {
    const box = document.getElementById('aiChatMessages');
    if (box && !box.querySelector('.ai-msg-row')) {
      box.innerHTML = '';
    }
    return _mountAgentThinking('wave', 'Thinking');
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
      _appendBubble(
        'assistant',
        data.reply || 'Đã xử lý.',
        Boolean(data.mutated),
        Boolean(data.can_undo),
        {
          pendingConfirmToken: data.pending_confirm_token || null,
          confirmSummaries: data.confirm_summaries || [],
          pendingChoiceToken: data.pending_choice_token || null,
          choices: data.choices || [],
        }
      );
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

  window.uploadAiChatFile = async function (inputEl) {
    const file = inputEl && inputEl.files && inputEl.files[0];
    if (!file || _sending) return;
    inputEl.value = '';

    const inp = document.getElementById('aiChatInput');
    const sendBtn = document.getElementById('aiChatSendBtn');
    const uploadBtn = document.getElementById('aiChatUploadBtn');
    const caption = (inp?.value || '').trim();
    if (caption && inp) {
      inp.value = '';
      inp.style.height = 'auto';
    }

    _appendBubble('user', caption ? `📎 ${file.name}\n${caption}` : `📎 ${file.name}`, false);
    const typingEl = _showTypingIndicator();
    _sending = true;
    if (sendBtn) sendBtn.disabled = true;
    if (uploadBtn) uploadBtn.disabled = true;

    try {
      const formData = new FormData();
      formData.append('file', file);
      if (caption) formData.append('caption', caption);
      const res = await fetch('/api/ai/chat/upload', { method: 'POST', body: formData });
      const data = await res.json().catch(() => ({}));
      if (typingEl) typingEl.remove();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      _appendBubble(
        'assistant',
        data.reply || 'Đã xử lý tệp.',
        Boolean(data.mutated),
        Boolean(data.can_undo),
        {
          pendingOcrToken: data.pending_ocr_token || null,
          ocrItems: data.ocr_items || [],
        }
      );
      if (data.mutated && typeof reloadActiveTabData === 'function') {
        reloadActiveTabData(true);
      }
    } catch (err) {
      if (typingEl) typingEl.remove();
      _appendBubble('assistant', `Không thể tải tệp lên: ${err.message}`, false);
    } finally {
      _sending = false;
      if (sendBtn) sendBtn.disabled = false;
      if (uploadBtn) uploadBtn.disabled = false;
      if (inp) inp.focus();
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
    let blinkTimer = 0;
    let nextBlink = performance.now() + 2200;
    let seen = true;

    const clearBlinkTimer = () => {
      if (blinkTimer) {
        window.clearTimeout(blinkTimer);
        blinkTimer = 0;
      }
    };

    const scheduleBlinkWake = (now) => {
      clearBlinkTimer();
      if (reduced() || !seen || document.hidden) return;
      const waitMs = Math.max(250, Math.round(nextBlink - now));
      blinkTimer = window.setTimeout(() => {
        blinkTimer = 0;
        resume();
      }, waitMs);
    };

    const draw = (now) => {
      let lid = 1;
      if (!reduced()) {
        if (now >= nextBlink) {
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
        clearBlinkTimer();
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

      const springSettled =
        reduced() ||
        (Math.abs(t.tx - t.x) < 0.001 &&
          Math.abs(t.ty - t.y) < 0.001 &&
          Math.abs(t.vx) < 0.001 &&
          Math.abs(t.vy) < 0.001);
      const blinking = !reduced() && (now - blink) < 160;
      if (springSettled && !blinking) {
        t.x = t.tx;
        t.y = t.ty;
        t.vx = 0;
        t.vy = 0;
        raf = 0;
        prev = 0;
        scheduleBlinkWake(now);
        return;
      }
      raf = requestAnimationFrame(tick);
    };

    const resume = () => {
      if (!raf && seen && !document.hidden) {
        clearBlinkTimer();
        raf = requestAnimationFrame(tick);
      } else if (!seen || document.hidden) {
        clearBlinkTimer();
      }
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
        resume();
      },
      { passive: true }
    );

    const rest = () => {
      t.tx = 0;
      t.ty = 0;
      resume();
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
