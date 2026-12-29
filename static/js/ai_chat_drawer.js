// Right-Side Floating AI Assistant Chat Drawer (Connected to Life Hub AI Backend)
(function () {
  let _drawerOpen = false;
  let _historyLoaded = false;
  let _sending = false;
  let _streamAbort = null;
  let _memoryPanelOpen = false;
  let _roleplayActive = false;
  let _roleplayScenario = 'daily';
  let _voiceRecording = false;
  let _voiceMediaRecorder = null;
  let _voiceMediaStream = null;
  let _voiceSpeechRec = null;
  let _reminderPollTimer = null;
  let _seenReminderIds = new Set();
  let _memoryState = {
    loading: false,
    error: '',
    tab: 'style',
    persona_mode: 'warm',
    unified_session: false,
    editingBudget: false,
    facts: [],
    aliases: [],
    notes: [],
    usage: null,
  };

  function _syncDrawerStatusLabel() {
    const lbl = document.getElementById('aiChatStatusLabel');
    if (!lbl) return;
    const labels = { warm: 'Warm', concise: 'Concise', strict_coach: 'Strict Coach' };
    const pName = labels[_memoryState.persona_mode] || 'Warm';
    const exceeded = Boolean(_memoryState.usage && _memoryState.usage.budget_exceeded);
    lbl.textContent = exceeded ? `${pName} • Offline mode` : `${pName} • Ready`;
  }

  const SAFE_TAB_MAP = {
    overview: 'dashboard',
    dashboard: 'dashboard',
    finance: 'finance',
    recurring: 'subscriptions',
    subscriptions: 'subscriptions',
    calendar: 'calendar',
    tasks: 'todos',
    todos: 'todos',
    habits: 'habits',
    location: 'routes',
    routes: 'routes',
    health: 'health',
    hust: 'study',
    study: 'study',
    english: 'english',
    journal: 'journal',
    settings: '__settings__',
  };

  window._aiNavigateDeepLink = function (rawTab) {
    const key = String(rawTab || '').trim().toLowerCase();
    const mapped = SAFE_TAB_MAP[key];
    if (!mapped) return;
    if (mapped === '__settings__') {
      if (typeof window.openSettingsModal === 'function') window.openSettingsModal();
      return;
    }
    if (typeof window.switchLifeTab === 'function') window.switchLifeTab(mapped);
    else if (typeof window.switchTab === 'function') window.switchTab(mapped);
  };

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
      return `<button type="button" onclick="sendAiQuickPrompt('${safeQ}')" class="w-full text-left px-3.5 py-2.5 rounded-2xl bg-[#F4F3EF] dark:bg-white/[0.06] hover:bg-[#EAE8E2] dark:hover:bg-white/[0.1] text-xs font-semibold text-[#111312] dark:text-[#F4F5F3] transition cursor-pointer flex items-center justify-between gap-2">
        <span class="truncate">${_esc(q)}</span>
        <span class="text-[#526F5D] dark:text-[#A7D7B8] shrink-0">↗</span>
      </button>`;
    }).join('');

    box.innerHTML = `
      <div class="flex flex-col items-center text-center pt-5 pb-3 px-2 space-y-2.5" data-ai-welcome="true">
        <div class="w-12 h-12 rounded-2xl border border-black/[0.06] dark:border-white/[0.08] bg-white dark:bg-[#262626] flex items-center justify-center overflow-hidden ai-static-eye-cube" aria-hidden="true">
          <svg class="w-full h-full block" viewBox="0 0 100 100">
            <rect x="0" y="0" width="100" height="100" rx="24" ry="24" fill="currentColor" class="text-white dark:text-[#262626]" />
            <rect x="31.75" y="38.75" width="13.5" height="22.5" rx="6.75" class="ai-static-eye-pupil" />
            <rect x="54.75" y="38.75" width="13.5" height="22.5" rx="6.75" class="ai-static-eye-pupil" />
          </svg>
        </div>
        <div>
          <h4 class="text-sm font-semibold text-[#111312] dark:text-[#F4F5F3]">Tiểu Cường</h4>
          <p class="text-[11px] text-[#6E726E] mt-0.5">Ask about finance, schedule, health, or quick notes.</p>
        </div>
      </div>
      <div class="space-y-1.5 px-1 pt-1">
        ${chips}
        <button type="button" id="aiRoleplayStartChip" onclick="startAiRoleplayMode('daily')" class="w-full text-left px-3.5 py-2.5 rounded-2xl bg-[#EEF1ED] dark:bg-[#526F5D]/15 hover:bg-[#E1E7DF] dark:hover:bg-[#526F5D]/25 text-xs font-semibold text-[#3E5247] dark:text-[#D8EBE4] transition cursor-pointer flex items-center justify-between gap-2 border border-black/[0.06] dark:border-white/[0.08]">
          <span class="inline-flex items-center gap-1.5 truncate"><i data-lucide="mic" class="w-3.5 h-3.5 shrink-0"></i><span class="truncate">Roleplay Speaking Coach (EN)</span></span>
          <span class="text-[#3E5247] dark:text-[#D8EBE4] shrink-0">→</span>
        </button>
      </div>
    `;
    if (window.lucide) window.lucide.createIcons({ root: box });
  }

  function _renderInlineSafeText(rawSeg) {
    let html = _esc(rawSeg);
    html = html.replace(/(^|\n)- (?=[^\n])/g, '$1• ');
    html = html.replace(/`([^`\n]{1,80})`/g, '<code class="px-1 py-0.5 rounded bg-black/[0.06] dark:bg-white/[0.1] font-mono text-[12px]">$1</code>');
    html = html.replace(/\*\*([^*\n]{1,120})\*\*/g, '<strong class="font-semibold">$1</strong>');
    return html;
  }

  function _renderRichText(raw) {
    const str = String(raw ?? '');
    const tokenRe = /\[\[tab:([a-zA-Z0-9_-]+)\|([^\[\]\n]{1,60})\]\]|https?:\/\/[^\s<>"'`]+/g;
    let out = '';
    let last = 0;
    for (const match of str.matchAll(tokenRe)) {
      const idx = match.index ?? 0;
      out += _renderInlineSafeText(str.slice(last, idx));
      if (match[1] !== undefined) {
        const tabKey = String(match[1] || '').trim().toLowerCase();
        const label = String(match[2] || '').trim();
        if (Object.prototype.hasOwnProperty.call(SAFE_TAB_MAP, tabKey) && label) {
          const safeTab = _esc(tabKey);
          const safeLabel = _esc(label);
          out += `<button type="button" data-ai-deeplink="${safeTab}" class="inline-flex items-center gap-1 px-2 py-0.5 mx-0.5 rounded-full bg-[#EEF1ED] hover:bg-[#DDE5DB] text-[#3E5247] border border-[#CFD5CE] text-[11px] font-semibold transition cursor-pointer align-baseline">${safeLabel} ↗</button>`;
        } else {
          out += _esc(match[0]);
        }
        last = idx + match[0].length;
      } else {
        let url = match[0];
        const trailing = url.match(/[.,!?;:)]+$/);
        if (trailing && !url.endsWith('/')) {
          url = url.slice(0, -trailing[0].length);
        }
        const safeUrl = _esc(url);
        out += `<a href="${safeUrl}" target="_blank" rel="noopener noreferrer" class="underline text-[#3E5247] hover:text-[#2F4037] break-all">${safeUrl}</a>`;
        last = idx + url.length;
      }
    }
    out += _renderInlineSafeText(str.slice(last));
    return out;
  }

  async function _triggerAiAction(kind, token, choiceId, containerEl, extraBody = null) {
    const btns = containerEl ? Array.from(containerEl.querySelectorAll('button')) : [];
    btns.forEach((b) => { b.disabled = true; b.classList.add('opacity-50'); });
    try {
      const bodyPayload = Object.assign(
        { kind, token: token || '', choice_id: choiceId || null },
        extraBody && typeof extraBody === 'object' ? extraBody : {}
      );
      const res = await fetch('/api/ai/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(bodyPayload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      if (containerEl) containerEl.remove();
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
          pendingRetryToken: data.pending_retry_token || null,
        }
      );
      if (data.mutated && typeof reloadActiveTabData === 'function') {
        reloadActiveTabData(true);
      }
    } catch (err) {
      btns.forEach((b) => { b.disabled = false; b.classList.remove('opacity-50'); });
      _appendBubble('assistant', `Không thể thực hiện thao tác: ${err.message}`, false);
    }
  }

  function _attachAssistantActions(row, mutated = false, canUndo = false, opts = null) {
    const extra = opts && typeof opts === 'object' ? opts : {};

    if (extra.pendingConfirmToken) {
      const card = document.createElement('div');
      card.className = 'max-w-[92%] flex flex-col gap-2 bg-[#FAF8F5] dark:bg-white/[0.04] border border-black/[0.08] dark:border-white/[0.1] rounded-2xl p-3';
      if (Array.isArray(extra.confirmSummaries) && extra.confirmSummaries.length) {
        const list = document.createElement('div');
        list.className = 'text-xs font-medium text-[#352116] dark:text-[#F4F5F3] space-y-1';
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
      okBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-[#3E5247] text-white hover:bg-[#2F4037] transition cursor-pointer';
      okBtn.textContent = 'Xác nhận';
      okBtn.onclick = () => _triggerAiAction('confirmop', extra.pendingConfirmToken, null, card);
      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-black/[0.05] dark:bg-white/[0.08] text-[#352116] dark:text-[#F4F5F3] hover:bg-black/[0.09] transition cursor-pointer';
      cancelBtn.textContent = 'Hủy';
      cancelBtn.onclick = () => _triggerAiAction('cancelop', extra.pendingConfirmToken, null, card);
      btnRow.appendChild(okBtn);
      btnRow.appendChild(cancelBtn);
      card.appendChild(btnRow);
      row.appendChild(card);
    }

    if (extra.pendingChoiceToken && Array.isArray(extra.choices) && extra.choices.length) {
      const card = document.createElement('div');
      card.className = 'max-w-[92%] flex items-center gap-1.5 flex-wrap pt-0.5';
      extra.choices.forEach((c) => {
        const pill = document.createElement('button');
        pill.type = 'button';
        pill.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-white/80 dark:bg-white/[0.06] border border-black/[0.09] dark:border-white/[0.1] text-[#352116] dark:text-[#F4F5F3] hover:bg-[#F4F3EF] transition cursor-pointer';
        pill.textContent = String(c.label || c.id || '');
        pill.onclick = () => _triggerAiAction('disambig', extra.pendingChoiceToken, String(c.id || ''), card);
        card.appendChild(pill);
      });
      row.appendChild(card);
    }

    if (extra.pendingOcrToken) {
      const card = document.createElement('div');
      card.className = 'max-w-[92%] flex items-center gap-1.5 flex-wrap pt-0.5';
      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-[#3E5247] text-white hover:bg-[#2F4037] transition cursor-pointer';
      saveBtn.textContent = 'Lưu 1 khoản';
      saveBtn.onclick = () => _triggerAiAction('ocrsave', extra.pendingOcrToken, null, card);
      card.appendChild(saveBtn);

      if (Array.isArray(extra.ocrItems) && extra.ocrItems.length >= 2) {
        const splitBtn = document.createElement('button');
        splitBtn.type = 'button';
        splitBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-[#F4F3EF] dark:bg-white/[0.08] text-[#C25E3A] border border-black/[0.08] hover:bg-[#EAE8E2] transition cursor-pointer tabular-nums';
        splitBtn.textContent = `Tách ${extra.ocrItems.length} mục`;
        splitBtn.onclick = () => _triggerAiAction('ocrsplit', extra.pendingOcrToken, null, card);
        card.appendChild(splitBtn);
      }

      const skipBtn = document.createElement('button');
      skipBtn.type = 'button';
      skipBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-black/[0.05] dark:bg-white/[0.08] text-[#6E726E] hover:text-[#352116] transition cursor-pointer';
      skipBtn.textContent = 'Bỏ qua';
      skipBtn.onclick = () => _triggerAiAction('ocrcancel', extra.pendingOcrToken, null, card);
      card.appendChild(skipBtn);
      row.appendChild(card);
    }

    if (extra.pendingHealthToken) {
      const card = document.createElement('div');
      card.className = 'max-w-[92%] flex flex-col gap-2 bg-[#F7F6F2] dark:bg-white/[0.04] border border-black/[0.08] dark:border-white/[0.1] rounded-2xl p-3';
      const pv = extra.healthPreview && typeof extra.healthPreview === 'object' ? extra.healthPreview : null;
      if (pv) {
        const line = document.createElement('div');
        line.className = 'text-xs font-medium text-[#3E5247] dark:text-[#D8EBE4] tabular-nums';
        const parts = [];
        if (pv.date) parts.push(String(pv.date));
        if (pv.steps) parts.push(`${Number(pv.steps).toLocaleString('en-US')} bước`);
        if (pv.sleep_minutes) parts.push(`${Math.round(Number(pv.sleep_minutes) / 60 * 10) / 10}h ngủ`);
        if (pv.resting_hr) parts.push(`RHR ${pv.resting_hr} bpm`);
        if (pv.notes || pv.summary) parts.push(String(pv.notes || pv.summary));
        line.textContent = parts.join(' • ') || 'Dữ liệu sức khỏe trích xuất từ ảnh';
        card.appendChild(line);
      }
      const btnRow = document.createElement('div');
      btnRow.className = 'flex items-center gap-1.5 flex-wrap';
      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-[#3E5247] text-white hover:bg-[#2F4037] transition cursor-pointer';
      saveBtn.textContent = 'Lưu vào Sức khỏe';
      saveBtn.onclick = () => _triggerAiAction('save_health_ocr', extra.pendingHealthToken, null, card);
      const skipBtn = document.createElement('button');
      skipBtn.type = 'button';
      skipBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-black/[0.05] dark:bg-white/[0.08] text-[#6E726E] hover:text-[#352116] transition cursor-pointer';
      skipBtn.textContent = 'Bỏ qua';
      skipBtn.onclick = () => _triggerAiAction('dismiss_card', extra.pendingHealthToken, null, card);
      btnRow.appendChild(saveBtn);
      btnRow.appendChild(skipBtn);
      card.appendChild(btnRow);
      row.appendChild(card);
    }

    if (extra.pendingScheduleToken) {
      const card = document.createElement('div');
      card.className = 'max-w-[92%] flex flex-col gap-2 bg-[#F7F6F2] dark:bg-white/[0.04] border border-black/[0.08] dark:border-white/[0.1] rounded-2xl p-3';
      const items = Array.isArray(extra.schedulePreview) ? extra.schedulePreview : [];
      if (items.length) {
        const list = document.createElement('div');
        list.className = 'text-xs text-[#352116] dark:text-[#F4F5F3] space-y-1 tabular-nums';
        items.slice(0, 5).forEach((ev) => {
          const item = document.createElement('div');
          item.textContent = `• ${ev.date || ''} ${ev.start_time || ''} ${ev.title || ev.course_name || ''}`.trim();
          list.appendChild(item);
        });
        card.appendChild(list);
      }
      const btnRow = document.createElement('div');
      btnRow.className = 'flex items-center gap-1.5 flex-wrap';
      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-[#3E5247] text-white hover:bg-[#2F4037] transition cursor-pointer';
      saveBtn.textContent = 'Lưu vào Lịch';
      saveBtn.onclick = () => _triggerAiAction('save_schedule_ocr', extra.pendingScheduleToken, null, card);
      const skipBtn = document.createElement('button');
      skipBtn.type = 'button';
      skipBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-black/[0.05] dark:bg-white/[0.08] text-[#6E726E] hover:text-[#352116] transition cursor-pointer';
      skipBtn.textContent = 'Bỏ qua';
      skipBtn.onclick = () => _triggerAiAction('dismiss_card', extra.pendingScheduleToken, null, card);
      btnRow.appendChild(saveBtn);
      btnRow.appendChild(skipBtn);
      card.appendChild(btnRow);
      row.appendChild(card);
    }

    if (extra.pendingBatchToken && Array.isArray(extra.bulkItems) && extra.bulkItems.length) {
      const card = document.createElement('div');
      card.className = 'max-w-[92%] flex flex-col gap-2 bg-[#F7F6F2] dark:bg-white/[0.04] border border-black/[0.08] dark:border-white/[0.1] rounded-2xl p-3';
      const list = document.createElement('div');
      list.className = 'space-y-1.5 max-h-40 overflow-y-auto';
      const checkboxes = [];
      extra.bulkItems.forEach((it, idx) => {
        const lbl = document.createElement('label');
        lbl.className = 'flex items-start gap-2 text-xs text-[#352116] dark:text-[#F4F5F3] cursor-pointer';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = true;
        cb.className = 'mt-0.5 accent-[#3E5247]';
        checkboxes.push({ cb, idx });
        const txt = document.createElement('span');
        txt.textContent = `${it.date ? `[${it.date}] ` : ''}${it.title || it.course_name || it.description || `Mục ${idx + 1}`}`;
        lbl.appendChild(cb);
        lbl.appendChild(txt);
        list.appendChild(lbl);
      });
      card.appendChild(list);
      const btnRow = document.createElement('div');
      btnRow.className = 'flex items-center gap-1.5 flex-wrap pt-0.5';
      const saveBtn = document.createElement('button');
      saveBtn.type = 'button';
      saveBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-[#3E5247] text-white hover:bg-[#2F4037] transition cursor-pointer';
      saveBtn.textContent = 'Lưu mục đã chọn';
      saveBtn.onclick = () => {
        const selected = checkboxes.filter((x) => x.cb.checked).map((x) => x.idx);
        _triggerAiAction('confirm_batch', extra.pendingBatchToken, null, card, { selected_indices: selected });
      };
      const skipBtn = document.createElement('button');
      skipBtn.type = 'button';
      skipBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-black/[0.05] dark:bg-white/[0.08] text-[#6E726E] hover:text-[#352116] transition cursor-pointer';
      skipBtn.textContent = 'Bỏ qua';
      skipBtn.onclick = () => _triggerAiAction('dismiss_card', extra.pendingBatchToken, null, card);
      btnRow.appendChild(saveBtn);
      btnRow.appendChild(skipBtn);
      card.appendChild(btnRow);
      row.appendChild(card);
    }

    if (extra.pendingRetryToken) {
      const card = document.createElement('div');
      card.className = 'max-w-[92%] flex items-center gap-1.5 flex-wrap pt-0.5';
      const retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-[#F4F3EF] dark:bg-white/[0.08] text-[#C25E3A] border border-black/[0.08] hover:bg-[#EAE8E2] transition cursor-pointer';
      retryBtn.textContent = 'Thử lại';
      retryBtn.onclick = () => _triggerAiAction('retry_ai', extra.pendingRetryToken, null, card);
      const dismissBtn = document.createElement('button');
      dismissBtn.type = 'button';
      dismissBtn.className = 'text-[11px] font-semibold px-3 py-1.5 rounded-xl bg-black/[0.05] dark:bg-white/[0.08] text-[#6E726E] hover:text-[#352116] transition cursor-pointer';
      dismissBtn.textContent = 'Đóng';
      dismissBtn.onclick = () => _triggerAiAction('dismiss_card', extra.pendingRetryToken, null, card);
      card.appendChild(retryBtn);
      card.appendChild(dismissBtn);
      row.appendChild(card);
    }

    if (mutated) {
      const metaRow = document.createElement('div');
      metaRow.className = 'flex items-center gap-1.5 flex-wrap';
      const badge = document.createElement('span');
      badge.className = 'inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-0.5 rounded-full bg-[#EEF1ED] text-[#3E5247] dark:bg-white/[0.08] dark:text-[#D8EBE4]';
      badge.textContent = 'Đã cập nhật';
      metaRow.appendChild(badge);
      if (canUndo) {
        const undoBtn = document.createElement('button');
        undoBtn.type = 'button';
        undoBtn.className = 'inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-0.5 rounded-full bg-black/[0.05] dark:bg-white/[0.08] text-[#6E726E] hover:text-[#352116] dark:hover:text-[#F4F5F3] transition cursor-pointer';
        undoBtn.textContent = 'Hoàn tác';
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
  }

  function _appendBubble(role, text, mutated = false, canUndo = false, opts = null) {
    const box = document.getElementById('aiChatMessages');
    if (!box) return null;
    const placeholder = box.querySelector('[data-ai-welcome="true"]');
    if (placeholder) placeholder.remove();
    if (!box.querySelector('.ai-msg-row')) {
      box.innerHTML = '';
    }

    const row = document.createElement('div');
    row.className = `ai-msg-row flex flex-col ${role === 'user' ? 'items-end' : 'items-start'} gap-1`;

    const bubble = document.createElement('div');
    if (role === 'user') {
      bubble.className = 'max-w-[85%] px-3.5 py-2.5 rounded-2xl rounded-tr-sm text-[13.5px] sm:text-sm font-medium leading-relaxed whitespace-pre-wrap break-words soft-cta-btn shadow-2xs';
      bubble.textContent = String(text || '');
    } else {
      bubble.className = 'max-w-[92%] px-3.5 py-2.5 rounded-2xl rounded-tl-sm bg-[#F4F3EF] dark:bg-white/[0.07] text-[#111312] dark:text-[#F4F5F3] text-[13.5px] sm:text-sm font-normal leading-relaxed whitespace-pre-wrap break-words';
      bubble.innerHTML = _renderRichText(text || '');
    }
    row.appendChild(bubble);

    if (role === 'assistant') {
      _attachAssistantActions(row, mutated, canUndo, opts);
    }

    box.appendChild(row);
    _scrollBottom();
    return { row, bubble };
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

  function _renderActivePendingCards(cards) {
    if (!Array.isArray(cards) || !cards.length) return;
    cards.forEach((c) => {
      if (!c || !c.token) return;
      const k = String(c.kind || '').toLowerCase();
      if (k === 'confirm_ops') {
        _appendBubble('assistant', '⏳ Thao tác đang chờ xác nhận:', false, false, {
          pendingConfirmToken: c.token,
          confirmSummaries: c.summaries || c.confirm_summaries || [],
        });
      } else if (k === 'disambig') {
        _appendBubble('assistant', '❓ Chọn mục cần xử lý:', false, false, {
          pendingChoiceToken: c.token,
          choices: c.choices || [],
        });
      } else if (k === 'ocr_tx') {
        _appendBubble('assistant', c.summary || '🧾 Hóa đơn OCR đang chờ lưu:', false, false, {
          pendingOcrToken: c.token,
          ocrItems: c.items || c.ocr_items || [],
        });
      } else if (k === 'health_ocr') {
        _appendBubble('assistant', '❤️ Dữ liệu sức khỏe đang chờ lưu:', false, false, {
          pendingHealthToken: c.token,
          healthPreview: c.health_preview || c.preview || null,
        });
      } else if (k === 'schedule_ocr') {
        _appendBubble('assistant', '📅 Lịch học/thi đang chờ lưu:', false, false, {
          pendingScheduleToken: c.token,
          schedulePreview: c.schedule_preview || c.items || [],
        });
      } else if (k === 'bulk_batch') {
        _appendBubble('assistant', '📋 Danh sách mục trích xuất đang chờ lưu:', false, false, {
          pendingBatchToken: c.token,
          bulkItems: c.items || c.bulk_items || [],
        });
      } else if (k === 'retry_ai') {
        _appendBubble('assistant', c.summary || '⚠️ Yêu cầu trước đó chưa hoàn tất — bấm Thử lại:', false, false, {
          pendingRetryToken: c.token,
        });
      }
    });
  }

  async function _loadHistory() {
    const box = document.getElementById('aiChatMessages');
    if (!box) return;
    try {
      const res = await fetch('/api/ai/chat/history?limit=30');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (data.persona_mode) {
        _memoryState.persona_mode = String(data.persona_mode);
        _syncDrawerStatusLabel();
      }
      const msgs = Array.isArray(data.messages) ? data.messages : [];
      const pendingCards = Array.isArray(data.active_pending_cards) ? data.active_pending_cards : [];
      _historyLoaded = true;
      box.innerHTML = '';
      if (!msgs.length && !pendingCards.length) {
        _renderEmptyWelcome();
        return;
      }
      msgs.forEach((m) => {
        if (m.user_text) _appendBubble('user', m.user_text, false);
        if (m.bot_reply) _appendBubble('assistant', m.bot_reply, false);
      });
      _renderActivePendingCards(pendingCards);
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
    drawer.setAttribute('aria-hidden', nextOpen ? 'false' : 'true');
    if ('inert' in drawer) drawer.inert = !nextOpen;
    else drawer.toggleAttribute('inert', !nextOpen);
    document.body.classList.toggle('ai-drawer-open', nextOpen);
    if (btn) btn.classList.toggle('ai-toggle-active', nextOpen);

    if (nextOpen) {
      if (!_historyLoaded) _loadHistory();
      else _scrollBottom();
      setTimeout(() => {
        const inp = document.getElementById('aiChatInput');
        if (inp) inp.focus();
      }, 220);
    } else {
      _stopVoiceRecording(true);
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

  function _setStreamingUi(isStreaming) {
    const sendBtn = document.getElementById('aiChatSendBtn');
    const stopBtn = document.getElementById('aiChatStopBtn');
    const uploadBtn = document.getElementById('aiChatUploadBtn');
    if (sendBtn) {
      sendBtn.disabled = isStreaming;
      sendBtn.classList.toggle('hidden', isStreaming);
    }
    if (stopBtn) {
      stopBtn.classList.toggle('hidden', !isStreaming);
    }
    if (uploadBtn) uploadBtn.disabled = isStreaming;
  }

  window.stopAiChatStream = function () {
    if (_streamAbort) {
      try {
        _streamAbort.abort();
      } catch (_) {}
    }
  };

  function _updateThinkingLabel(label) {
    const bar = document.getElementById('aiAgentThinkingBar');
    const lblEl = bar ? bar.querySelector('.bui-agent-thinking-label') : null;
    if (lblEl && label) lblEl.textContent = String(label);
  }

  async function _sendViaLegacyChat(msg, typingEl) {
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
        pendingRetryToken: data.pending_retry_token || null,
      }
    );
    if (data.mutated && typeof reloadActiveTabData === 'function') {
      reloadActiveTabData(true);
    }
  }

  window.startAiRoleplayMode = async function (scenario = 'daily') {
    _roleplayActive = true;
    _roleplayScenario = scenario || 'daily';
    const inp = document.getElementById('aiChatInput');
    if (inp) inp.placeholder = 'Practicing English... (type "stop" to finish)';
    _appendBubble('user', `Roleplay (${_roleplayScenario})`, false);
    const typingEl = _showTypingIndicator();
    try {
      const res = await fetch('/api/ai/speaking/roleplay', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: 'Start a natural English roleplay conversation.', scenario: _roleplayScenario, reset: true }),
      });
      const data = await res.json().catch(() => ({}));
      if (typingEl) typingEl.remove();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      _roleplayActive = data.active !== false;
      _appendBubble('assistant', data.reply || 'Hello! Ready to practice English?', false);
    } catch (err) {
      if (typingEl) typingEl.remove();
      _roleplayActive = false;
      _appendBubble('assistant', `Không khởi động được Roleplay: ${err.message}`, false);
    }
  };

  window.sendAiChatMessage = async function () {
    if (_sending) return;
    const inp = document.getElementById('aiChatInput');
    if (!inp) return;
    const msg = inp.value.trim();
    if (!msg) return;

    if (_roleplayActive) {
      inp.value = '';
      inp.style.height = 'auto';
      _appendBubble('user', msg, false);
      const typingEl = _showTypingIndicator();
      _sending = true;
      _setStreamingUi(true);
      try {
        const res = await fetch('/api/ai/speaking/roleplay', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message: msg, scenario: _roleplayScenario, reset: false }),
        });
        const data = await res.json().catch(() => ({}));
        if (typingEl) typingEl.remove();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        _roleplayActive = Boolean(data.active);
        if (!_roleplayActive) {
          inp.placeholder = 'Ask or drop an image...';
        }
        let replyTxt = data.reply || 'Nice!';
        if (Array.isArray(data.new_vocab_saved) && data.new_vocab_saved.length) {
          replyTxt += `\n\n📚 Đã lưu từ mới: ${data.new_vocab_saved.join(', ')}`;
        }
        _appendBubble('assistant', replyTxt, Boolean(data.new_vocab_saved?.length), false);
      } catch (err) {
        if (typingEl) typingEl.remove();
        _appendBubble('assistant', `Lỗi Roleplay: ${err.message}`, false);
      } finally {
        _sending = false;
        _setStreamingUi(false);
        inp.focus();
      }
      return;
    }

    inp.value = '';
    inp.style.height = 'auto';
    _appendBubble('user', msg, false);
    const typingEl = _showTypingIndicator();

    _sending = true;
    _streamAbort = typeof AbortController !== 'undefined' ? new AbortController() : null;
    _setStreamingUi(true);

    let liveEntry = null;
    let streamedText = '';
    let gotAnyStreamEvent = false;
    let gotDoneEvent = false;

    try {
      const res = await fetch('/api/ai/chat/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify({ message: msg }),
        signal: _streamAbort ? _streamAbort.signal : undefined,
      });

      const contentType = (res.headers.get('content-type') || '').toLowerCase();
      if (!res.ok || !res.body || !contentType.includes('text/event-stream')) {
        await _sendViaLegacyChat(msg, typingEl);
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      const handleEvent = (ev) => {
        if (!ev || typeof ev !== 'object') return;
        gotAnyStreamEvent = true;
        const etype = String(ev.type || '').toLowerCase();
        if (etype === 'status') {
          _updateThinkingLabel(ev.label || ev.message || ev.status || 'Thinking');
        } else if (etype === 'delta') {
          const chunk = String(ev.delta ?? ev.text ?? '');
          if (!chunk) return;
          streamedText += chunk;
          if (!liveEntry) {
            liveEntry = _appendBubble('assistant', streamedText, false, false);
          } else if (liveEntry.bubble) {
            liveEntry.bubble.innerHTML = _renderRichText(streamedText);
            _scrollBottom();
          }
        } else if (etype === 'done') {
          gotDoneEvent = true;
          if (typingEl) typingEl.remove();
          const finalReply = (ev.reply !== undefined && ev.reply !== null && String(ev.reply).length > 0)
            ? String(ev.reply)
            : (streamedText || 'Đã xử lý.');
          if (!liveEntry) {
            liveEntry = _appendBubble('assistant', finalReply, false, false);
          } else if (liveEntry.bubble) {
            liveEntry.bubble.innerHTML = _renderRichText(finalReply);
          }
          if (liveEntry && liveEntry.row) {
            _attachAssistantActions(liveEntry.row, Boolean(ev.mutated), Boolean(ev.can_undo), {
              pendingConfirmToken: ev.pending_confirm_token || null,
              confirmSummaries: ev.confirm_summaries || [],
              pendingChoiceToken: ev.pending_choice_token || null,
              choices: ev.choices || [],
              pendingRetryToken: ev.pending_retry_token || null,
            });
            _scrollBottom();
          }
          if (ev.mutated && typeof reloadActiveTabData === 'function') {
            reloadActiveTabData(true);
          }
        } else if (etype === 'error') {
          throw new Error(ev.detail || ev.message || 'Lỗi xử lý stream');
        }
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() || '';
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line.startsWith('data:')) continue;
          const jsonStr = line.slice(5).trim();
          if (!jsonStr || jsonStr === '[DONE]') continue;
          let parsed = null;
          try {
            parsed = JSON.parse(jsonStr);
          } catch (_) {
            continue;
          }
          handleEvent(parsed);
        }
      }

      const tail = buffer.trim();
      if (tail.startsWith('data:')) {
        const jsonStr = tail.slice(5).trim();
        if (jsonStr && jsonStr !== '[DONE]') {
          try {
            handleEvent(JSON.parse(jsonStr));
          } catch (_) {}
        }
      }

      if (!gotDoneEvent) {
        if (typingEl) typingEl.remove();
        if (!gotAnyStreamEvent && !streamedText) {
          await _sendViaLegacyChat(msg, null);
        } else if (liveEntry && liveEntry.bubble && streamedText) {
          liveEntry.bubble.innerHTML = _renderRichText(streamedText);
        }
      }
    } catch (err) {
      if (typingEl) typingEl.remove();
      if (err && err.name === 'AbortError') {
        if (liveEntry && liveEntry.bubble) {
          const stoppedNote = streamedText ? `${streamedText}\n\n_(Đã dừng)_` : '_(Đã dừng phản hồi)_';
          liveEntry.bubble.innerHTML = _renderRichText(stoppedNote);
        }
      } else if (!gotAnyStreamEvent && !streamedText) {
        try {
          await _sendViaLegacyChat(msg, null);
        } catch (fallbackErr) {
          _appendBubble('assistant', `Không thể phản hồi lúc này: ${fallbackErr.message}`, false);
        }
      } else {
        _appendBubble('assistant', `Không thể phản hồi lúc này: ${err.message}`, false);
      }
    } finally {
      _sending = false;
      _streamAbort = null;
      _setStreamingUi(false);
      inp.focus();
    }
  };

  async function _uploadAiChatFileObj(file) {
    if (!file || _sending) return;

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
          pendingHealthToken: data.pending_health_token || null,
          healthPreview: data.health_preview || null,
          pendingScheduleToken: data.pending_schedule_token || null,
          schedulePreview: data.schedule_preview || [],
          pendingBatchToken: data.pending_batch_token || null,
          bulkItems: data.bulk_items || [],
          pendingRetryToken: data.pending_retry_token || null,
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
  }

  window.uploadAiChatFile = async function (inputEl) {
    const file = inputEl && inputEl.files && inputEl.files[0];
    if (!file || _sending) return;
    inputEl.value = '';
    return _uploadAiChatFileObj(file);
  };

  function _setMicBtnRecording(active) {
    _voiceRecording = active;
    const btn = document.getElementById('aiChatMicBtn');
    if (!btn) return;
    btn.classList.toggle('bg-[#FCEEED]', active);
    btn.classList.toggle('text-[#D05D0A]', active);
    btn.classList.toggle('animate-pulse', active);
  }

  async function _sendVoiceAudioBlob(blob, mime) {
    const typingEl = _showTypingIndicator();
    _sending = true;
    _setStreamingUi(true);
    try {
      const ext = mime.includes('ogg') ? 'ogg' : mime.includes('mp4') ? 'm4a' : 'webm';
      const fd = new FormData();
      fd.append('file', blob, `voice.${ext}`);
      const res = await fetch('/api/ai/chat/voice', { method: 'POST', body: fd });
      const data = await res.json().catch(() => ({}));
      if (typingEl) typingEl.remove();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      if (data.transcript) {
        _appendBubble('user', `🎤 ${data.transcript}`, false);
      }
      _appendBubble(
        'assistant',
        data.reply || 'Đã xử lý giọng nói.',
        Boolean(data.mutated),
        Boolean(data.can_undo),
        {
          pendingConfirmToken: data.pending_confirm_token || null,
          confirmSummaries: data.confirm_summaries || [],
          pendingChoiceToken: data.pending_choice_token || null,
          choices: data.choices || [],
          pendingRetryToken: data.pending_retry_token || null,
        }
      );
      if (data.mutated && typeof reloadActiveTabData === 'function') {
        reloadActiveTabData(true);
      }
    } catch (err) {
      if (typingEl) typingEl.remove();
      _appendBubble('assistant', `Không thể xử lý giọng nói: ${err.message}`, false);
    } finally {
      _sending = false;
      _setStreamingUi(false);
    }
  }

  function _stopVoiceRecording(discard = true) {
    if (_voiceMediaRecorder) {
      try {
        if (discard) _voiceMediaRecorder.onstop = null;
        if (_voiceMediaRecorder.state !== 'inactive') _voiceMediaRecorder.stop();
      } catch (_) {}
      if (discard) _voiceMediaRecorder = null;
    }
    if (_voiceSpeechRec) {
      try { _voiceSpeechRec.abort ? _voiceSpeechRec.abort() : _voiceSpeechRec.stop(); } catch (_) {}
      _voiceSpeechRec = null;
    }
    if (discard && _voiceMediaStream) {
      try { _voiceMediaStream.getTracks().forEach((tr) => tr.stop()); } catch (_) {}
      _voiceMediaStream = null;
    }
    _setMicBtnRecording(false);
  }

  if (typeof window !== 'undefined' && !window.__lhAiVoiceCleanupBound) {
    window.__lhAiVoiceCleanupBound = true;
    window.addEventListener('pagehide', () => _stopVoiceRecording(true));
  }

  window.toggleAiVoiceInput = async function () {
    if (_sending) return;
    if (_voiceRecording) {
      _stopVoiceRecording(false);
      return;
    }

    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia && typeof MediaRecorder !== 'undefined') {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        _voiceMediaStream = stream;
        const chunks = [];
        const mime = MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '';
        const rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
        _voiceMediaRecorder = rec;
        rec.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) chunks.push(ev.data);
        };
        rec.onstop = () => {
          try { stream.getTracks().forEach((tr) => tr.stop()); } catch (_) {}
          _voiceMediaStream = null;
          _voiceMediaRecorder = null;
          _setMicBtnRecording(false);
          if (chunks.length) {
            const blob = new Blob(chunks, { type: rec.mimeType || 'audio/webm' });
            _sendVoiceAudioBlob(blob, rec.mimeType || 'audio/webm');
          }
        };
        rec.start();
        _setMicBtnRecording(true);
        return;
      } catch (_) {
        // Fall through to SpeechRecognition
      }
    }

    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      if (typeof showToast === 'function') showToast('Trình duyệt không hỗ trợ thu âm giọng nói.', 'error');
      return;
    }
    const sr = new SpeechRec();
    _voiceSpeechRec = sr;
    sr.lang = 'vi-VN';
    sr.interimResults = false;
    sr.onresult = (ev) => {
      const txt = ev?.results?.[0]?.[0]?.transcript || '';
      if (txt) {
        const inp = document.getElementById('aiChatInput');
        if (inp) inp.value = txt;
        window.sendAiChatMessage();
      }
    };
    sr.onerror = () => { _setMicBtnRecording(false); };
    sr.onend = () => { _setMicBtnRecording(false); _voiceSpeechRec = null; };
    _setMicBtnRecording(true);
    sr.start();
  };

  function _initAiEyeTracker() {
    const btn = document.getElementById('aiChatToggleBtn');
    const gL = document.getElementById('aiEyeLeft');
    const gR = document.getElementById('aiEyeRight');
    if (!btn || !gL || !gR) return;

    const rL = gL.firstElementChild;
    const rR = gR.firstElementChild;
    if (!rL || !rR) return;

    const R = 28;
    const EYE = { w: 14.5, h: 23.5, r: 7.25 };
    const GAP = 0.36;
    const TILT = 24;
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

  function _renderAiMemoryPanel() {
    const panel = document.getElementById('aiMemoryPanel');
    if (!panel) return;

    const personas = [
      { id: 'warm', label: 'Warm' },
      { id: 'concise', label: 'Concise' },
      { id: 'strict_coach', label: 'Coach' },
    ];

    const personaPills = personas.map((p) => {
      const active = _memoryState.persona_mode === p.id;
      return `<button type="button" data-persona-mode="${p.id}" class="apple-seg-btn flex-1 ${active ? 'is-active' : ''}">${p.label}</button>`;
    }).join('');

    const facts = Array.isArray(_memoryState.facts) ? _memoryState.facts : [];
    const aliases = Array.isArray(_memoryState.aliases) ? _memoryState.aliases : [];

    const factsHtml = _memoryState.loading
      ? '<div class="text-[11px] text-[#6E726E] py-2">Loading memories...</div>'
      : facts.length
        ? facts.map((f) => {
            const fid = Number(f.id);
            const fKey = _esc(f.fact_key || f.key || '');
            const fVal = _esc(f.fact_value || f.value || f.content || '');
            return `
              <div class="flex items-start justify-between gap-2 px-3 py-2 rounded-xl bg-[#F4F3EF] dark:bg-white/[0.06] border border-black/[0.06] dark:border-white/[0.08] text-xs">
                <div class="min-w-0">
                  ${fKey ? `<div class="text-[11px] font-semibold text-[#526F5D] uppercase tracking-wide truncate">${fKey}</div>` : ''}
                  <div class="text-xs font-medium text-[#111312] dark:text-[#F4F5F3] break-words">${fVal}</div>
                </div>
                <button type="button" data-del-fact-id="${fid}" title="Xóa ghi nhớ" class="p-1 rounded-lg text-[#9BA09B] hover:text-[#C25E3A] hover:bg-black/[0.05] dark:hover:bg-white/[0.08] shrink-0 cursor-pointer">
                  <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                </button>
              </div>
            `;
          }).join('')
        : '<div class="text-[11px] text-[#9BA09B] py-1">No saved profile memories yet.</div>';

    const aliasesHtml = _memoryState.loading
      ? '<div class="text-[11px] text-[#6E726E] py-2">Loading aliases...</div>'
      : aliases.length
        ? aliases.map((a) => {
            const aid = Number(a.id);
            return `
              <div class="flex items-center justify-between gap-2 px-3 py-1.5 rounded-xl bg-[#F4F3EF] dark:bg-white/[0.06] border border-black/[0.06] dark:border-white/[0.08] text-xs">
                <div class="min-w-0 truncate">
                  <span class="font-semibold text-[#111312] dark:text-[#F4F5F3]">${_esc(a.alias)}</span>
                  <span class="text-[#6E726E] mx-1">→</span>
                  <span class="font-semibold text-[#526F5D] dark:text-[#8FB9A0]">${_esc(a.canonical_name)}</span>
                </div>
                <button type="button" data-del-alias-id="${aid}" title="Xóa biệt danh" class="p-1 rounded-lg text-[#9BA09B] hover:text-[#C25E3A] hover:bg-black/[0.05] dark:hover:bg-white/[0.08] shrink-0 cursor-pointer">
                  <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                </button>
              </div>
            `;
          }).join('')
        : '<div class="text-[11px] text-[#9BA09B] py-1">No aliases configured yet.</div>';

    const u = _memoryState.usage && typeof _memoryState.usage === 'object' ? _memoryState.usage : null;
    const uTokens = u ? Number(u.total_tokens || 0) : 0;
    const uBudget = u ? Number(u.budget_tokens || 0) : 0;
    const uCalls = u ? Number(u.calls_today || 0) : 0;
    const uLat = u ? Math.round(Number(u.avg_latency_ms || 0)) : 0;
    const uExceeded = Boolean(u && u.budget_exceeded);
    const activeTab = _memoryState.tab || 'style';

    const segTabs = [
      { id: 'style', label: 'Style & Budget' },
      { id: 'memories', label: `Memories (${facts.length})` },
      { id: 'aliases', label: `Aliases (${aliases.length})` },
    ].map((t) => `<button type="button" data-memory-tab="${t.id}" class="apple-seg-btn flex-1 ${activeTab === t.id ? 'is-active' : ''}">${t.label}</button>`).join('');

    panel.innerHTML = `
      <div class="shrink-0 flex items-center justify-between gap-2 px-4 py-3.5 border-b border-black/[0.06] dark:border-white/[0.08]">
        <div class="flex items-center gap-2 min-w-0">
          <i data-lucide="sliders-horizontal" class="w-4 h-4 text-[#526F5D] shrink-0"></i>
          <div class="text-sm font-semibold text-[#111312] dark:text-[#F4F5F3] truncate">AI Preferences &amp; Memory</div>
        </div>
        <button type="button" id="aiMemoryCloseBtn" class="px-2.5 py-1 rounded-full text-[11px] font-semibold bg-black/[0.05] dark:bg-white/[0.08] hover:bg-black/[0.09] text-[#111312] dark:text-[#F4F5F3] transition cursor-pointer">Xong</button>
      </div>
      <div class="shrink-0 px-4 pt-3 pb-1">
        <div class="apple-segmented w-full flex">${segTabs}</div>
      </div>
      <div class="flex-1 min-h-0 overflow-y-auto px-4 py-3 space-y-4">
        ${_memoryState.error ? `<div class="text-[11px] text-[#C25E3A] bg-[#F6DDD4]/60 border border-[#C25E3A]/20 rounded-xl px-3 py-2">${_esc(_memoryState.error)}</div>` : ''}

        <div class="${activeTab === 'style' ? 'space-y-4' : 'hidden'}">
          <section class="space-y-2">
            <div class="text-[11px] font-semibold uppercase tracking-wider text-[#6E726E]">Persona</div>
            <div class="apple-segmented w-full flex">${personaPills}</div>
            <label class="apple-inset-group flex items-center justify-between gap-3 px-3.5 py-2.5 cursor-pointer">
              <span class="text-xs font-medium text-[#111312] dark:text-[#F4F5F3]">Sync Telegram ↔ Web context</span>
              <input type="checkbox" id="aiUnifiedSessionToggle" class="w-4 h-4 accent-[#526F5D] cursor-pointer" ${_memoryState.unified_session ? 'checked' : ''} />
            </label>
          </section>

          <section class="space-y-2">
            <div class="flex items-center justify-between">
              <span class="text-[11px] font-semibold uppercase tracking-wider text-[#6E726E]">Daily Token Usage</span>
              ${uExceeded ? '<span class="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-[#F6DDD4]/70 text-[#C25E3A]">Limit reached</span>' : ''}
            </div>
            <div class="apple-inset-group p-3.5 space-y-2 text-xs">
              <div class="flex items-center justify-between tabular-nums">
                <span class="text-[#6E726E]">Used / Limit</span>
                <div class="flex items-center gap-2">
                  <strong class="font-semibold text-[#111312] dark:text-[#F4F5F3]">${uTokens.toLocaleString('en-US')}${uBudget > 0 ? ` / ${uBudget.toLocaleString('en-US')}` : ' (Unlimited)'}</strong>
                  <button type="button" id="aiTokenBudgetEditBtn" class="text-[11px] font-semibold text-[#526F5D] hover:underline cursor-pointer">${_memoryState.editingBudget ? 'Hủy' : 'Sửa giới hạn'}</button>
                </div>
              </div>
              <div class="flex items-center justify-between text-[11px] text-[#6E726E] tabular-nums">
                <span>${uCalls} calls today</span>
                <span>Avg ${uLat} ms</span>
              </div>
              ${_memoryState.editingBudget ? `
              <div class="flex items-center gap-1.5 pt-1.5 border-t border-black/[0.05] dark:border-white/[0.08]">
                <input type="number" min="0" step="1000" id="aiTokenBudgetInput" value="${uBudget}" placeholder="0 = Unlimited" class="flex-1 min-w-0 bg-white/80 dark:bg-white/[0.06] border border-black/[0.08] dark:border-white/[0.1] rounded-xl px-2.5 py-1.5 text-xs text-[#111312] dark:text-[#F4F5F3] outline-none focus:border-[#526F5D] tabular-nums" />
                <button type="button" id="aiTokenBudgetSaveBtn" class="px-3 py-1.5 rounded-xl bg-[#526F5D] hover:bg-[#425B4C] text-white text-[11px] font-semibold shrink-0 cursor-pointer">Save</button>
              </div>` : ''}
            </div>
          </section>
        </div>

        <section class="${activeTab === 'memories' ? 'space-y-2.5' : 'hidden'}">
          <div class="flex items-center gap-1.5">
            <input type="text" id="aiFactValueInput" placeholder="e.g. Prefer low-sugar tea, cutting budget..." class="flex-1 min-w-0 bg-[#F4F3EF] dark:bg-white/[0.06] border border-black/[0.08] dark:border-white/[0.1] rounded-xl px-3 py-2 text-xs text-[#111312] dark:text-[#F4F5F3] outline-none focus:border-[#526F5D]" />
            <button type="button" id="aiFactAddBtn" class="px-3.5 py-2 rounded-xl bg-[#526F5D] hover:bg-[#425B4C] text-white text-xs font-semibold shrink-0 cursor-pointer">Save</button>
          </div>
          <div class="space-y-1.5">${factsHtml}</div>
        </section>

        <section class="${activeTab === 'aliases' ? 'space-y-2.5 pb-2' : 'hidden'}">
          <div class="grid grid-cols-12 gap-1.5">
            <input type="text" id="aiAliasInput" placeholder="TDAT" class="col-span-4 bg-[#F4F3EF] dark:bg-white/[0.06] border border-black/[0.08] dark:border-white/[0.1] rounded-xl px-2.5 py-2 text-xs text-[#111312] dark:text-[#F4F5F3] outline-none focus:border-[#526F5D]" />
            <input type="text" id="aiAliasCanonicalInput" placeholder="Canonical name" class="col-span-5 bg-[#F4F3EF] dark:bg-white/[0.06] border border-black/[0.08] dark:border-white/[0.1] rounded-xl px-2.5 py-2 text-xs text-[#111312] dark:text-[#F4F5F3] outline-none focus:border-[#526F5D]" />
            <button type="button" id="aiAliasAddBtn" class="col-span-3 px-2 py-2 rounded-xl bg-[#526F5D] hover:bg-[#425B4C] text-white text-xs font-semibold cursor-pointer">Add</button>
          </div>
          <div class="space-y-1.5">${aliasesHtml}</div>
        </section>
      </div>
    `;

    _syncDrawerStatusLabel();
    if (window.lucide) window.lucide.createIcons({ root: panel });
  }

  async function _loadAiMemoryData() {
    _memoryState.loading = true;
    _memoryState.error = '';
    _renderAiMemoryPanel();
    try {
      const [pRes, mRes, uRes] = await Promise.all([
        fetch('/api/ai/persona'),
        fetch('/api/ai/memories'),
        fetch('/api/ai/usage'),
      ]);
      if (pRes.ok) {
        const pData = await pRes.json().catch(() => ({}));
        if (pData.persona_mode) _memoryState.persona_mode = String(pData.persona_mode);
        _memoryState.unified_session = Boolean(pData.unified_session);
      }
      if (mRes.ok) {
        const mData = await mRes.json().catch(() => ({}));
        _memoryState.facts = Array.isArray(mData.facts) ? mData.facts : [];
        _memoryState.aliases = Array.isArray(mData.aliases) ? mData.aliases : [];
        _memoryState.notes = Array.isArray(mData.notes) ? mData.notes : [];
      } else {
        _memoryState.error = `Không tải được trí nhớ (HTTP ${mRes.status}).`;
      }
      if (uRes.ok) {
        _memoryState.usage = await uRes.json().catch(() => null);
      }
    } catch (err) {
      _memoryState.error = err.message || 'Lỗi kết nối khi tải cài đặt AI.';
    } finally {
      _memoryState.loading = false;
      _renderAiMemoryPanel();
    }
  }

  async function _savePersonaSettings(nextMode, nextUnified) {
    const prevMode = _memoryState.persona_mode;
    const prevUnified = _memoryState.unified_session;
    _memoryState.persona_mode = nextMode;
    _memoryState.unified_session = Boolean(nextUnified);
    _memoryState.error = '';
    _renderAiMemoryPanel();
    try {
      const res = await fetch('/api/ai/persona', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          persona_mode: _memoryState.persona_mode,
          unified_session: _memoryState.unified_session,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
    } catch (err) {
      _memoryState.persona_mode = prevMode;
      _memoryState.unified_session = prevUnified;
      _memoryState.error = `Không thể lưu cài đặt: ${err.message}`;
      _renderAiMemoryPanel();
    }
  }

  async function _addAiMemoryFact() {
    const inp = document.getElementById('aiFactValueInput');
    const val = (inp?.value || '').trim();
    if (!val) return;
    const slug = val
      .toLowerCase()
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .replace(/[^a-z0-9]+/g, '_')
      .replace(/^_+|_+$/g, '')
      .slice(0, 32) || `fact_${Date.now()}`;
    try {
      const res = await fetch('/api/ai/memories', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ fact_key: slug, fact_value: val, category: 'general' }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (inp) inp.value = '';
      await _loadAiMemoryData();
    } catch (err) {
      _memoryState.error = `Không thể lưu ghi nhớ: ${err.message}`;
      _renderAiMemoryPanel();
    }
  }

  async function _deleteAiMemoryFact(factId) {
    if (!Number.isFinite(factId)) return;
    try {
      const res = await fetch(`/api/ai/memories/${factId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      _memoryState.facts = _memoryState.facts.filter((f) => Number(f.id) !== factId);
      _renderAiMemoryPanel();
    } catch (err) {
      _memoryState.error = `Không thể xóa ghi nhớ: ${err.message}`;
      _renderAiMemoryPanel();
    }
  }

  async function _addAiAlias() {
    const aInp = document.getElementById('aiAliasInput');
    const cInp = document.getElementById('aiAliasCanonicalInput');
    const alias = (aInp?.value || '').trim();
    const canonical = (cInp?.value || '').trim();
    if (!alias || !canonical) return;
    try {
      const res = await fetch('/api/ai/aliases', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ alias, canonical_name: canonical, entity_type: 'person' }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (aInp) aInp.value = '';
      if (cInp) cInp.value = '';
      await _loadAiMemoryData();
    } catch (err) {
      _memoryState.error = `Không thể thêm biệt danh: ${err.message}`;
      _renderAiMemoryPanel();
    }
  }

  async function _deleteAiAlias(aliasId) {
    if (!Number.isFinite(aliasId)) return;
    try {
      const res = await fetch(`/api/ai/aliases/${aliasId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      _memoryState.aliases = _memoryState.aliases.filter((a) => Number(a.id) !== aliasId);
      _renderAiMemoryPanel();
    } catch (err) {
      _memoryState.error = `Không thể xóa biệt danh: ${err.message}`;
      _renderAiMemoryPanel();
    }
  }

  async function _saveAiTokenBudget() {
    const inp = document.getElementById('aiTokenBudgetInput');
    const val = Math.max(0, Math.round(Number(inp?.value || 0)));
    if (!Number.isFinite(val)) return;
    try {
      const res = await fetch('/api/ai/usage/budget', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ budget_tokens: val }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      _memoryState.editingBudget = false;
      await _loadAiMemoryData();
      if (typeof showToast === 'function') showToast('Đã lưu hạn mức token AI.', 'success');
    } catch (err) {
      _memoryState.error = `Không lưu được hạn mức token: ${err.message}`;
      _renderAiMemoryPanel();
    }
  }

  async function _pollDueWebReminders() {
    if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return;
    if (
      (typeof document !== 'undefined' && document.documentElement.classList.contains('pin-prelocked')) ||
      window.__appPinLocked
    ) {
      return;
    }
    try {
      const res = await fetch('/api/reminders/due');
      if (!res.ok) return;
      const data = await res.json().catch(() => ({}));
      const items = Array.isArray(data.reminders) ? data.reminders : (Array.isArray(data.items) ? data.items : []);
      for (const rem of items) {
        const rid = Number(rem.id);
        if (!Number.isFinite(rid) || _seenReminderIds.has(rid)) continue;
        _seenReminderIds.add(rid);
        const msg = String(rem.message || rem.text || 'Nhắc nhở đến hạn');
        if (typeof showToast === 'function') {
          showToast(`⏰ ${msg}`, 'info');
        }
        if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
          try {
            new Notification('Life Hub OS — Nhắc nhở', { body: msg });
          } catch (_) {}
        }
        fetch(`/api/reminders/${rid}/ack`, { method: 'POST' }).catch(() => {});
      }
    } catch (_) {}
  }

  function _startDueReminderPolling() {
    if (_reminderPollTimer) return;
    setTimeout(_pollDueWebReminders, 2500);
    _reminderPollTimer = window.setInterval(_pollDueWebReminders, 60000);
  }

  window.openAiMemoryDrawer = function (tabName) {
    if (tabName) _memoryState.tab = String(tabName);
    window.toggleAiChatDrawer(true);
    window.toggleAiMemoryPanel(true);
  };
  window.openAiMemoryModal = function () {
    window.openAiMemoryDrawer('memories');
  };

  window.toggleAiMemoryPanel = function (forceState) {
    const panel = document.getElementById('aiMemoryPanel');
    const btn = document.getElementById('aiChatMemoryBtn');
    if (!panel) return;
    const nextOpen = typeof forceState === 'boolean' ? forceState : !_memoryPanelOpen;
    _memoryPanelOpen = nextOpen;
    panel.classList.toggle('hidden', !nextOpen);
    if (btn) {
      btn.classList.toggle('bg-[#F4F3EF]', nextOpen);
      btn.classList.toggle('dark:bg-white/[0.1]', nextOpen);
      btn.classList.toggle('text-[#111312]', nextOpen);
      btn.classList.toggle('dark:text-[#F4F5F3]', nextOpen);
    }
    if (nextOpen) {
      _loadAiMemoryData();
    }
  };

  document.addEventListener('DOMContentLoaded', () => {
    _initAiEyeTracker();
    const panel = document.getElementById('aiMemoryPanel');
    if (panel) {
      panel.addEventListener('click', (e) => {
        const closeBtn = e.target.closest('#aiMemoryCloseBtn');
        if (closeBtn) {
          window.toggleAiMemoryPanel(false);
          return;
        }
        const memTabBtn = e.target.closest('[data-memory-tab]');
        if (memTabBtn) {
          _memoryState.tab = memTabBtn.getAttribute('data-memory-tab') || 'style';
          _renderAiMemoryPanel();
          return;
        }
        const personaBtn = e.target.closest('[data-persona-mode]');
        if (personaBtn) {
          _savePersonaSettings(personaBtn.getAttribute('data-persona-mode'), _memoryState.unified_session);
          return;
        }
        if (e.target.closest('#aiFactAddBtn')) {
          _addAiMemoryFact();
          return;
        }
        const delFactBtn = e.target.closest('[data-del-fact-id]');
        if (delFactBtn) {
          _deleteAiMemoryFact(Number(delFactBtn.getAttribute('data-del-fact-id')));
          return;
        }
        if (e.target.closest('#aiAliasAddBtn')) {
          _addAiAlias();
          return;
        }
        if (e.target.closest('#aiTokenBudgetEditBtn')) {
          _memoryState.editingBudget = !_memoryState.editingBudget;
          _renderAiMemoryPanel();
          if (_memoryState.editingBudget) {
            setTimeout(() => document.getElementById('aiTokenBudgetInput')?.focus(), 20);
          }
          return;
        }
        if (e.target.closest('#aiTokenBudgetSaveBtn')) {
          _saveAiTokenBudget();
          return;
        }
        const delAliasBtn = e.target.closest('[data-del-alias-id]');
        if (delAliasBtn) {
          _deleteAiAlias(Number(delAliasBtn.getAttribute('data-del-alias-id')));
        }
      });
      panel.addEventListener('change', (e) => {
        if (e.target && e.target.id === 'aiUnifiedSessionToggle') {
          _savePersonaSettings(_memoryState.persona_mode, Boolean(e.target.checked));
        }
      });
      panel.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && e.target) {
          if (e.target.id === 'aiFactValueInput') {
            e.preventDefault();
            _addAiMemoryFact();
          } else if (e.target.id === 'aiAliasInput' || e.target.id === 'aiAliasCanonicalInput') {
            e.preventDefault();
            _addAiAlias();
          } else if (e.target.id === 'aiTokenBudgetInput') {
            e.preventDefault();
            _saveAiTokenBudget();
          }
        }
      });
    }

    const msgBox = document.getElementById('aiChatMessages');
    if (msgBox) {
      msgBox.addEventListener('click', (e) => {
        const dl = e.target.closest('[data-ai-deeplink]');
        if (dl) {
          window._aiNavigateDeepLink(dl.getAttribute('data-ai-deeplink'));
        }
      });
    }

    const drawer = document.getElementById('aiChatDrawer');
    if (drawer) {
      drawer.addEventListener('dragover', (e) => {
        if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) {
          e.preventDefault();
          drawer.classList.add('ring-2', 'ring-[#3E5247]/60');
        }
      });
      drawer.addEventListener('dragleave', (e) => {
        if (!drawer.contains(e.relatedTarget)) {
          drawer.classList.remove('ring-2', 'ring-[#3E5247]/60');
        }
      });
      drawer.addEventListener('drop', (e) => {
        drawer.classList.remove('ring-2', 'ring-[#3E5247]/60');
        const files = e.dataTransfer && e.dataTransfer.files;
        if (files && files.length) {
          e.preventDefault();
          _uploadAiChatFileObj(files[0]);
        }
      });
    }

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
      inp.addEventListener('paste', (e) => {
        const items = e.clipboardData && e.clipboardData.items;
        if (!items) return;
        for (const it of items) {
          if (it.kind === 'file') {
            const f = it.getAsFile();
            if (f) {
              e.preventDefault();
              _uploadAiChatFileObj(f);
              break;
            }
          }
        }
      });
    }
    const initDrawer = document.getElementById('aiChatDrawer');
    if (initDrawer && !initDrawer.classList.contains('is-open')) {
      initDrawer.setAttribute('aria-hidden', 'true');
      if ('inert' in initDrawer) initDrawer.inert = true;
      else initDrawer.setAttribute('inert', '');
    }
    _startDueReminderPolling();
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && _drawerOpen) {
        const hasModalAbove = Boolean(
          document.querySelector('[role="dialog"][aria-modal="true"]:not(.hidden), .modal-backdrop-dimmed:not(.hidden)')
        );
        if (hasModalAbove) return;
        if (_memoryPanelOpen) window.toggleAiMemoryPanel(false);
        else window.toggleAiChatDrawer(false);
      }
    });
  });
})();
