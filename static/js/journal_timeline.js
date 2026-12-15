// Journal Activity Timeline & AI Synthesize Helper
(function () {
  function escHtml(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function _todayLocal() {
    if (typeof window.getLocalTodayIso === 'function') return window.getLocalTodayIso();
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }

  window.loadJournalActivityLogs = async function (dateStr) {
    const d = (dateStr || (document.getElementById('journalDateInput') || {}).value || _todayLocal()).slice(0, 10);
    const listEl = document.getElementById('journalTimelineList');
    if (!listEl) return;
    try {
      const res = await fetch(`/api/journal/activity-logs?date=${encodeURIComponent(d)}`);
      if (!res.ok) return;
      const data = await res.json();
      const logs = data.logs || [];
      if (!logs.length) {
        listEl.innerHTML = '<p class="text-xs text-[#9BA59D] py-2">Chưa có ghi nhận nào trong ngày. Bạn có thể nhắn bot Telegram (vd: "bây giờ tôi về nhà") hoặc thêm nhanh bên dưới.</p>';
        return;
      }
      listEl.innerHTML = logs
        .map((lg) => `
          <div class="flex items-start gap-2.5 text-xs py-1.5 border-b border-[#BABDB2]/40 last:border-0">
            <span class="font-mono font-bold text-[#3E5247] shrink-0">${escHtml(lg.time)}</span>
            <span class="text-[#352116] flex-1">${escHtml(lg.content)}</span>
          </div>
        `)
        .join('');
    } catch (e) {
      console.error('loadJournalActivityLogs error:', e);
    }
  };

  window.addJournalActivityLog = async function () {
    const inp = document.getElementById('journalQuickLogInput');
    const dateInp = document.getElementById('journalDateInput');
    if (!inp || !inp.value.trim()) return;
    const content = inp.value.trim();
    const d = (dateInp && dateInp.value) || _todayLocal();
    try {
      const res = await fetch('/api/journal/activity-logs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content, date: d }),
      });
      if (res.ok) {
        inp.value = '';
        window.loadJournalActivityLogs(d);
      }
    } catch (e) {
      console.error('addJournalActivityLog error:', e);
    }
  };

  window.synthesizeJournalToday = async function () {
    const btn = document.getElementById('journalSynthesizeBtn');
    const dateInp = document.getElementById('journalDateInput');
    const d = (dateInp && dateInp.value) || _todayLocal();
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Đang tổng hợp...';
    }
    try {
      const res = await fetch(`/api/journal/synthesize?date=${encodeURIComponent(d)}`, { method: 'POST' });
      if (res.ok) {
        if (typeof loadJournal === 'function') await loadJournal(d);
        if (typeof loadJournalHistory === 'function') await loadJournalHistory();
        const statusEl = document.getElementById('journalSaveStatus');
        if (statusEl) {
          statusEl.textContent = '✨ Đã tổng hợp AI';
          statusEl.classList.remove('hidden');
        }
      }
    } catch (e) {
      console.error('synthesizeJournalToday error:', e);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = '✨ Tổng hợp AI vào Journal';
      }
    }
  };
})();
