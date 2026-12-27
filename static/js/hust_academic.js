// HUST Academic Tracker (K70 Mechatronics)
let hustData = null;
let hustCourseFilter = 'all';
let hustSubTab = 'overview';
const hustCollapsedBlocks = new Set();

function _stripHustEmoji(text) {
  return String(text || '')
    .replace(/^[\u{1F300}-\u{1FAFF}\u2600-\u27BF]\s*/u, '')
    .trim();
}

function _initHustSegmentedWorkspace() {
  const sec = document.getElementById('section-study');
  if (!sec) return;
  if (!sec.dataset.hustCalmInit) {
    sec.dataset.hustCalmInit = '1';
    // Strip leading emojis from headings cleanly (including nested flex headings)
    sec.querySelectorAll('h3, .text-xs.font-extrabold').forEach((el) => {
      if (el.children.length === 0) {
        el.textContent = _stripHustEmoji(el.textContent);
      } else {
        el.childNodes.forEach((n) => {
          if (n.nodeType === 3 && n.nodeValue.trim()) {
            n.nodeValue = _stripHustEmoji(n.nodeValue) + ' ';
          }
        });
      }
    });

    // Upgrade course filter buttons into a calm .apple-segmented bar
    const firstFilter = sec.querySelector('[data-hust-filter]');
    if (firstFilter && firstFilter.parentElement) {
      firstFilter.parentElement.className = 'apple-segmented inline-flex flex-wrap items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70';
      setHustCourseFilter(hustCourseFilter);
    }

    // Replace ornate Uiverse SVG checkboxes with clean pill toggle chips
    sec.querySelectorAll('label.uiverse-cbx-wrap').forEach((lbl) => {
      const inp = lbl.querySelector('input[data-hust-mod]');
      if (!inp) return;
      lbl.className = 'inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-xs font-semibold cursor-pointer select-none border transition';
      const svgWrap = lbl.querySelector('.uiverse-cbx');
      if (svgWrap) {
        inp.className = 'accent-[#3E5247] w-3.5 h-3.5 cursor-pointer';
        svgWrap.replaceWith(inp);
      }
    });

    // Insert 3-segment switcher after #hustKpiGrid
    const kpiGrid = document.getElementById('hustKpiGrid');
    if (kpiGrid && !document.getElementById('hustSubTabBar')) {
      const bar = document.createElement('div');
      bar.id = 'hustSubTabBar';
      bar.className = 'flex items-center justify-between flex-wrap gap-2';
      bar.innerHTML = `
        <div class="apple-segmented inline-flex items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70" role="tablist">
          <button type="button" data-hust-subtab="overview" onclick="setHustSubTab('overview')" class="apple-seg-btn is-active px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer">Overview &amp; Simulator</button>
          <button type="button" data-hust-subtab="schedule" onclick="setHustSubTab('schedule')" class="apple-seg-btn px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer">Schedule &amp; Exams</button>
          <button type="button" data-hust-subtab="curriculum" onclick="setHustSubTab('curriculum')" class="apple-seg-btn px-3.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer">Curriculum</button>
        </div>
      `;
      kpiGrid.insertAdjacentElement('afterend', bar);
    }

    // Tag direct section panels cleanly
    const panels = Array.from(sec.children).filter(
      (el) => el.id !== 'hustKpiGrid' && el.id !== 'hustSubTabBar'
    );
    // Order in index.html: [0]=Schedule+Exams, [1]=TargetCPA+Simulator, [2]=BlockProgress, [3]=RegularCourses, [4]=ElectiveModules
    if (panels[0]) panels[0].setAttribute('data-hust-panel', 'schedule');
    if (panels[1]) panels[1].setAttribute('data-hust-panel', 'overview');
    if (panels[2]) panels[2].setAttribute('data-hust-panel', 'overview');
    if (panels[3]) panels[3].setAttribute('data-hust-panel', 'curriculum');
    if (panels[4]) panels[4].setAttribute('data-hust-panel', 'curriculum');
  }
  setHustSubTab(hustSubTab);
}

window.setHustSubTab = function (tab) {
  hustSubTab = ['overview', 'schedule', 'curriculum'].includes(tab) ? tab : 'overview';
  const sec = document.getElementById('section-study');
  if (!sec) return;
  sec.querySelectorAll('[data-hust-subtab]').forEach((btn) => {
    const active = btn.getAttribute('data-hust-subtab') === hustSubTab;
    btn.classList.toggle('is-active', active);
    btn.classList.toggle('bg-[#FFF9F6]', active);
    btn.classList.toggle('text-[#352116]', active);
    btn.classList.toggle('shadow-2xs', active);
    btn.classList.toggle('text-[#6F7C6B]', !active);
  });
  sec.querySelectorAll('[data-hust-panel]').forEach((panel) => {
    panel.classList.toggle('hidden', panel.getAttribute('data-hust-panel') !== hustSubTab);
  });
};

window.toggleHustBlock = function (blockKey) {
  if (hustCollapsedBlocks.has(blockKey)) hustCollapsedBlocks.delete(blockKey);
  else hustCollapsedBlocks.add(blockKey);
  renderHustCoursesTable();
  renderHustModulesTable();
};

const HUST_BLOCK_ORDER = ['LLCT', 'TKHCB', 'CSCLN', 'KTBT', 'TT_DATN', 'GDQP', 'GDTC'];
const HUST_BLOCK_LABELS = {
  LLCT: 'Lý luận chính trị & Pháp luật',
  TKHCB: 'Toán và Khoa học cơ bản',
  CSCLN: 'Cơ sở cốt lõi ngành',
  KTBT: 'Kiến thức bổ trợ',
  TT_DATN: 'Thực tập & Đồ án tốt nghiệp',
  GDQP: 'Giáo dục Quốc phòng - An ninh (GDQP-AN)',
  GDTC: 'Giáo dục Thể chất (GDTC)',
};

const HUST_MODULE_ORDER = ['MOD1', 'MOD2', 'MOD3', 'MOD4'];
const HUST_MODULE_LABELS = {
  MOD1: 'Mô đun 1: Hệ thống sản xuất tự động',
  MOD2: 'Mô đun 2: Thiết bị tự động',
  MOD3: 'Mô đun 3: Robot',
  MOD4: 'Mô đun 4: Hệ thống cơ điện tử thông minh',
};

function getHustVisibleModules() {
  try {
    const raw = localStorage.getItem('hust_visible_modules');
    if (raw) {
      const arr = JSON.parse(raw);
      if (Array.isArray(arr)) return arr;
    }
  } catch (e) {}
  return [...HUST_MODULE_ORDER];
}
let hustVisibleModules = getHustVisibleModules();

function escHust(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
    .replace(/\\/g, '&#92;');
}

async function loadHustAcademic() {
  const semList = document.getElementById('hustKpiGrid') || document.getElementById('hustCoursesTableBody');
  if (semList && !hustData) {
    semList.innerHTML = '<div class="col-span-full grid grid-cols-2 lg:grid-cols-4 gap-3"><div class="h-20 rounded-2xl skeleton skeleton-shimmer"></div><div class="h-20 rounded-2xl skeleton skeleton-shimmer"></div><div class="h-20 rounded-2xl skeleton skeleton-shimmer"></div><div class="h-20 rounded-2xl skeleton skeleton-shimmer"></div></div>';
  }
  try {
    const res = await fetch('/api/hust/summary');
    if (!res.ok) throw new Error('Failed to load HUST summary');
    hustData = await res.json();
    renderHustAcademic();
    const studySec = document.getElementById('section-study');
    if (window.lucide && typeof lucide.createIcons === 'function') lucide.createIcons({ root: studySec || document.body });
  } catch (err) {
    console.error('loadHustAcademic error:', err);
    if (semList && typeof window.renderErrorRetry === 'function') {
      window.renderErrorRetry(semList, 'Không thể tải dữ liệu HUST Academic.', () => loadHustAcademic());
    }
    if (typeof showToast === 'function') showToast('Không thể tải dữ liệu HUST Academic', 'error');
  }
}

function renderHustAcademic() {
  _initHustSegmentedWorkspace();
  if (!hustData) return;
  const prof = hustData.profile || {};
  const m = hustData.metrics || {};
  const tgt = hustData.target_analysis || {};
  const sems = hustData.semesters || [];

  // Program subtitle & dynamic semester labels
  const curSem = prof.current_semester || '20261';
  const progEl = document.getElementById('hustProgramBadge');
  if (progEl) progEl.textContent = `${prof.program_name || 'Kỹ thuật Cơ điện tử 2025'} • Kỳ ${curSem}`;
  const studySec = document.getElementById('section-study');
  if (studySec) {
    studySec.querySelectorAll('h3').forEach((h) => {
      if (/\(20\d{3}\)/.test(h.textContent)) h.textContent = h.textContent.replace(/\(20\d{3}\)/, `(${curSem})`);
      if (/kỳ\s+20\d{3}/i.test(h.textContent)) h.textContent = h.textContent.replace(/kỳ\s+20\d{3}/i, `kỳ ${curSem}`);
    });
  }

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
      <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2] dark:border-white/10 rounded-2xl p-4 shadow-2xs tabular-nums">
        <div class="text-[11px] font-bold text-[#6F7C6B] uppercase tracking-wider">CPA Tích lũy</div>
        <div class="text-2xl font-semibold text-[#352116] mt-1 tracking-tight">${Number(m.cpa || 0).toFixed(2)} <span class="apple-badge-calm text-xs font-semibold px-2 py-0.5 rounded-full bg-[#E2E8E0] text-[#3E5247]">${escHust(m.classification || '')}</span></div>
        <div class="text-[11px] text-[#6F7C6B] mt-1">GPA: ${escHust(semSummary)}</div>
      </div>
      <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2] dark:border-white/10 rounded-2xl p-4 shadow-2xs tabular-nums">
        <div class="text-[11px] font-bold text-[#6F7C6B] uppercase tracking-wider">Tín chỉ tích lũy</div>
        <div class="text-2xl font-semibold text-[#352116] mt-1 tracking-tight">${m.earned_credits || 0} <span class="text-sm font-medium text-[#6F7C6B]">/ ${m.total_required_credits || 132} TC (${pct}%)</span></div>
        <div class="w-full h-1.5 bg-[#F2E4DC] rounded-full overflow-hidden mt-2">
          <div class="h-full bg-[#3E5247]" style="width:${Math.min(100, pct)}%"></div>
        </div>
      </div>
      <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2] dark:border-white/10 rounded-2xl p-4 shadow-2xs tabular-nums">
        <div class="text-[11px] font-bold text-[#6F7C6B] uppercase tracking-wider">Đang học (${escHust(prof.current_semester || '20261')})</div>
        <div class="text-2xl font-semibold text-[#352116] mt-1 tracking-tight">${m.in_progress_credits || 0} <span class="text-sm font-medium text-[#6F7C6B]">TC tính CPA</span></div>
        <div class="text-[11px] text-[#6F7C6B] mt-1">+ ${m.gdtc_in_progress || 0} môn GDTC đang học</div>
      </div>
      <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2] dark:border-white/10 rounded-2xl p-4 shadow-2xs tabular-nums">
        <div class="text-[11px] font-bold text-[#6F7C6B] uppercase tracking-wider">Điều kiện &amp; Cảnh báo</div>
        <div class="text-lg font-semibold text-[#3E5247] mt-1">${escHust(m.warning_level || 'Mức 0')}</div>
        <div class="text-[11px] text-[#6F7C6B] mt-1">GDQP: ${m.gdqp_done || 0}/${m.gdqp_required || 4} · GDTC: ${m.gdtc_done || 0}/${m.gdtc_required || 5} (+${m.gdtc_in_progress || 0})</div>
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
        <select data-hust-sim-code="${escHust(c.code)}" onchange="runHustSimulation()" class="bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2] dark:border-white/10 rounded-lg px-2 py-1 text-xs font-bold text-[#352116] dark:text-[#F4F5F3]">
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
          ${c.schedule_info ? `<div class="text-[11px] text-[#352116] dark:text-[#F4F5F3] leading-relaxed bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-xl p-2 border border-[#BABDB2]/50">${escHust(c.schedule_info)}</div>` : ''}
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

  // 5. Upcoming Exams, Regular Courses (Grouped) & Modules (Checkboxes)
  renderHustUpcomingExams();
  renderHustCoursesTable();
  renderHustModulesTable();
}

function formatHustExamDate(isoDate) {
  if (!isoDate || isoDate.length < 10) return 'Chưa rõ ngày';
  const parts = isoDate.slice(0, 10).split('-');
  if (parts.length !== 3) return isoDate;
  return `${parts[2]}/${parts[1]}/${parts[0]}`;
}

function renderHustUpcomingExams() {
  const wrap = document.getElementById('hustUpcomingExams');
  if (!wrap || !hustData) return;
  const exams = hustData.upcoming_exams || [];
  if (!exams.length) {
    wrap.innerHTML = `
      <div class="bg-[#FFF0E9]/60 border border-dashed border-[#BABDB2] rounded-2xl p-6 text-center space-y-1">
        <div class="text-sm font-extrabold text-[#352116]">Chưa có lịch thi</div>
        <div class="text-xs text-[#6F7C6B]">Khi có lịch thi giữa kì hoặc cuối kì, hãy nhắn qua Telegram (hoặc bấm "+ Thêm lịch thi") để AI tự phân tích môn thi, thời gian và nội dung kiến thức.</div>
      </div>
    `;
    return;
  }

  wrap.innerHTML = exams.map(ex => {
    const typeLabel = ex.exam_type_label || (ex.exam_type === 'final' ? 'Cuối kì' : ex.exam_type === 'quiz' ? 'Kiểm tra' : 'Giữa kì');
    let countdownText = 'Chưa rõ ngày';
    let countdownCls = 'bg-[#F2E4DC] text-[#6F7C6B]';
    if (typeof ex.days_until === 'number') {
      if (ex.days_until === 0) { countdownText = 'Hôm nay'; countdownCls = 'bg-[#FCF0E3] text-[#B34E06]'; }
      else if (ex.days_until === 1) { countdownText = 'Ngày mai'; countdownCls = 'bg-[#FCF0E3] text-[#B34E06]'; }
      else if (ex.days_until > 1) { countdownText = `Còn ${ex.days_until} ngày`; countdownCls = 'bg-[#EEF1ED] text-[#3E5247]'; }
    }

    const dShort = (ex.date && ex.date.length >= 10) ? `${ex.date.slice(8, 10)}/${ex.date.slice(5, 7)}` : 'Chưa rõ ngày';
    const timePart = ex.start_time ? ` (${ex.start_time}${ex.end_time ? '–' + ex.end_time : ''})` : '';
    const locPart = ex.location ? ` • ${ex.location}` : '';
    const titleStr = ex.course_code ? `${ex.course_name} (${ex.course_code})` : ex.course_name;

    return `
      <div class="flex items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl bg-[#FFF0E9]/60 border border-[#BABDB2]/70 text-xs">
        <div class="flex-1 min-w-0">
          <div class="font-bold text-[#352116] break-words">
            ${escHust(titleStr)}
            <span class="text-[11px] font-semibold text-[#6F7C6B] ml-1">· ${escHust(typeLabel)}</span>
          </div>
          <div class="text-[11px] text-[#6F7C6B] mt-0.5">${escHust(dShort + timePart + locPart)}</div>
          ${ex.topics ? `<div class="text-[11px] text-[#3E5247] mt-0.5 break-words">Ôn tập: ${escHust(ex.topics)}</div>` : ''}
        </div>
        <div class="flex items-center gap-1.5 shrink-0">
          <span class="px-2.5 py-0.5 rounded-full text-[11px] font-bold whitespace-nowrap ${countdownCls}">${escHust(countdownText)}</span>
          ${ex.id ? `<button type="button" onclick="deleteHustExam(${ex.id})" class="text-[#9BA59D] hover:text-[#B34E06] font-bold px-1 cursor-pointer" title="Xóa">&times;</button>` : ''}
        </div>
      </div>
    `;
  }).join('');
}

function toggleHustExamForm(forceState) {
  const form = document.getElementById('hustExamForm');
  if (!form) return;
  if (typeof forceState === 'boolean') {
    form.classList.toggle('hidden', !forceState);
  } else {
    form.classList.toggle('hidden');
  }
}

async function submitHustExamForm(e) {
  e.preventDefault();
  const payload = {
    course_name: document.getElementById('hustExamCourse')?.value.trim() || '',
    course_code: document.getElementById('hustExamCode')?.value.trim().toUpperCase() || '',
    exam_type: document.getElementById('hustExamType')?.value || 'midterm',
    date: document.getElementById('hustExamDate')?.value || '',
    start_time: document.getElementById('hustExamTime')?.value || '',
    location: document.getElementById('hustExamLocation')?.value.trim() || '',
    topics: document.getElementById('hustExamTopics')?.value.trim() || '',
    source: 'manual',
  };
  if (!payload.course_name) return;
  try {
    const res = await fetch('/api/hust/exams', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error('Save exam failed');
    const data = await res.json();
    hustData.upcoming_exams = data.exams || [];
    document.getElementById('hustExamForm')?.reset();
    toggleHustExamForm(false);
    renderHustUpcomingExams();
    if (typeof showToast === 'function') showToast('Đã lưu lịch thi mới', 'success');
  } catch (err) {
    if (typeof showToast === 'function') showToast('Lỗi khi lưu lịch thi', 'error');
  }
}

async function deleteHustExam(examId) {
  try {
    const res = await fetch(`/api/hust/exams/${examId}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Delete exam failed');
    const data = await res.json();
    hustData.upcoming_exams = data.exams || [];
    renderHustUpcomingExams();
    if (typeof showToast === 'function') showToast('Đã xóa lịch thi', 'success');
  } catch (err) {
    if (typeof showToast === 'function') showToast('Lỗi khi xóa lịch thi', 'error');
  }
}

function setHustCourseFilter(filterVal) {
  hustCourseFilter = filterVal;
  document.querySelectorAll('[data-hust-filter]').forEach(btn => {
    const active = btn.getAttribute('data-hust-filter') === filterVal;
    btn.className = active
      ? 'apple-seg-btn is-active px-3 py-1 rounded-lg text-xs font-semibold bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] shadow-2xs cursor-pointer'
      : 'apple-seg-btn px-3 py-1 rounded-lg text-xs font-medium text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
  });
  renderHustCoursesTable();
  renderHustModulesTable();
}

// Standard HUST midterm/final grading weights (QT/CK) by course code/prefix
const HUST_COURSE_WEIGHTS = {
  MI1111: '50/50', MI1121: '50/50', MI1131: '50/50', MI1141: '50/50',
  MI2020: '50/50', MI2110: '50/50', MI3052: '50/50',
  PH1110: '30/70', PH1120: '30/70', PH1131: '30/70',
  SSH1111: '30/70', SSH1121: '30/70', SSH1131: '30/70', SSH1141: '30/70', SSH1151: '30/70',
  EM1170: '30/70', EM1180: '40/60', EM1010: '30/70',
  IT1110: '40/60', IT1140: '40/60',
  ME2011: '40/60', ME2012: '40/60', ME2020: '40/60', ME2032: '30/70',
  ME3123: '40/60', ME3213: '40/60', ME2112: '30/70',
  EE2012: '30/70', EE2020: '30/70',
};

function getHustCourseWeight(c) {
  if (c && c.qt_weight !== null && c.qt_weight !== undefined && c.qt_weight !== '') {
    const qt = Math.max(0, Math.min(100, Number(c.qt_weight)));
    const ck = (c.ck_weight !== null && c.ck_weight !== undefined && c.ck_weight !== '')
      ? Math.max(0, Math.min(100, Number(c.ck_weight)))
      : (100 - qt);
    if (Number.isFinite(qt) && Number.isFinite(ck)) return `${qt}/${ck}`;
  }
  if (c && c.weight_ratio) return String(c.weight_ratio);
  const code = String((c && c.code) || '').trim().toUpperCase();
  if (HUST_COURSE_WEIGHTS[code]) return HUST_COURSE_WEIGHTS[code];
  if (code.startsWith('MI')) return '50/50';
  if (code.startsWith('SSH')) return '30/70';
  if (code.startsWith('PH')) return '30/70';
  if (code.startsWith('IT')) return '40/60';
  if (code.startsWith('PE')) return '50/50';
  if (code.startsWith('MIL')) return '50/50';
  if (code.startsWith('FL')) return '40/60';
  if (code.startsWith('ME') || code.startsWith('EE')) return '30/70';
  return '30/70';
}

function _parseQtWeight(c) {
  if (c && c.qt_weight !== null && c.qt_weight !== undefined && c.qt_weight !== '') {
    const n = Number(c.qt_weight);
    if (Number.isFinite(n)) return Math.max(0, Math.min(100, Math.round(n)));
  }
  const ratio = getHustCourseWeight(c);
  const m = String(ratio).match(/^(\d+)\s*\//);
  return m ? Math.max(0, Math.min(100, parseInt(m[1], 10))) : 30;
}

function _syncHustWeightUi(qtVal) {
  const qt = Math.max(0, Math.min(100, parseInt(qtVal, 10) || 0));
  const ck = 100 - qt;
  const readout = document.getElementById('hustWeightRatioReadout');
  if (readout) readout.textContent = `${qt}/${ck}`;
  document.querySelectorAll('[data-hust-weight-preset]').forEach((btn) => {
    const active = Number(btn.getAttribute('data-hust-weight-preset')) === qt;
    btn.className = active
      ? 'px-2 py-0.5 rounded-lg text-[11px] font-semibold bg-[#3E5247] text-white cursor-pointer'
      : 'px-2 py-0.5 rounded-lg text-[11px] font-semibold bg-[#F2E4DC] text-[#352116] hover:bg-[#E5D5CC] cursor-pointer';
  });
}

window.setHustWeightPreset = function (qtPct) {
  const inp = document.getElementById('hustEditQtWeight');
  if (inp) inp.value = String(qtPct);
  _syncHustWeightUi(qtPct);
};

function renderHustCourseRowHtml(c) {
  const statusBadge = (s) => {
    if (s === 'completed') return '<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-[#E2E8E0] text-[#3E5247]">Đã xong</span>';
    if (s === 'in_progress') return '<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-[#FCF0E3] text-[#B34E06]">Đang học</span>';
    return '<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-[#F2E4DC] text-[#6F7C6B]">Dự kiến</span>';
  };
  return `
    <tr class="border-b border-[#BABDB2]/40 hover:bg-[#F2E4DC]/30 text-xs tabular-nums">
      <td class="py-2 px-2 font-semibold text-[#352116] whitespace-nowrap">${escHust(c.code)}</td>
      <td class="py-2 px-2 font-medium text-[#352116]">${escHust(c.name)}</td>
      <td class="py-2 px-2 text-center font-semibold">${c.credits}</td>
      <td class="py-2 px-2 text-center text-[#6F7C6B]">${c.semester ? escHust(c.semester) : 'Kỳ ' + (c.recommended_term || '-')}</td>
      <td class="py-2 px-2 text-center text-[11px] font-semibold text-[#3E5247] whitespace-nowrap">${escHust(getHustCourseWeight(c))}</td>
      <td class="py-2 px-2 text-center">${c.qt_score !== null && c.qt_score !== undefined ? c.qt_score : '-'}</td>
      <td class="py-2 px-2 text-center">${c.exam_score !== null && c.exam_score !== undefined ? c.exam_score : '-'}</td>
      <td class="py-2 px-2 text-center font-bold text-[#352116]">${escHust(c.letter_grade || '-')}</td>
      <td class="py-2 px-2 text-center">${statusBadge(c.status)}</td>
      <td class="py-2 px-2 text-right">
        <button onclick="openEditHustCourse(${c.id})" class="px-2 py-1 rounded-lg bg-[#F2E4DC] hover:bg-[#E2E5DE] text-[#352116] font-semibold text-[11px] cursor-pointer">Sửa</button>
      </td>
    </tr>
  `;
}

function filterHustCourseItem(c, q) {
  if (hustCourseFilter === 'completed' || hustCourseFilter === 'in_progress' || hustCourseFilter === 'planned') {
    if (c.status !== hustCourseFilter) return false;
  }
  if (q) {
    const code = (c.code || '').toLowerCase();
    const name = (c.name || '').toLowerCase();
    if (!code.includes(q) && !name.includes(q)) return false;
  }
  return true;
}

function renderHustCoursesTable() {
  const tbody = document.getElementById('hustCoursesTableBody');
  if (!tbody || !hustData) return;
  const q = (document.getElementById('hustCourseSearch')?.value || '').trim().toLowerCase();

  const regularCourses = (hustData.courses || []).filter(
    c => c.module_group !== 'MOD' && filterHustCourseItem(c, q)
  );

  const grouped = {};
  regularCourses.forEach(c => {
    const grp = c.module_group || 'OTHER';
    if (!grouped[grp]) grouped[grp] = [];
    grouped[grp].push(c);
  });

  const orderedKeys = [
    ...HUST_BLOCK_ORDER.filter(k => grouped[k]?.length),
    ...Object.keys(grouped).filter(k => !HUST_BLOCK_ORDER.includes(k)),
  ];

  if (!orderedKeys.length) {
    tbody.innerHTML = '<tr><td colspan="10" class="py-4 text-center text-xs text-[#6F7C6B]">Không có học phần nào khớp bộ lọc.</td></tr>';
    return;
  }

  tbody.innerHTML = orderedKeys.map(grpKey => {
    const items = grouped[grpKey];
    const label = HUST_BLOCK_LABELS[grpKey] || grpKey;
    const totalTc = items.reduce((acc, item) => acc + Number(item.credits || 0), 0);
    const doneTc = items.filter(item => item.status === 'completed').reduce((acc, item) => acc + Number(item.credits || 0), 0);
    const isCollapsed = !q && hustCollapsedBlocks.has(grpKey);
    const headerRow = `
      <tr data-hust-block="${escHust(grpKey)}" onclick="toggleHustBlock(this.dataset.hustBlock)" class="bg-[#F2E4DC]/70 border-y border-[#BABDB2]/70 cursor-pointer hover:bg-[#F2E4DC] transition select-none">
        <td colspan="10" class="py-2 px-2.5 text-xs font-bold text-[#352116]">
          <div class="flex items-center justify-between gap-2">
            <span class="flex items-center gap-1.5">
              <span class="inline-block text-[11px] text-[#6F7C6B] transition-transform ${isCollapsed ? '' : 'rotate-90'}">›</span>
              <span>${escHust(label)} <span class="font-medium text-[#6F7C6B] tabular-nums">(${items.length})</span></span>
            </span>
            <span class="text-[11px] font-semibold text-[#3E5247] tabular-nums">${doneTc}/${totalTc} TC</span>
          </div>
        </td>
      </tr>
    `;
    return headerRow + (isCollapsed ? '' : items.map(renderHustCourseRowHtml).join(''));
  }).join('');
}

function toggleHustModuleVisibility() {
  const checked = [];
  document.querySelectorAll('[data-hust-mod]').forEach(cb => {
    if (cb.checked) checked.push(cb.getAttribute('data-hust-mod'));
  });
  hustVisibleModules = checked;
  try {
    localStorage.setItem('hust_visible_modules', JSON.stringify(checked));
  } catch (e) {}
  renderHustModulesTable();
}

function renderHustModulesTable() {
  const tbody = document.getElementById('hustModulesTableBody');
  if (!tbody || !hustData) return;

  // Sync checkbox UI state with hustVisibleModules
  document.querySelectorAll('[data-hust-mod]').forEach(cb => {
    const modKey = cb.getAttribute('data-hust-mod');
    const isChecked = hustVisibleModules.includes(modKey);
    cb.checked = isChecked;
    const lbl = cb.closest('label');
    if (lbl) {
      lbl.classList.toggle('bg-[#EEF1ED]', isChecked);
      lbl.classList.toggle('border-[#3E5247]/40', isChecked);
      lbl.classList.toggle('text-[#3E5247]', isChecked);
      lbl.classList.toggle('bg-[#FFF0E9]/50', !isChecked);
      lbl.classList.toggle('border-[#BABDB2]', !isChecked);
      lbl.classList.toggle('text-[#6F7C6B]', !isChecked);
    }
  });

  if (!hustVisibleModules.length) {
    tbody.innerHTML = '<tr><td colspan="10" class="py-5 text-center text-xs text-[#6F7C6B]">Chọn ít nhất 1 mô đun ở trên để hiển thị danh sách học phần.</td></tr>';
    return;
  }

  const q = (document.getElementById('hustCourseSearch')?.value || '').trim().toLowerCase();
  const modCourses = (hustData.courses || []).filter(
    c => c.module_group === 'MOD' && filterHustCourseItem(c, q)
  );

  const htmlParts = [];
  HUST_MODULE_ORDER.forEach(modKey => {
    if (!hustVisibleModules.includes(modKey)) return;
    const items = modCourses.filter(c =>
      (c.module_tags || '').split(',').map(s => s.trim().toUpperCase()).includes(modKey)
    );
    if (!items.length) return;
    const totalTc = items.reduce((acc, item) => acc + Number(item.credits || 0), 0);
    const doneTc = items.filter(item => item.status === 'completed').reduce((acc, item) => acc + Number(item.credits || 0), 0);
    const isCollapsed = !q && hustCollapsedBlocks.has(modKey);
    htmlParts.push(`
      <tr data-hust-block="${escHust(modKey)}" onclick="toggleHustBlock(this.dataset.hustBlock)" class="bg-[#EEF1ED] border-y border-[#BABDB2]/70 cursor-pointer hover:bg-[#E2E8E0] transition select-none">
        <td colspan="10" class="py-2 px-2.5 text-xs font-bold text-[#3E5247]">
          <div class="flex items-center justify-between gap-2">
            <span class="flex items-center gap-1.5">
              <span class="inline-block text-[11px] transition-transform ${isCollapsed ? '' : 'rotate-90'}">›</span>
              <span>${escHust(HUST_MODULE_LABELS[modKey] || modKey)} <span class="font-medium text-[#6F7C6B] tabular-nums">(${items.length})</span></span>
            </span>
            <span class="text-[11px] font-semibold text-[#3E5247] tabular-nums">${doneTc}/${totalTc} TC</span>
          </div>
        </td>
      </tr>
    `);
    if (!isCollapsed) htmlParts.push(items.map(renderHustCourseRowHtml).join(''));
  });

  tbody.innerHTML = htmlParts.join('') || '<tr><td colspan="10" class="py-4 text-center text-xs text-[#6F7C6B]">Không có học phần mô đun nào khớp bộ lọc.</td></tr>';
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
  _initHustSegmentedWorkspace();
  if (!hustData) return;
  const c = (hustData.courses || []).find(x => x.id === courseId);
  if (!c) return;
  const modal = document.getElementById('hustCourseModal');
  if (!modal) return;
  document.getElementById('hustEditCourseId').value = c.id;
  document.getElementById('hustEditCourseHeader').textContent = `${c.code} — ${c.name} (${c.credits} TC)`;
  document.getElementById('hustEditStatus').value = c.status || 'planned';
  document.getElementById('hustEditSemester').value = c.semester || '';
  const qtWEl = document.getElementById('hustEditQtWeight');
  const qtDefault = _parseQtWeight(c);
  if (qtWEl) {
    qtWEl.value = qtDefault;
    if (!document.getElementById('hustWeightPresetBar') && qtWEl.parentElement) {
      const bar = document.createElement('div');
      bar.id = 'hustWeightPresetBar';
      bar.className = 'flex items-center justify-between gap-2 mt-1.5';
      bar.innerHTML = `
        <span class="text-[11px] text-[#6F7C6B] tabular-nums">Hệ số QT/CK: <b id="hustWeightRatioReadout" class="text-[#3E5247]">${qtDefault}/${100 - qtDefault}</b></span>
        <div class="flex items-center gap-1">
          <button type="button" data-hust-weight-preset="30" onclick="setHustWeightPreset(30)" class="px-2 py-0.5 rounded-lg text-[11px] font-semibold bg-[#F2E4DC] text-[#352116] cursor-pointer">30/70</button>
          <button type="button" data-hust-weight-preset="40" onclick="setHustWeightPreset(40)" class="px-2 py-0.5 rounded-lg text-[11px] font-semibold bg-[#F2E4DC] text-[#352116] cursor-pointer">40/60</button>
          <button type="button" data-hust-weight-preset="50" onclick="setHustWeightPreset(50)" class="px-2 py-0.5 rounded-lg text-[11px] font-semibold bg-[#F2E4DC] text-[#352116] cursor-pointer">50/50</button>
        </div>
      `;
      qtWEl.parentElement.appendChild(bar);
      qtWEl.addEventListener('input', () => _syncHustWeightUi(qtWEl.value));
    }
    _syncHustWeightUi(qtDefault);
  }
  document.getElementById('hustEditQt').value = c.qt_score !== null && c.qt_score !== undefined ? c.qt_score : '';
  document.getElementById('hustEditExam').value = c.exam_score !== null && c.exam_score !== undefined ? c.exam_score : '';
  document.getElementById('hustEditLetter').value = c.letter_grade || '';
  document.getElementById('hustEditSchedule').value = c.schedule_info || '';
  if (typeof window.openAppModal === 'function') window.openAppModal('hustCourseModal');
  else modal.classList.remove('hidden');
}

function closeEditHustCourseModal() {
  if (typeof window.closeAppModal === 'function') window.closeAppModal('hustCourseModal');
  else document.getElementById('hustCourseModal')?.classList.add('hidden');
}

async function submitEditHustCourse(e) {
  e.preventDefault();
  const id = document.getElementById('hustEditCourseId').value;
  const qtRaw = document.getElementById('hustEditQt').value.trim();
  const examRaw = document.getElementById('hustEditExam').value.trim();
  const qtWEl = document.getElementById('hustEditQtWeight');
  const parsedQtW = qtWEl && qtWEl.value.trim() !== '' ? parseInt(qtWEl.value, 10) : NaN;
  const qtW = Number.isNaN(parsedQtW) ? undefined : Math.max(0, Math.min(100, parsedQtW));
  const payload = {
    status: document.getElementById('hustEditStatus').value,
    semester: document.getElementById('hustEditSemester').value.trim(),
    qt_score: qtRaw === '' ? null : parseFloat(qtRaw),
    exam_score: examRaw === '' ? null : parseFloat(examRaw),
    letter_grade: document.getElementById('hustEditLetter').value.trim().toUpperCase(),
    schedule_info: document.getElementById('hustEditSchedule').value.trim(),
  };
  if (qtW !== undefined) {
    payload.qt_weight = qtW;
    payload.ck_weight = 100 - qtW;
  }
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
