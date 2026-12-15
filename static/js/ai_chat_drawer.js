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

  document.addEventListener('DOMContentLoaded', () => {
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
