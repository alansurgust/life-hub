// HUST Exam Countdown Widget for Overview (section-dashboard)
(function () {
  function escHtml(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  window.loadExamCountdown = async function () {
    const badgeEl = document.getElementById('dashExamNextBadge');
    const listEl = document.getElementById('dashExamCountdownList');
    if (!listEl) return;

    try {
      const res = await fetch('/api/hust/exam-countdown');
      if (!res.ok) return;
      const data = await res.json();
      const exams = data.exams || [];
      const next = data.next_exam;

      if (badgeEl) {
        if (next && next.days_until !== null && next.days_until !== undefined) {
          badgeEl.textContent = `Còn ${next.days_until} ngày tới môn đầu`;
        } else {
          badgeEl.textContent = 'Không có lịch thi sắp tới';
        }
      }

      if (!exams.length) {
        listEl.innerHTML = '<div class="text-xs text-[#9BA59D] py-2">Chưa có lịch thi nào được đồng bộ.</div>';
        return;
      }

      listEl.innerHTML = exams
        .map((ex) => {
          const dParts = String(ex.date || '').split('-');
          const dShort = dParts.length === 3 ? `${dParts[2]}/${dParts[1]}` : ex.date;
          const loc = ex.location ? ` • ${escHtml(ex.location)}` : '';
          const daysTxt = ex.days_until === 0 ? 'Hôm nay' : `Còn ${ex.days_until} ngày`;
          return `
            <div class="w-full flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#F2E4DC]/40 border border-[#BABDB2]/60 text-xs">
              <div class="flex-1 min-w-0">
                <div class="font-bold text-[#352116] leading-snug break-words">${escHtml(ex.title.replace('📝 Thi CK: ', ''))}</div>
                <div class="text-[11px] text-[#6F7C6B] leading-snug break-words">${escHtml(dShort)} (${escHtml(ex.start_time)}–${escHtml(ex.end_time)})${loc}</div>
              </div>
              <span class="px-2 py-0.5 rounded-full bg-[#EEF1ED] text-[#3E5247] font-bold text-[11px] shrink-0 whitespace-nowrap">${daysTxt}</span>
            </div>
          `;
        })
        .join('');
    } catch (e) {
      console.error('loadExamCountdown error:', e);
    }
  };
})();
