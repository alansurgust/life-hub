/**
 * English Speaking & Vocabulary Tracker (SpeakUp) for Life Hub OS
 */

const engState = {
  loaded: false,
  subTab: 'overview',
  sessions: [],
  vocabulary: [],
  sessionSearch: '',
  vocabSearch: '',
  vocabFilter: 'all',
  fcFilter: 'unmastered',
  fcOrder: [],
  fcIndex: 0,
  fcFlipped: false,
  activeSeries: {
    average: true,
    pronunciation: true,
    vocabulary: true,
    grammar: true,
    fluency: true,
  },
  trendChart: null,
};

const ENG_SERIES_META = [
  { key: 'average', label: 'Trung bình', color: '#3E5247' },
  { key: 'pronunciation', label: 'Phát âm', color: '#D05D0A' },
  { key: 'vocabulary', label: 'Từ vựng', color: '#6F7C6B' },
  { key: 'grammar', label: 'Ngữ pháp', color: '#C98349' },
  { key: 'fluency', label: 'Trôi chảy', color: '#8A5A44' },
];

function _engEsc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function _engToast(msg, type = 'success') {
  if (typeof showToast === 'function') {
    showToast(msg, type);
  }
}

function _engSessionAvg(s) {
  const sc = s?.scores || {};
  return ((Number(sc.pronunciation || 0) + Number(sc.vocabulary || 0) + Number(sc.grammar || 0) + Number(sc.fluency || 0)) / 4);
}

function _engSortedSessions() {
  return [...engState.sessions].sort((a, b) => {
    const d = String(a.date || '').localeCompare(String(b.date || ''));
    if (d !== 0) return d;
    return String(a.createdAt || '').localeCompare(String(b.createdAt || ''));
  });
}

function _engComputeStreak(sessions) {
  if (!sessions.length) return 0;
  const dates = Array.from(new Set(sessions.map(s => s.date).filter(Boolean))).sort().reverse();
  if (!dates.length) return 0;

  const today = new Date().toISOString().slice(0, 10);
  const yest = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
  if (dates[0] !== today && dates[0] !== yest) return 0;

  let streak = 1;
  for (let i = 1; i < dates.length; i++) {
    const prev = new Date(dates[i - 1] + 'T00:00:00Z');
    const curr = new Date(dates[i] + 'T00:00:00Z');
    const diff = Math.round((prev - curr) / 86400000);
    if (diff === 1) streak++;
    else break;
  }
  return streak;
}

function speakEnglishText(text) {
  if (!('speechSynthesis' in window) || !text) {
    _engToast('Trình duyệt không hỗ trợ phát âm TTS', 'error');
    return;
  }
  window.speechSynthesis.cancel();
  const utter = new SpeechSynthesisUtterance(text);
  utter.lang = 'en-US';
  utter.rate = 0.95;
  window.speechSynthesis.speak(utter);
}

async function _engApi(url, options = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || data.error || 'Lỗi kết nối API Tiếng Anh');
  return data;
}

async function loadEnglishData(force = false) {
  if (engState.loaded && !force) {
    renderEnglishAll();
    return;
  }
  try {
    const data = await _engApi('/api/english/data');
    engState.sessions = Array.isArray(data.sessions) ? data.sessions : [];
    engState.vocabulary = Array.isArray(data.vocabulary) ? data.vocabulary : [];
    engState.loaded = true;
    _rebuildEnglishFlashcardOrder();
    renderEnglishAll();
  } catch (err) {
    console.error('Failed to load English tracker data:', err);
  }
}

function switchEnglishSubTab(subTab) {
  engState.subTab = subTab;
  const subTabs = ['overview', 'sessions', 'vocabulary', 'flashcards'];
  subTabs.forEach(t => {
    const btn = document.getElementById(`engSubTabBtn_${t}`);
    const panel = document.getElementById(`engSubPanel_${t}`);
    if (btn) {
      btn.className = t === subTab
        ? 'px-3.5 py-1.5 rounded-xl text-xs font-bold bg-[#3E5247] text-[#FFF9F6] shadow-2xs transition cursor-pointer'
        : 'px-3.5 py-1.5 rounded-xl text-xs font-semibold text-[#6F7C6B] hover:text-[#352116] hover:bg-[#F2E4DC]/60 transition cursor-pointer';
    }
    if (panel) {
      if (t === subTab) panel.classList.remove('hidden');
      else panel.classList.add('hidden');
    }
  });

  if (subTab === 'overview') {
    requestAnimationFrame(() => renderEnglishTrendChart());
  } else if (subTab === 'flashcards') {
    renderEnglishFlashcards();
  }
  if (window.lucide) lucide.createIcons();
}

function renderEnglishAll() {
  renderEnglishOverview();
  renderEnglishSessions();
  renderEnglishVocabulary();
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons();
}

// ----------------- OVERVIEW -----------------
function renderEnglishOverview() {
  const ordered = _engSortedSessions();
  const count = ordered.length;
  const kpiAvg = document.getElementById('engKpiAvg');
  const kpiDelta = document.getElementById('engKpiDelta');
  const kpiStreak = document.getElementById('engKpiStreak');
  const kpiLastDate = document.getElementById('engKpiLastDate');
  const kpiSessions = document.getElementById('engKpiSessions');
  const kpiVocab = document.getElementById('engKpiVocab');
  const kpiMastered = document.getElementById('engKpiMastered');

  if (count === 0) {
    if (kpiAvg) kpiAvg.textContent = '—';
    if (kpiDelta) kpiDelta.textContent = '';
    if (kpiStreak) kpiStreak.textContent = '0 ngày';
    if (kpiLastDate) kpiLastDate.textContent = 'Chưa có buổi luyện nào';
  } else {
    const avgs = ordered.map(_engSessionAvg);
    const overall = avgs.reduce((a, b) => a + b, 0) / count;
    if (kpiAvg) kpiAvg.textContent = overall.toFixed(1);

    if (kpiDelta) {
      if (count >= 2) {
        const diff = avgs[count - 1] - avgs[count - 2];
        const sign = diff >= 0 ? '+' : '';
        kpiDelta.textContent = `${sign}${diff.toFixed(1)} so với buổi trước`;
        kpiDelta.className = `text-[11px] font-bold ${diff >= 0 ? 'text-[#3E5247]' : 'text-[#D05D0A]'}`;
      } else {
        kpiDelta.textContent = 'Buổi đầu tiên';
        kpiDelta.className = 'text-[11px] font-semibold text-[#6F7C6B]';
      }
    }

    if (kpiStreak) kpiStreak.textContent = `${_engComputeStreak(ordered)} ngày`;
    if (kpiLastDate) kpiLastDate.textContent = `Gần nhất: ${ordered[count - 1].date}`;
  }

  if (kpiSessions) kpiSessions.textContent = String(count);
  const totalVocab = engState.vocabulary.length;
  const masteredCount = engState.vocabulary.filter(v => v.status === 'mastered').length;
  if (kpiVocab) kpiVocab.textContent = String(totalVocab);
  if (kpiMastered) kpiMastered.textContent = `${masteredCount} đã thuộc`;

  renderEnglishSeriesToggles();
  renderEnglishTrendChart(ordered);
  renderEnglishSkillBars(ordered);
  renderEnglishLatestSession(ordered);
  renderEnglishReviewVocab();
}

function renderEnglishSeriesToggles() {
  const wrap = document.getElementById('engSeriesToggles');
  if (!wrap) return;
  wrap.innerHTML = ENG_SERIES_META.map(s => {
    const active = engState.activeSeries[s.key];
    return `
      <button type="button" onclick="toggleEnglishSeries('${s.key}')"
        class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold border transition cursor-pointer ${
          active
            ? 'bg-[#FFF9F6] text-[#352116] border-[#BABDB2] shadow-2xs'
            : 'bg-transparent text-[#6F7C6B]/60 border-transparent hover:bg-[#FFF0E9]'
        }">
        <span class="w-2 h-2 rounded-full" style="background-color: ${s.color}; opacity: ${active ? 1 : 0.35}"></span>
        <span>${s.label}</span>
      </button>
    `;
  }).join('');
}

function toggleEnglishSeries(key) {
  engState.activeSeries[key] = !engState.activeSeries[key];
  renderEnglishSeriesToggles();
  renderEnglishTrendChart();
}

function renderEnglishTrendChart(ordered = _engSortedSessions()) {
  const sec = document.getElementById('section-english');
  if (sec && sec.classList.contains('hidden')) return;
  const canvas = document.getElementById('engTrendChart');
  const emptyEl = document.getElementById('engTrendEmpty');
  if (!canvas) return;

  if (!ordered.length) {
    if (emptyEl) emptyEl.classList.remove('hidden');
    if (engState.trendChart) { engState.trendChart.destroy(); engState.trendChart = null; }
    return;
  }
  if (emptyEl) emptyEl.classList.add('hidden');

  const labels = ordered.map(s => s.date.slice(5));
  const datasets = ENG_SERIES_META
    .filter(meta => engState.activeSeries[meta.key])
    .map(meta => ({
      label: meta.label,
      data: ordered.map(s =>
        meta.key === 'average'
          ? Number(_engSessionAvg(s).toFixed(2))
          : Number(s.scores?.[meta.key] ?? 0)
      ),
      borderColor: meta.color,
      backgroundColor: meta.color,
      borderWidth: meta.key === 'average' ? 3 : 2,
      tension: 0.32,
      pointRadius: 4,
      pointHoverRadius: 6,
      fill: false,
    }));

  if (engState.trendChart) engState.trendChart.destroy();
  engState.trendChart = new Chart(canvas.getContext('2d'), {
    type: 'line',
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#352116',
          titleColor: '#FFF9F6',
          bodyColor: '#FFF0E9',
          borderColor: '#BABDB2',
          borderWidth: 1,
          padding: 10,
          cornerRadius: 8,
        },
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: '#6F7C6B', font: { size: 11 } } },
        y: {
          min: 0,
          max: 10,
          ticks: { stepSize: 2, color: '#6F7C6B', font: { size: 11 } },
          grid: { color: '#F2E4DC' },
        },
      },
    },
  });
}

function renderEnglishSkillBars(ordered = _engSortedSessions()) {
  const wrap = document.getElementById('engSkillBars');
  if (!wrap) return;
  if (!ordered.length) {
    wrap.innerHTML = '<p class="text-xs text-[#6F7C6B] py-6 text-center">Chưa có dữ liệu kỹ năng.</p>';
    return;
  }

  const latest = ordered[ordered.length - 1];
  const skills = [
    { key: 'pronunciation', label: 'Phát âm', color: '#D05D0A' },
    { key: 'vocabulary', label: 'Từ vựng', color: '#6F7C6B' },
    { key: 'grammar', label: 'Ngữ pháp', color: '#C98349' },
    { key: 'fluency', label: 'Trôi chảy', color: '#3E5247' },
  ];

  wrap.innerHTML = skills.map(sk => {
    const latestVal = Number(latest.scores?.[sk.key] || 0);
    const avgVal = ordered.reduce((acc, s) => acc + Number(s.scores?.[sk.key] || 0), 0) / ordered.length;
    return `
      <div class="space-y-1.5">
        <div class="flex items-center justify-between text-xs">
          <span class="font-bold text-[#352116]">${sk.label}</span>
          <span class="text-[#6F7C6B] tabular-nums">
            <strong class="text-[#352116]">${latestVal.toFixed(1)}</strong>
            <span class="text-[11px]">(TB ${avgVal.toFixed(1)})</span>
          </span>
        </div>
        <div class="w-full h-2.5 rounded-full bg-[#F2E4DC] overflow-hidden">
          <div class="h-full rounded-full transition-all duration-500" style="width: ${Math.min(100, latestVal * 10)}%; background-color: ${sk.color}"></div>
        </div>
      </div>
    `;
  }).join('');
}

function renderEnglishLatestSession(ordered = _engSortedSessions()) {
  const box = document.getElementById('engLatestSessionBox');
  if (!box) return;
  if (!ordered.length) {
    box.innerHTML = '<p class="text-xs text-[#6F7C6B] py-6 text-center">Chưa có buổi luyện nói nào. Bấm "+ Ghi buổi luyện" để bắt đầu!</p>';
    return;
  }

  const s = ordered[ordered.length - 1];
  const avg = _engSessionAvg(s).toFixed(1);
  box.innerHTML = `
    <div class="space-y-3">
      <div class="flex items-start justify-between gap-2">
        <div>
          <p class="text-sm font-extrabold text-[#352116]">${_engEsc(s.topic)}</p>
          <p class="text-[11px] text-[#6F7C6B] mt-0.5">${_engEsc(s.date)}${s.duration ? ' • ' + _engEsc(s.duration) : ''}</p>
        </div>
        <span class="px-2.5 py-1 rounded-xl bg-[#3E5247] text-[#FFF9F6] text-xs font-extrabold tabular-nums shrink-0">${avg} / 10</span>
      </div>
      ${s.feedback ? `<p class="text-xs text-[#352116] leading-relaxed bg-[#FFF0E9] rounded-xl p-3 border border-[#BABDB2]/60">${_engEsc(s.feedback)}</p>` : ''}
      ${s.improvements ? `
        <div class="text-xs text-[#352116] bg-[#FFF0E9]/60 rounded-xl p-3 border border-[#E7A366]/50">
          <span class="font-bold text-[#D05D0A] block mb-1">Điểm cần cải thiện:</span>
          <span class="text-[#6F7C6B] leading-relaxed">${_engEsc(s.improvements)}</span>
        </div>
      ` : ''}
    </div>
  `;
}

function renderEnglishReviewVocab() {
  const box = document.getElementById('engReviewVocabBox');
  if (!box) return;
  const pending = engState.vocabulary.filter(v => v.status !== 'mastered').slice(0, 5);
  if (!pending.length) {
    box.innerHTML = '<p class="text-xs text-[#6F7C6B] py-6 text-center">Bạn đã thuộc hết từ vựng hiện có! Hãy thêm từ mới hoặc ghi thêm buổi luyện.</p>';
    return;
  }

  box.innerHTML = `<div class="space-y-2">${pending.map(v => `
    <div class="flex items-start justify-between gap-2 p-2.5 rounded-xl bg-[#FFF0E9]/80 border border-[#BABDB2]/70">
      <div class="min-w-0">
        <div class="flex items-center gap-1.5 flex-wrap">
          <span class="font-extrabold text-xs text-[#352116]">${_engEsc(v.word)}</span>
          ${v.phonetic ? `<span class="text-[11px] text-[#6F7C6B] font-mono">${_engEsc(v.phonetic)}</span>` : ''}
        </div>
        <p class="text-[11px] text-[#6F7C6B] mt-0.5 line-clamp-2">${_engEsc(v.meaning)}</p>
      </div>
      <button type="button" onclick="speakEnglishText('${_engEsc(v.word).replace(/'/g, "\\'")}')" title="Nghe phát âm"
        class="p-1.5 rounded-lg bg-[#FFF9F6] border border-[#BABDB2] text-[#3E5247] hover:bg-[#EEF1ED] shrink-0 cursor-pointer">
        <i data-lucide="volume-2" class="w-3.5 h-3.5"></i>
      </button>
    </div>
  `).join('')}</div>`;
}

// ----------------- SESSIONS -----------------
function onEnglishSessionSearch(val) {
  engState.sessionSearch = (val || '').trim().toLowerCase();
  renderEnglishSessions();
  if (window.lucide) lucide.createIcons();
}

function renderEnglishSessions() {
  const list = document.getElementById('engSessionsList');
  if (!list) return;
  const q = engState.sessionSearch;
  const ordered = _engSortedSessions().reverse().filter(s => {
    if (!q) return true;
    const hay = `${s.topic} ${s.date} ${s.feedback} ${s.highlights} ${s.improvements}`.toLowerCase();
    return hay.includes(q);
  });

  if (!ordered.length) {
    list.innerHTML = '<div class="bg-[#FFF9F6] rounded-2xl border border-[#BABDB2] p-8 text-center text-xs text-[#6F7C6B]">Không tìm thấy buổi luyện nói nào.</div>';
    return;
  }

  list.innerHTML = ordered.map(s => {
    const avg = _engSessionAvg(s).toFixed(1);
    const sc = s.scores || {};
    return `
      <div class="bg-[#FFF9F6] rounded-2xl border border-[#BABDB2] p-4 sm:p-5 shadow-2xs space-y-3">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <h4 class="font-extrabold text-sm sm:text-base text-[#352116]">${_engEsc(s.topic)}</h4>
              <span class="px-2 py-0.5 rounded-full bg-[#EEF1ED] text-[#3E5247] text-[11px] font-bold border border-[#CFD5CE]">TB ${avg}</span>
            </div>
            <p class="text-xs text-[#6F7C6B] mt-0.5">${_engEsc(s.date)}${s.duration ? ' • ' + _engEsc(s.duration) : ''}</p>
          </div>
          <div class="flex items-center gap-1.5">
            <button type="button" onclick="openEnglishSessionModal('${s.id}')" class="px-2.5 py-1 rounded-xl bg-[#FFF0E9] hover:bg-[#F2E4DC] border border-[#BABDB2] text-xs font-semibold text-[#352116] cursor-pointer">Sửa</button>
            <button type="button" onclick="deleteEnglishSession('${s.id}')" class="px-2.5 py-1 rounded-xl bg-[#FFF0E9] hover:bg-[#FCEEED] border border-[#BABDB2] text-xs font-semibold text-[#D05D0A] cursor-pointer">Xóa</button>
          </div>
        </div>

        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
          <div class="bg-[#FFF0E9] rounded-xl px-3 py-2 border border-[#BABDB2]/60 text-xs flex justify-between">
            <span class="text-[#6F7C6B]">Phát âm</span><strong class="text-[#352116] tabular-nums">${Number(sc.pronunciation || 0).toFixed(1)}</strong>
          </div>
          <div class="bg-[#FFF0E9] rounded-xl px-3 py-2 border border-[#BABDB2]/60 text-xs flex justify-between">
            <span class="text-[#6F7C6B]">Từ vựng</span><strong class="text-[#352116] tabular-nums">${Number(sc.vocabulary || 0).toFixed(1)}</strong>
          </div>
          <div class="bg-[#FFF0E9] rounded-xl px-3 py-2 border border-[#BABDB2]/60 text-xs flex justify-between">
            <span class="text-[#6F7C6B]">Ngữ pháp</span><strong class="text-[#352116] tabular-nums">${Number(sc.grammar || 0).toFixed(1)}</strong>
          </div>
          <div class="bg-[#FFF0E9] rounded-xl px-3 py-2 border border-[#BABDB2]/60 text-xs flex justify-between">
            <span class="text-[#6F7C6B]">Trôi chảy</span><strong class="text-[#352116] tabular-nums">${Number(sc.fluency || 0).toFixed(1)}</strong>
          </div>
        </div>

        ${s.feedback ? `<p class="text-xs text-[#352116] leading-relaxed">${_engEsc(s.feedback)}</p>` : ''}
        <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-xs">
          ${s.highlights ? `<div class="bg-[#EEF1ED]/70 rounded-xl p-2.5 border border-[#CFD5CE]"><strong class="text-[#3E5247]">Điểm tốt:</strong> <span class="text-[#352116]">${_engEsc(s.highlights)}</span></div>` : ''}
          ${s.improvements ? `<div class="bg-[#FFF0E9] rounded-xl p-2.5 border border-[#E7A366]/60"><strong class="text-[#D05D0A]">Cần cải thiện:</strong> <span class="text-[#352116]">${_engEsc(s.improvements)}</span></div>` : ''}
        </div>
      </div>
    `;
  }).join('');
}

// ----------------- VOCABULARY -----------------
function onEnglishVocabSearch(val) {
  engState.vocabSearch = (val || '').trim().toLowerCase();
  renderEnglishVocabulary();
  if (window.lucide) lucide.createIcons();
}

function setEnglishVocabFilter(filter) {
  engState.vocabFilter = filter;
  ['all', 'new', 'practicing', 'mastered'].forEach(f => {
    const btn = document.getElementById(`engVocabFilter_${f}`);
    if (btn) {
      btn.className = f === filter
        ? 'px-3 py-1.5 rounded-xl text-xs font-bold bg-[#3E5247] text-[#FFF9F6] cursor-pointer'
        : 'px-3 py-1.5 rounded-xl text-xs font-semibold bg-[#FFF0E9] text-[#6F7C6B] border border-[#BABDB2] hover:text-[#352116] cursor-pointer';
    }
  });
  renderEnglishVocabulary();
  if (window.lucide) lucide.createIcons();
}

function renderEnglishVocabulary() {
  const grid = document.getElementById('engVocabGrid');
  if (!grid) return;
  const q = engState.vocabSearch;
  const f = engState.vocabFilter;
  const statusMap = {
    new: { label: 'Mới', cls: 'bg-[#F2E4DC] text-[#352116] border-[#BABDB2]' },
    practicing: { label: 'Đang luyện', cls: 'bg-[#FFF0E9] text-[#D05D0A] border-[#E7A366]' },
    mastered: { label: 'Đã thuộc', cls: 'bg-[#EEF1ED] text-[#3E5247] border-[#CFD5CE]' },
  };

  const items = engState.vocabulary.filter(v => {
    if (f !== 'all' && v.status !== f) return false;
    if (!q) return true;
    return `${v.word} ${v.meaning} ${v.example} ${v.context}`.toLowerCase().includes(q);
  });

  if (!items.length) {
    grid.innerHTML = '<div class="col-span-full bg-[#FFF9F6] rounded-2xl border border-[#BABDB2] p-8 text-center text-xs text-[#6F7C6B]">Không có từ vựng nào khớp bộ lọc.</div>';
    return;
  }

  grid.innerHTML = items.map(v => {
    const st = statusMap[v.status] || statusMap.new;
    const nextStatus = v.status === 'new' ? 'practicing' : (v.status === 'practicing' ? 'mastered' : 'new');
    return `
      <div class="bg-[#FFF9F6] rounded-2xl border border-[#BABDB2] p-4 shadow-2xs flex flex-col justify-between gap-3">
        <div class="space-y-2">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <h4 class="font-extrabold text-sm text-[#352116] break-words">${_engEsc(v.word)}</h4>
              ${v.phonetic ? `<p class="text-[11px] text-[#6F7C6B] font-mono">${_engEsc(v.phonetic)}</p>` : ''}
            </div>
            <button type="button" onclick="speakEnglishText('${_engEsc(v.word).replace(/'/g, "\\'")}')" title="Phát âm"
              class="p-1.5 rounded-lg bg-[#FFF0E9] border border-[#BABDB2] text-[#3E5247] hover:bg-[#EEF1ED] shrink-0 cursor-pointer">
              <i data-lucide="volume-2" class="w-3.5 h-3.5"></i>
            </button>
          </div>
          <p class="text-xs font-semibold text-[#352116] leading-snug">${_engEsc(v.meaning)}</p>
          ${v.example ? `<p class="text-[11px] text-[#6F7C6B] italic leading-snug">“${_engEsc(v.example)}”</p>` : ''}
          ${v.context ? `<p class="text-[11px] text-[#D05D0A] bg-[#FFF0E9] rounded-lg px-2 py-1 border border-[#E7A366]/40">${_engEsc(v.context)}</p>` : ''}
        </div>
        <div class="flex items-center justify-between gap-2 pt-2 border-t border-[#F2E4DC]">
          <button type="button" onclick="updateEnglishVocabStatus('${v.id}', '${nextStatus}')" title="Bấm để đổi trạng thái"
            class="px-2.5 py-0.5 rounded-full text-[11px] font-bold border cursor-pointer ${st.cls}">
            ${st.label}
          </button>
          <div class="flex items-center gap-1">
            <button type="button" onclick="openEnglishVocabModal('${v.id}')" class="px-2 py-1 rounded-lg text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] hover:bg-[#FFF0E9] cursor-pointer">Sửa</button>
            <button type="button" onclick="deleteEnglishVocab('${v.id}')" class="px-2 py-1 rounded-lg text-[11px] font-semibold text-[#D05D0A] hover:bg-[#FCEEED] cursor-pointer">Xóa</button>
          </div>
        </div>
      </div>
    `;
  }).join('');
}

// ----------------- FLASHCARDS -----------------
function _getFlashcardDeck() {
  if (engState.fcFilter === 'all') return engState.vocabulary;
  return engState.vocabulary.filter(v => v.status !== 'mastered');
}

function _rebuildEnglishFlashcardOrder() {
  const deck = _getFlashcardDeck();
  engState.fcOrder = deck.map(v => v.id);
  engState.fcIndex = 0;
  engState.fcFlipped = false;
}

function setEnglishFlashcardFilter(filter) {
  engState.fcFilter = filter;
  ['unmastered', 'all'].forEach(f => {
    const btn = document.getElementById(`engFcFilter_${f}`);
    if (btn) {
      btn.className = f === filter
        ? 'px-3 py-1.5 rounded-xl text-xs font-bold bg-[#3E5247] text-[#FFF9F6] cursor-pointer'
        : 'px-3 py-1.5 rounded-xl text-xs font-semibold bg-[#FFF0E9] text-[#6F7C6B] border border-[#BABDB2] cursor-pointer';
    }
  });
  _rebuildEnglishFlashcardOrder();
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons();
}

function shuffleEnglishFlashcards() {
  for (let i = engState.fcOrder.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [engState.fcOrder[i], engState.fcOrder[j]] = [engState.fcOrder[j], engState.fcOrder[i]];
  }
  engState.fcIndex = 0;
  engState.fcFlipped = false;
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons();
}

function flipEnglishFlashcard() {
  engState.fcFlipped = !engState.fcFlipped;
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons();
}

function moveEnglishFlashcard(delta) {
  if (!engState.fcOrder.length) return;
  engState.fcIndex = (engState.fcIndex + delta + engState.fcOrder.length) % engState.fcOrder.length;
  engState.fcFlipped = false;
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons();
}

async function markCurrentEnglishFlashcard(status) {
  const deckMap = new Map(engState.vocabulary.map(v => [v.id, v]));
  const id = engState.fcOrder[engState.fcIndex];
  const card = deckMap.get(id);
  if (!card) return;
  await updateEnglishVocabStatus(card.id, status, true);
  if (engState.fcFilter === 'unmastered' && status === 'mastered') {
    engState.fcOrder = engState.fcOrder.filter(x => x !== id);
    if (engState.fcIndex >= engState.fcOrder.length) engState.fcIndex = 0;
    engState.fcFlipped = false;
  } else {
    moveEnglishFlashcard(1);
    return;
  }
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons();
}

function renderEnglishFlashcards() {
  const container = document.getElementById('engFlashcardContainer');
  const counter = document.getElementById('engFcCounter');
  const actions = document.getElementById('engFlashcardActions');
  if (!container) return;

  const vocabMap = new Map(engState.vocabulary.map(v => [v.id, v]));
  engState.fcOrder = engState.fcOrder.filter(id => {
    const v = vocabMap.get(id);
    if (!v) return false;
    return engState.fcFilter === 'all' || v.status !== 'mastered';
  });

  if (!engState.fcOrder.length) {
    if (counter) counter.textContent = '0 / 0';
    if (actions) actions.classList.add('hidden');
    container.innerHTML = '<div class="bg-[#FFF9F6] rounded-2xl border border-[#BABDB2] p-10 text-center text-xs text-[#6F7C6B]">Không còn thẻ nào cần ôn trong bộ lọc này!</div>';
    return;
  }

  if (actions) actions.classList.remove('hidden');
  if (engState.fcIndex >= engState.fcOrder.length) engState.fcIndex = 0;
  const card = vocabMap.get(engState.fcOrder[engState.fcIndex]);
  if (counter) counter.textContent = `${engState.fcIndex + 1} / ${engState.fcOrder.length}`;

  if (!engState.fcFlipped) {
    container.innerHTML = `
      <div onclick="flipEnglishFlashcard()" class="bg-[#FFF9F6] rounded-3xl border-2 border-[#BABDB2] p-8 sm:p-12 shadow-sm text-center cursor-pointer hover:border-[#3E5247] transition space-y-4 min-h-[240px] flex flex-col items-center justify-center">
        <span class="text-[11px] uppercase tracking-wider font-bold text-[#6F7C6B]">Nhấn để lật xem nghĩa</span>
        <h3 class="text-2xl sm:text-3xl font-extrabold text-[#352116]">${_engEsc(card.word)}</h3>
        ${card.phonetic ? `<p class="text-sm font-mono text-[#6F7C6B]">${_engEsc(card.phonetic)}</p>` : ''}
        <button type="button" onclick="event.stopPropagation(); speakEnglishText('${_engEsc(card.word).replace(/'/g, "\\'")}')"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#EEF1ED] text-[#3E5247] border border-[#CFD5CE] text-xs font-bold cursor-pointer">
          <i data-lucide="volume-2" class="w-4 h-4"></i> Nghe phát âm
        </button>
      </div>
    `;
  } else {
    container.innerHTML = `
      <div onclick="flipEnglishFlashcard()" class="bg-[#FFF0E9] rounded-3xl border-2 border-[#3E5247] p-8 sm:p-10 shadow-sm text-center cursor-pointer transition space-y-3 min-h-[240px] flex flex-col items-center justify-center">
        <span class="text-[11px] uppercase tracking-wider font-bold text-[#3E5247]">${_engEsc(card.word)}</span>
        <p class="text-lg font-extrabold text-[#352116] max-w-lg">${_engEsc(card.meaning)}</p>
        ${card.example ? `<p class="text-xs italic text-[#6F7C6B] max-w-lg">“${_engEsc(card.example)}”</p>` : ''}
        ${card.context ? `<p class="text-xs text-[#D05D0A] bg-[#FFF9F6] px-3 py-1.5 rounded-xl border border-[#E7A366]/60 max-w-lg">${_engEsc(card.context)}</p>` : ''}
      </div>
    `;
  }
}

// ----------------- CRUD & MODALS -----------------
function openEnglishSessionModal(sessionId = null) {
  const modal = document.getElementById('englishSessionModal');
  const title = document.getElementById('engSessionModalTitle');
  const existing = sessionId ? engState.sessions.find(s => s.id === sessionId) : null;

  document.getElementById('engSessionIdInput').value = existing ? existing.id : '';
  document.getElementById('engSessionDateInput').value = existing ? existing.date : new Date().toISOString().slice(0, 10);
  document.getElementById('engSessionDurationInput').value = existing ? (existing.duration || '') : '';
  document.getElementById('engSessionTopicInput').value = existing ? (existing.topic || '') : '';
  document.getElementById('engScorePronInput').value = existing ? existing.scores?.pronunciation ?? 6 : 6;
  document.getElementById('engScoreVocabInput').value = existing ? existing.scores?.vocabulary ?? 6 : 6;
  document.getElementById('engScoreGramInput').value = existing ? existing.scores?.grammar ?? 6 : 6;
  document.getElementById('engScoreFluInput').value = existing ? existing.scores?.fluency ?? 6 : 6;
  document.getElementById('engSessionFeedbackInput').value = existing ? (existing.feedback || '') : '';
  document.getElementById('engSessionHighlightsInput').value = existing ? (existing.highlights || '') : '';
  document.getElementById('engSessionImprovementsInput').value = existing ? (existing.improvements || '') : '';
  if (title) title.textContent = existing ? 'Sửa Buổi Luyện Nói' : 'Ghi Buổi Luyện Nói';
  if (modal) modal.classList.remove('hidden');
}

function closeEnglishSessionModal() {
  const modal = document.getElementById('englishSessionModal');
  if (modal) modal.classList.add('hidden');
}

async function submitEnglishSession(e) {
  e.preventDefault();
  const id = document.getElementById('engSessionIdInput').value.trim();
  const payload = {
    date: document.getElementById('engSessionDateInput').value,
    duration: document.getElementById('engSessionDurationInput').value.trim(),
    topic: document.getElementById('engSessionTopicInput').value.trim(),
    scores: {
      pronunciation: Number(document.getElementById('engScorePronInput').value || 0),
      vocabulary: Number(document.getElementById('engScoreVocabInput').value || 0),
      grammar: Number(document.getElementById('engScoreGramInput').value || 0),
      fluency: Number(document.getElementById('engScoreFluInput').value || 0),
    },
    feedback: document.getElementById('engSessionFeedbackInput').value.trim(),
    highlights: document.getElementById('engSessionHighlightsInput').value.trim(),
    improvements: document.getElementById('engSessionImprovementsInput').value.trim(),
  };

  try {
    const res = id
      ? await _engApi(`/api/english/sessions/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(payload) })
      : await _engApi('/api/english/sessions', { method: 'POST', body: JSON.stringify(payload) });
    engState.sessions = res.data.sessions || [];
    engState.vocabulary = res.data.vocabulary || [];
    closeEnglishSessionModal();
    renderEnglishAll();
    _engToast(id ? 'Đã cập nhật buổi luyện nói' : 'Đã lưu buổi luyện nói mới!');
  } catch (err) {
    _engToast(err.message, 'error');
  }
}

async function deleteEnglishSession(id) {
  if (!confirm('Xóa buổi luyện nói này?')) return;
  try {
    const res = await _engApi(`/api/english/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
    engState.sessions = res.data.sessions || [];
    engState.vocabulary = res.data.vocabulary || [];
    renderEnglishAll();
    _engToast('Đã xóa buổi luyện nói');
  } catch (err) {
    _engToast(err.message, 'error');
  }
}

function openEnglishVocabModal(vocabId = null) {
  const modal = document.getElementById('englishVocabModal');
  const title = document.getElementById('engVocabModalTitle');
  const existing = vocabId ? engState.vocabulary.find(v => v.id === vocabId) : null;

  document.getElementById('engVocabIdInput').value = existing ? existing.id : '';
  document.getElementById('engVocabWordInput').value = existing ? (existing.word || '') : '';
  document.getElementById('engVocabPhoneticInput').value = existing ? (existing.phonetic || '') : '';
  document.getElementById('engVocabMeaningInput').value = existing ? (existing.meaning || '') : '';
  document.getElementById('engVocabExampleInput').value = existing ? (existing.example || '') : '';
  document.getElementById('engVocabContextInput').value = existing ? (existing.context || '') : '';
  if (title) title.textContent = existing ? 'Sửa Từ Vựng' : 'Thêm Từ Vựng Mới';
  if (modal) modal.classList.remove('hidden');
}

function closeEnglishVocabModal() {
  const modal = document.getElementById('englishVocabModal');
  if (modal) modal.classList.add('hidden');
}

async function submitEnglishVocab(e) {
  e.preventDefault();
  const id = document.getElementById('engVocabIdInput').value.trim();
  const payload = {
    word: document.getElementById('engVocabWordInput').value.trim(),
    phonetic: document.getElementById('engVocabPhoneticInput').value.trim(),
    meaning: document.getElementById('engVocabMeaningInput').value.trim(),
    example: document.getElementById('engVocabExampleInput').value.trim(),
    context: document.getElementById('engVocabContextInput').value.trim(),
  };

  try {
    const res = id
      ? await _engApi(`/api/english/vocab/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(payload) })
      : await _engApi('/api/english/vocab', { method: 'POST', body: JSON.stringify(payload) });
    engState.sessions = res.data.sessions || [];
    engState.vocabulary = res.data.vocabulary || [];
    _rebuildEnglishFlashcardOrder();
    closeEnglishVocabModal();
    renderEnglishAll();
    _engToast(id ? 'Đã cập nhật từ vựng' : 'Đã thêm từ vựng mới!');
  } catch (err) {
    _engToast(err.message, 'error');
  }
}

async function updateEnglishVocabStatus(id, status, skipRender = false) {
  try {
    const res = await _engApi(`/api/english/vocab/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    });
    engState.vocabulary = res.data.vocabulary || [];
    if (!skipRender) {
      renderEnglishAll();
    } else {
      renderEnglishOverview();
      renderEnglishVocabulary();
    }
  } catch (err) {
    _engToast(err.message, 'error');
  }
}

async function deleteEnglishVocab(id) {
  if (!confirm('Xóa từ vựng này?')) return;
  try {
    const res = await _engApi(`/api/english/vocab/${encodeURIComponent(id)}`, { method: 'DELETE' });
    engState.vocabulary = res.data.vocabulary || [];
    _rebuildEnglishFlashcardOrder();
    renderEnglishAll();
    _engToast('Đã xóa từ vựng');
  } catch (err) {
    _engToast(err.message, 'error');
  }
}

function exportEnglishBackup() {
  const blob = new Blob([JSON.stringify({ sessions: engState.sessions, vocabulary: engState.vocabulary }, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `speakup-backup-${new Date().toISOString().slice(0, 10)}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
}

async function importEnglishBackup(event) {
  const file = event.target?.files?.[0];
  if (!file) return;
  try {
    const text = await file.text();
    const parsed = JSON.parse(text);
    const res = await _engApi('/api/english/import', { method: 'POST', body: JSON.stringify(parsed) });
    engState.sessions = res.data.sessions || [];
    engState.vocabulary = res.data.vocabulary || [];
    _rebuildEnglishFlashcardOrder();
    renderEnglishAll();
    _engToast('Đã nhập backup SpeakUp thành công!');
  } catch (err) {
    _engToast('File backup không hợp lệ: ' + err.message, 'error');
  } finally {
    event.target.value = '';
  }
}
