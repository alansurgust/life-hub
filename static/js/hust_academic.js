// HUST Academic Tracker (K70 Mechatronics)
let hustData = null;
let hustCourseFilter = 'all';

function escHust(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

async function loadHustAcademic() {
  try {
    const res = await fetch('/api/hust/summary');
    if (!res.ok) throw new Error('Failed to load HUST summary');
    hustData = await res.json();
    renderHustAcademic();
    if (window.lucide && typeof lucide.createIcons === 'function') lucide.createIcons();
  } catch (err) {
    console.error('loadHustAcademic error:', err);
    if (typeof showToast === 'function') showToast('Không thể tải dữ liệu HUST Academic', 'error');
  }
}

function renderHustAcademic() {
  if (!hustData) return;
  const prof = hustData.profile || {};
  const m = hustData.metrics || {};
  const tgt = hustData.target_analysis || {};
  const sems = hustData.semesters || [];

  // Program subtitle
  const progEl = document.getElementById('hustProgramBadge');
  if (progEl) progEl.textContent = `${prof.program_name || 'Kỹ thuật Cơ điện tử 2025'} • Kỳ ${prof.current_semester || '20261'}`;

  // Student Profile Banner
  const stuCard = document.getElementById('hustStudentCard');
  if (stuCard) {
    if (prof.student_name || prof.student_id) {
      const chips = [
        prof.student_id ? `<span class="px-2.5 py-1 rounded-full bg-[#352116] text-[#FFF9F6] font-bold text-[11px]">MSSV: ${escHust(prof.student_id)}</span>` : '',
        prof.class_name ? `<span class="px-2.5 py-1 rounded-full bg-[#F2E4DC] text-[#352116] font-bold text-[11px]">Lớp: ${escHust(prof.class_name)}</span>` : '',
        prof.school_name ? `<span class="px-2.5 py-1 rounded-full bg-[#E2E8E0] text-[#3E5247] font-bold text-[11px]">${escHust(prof.school_name)}</span>` : '',
        prof.admission_year ? `<span class="px-2.5 py-1 rounded-full bg-[#FFF0E9] border border-[#BABDB2] text-[#6F7C6B] font-semibold text-[11px]">Khóa ${escHust(prof.cohort || 'K70')} (${escHust(prof.admission_year)})</span>` : '',
      ].filter(Boolean).join('');
      const subLines = [
        prof.student_email ? `📧 ${escHust(prof.student_email)}` : '',
        prof.high_school ? `🏫 ${escHust(prof.high_school)}` : '',
        prof.hometown ? `📍 ${escHust(prof.hometown)}` : '',
      ].filter(Boolean).join(' &nbsp;•&nbsp; ');
      stuCard.innerHTML = `
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div class="text-base font-extrabold text-[#352116]">${escHust(prof.student_name || 'Sinh viên HUST')}</div>
            ${subLines ? `<div class="text-[11px] text-[#6F7C6B] mt-1">${subLines}</div>` : ''}
          </div>
          <div class="flex flex-wrap items-center gap-1.5">${chips}</div>
        </div>
      `;
      stuCard.classList.remove('hidden');
    } else {
      stuCard.classList.add('hidden');
    }
  }

  // 1. KPI Grid
  const kpiGrid = document.getElementById('hustKpiGrid');
  if (kpiGrid) {
    const pct = m.total_required_credits ? Math.round((m.earned_credits / m.total_required_credits) * 100) : 0;
    const semSummary = sems.filter(s => s.gpa !== null).map(s => `${s.semester}: ${s.gpa.toFixed(2)}`).join(' | ') || 'Chưa có';
    kpiGrid.innerHTML = `
      <div class="bg-[#FFF9F6] border border-[#BABDB2] rounded-2xl p-4 shadow-2xs">
        <div class="text-[11px] font-bold text-[#6F7C6B] uppercase tracking-wider">CPA Tích lũy</div>
        <div class="text-2xl font-extrabold text-[#352116] mt-1">${Number(m.cpa || 0).toFixed(2)} <span class="text-xs font-bold px-2 py-0.5 rounded-full bg-[#E2E8E0] text-[#3E5247]">${escHust(m.classification || '')}</span></div>
        <div class="text-[11px] text-[#6F7C6B] mt-1">GPA: ${escHust(semSummary)}</div>
      </div>
      <div class="bg-[#FFF9F6] border border-[#BABDB2] rounded-2xl p-4 shadow-2xs">
        <div class="text-[11px] font-bold text-[#6F7C6B] uppercase tracking-wider">Tín chỉ tích lũy</div>
        <div class="text-2xl font-extrabold text-[#352116] mt-1">${m.earned_credits || 0} <span class="text-sm font-semibold text-[#6F7C6B]">/ ${m.total_required_credits || 132} TC (${pct}%)</span></div>
        <div class="w-full h-1.5 bg-[#F2E4DC] rounded-full overflow-hidden mt-2">
          <div class="h-full bg-[#3E5247]" style="width:${Math.min(100, pct)}%"></div>
        </div>
      </div>
      <div class="bg-[#FFF9F6] border border-[#BABDB2] rounded-2xl p-4 shadow-2xs">
        <div class="text-[11px] font-bold text-[#6F7C6B] uppercase tracking-wider">Đang học (${escHust(prof.current_semester || '20261')})</div>
        <div class="text-2xl font-extrabold text-[#352116] mt-1">${m.in_progress_credits || 0} <span class="text-sm font-semibold text-[#6F7C6B]">TC tính CPA</span></div>
        <div class="text-[11px] text-[#6F7C6B] mt-1">+ ${m.gdtc_in_progress || 0} môn GDTC đang học</div>
      </div>
      <div class="bg-[#FFF9F6] border border-[#BABDB2] rounded-2xl p-4 shadow-2xs">
        <div class="text-[11px] font-bold text-[#6F7C6B] uppercase tracking-wider">Điều kiện &amp; Cảnh báo</div>
        <div class="text-lg font-extrabold text-[#3E5247] mt-1">${escHust(m.warning_level || 'Mức 0')}</div>
        <div class="text-[11px] text-[#6F7C6B] mt-1">GDQP: ${m.gdqp_done || 0}/${m.gdqp_required || 4} • GDTC: ${m.gdtc_done || 0}/${m.gdtc_required || 5} (+${m.gdtc_in_progress || 0})</div>
      </div>
    `;
  }

  // 2. Profile Controls & Target Analysis
  const targetSel = document.getElementById('hustTargetCpaInput');
  if (targetSel) targetSel.value = Number(prof.target_cpa || 3.20).toFixed(2);
  const modSel = document.getElementById('hustModuleSelect');
  if (modSel) modSel.value = prof.selected_module || 'MOD1';

  const tgtInfo = document.getElementById('hustTargetSummary');
  if (tgtInfo) {
    const needCur = tgt.needed_gpa_current_term;
    const needAll = tgt.needed_gpa_remaining_all;
    const curBadge = needCur !== null
      ? (needCur > 4.0 ? `<span class="text-[#B34E06] font-bold">${needCur.toFixed(2)} (vượt 4.0 nếu chỉ tính 1 kỳ)</span>` : `<span class="text-[#3E5247] font-bold">${needCur.toFixed(2)}</span>`)
      : 'N/A';
    tgtInfo.innerHTML = `
      <div>Để đạt CPA <b>${Number(tgt.target_cpa || 3.2).toFixed(2)}</b> ngay sau kỳ <b>${escHust(prof.current_semester || '20261')}</b> (${m.in_progress_credits || 0} TC): cần GPA kỳ này &ge; ${curBadge}.</div>
      <div class="mt-0.5">Tính trung bình cho toàn bộ <b>${m.remaining_credits || 0} TC</b> còn lại đến khi tốt nghiệp: chỉ cần duy trì GPA &ge; <b>${needAll !== null ? needAll.toFixed(2) : 'N/A'}</b>.</div>
    `;
  }

  // Retake suggestions
  const retakeEl = document.getElementById('hustRetakeList');
  if (retakeEl) {
    const retakes = hustData.retake_suggestions || [];
    if (!retakes.length) {
      retakeEl.innerHTML = '<div class="text-xs text-[#6F7C6B]">Không có môn nào dưới B để cần cải thiện.</div>';
    } else {
      retakeEl.innerHTML = retakes.slice(0, 4).map(r => `
        <div class="flex items-center justify-between px-3 py-2 rounded-xl bg-[#FFF0E9] border border-[#BABDB2]/70 text-xs">
          <div>
            <span class="font-bold text-[#352116]">${escHust(r.code)}</span> ${escHust(r.name)}
            <span class="text-[#6F7C6B]">(${r.credits} TC • Hiện tại: <b>${escHust(r.current_grade)}</b>)</span>
          </div>
          <div class="font-bold text-[#3E5247]">Nếu lên A &rarr; CPA ${r.if_A_cpa.toFixed(2)} (+${r.cpa_delta.toFixed(2)})</div>
        </div>
      `).join('');
    }
  }

  // Simulator inputs for current in_progress GPA courses
  const simWrap = document.getElementById('hustSimInputs');
  if (simWrap) {
    const curGpaCourses = (hustData.courses || []).filter(c => c.status === 'in_progress' && Number(c.credits) > 0);
    const grades = ['A+', 'A', 'B+', 'B', 'C+', 'C', 'D+', 'D'];
    simWrap.innerHTML = curGpaCourses.map(c => `
      <div class="flex items-center justify-between gap-2 bg-[#FFF0E9] border border-[#BABDB2]/70 rounded-xl px-3 py-2 text-xs">
        <div class="truncate">
          <span class="font-bold text-[#352116]">${escHust(c.code)}</span>
          <span class="text-[#6F7C6B]">(${c.credits}TC)</span>
          <div class="text-[11px] text-[#6F7C6B] truncate">${escHust(c.name)}</div>
        </div>
        <select data-hust-sim-code="${escHust(c.code)}" onchange="runHustSimulation()" class="bg-[#FFF9F6] border border-[#BABDB2] rounded-lg px-2 py-1 text-xs font-bold text-[#352116]">
          ${grades.map(g => `<option value="${g}" ${g === 'B+' ? 'selected' : ''}>${g}</option>`).join('')}
        </select>
      </div>
    `).join('');
    runHustSimulation();
  }

  // 3. Current Semester Schedule
  const schedWrap = document.getElementById('hustCurrentSchedule');
  if (schedWrap) {
    const curCourses = (hustData.courses || []).filter(c => c.status === 'in_progress');
    if (!curCourses.length) {
      schedWrap.innerHTML = '<div class="text-xs text-[#6F7C6B]">Chưa có môn nào đang học trong kỳ hiện tại.</div>';
    } else {
      schedWrap.innerHTML = curCourses.map(c => `
        <div class="bg-[#FFF0E9]/60 border border-[#BABDB2]/80 rounded-2xl p-3.5 space-y-1.5">
          <div class="flex items-start justify-between gap-2">
            <div>
              <span class="text-[11px] font-extrabold px-2 py-0.5 rounded-full bg-[#352116] text-[#FFF9F6]">${escHust(c.code)}</span>
              <span class="text-[11px] font-bold text-[#6F7C6B] ml-1">${c.credits > 0 ? c.credits + ' TC' : 'GDTC'}</span>
            </div>
            <button onclick="openEditHustCourse(${c.id})" class="text-[11px] font-bold text-[#8A5A44] hover:underline cursor-pointer">Nhập điểm / Sửa</button>
          </div>
          <div class="text-xs font-extrabold text-[#352116]">${escHust(c.name)}</div>
          ${c.class_code ? `<div class="text-[11px] text-[#6F7C6B]">Mã lớp: <span class="font-semibold text-[#352116]">${escHust(c.class_code)}</span></div>` : ''}
          ${c.schedule_info ? `<div class="text-[11px] text-[#352116] leading-relaxed bg-[#FFF9F6] rounded-xl p-2 border border-[#BABDB2]/50">${escHust(c.schedule_info)}</div>` : ''}
        </div>
      `).join('');
    }
  }

  // 4. Curriculum Block Progress
  const blkWrap = document.getElementById('hustBlockProgress');
  if (blkWrap) {
    const blocks = hustData.block_progress || [];
    blkWrap.innerHTML = blocks.map(b => `
      <div class="bg-[#FFF0E9]/50 border border-[#BABDB2]/70 rounded-2xl p-3">
        <div class="flex items-center justify-between text-xs font-bold text-[#352116]">
          <span class="truncate pr-2">${escHust(b.label)}</span>
          <span class="shrink-0">${b.completed}${b.in_progress > 0 ? `+${b.in_progress}` : ''}/${b.required} TC</span>
        </div>
        <div class="w-full h-1.5 bg-[#F2E4DC] rounded-full overflow-hidden mt-2">
          <div class="h-full bg-[#6F7C6B]" style="width:${b.pct}%"></div>
        </div>
      </div>
    `).join('');
  }

  // 5. Courses Table
  renderHustCoursesTable();
}

function setHustCourseFilter(filterVal) {
  hustCourseFilter = filterVal;
  document.querySelectorAll('[data-hust-filter]').forEach(btn => {
    const active = btn.getAttribute('data-hust-filter') === filterVal;
    btn.className = active
      ? 'px-3 py-1.5 rounded-xl text-xs font-bold bg-[#352116] text-[#FFF9F6] cursor-pointer'
      : 'px-3 py-1.5 rounded-xl text-xs font-bold bg-[#F2E4DC] text-[#352116] hover:opacity-80 cursor-pointer';
  });
  renderHustCoursesTable();
}

function renderHustCoursesTable() {
  const tbody = document.getElementById('hustCoursesTableBody');
  if (!tbody || !hustData) return;
  const q = (document.getElementById('hustCourseSearch')?.value || '').trim().toLowerCase();
  const selMod = (hustData.profile?.selected_module || 'MOD1').toUpperCase();

  let list = hustData.courses || [];
  if (hustCourseFilter === 'completed' || hustCourseFilter === 'in_progress' || hustCourseFilter === 'planned') {
    list = list.filter(c => c.status === hustCourseFilter);
  } else if (hustCourseFilter === 'MOD') {
    list = list.filter(c => c.module_group === 'MOD' && (c.module_tags || '').split(',').includes(selMod));
  }
  if (q) {
    list = list.filter(c => (c.code || '').toLowerCase().includes(q) || (c.name || '').toLowerCase().includes(q));
  }

  const statusBadge = (s) => {
    if (s === 'completed') return '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[#E2E8E0] text-[#3E5247]">Đã xong</span>';
    if (s === 'in_progress') return '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[#FCF0E3] text-[#B34E06]">Đang học</span>';
    return '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[#F2E4DC] text-[#6F7C6B]">Dự kiến</span>';
  };

  tbody.innerHTML = list.map(c => `
    <tr class="border-b border-[#BABDB2]/40 hover:bg-[#F2E4DC]/30 text-xs">
      <td class="py-2 px-2 font-bold text-[#352116] whitespace-nowrap">${escHust(c.code)}</td>
      <td class="py-2 px-2 font-semibold text-[#352116]">${escHust(c.name)}</td>
      <td class="py-2 px-2 text-center font-bold">${c.credits}</td>
      <td class="py-2 px-2 text-[11px] text-[#6F7C6B]">${escHust(c.module_group)}${c.module_tags ? ' (' + escHust(c.module_tags) + ')' : ''}</td>
      <td class="py-2 px-2 text-center">${c.semester ? escHust(c.semester) : 'Kỳ ' + (c.recommended_term || '-')}</td>
      <td class="py-2 px-2 text-center">${c.qt_score !== null && c.qt_score !== undefined ? c.qt_score : '-'}</td>
      <td class="py-2 px-2 text-center">${c.exam_score !== null && c.exam_score !== undefined ? c.exam_score : '-'}</td>
      <td class="py-2 px-2 text-center font-extrabold text-[#352116]">${escHust(c.letter_grade || '-')}</td>
      <td class="py-2 px-2 text-center">${statusBadge(c.status)}</td>
      <td class="py-2 px-2 text-right">
        <button onclick="openEditHustCourse(${c.id})" class="px-2 py-1 rounded-lg bg-[#F2E4DC] hover:bg-[#E2E5DE] text-[#352116] font-bold text-[11px] cursor-pointer">Sửa</button>
      </td>
    </tr>
  `).join('') || '<tr><td colspan="10" class="py-4 text-center text-xs text-[#6F7C6B]">Không có học phần nào khớp bộ lọc.</td></tr>';
}

async function saveHustProfile() {
  const targetVal = parseFloat(document.getElementById('hustTargetCpaInput')?.value || '3.20');
  const modVal = document.getElementById('hustModuleSelect')?.value || 'MOD1';
  try {
    const res = await fetch('/api/hust/profile', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_cpa: targetVal, selected_module: modVal }),
    });
    if (!res.ok) throw new Error('Update failed');
    hustData = await res.json();
    renderHustAcademic();
    if (typeof showToast === 'function') showToast('Đã cập nhật mục tiêu & mô đun HUST', 'success');
  } catch (err) {
    if (typeof showToast === 'function') showToast('Lỗi cập nhật mục tiêu HUST', 'error');
  }
}

async function runHustSimulation() {
  const grades = {};
  document.querySelectorAll('[data-hust-sim-code]').forEach(sel => {
    grades[sel.getAttribute('data-hust-sim-code')] = sel.value;
  });
  try {
    const res = await fetch('/api/hust/simulate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ grades }),
    });
    if (!res.ok) return;
    const sim = await res.json();
    const out = document.getElementById('hustSimResult');
    if (out) {
      out.innerHTML = `Dự kiến kỳ này: <b>GPA ${sim.projected_term_gpa !== null ? sim.projected_term_gpa.toFixed(2) : '-'}</b> &rarr; <b>CPA ${Number(sim.projected_cpa || 0).toFixed(2)} (${escHust(sim.projected_classification || '')})</b>`;
    }
  } catch (e) {}
}

function openEditHustCourse(courseId) {
  if (!hustData) return;
  const c = (hustData.courses || []).find(x => x.id === courseId);
  if (!c) return;
  const modal = document.getElementById('hustCourseModal');
  if (!modal) return;
  document.getElementById('hustEditCourseId').value = c.id;
  document.getElementById('hustEditCourseHeader').textContent = `${c.code} — ${c.name} (${c.credits} TC)`;
  document.getElementById('hustEditStatus').value = c.status || 'planned';
  document.getElementById('hustEditSemester').value = c.semester || '';
  document.getElementById('hustEditQt').value = c.qt_score !== null && c.qt_score !== undefined ? c.qt_score : '';
  document.getElementById('hustEditExam').value = c.exam_score !== null && c.exam_score !== undefined ? c.exam_score : '';
  document.getElementById('hustEditLetter').value = c.letter_grade || '';
  document.getElementById('hustEditSchedule').value = c.schedule_info || '';
  modal.classList.remove('hidden');
}

function closeEditHustCourseModal() {
  document.getElementById('hustCourseModal')?.classList.add('hidden');
}

async function submitEditHustCourse(e) {
  e.preventDefault();
  const id = document.getElementById('hustEditCourseId').value;
  const qtRaw = document.getElementById('hustEditQt').value.trim();
  const examRaw = document.getElementById('hustEditExam').value.trim();
  const payload = {
    status: document.getElementById('hustEditStatus').value,
    semester: document.getElementById('hustEditSemester').value.trim(),
    qt_score: qtRaw === '' ? null : parseFloat(qtRaw),
    exam_score: examRaw === '' ? null : parseFloat(examRaw),
    letter_grade: document.getElementById('hustEditLetter').value.trim().toUpperCase(),
    schedule_info: document.getElementById('hustEditSchedule').value.trim(),
  };
  try {
    const res = await fetch(`/api/hust/courses/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error('Update failed');
    const data = await res.json();
    hustData = data.summary;
    closeEditHustCourseModal();
    renderHustAcademic();
    if (typeof showToast === 'function') showToast('Đã lưu học phần HUST', 'success');
  } catch (err) {
    if (typeof showToast === 'function') showToast('Lỗi khi lưu học phần', 'error');
  }
}
