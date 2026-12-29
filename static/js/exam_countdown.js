// HUST Exam Countdown Widget for Overview (section-dashboard)
(function () {
  function escHtml(s) {
    if (typeof window.escapeHtml === 'function') return window.escapeHtml(s);
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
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
          badgeEl.textContent = next.days_until === 0 ? 'Thi hôm nay' : `Còn ${next.days_until} ngày`;
        } else if (exams.length) {
          badgeEl.textContent = `${exams.length} môn`;
        } else {
          badgeEl.textContent = 'Chưa có lịch thi';
        }
      }

      if (!exams.length) {
        listEl.innerHTML = '<div class="text-xs text-[#9BA59D] py-2">Chưa có lịch thi.</div>';
        return;
      }

      listEl.innerHTML = exams
        .map((ex) => {
          const dParts = String(ex.date || '').split('-');
          const dShort = dParts.length === 3 ? `${dParts[2]}/${dParts[1]}` : (ex.date || 'Chưa chốt ngày');
          const timeStr = ex.start_time
            ? (ex.end_time ? ` · ${escHtml(ex.start_time)}–${escHtml(ex.end_time)}` : ` · ${escHtml(ex.start_time)}`)
            : '';
          const loc = ex.location ? ` · ${escHtml(ex.location)}` : '';
          const typeTag = ex.exam_type_label ? `<span class="ml-1.5 text-[11px] font-semibold text-[#6F7C6B]">· ${escHtml(ex.exam_type_label)}</span>` : '';
          let daysTxt = 'Sắp xếp';
          let badgeCls = 'bg-[#F4F3EF] text-[#6E726E]';
          if (ex.days_until === 0) {
            daysTxt = 'Hôm nay';
            badgeCls = 'pastel-coral';
          } else if (ex.days_until === 1) {
            daysTxt = 'Ngày mai';
            badgeCls = 'pastel-coral';
          } else if (ex.days_until !== null && ex.days_until !== undefined) {
            daysTxt = `Còn ${ex.days_until} ngày`;
            badgeCls = 'pastel-mint';
          }
          const titleClean = String(ex.title || '').replace(/^📝\s*Thi\s*CK:\s*/i, '');
          return `
            <button type="button" onclick="switchLifeTab('study')" class="w-full text-left flex items-center justify-between gap-2 p-2.5 rounded-2xl bg-[#F4F3EF] hover:bg-[#EAE8E2] text-xs cursor-pointer transition">
              <div class="flex-1 min-w-0">
                <div class="font-bold text-[#352116] leading-snug break-words">${escHtml(titleClean)}${typeTag}</div>
                <div class="text-[11px] text-[#6F7C6B] leading-snug break-words mt-0.5">${escHtml(dShort)}${timeStr}${loc}</div>
              </div>
              <span class="px-2.5 py-0.5 rounded-full ${badgeCls} font-bold text-[11px] shrink-0 whitespace-nowrap">${daysTxt}</span>
            </button>
          `;
        })
        .join('');
    } catch (e) {
      console.error('loadExamCountdown error:', e);
    }
  };
})();
