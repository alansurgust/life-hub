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
  isRecording: false,
  mediaRecorder: null,
  mediaStream: null,
  recordedChunks: [],
  recordTimerId: null,
  recordSeconds: 0,
  lastAssessment: null,
  activeFollowUpQuestion: '',
  lastRecordedBlob: null,
  lastRecordedMime: 'audio/webm',
  lastRecordedName: '',
  practiceMode: 'free',
  currentPassage: null,
};

const ENG_SERIES_META = [
  { key: 'average', label: 'Average', color: '#352116' },
  { key: 'pronunciation', label: 'Pronunciation', color: '#C25E3A' },
  { key: 'vocabulary', label: 'Vocabulary', color: '#3B6B9B' },
  { key: 'grammar', label: 'Grammar', color: '#B07D35' },
  { key: 'fluency', label: 'Fluency', color: '#526F5D' },
];

function _initEnglishCalmUI() {
  const sec = document.getElementById('section-english');
  if (!sec || sec.dataset.engCalmInit === '1') return;
  sec.dataset.engCalmInit = '1';

  const subLabels = {
    practice: '<i data-lucide="mic" class="w-3.5 h-3.5"></i><span>AI Speaking</span>',
    overview: 'Overview',
    sessions: 'Sessions',
    vocabulary: 'Vocabulary',
    flashcards: 'Flashcards',
  };
  const subWrap = document.getElementById('engSubTabBtn_overview')?.parentElement;
  if (subWrap) {
    subWrap.className = 'apple-segmented inline-flex flex-wrap items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70';
  }
  Object.entries(subLabels).forEach(([k, html]) => {
    const btn = document.getElementById(`engSubTabBtn_${k}`);
    if (btn) btn.innerHTML = html;
  });

  const btnFree = document.getElementById('engModeBtn_free');
  const btnRead = document.getElementById('engModeBtn_read');
  if (btnFree && btnFree.parentElement) {
    btnFree.parentElement.className = 'apple-segmented inline-flex items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70';
  }
  if (btnFree) btnFree.innerHTML = '<i data-lucide="message-circle" class="w-3.5 h-3.5"></i><span>Free Speaking</span>';
  if (btnRead) btnRead.innerHTML = '<i data-lucide="book-open" class="w-3.5 h-3.5"></i><span>Read-Aloud</span>';

  const genBtn = document.getElementById('engGenPassageBtn');
  if (genBtn) genBtn.innerHTML = '<i data-lucide="sparkles" class="w-3.5 h-3.5 inline mr-1"></i>Generate Passage';
  const dlBtn = document.getElementById('engDownloadAudioBtn');
  if (dlBtn) dlBtn.textContent = 'Download';
  const retryBtn = document.getElementById('engRetryAssessBtn');
  if (retryBtn) retryBtn.textContent = 'Re-assess Recording';

  const fcWrap = document.getElementById('engFcFilter_unmastered')?.parentElement;
  if (fcWrap) {
    fcWrap.className = 'apple-segmented inline-flex items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70';
    if (!document.getElementById('engFcFilter_due')) {
      const dueBtn = document.createElement('button');
      dueBtn.type = 'button';
      dueBtn.id = 'engFcFilter_due';
      dueBtn.onclick = () => setEnglishFlashcardFilter('due');
      dueBtn.className = 'apple-seg-btn px-3 py-1 rounded-lg text-xs font-medium text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
      dueBtn.textContent = 'Due (SM-2)';
      fcWrap.insertBefore(dueBtn, fcWrap.firstChild);
    }
  }
  const vocabWrap = document.getElementById('engVocabFilter_all')?.parentElement;
  if (vocabWrap) vocabWrap.className = 'apple-segmented inline-flex flex-wrap items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70';
}

function _engEsc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function _engSafeHttpUrl(url) {
  const s = String(url ?? '').trim();
  return /^https?:\/\//i.test(s) ? s : '';
}

function speakEnglishFromEl(el) {
  if (!el) return;
  const txt = el.getAttribute('data-speak-text') || '';
  speakEnglishText(txt);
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

  const today = typeof window.getLocalTodayIso === 'function' ? window.getLocalTodayIso() : new Date().toLocaleDateString('en-CA');
  const yestD = new Date(Date.now() - 86400000);
  const yest = typeof window.formatLocalDateIso === 'function' ? window.formatLocalDateIso(yestD) : yestD.toLocaleDateString('en-CA');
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
    _engToast('Browser does not support TTS playback', 'error');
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
  if (!res.ok) throw new Error(data.detail || data.error || 'Failed to connect to English Tracker API');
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
  _initEnglishCalmUI();
  engState.subTab = subTab;
  const subTabs = ['practice', 'overview', 'sessions', 'vocabulary', 'flashcards'];
  subTabs.forEach(t => {
    const btn = document.getElementById(`engSubTabBtn_${t}`);
    const panel = document.getElementById(`engSubPanel_${t}`);
    if (btn) {
      const active = t === subTab;
      btn.className = active
        ? 'apple-seg-btn is-active inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] shadow-2xs transition cursor-pointer'
        : 'apple-seg-btn inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium text-[#6F7C6B] hover:text-[#352116] transition cursor-pointer';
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
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
}

function renderEnglishAll() {
  _initEnglishCalmUI();
  switchEnglishSubTab(engState.subTab || 'overview');
  renderEnglishOverview();
  renderEnglishSessions();
  renderEnglishVocabulary();
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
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
    if (kpiStreak) kpiStreak.textContent = '0 days';
    if (kpiLastDate) kpiLastDate.textContent = 'No sessions logged yet';
  } else {
    const avgs = ordered.map(_engSessionAvg);
    const overall = avgs.reduce((a, b) => a + b, 0) / count;
    if (kpiAvg) kpiAvg.textContent = overall.toFixed(1);

    if (kpiDelta) {
      if (count >= 2) {
        const diff = avgs[count - 1] - avgs[count - 2];
        const sign = diff >= 0 ? '+' : '';
        kpiDelta.textContent = `${sign}${diff.toFixed(1)} vs previous`;
        kpiDelta.className = `text-[11px] font-bold ${diff >= 0 ? 'text-[#3E5247]' : 'text-[#D05D0A]'}`;
      } else {
        kpiDelta.textContent = 'First session';
        kpiDelta.className = 'text-[11px] font-semibold text-[#6F7C6B]';
      }
    }

    if (kpiStreak) kpiStreak.textContent = `${_engComputeStreak(ordered)} days`;
    if (kpiLastDate) kpiLastDate.textContent = `Latest: ${ordered[count - 1].date}`;
  }

  if (kpiSessions) kpiSessions.textContent = String(count);
  const totalVocab = engState.vocabulary.length;
  const masteredCount = engState.vocabulary.filter(v => v.status === 'mastered').length;
  if (kpiVocab) kpiVocab.textContent = String(totalVocab);
  if (kpiMastered) kpiMastered.textContent = `${masteredCount} mastered`;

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
            ? 'bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] border-[#BABDB2] dark:border-white/10 shadow-2xs'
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
  const engTheme = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
  const themeColorMap = engTheme ? {
    average: engTheme.accentPrimary,
    pronunciation: engTheme.catCoral || '#C25E3A',
    vocabulary: engTheme.catBlue || '#3B6B9B',
    grammar: engTheme.catAmber || '#B07D35',
    fluency: engTheme.catMint || '#526F5D',
  } : null;
  const datasets = ENG_SERIES_META
    .filter(meta => engState.activeSeries[meta.key])
    .map(meta => {
      const col = (themeColorMap && themeColorMap[meta.key]) || meta.color;
      return {
        label: meta.label,
        data: ordered.map(s =>
          meta.key === 'average'
            ? Number(_engSessionAvg(s).toFixed(2))
            : Number(s.scores?.[meta.key] ?? 0)
        ),
        borderColor: col,
        backgroundColor: meta.key === 'average'
          ? (engTheme && engTheme.isDark ? 'rgba(99,146,120,0.12)' : 'rgba(82,111,93,0.08)')
          : col,
        borderWidth: meta.key === 'average' ? 2.5 : 1.75,
        tension: 0.35,
        pointRadius: 0,
        pointHoverRadius: 5,
        pointHitRadius: 12,
        fill: meta.key === 'average',
      };
    });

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
          backgroundColor: engTheme ? engTheme.tooltipBg : '#18181B',
          titleColor: engTheme ? engTheme.tooltipTitle : '#FFFFFF',
          bodyColor: engTheme ? engTheme.tooltipBody : '#E4E4E7',
          borderColor: engTheme ? engTheme.tooltipBorder : 'rgba(255,255,255,0.1)',
          borderWidth: 1,
          padding: 10,
          cornerRadius: 8,
        },
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: engTheme ? engTheme.muted : '#71717A', font: { size: 11 } } },
        y: {
          min: 0,
          max: 10,
          ticks: { stepSize: 2, color: engTheme ? engTheme.muted : '#71717A', font: { size: 11 } },
          grid: { color: engTheme ? engTheme.grid : 'rgba(24,24,27,0.06)' },
        },
      },
    },
  });
}

window.addEventListener('lh:themechange', () => {
  if (engState.trendChart && typeof window.applyThemeToChart === 'function') {
    const t = window.getChartThemeTokens();
    const avgDs = (engState.trendChart.data.datasets || []).find(d => d.label === 'Average');
    if (avgDs) {
      avgDs.borderColor = t.accentPrimary;
      avgDs.backgroundColor = t.accentPrimary;
    }
    window.applyThemeToChart(engState.trendChart);
  }
});

function renderEnglishSkillBars(ordered = _engSortedSessions()) {
  const wrap = document.getElementById('engSkillBars');
  if (!wrap) return;
  if (!ordered.length) {
    wrap.innerHTML = '<p class="text-xs text-[#6F7C6B] py-6 text-center">No skill data yet.</p>';
    return;
  }

  const latest = ordered[ordered.length - 1];
  const t = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
  const skills = [
    { key: 'pronunciation', label: 'Pronunciation', color: (t && t.catCoral) || '#C25E3A' },
    { key: 'vocabulary', label: 'Vocabulary', color: (t && t.catBlue) || '#3B6B9B' },
    { key: 'grammar', label: 'Grammar', color: (t && t.catAmber) || '#B07D35' },
    { key: 'fluency', label: 'Fluency', color: (t && t.catMint) || '#526F5D' },
  ];

  wrap.innerHTML = skills.map(sk => {
    const latestVal = Number(latest.scores?.[sk.key] || 0);
    const avgVal = ordered.reduce((acc, s) => acc + Number(s.scores?.[sk.key] || 0), 0) / ordered.length;
    return `
      <div class="space-y-1.5">
        <div class="flex items-center justify-between text-xs">
          <span class="font-semibold text-[#352116]">${sk.label}</span>
          <span class="text-[#6F7C6B] tabular-nums">
            <strong class="text-[#352116]">${latestVal.toFixed(1)}</strong>
            <span class="text-[11px]">(Avg ${avgVal.toFixed(1)})</span>
          </span>
        </div>
        <div class="w-full h-1.5 rounded-full bg-[#F2E4DC] overflow-hidden">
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
    box.innerHTML = '<p class="text-xs text-[#6F7C6B] py-6 text-center">No speaking sessions yet. Click "+ Log Session" to start!</p>';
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
        <div class="flex items-center gap-1.5 shrink-0">
          ${_engSafeHttpUrl(s.audio_url) ? `<a href="${_engEsc(_engSafeHttpUrl(s.audio_url))}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl bg-[#EEF1ED] text-[#3E5247] border border-[#CFD5CE] text-[11px] font-semibold hover:bg-[#E2E8E0]"><i data-lucide="headphones" class="w-3 h-3"></i><span>Listen</span></a>` : ''}
          <span class="px-2.5 py-1 rounded-xl bg-[#3E5247] text-[#FFF9F6] text-xs font-extrabold tabular-nums">${avg} / 10</span>
        </div>
      </div>
      ${s.feedback ? `<p class="text-xs text-[#352116] leading-relaxed bg-[#FFF0E9] rounded-xl p-3 border border-[#BABDB2]/60">${_engEsc(s.feedback)}</p>` : ''}
      ${s.improvements ? `
        <div class="text-xs text-[#352116] bg-[#FFF0E9]/60 rounded-xl p-3 border border-[#E7A366]/50">
          <span class="font-bold text-[#D05D0A] block mb-1">Areas to Improve:</span>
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
    box.innerHTML = '<p class="text-xs text-[#6F7C6B] py-6 text-center">You have mastered all current words! Add new words or log a new session.</p>';
    return;
  }

  box.innerHTML = `<div class="apple-inset-group divide-y divide-[#BABDB2]/35 rounded-2xl border border-[#BABDB2]/60 bg-[#FFF9F6]/60 dark:bg-[#1B1E1C]/80 overflow-hidden">${pending.map(v => `
    <div class="apple-inset-row flex items-center justify-between gap-2.5 px-3 py-2.5">
      <div class="min-w-0">
        <div class="flex items-center gap-1.5 flex-wrap">
          <span class="font-semibold text-xs text-[#352116]">${_engEsc(v.word)}</span>
          ${v.phonetic ? `<span class="text-[11px] text-[#6F7C6B] font-mono">${_engEsc(v.phonetic)}</span>` : ''}
        </div>
        <p class="text-[11px] text-[#6F7C6B] mt-0.5 line-clamp-1">${_engEsc(v.meaning)}</p>
      </div>
      <button type="button" data-speak-text="${_engEsc(v.word)}" onclick="speakEnglishFromEl(this)" title="Listen"
        class="p-1.5 rounded-lg text-[#3E5247] hover:bg-[#EEF1ED] shrink-0 cursor-pointer">
        <i data-lucide="volume-2" class="w-3.5 h-3.5"></i>
      </button>
    </div>
  `).join('')}</div>`;
}

// ----------------- SESSIONS -----------------
function onEnglishSessionSearch(val) {
  engState.sessionSearch = (val || '').trim().toLowerCase();
  renderEnglishSessions();
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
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
    list.innerHTML = '<div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-[#BABDB2] dark:border-white/10 p-8 text-center text-xs text-[#6F7C6B]">No speaking sessions found.</div>';
    return;
  }

  list.innerHTML = ordered.map(s => {
    const avg = _engSessionAvg(s).toFixed(1);
    const sc = s.scores || {};
    return `
      <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-[#BABDB2] dark:border-white/10 p-4 sm:p-5 shadow-2xs space-y-3">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <h4 class="font-extrabold text-sm sm:text-base text-[#352116]">${_engEsc(s.topic)}</h4>
              <span class="px-2 py-0.5 rounded-full bg-[#EEF1ED] text-[#3E5247] text-[11px] font-bold border border-[#CFD5CE]">Avg ${avg}</span>
            </div>
            <p class="text-xs text-[#6F7C6B] mt-0.5">${_engEsc(s.date)}${s.duration ? ' • ' + _engEsc(s.duration) : ''}</p>
          </div>
          <div class="flex items-center gap-1.5">
            ${_engSafeHttpUrl(s.audio_url) ? `<a href="${_engEsc(_engSafeHttpUrl(s.audio_url))}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl bg-[#EEF1ED] hover:bg-[#E2E8E0] border border-[#CFD5CE] text-xs font-semibold text-[#3E5247]"><i data-lucide="headphones" class="w-3.5 h-3.5"></i><span>Listen</span></a>` : ''}
            <button type="button" data-eng-session-id="${_engEsc(s.id)}" onclick="openEnglishSessionModal(this.dataset.engSessionId)" class="px-2.5 py-1 rounded-xl bg-[#FFF0E9] hover:bg-[#F2E4DC] border border-[#BABDB2] text-xs font-semibold text-[#352116] cursor-pointer">Edit</button>
            <button type="button" data-eng-session-id="${_engEsc(s.id)}" onclick="deleteEnglishSession(this.dataset.engSessionId)" class="px-2.5 py-1 rounded-xl bg-[#FFF0E9] hover:bg-[#FCEEED] border border-[#BABDB2] text-xs font-semibold text-[#D05D0A] cursor-pointer">Delete</button>
          </div>
        </div>

        <div class="grid grid-cols-2 sm:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-[#BABDB2]/40 rounded-xl border border-[#BABDB2]/50 bg-[#FFF0E9]/35 overflow-hidden text-xs">
          <div class="px-3 py-2 flex items-center justify-between gap-2">
            <span class="text-[#6F7C6B]">Pronunciation</span><strong class="text-[#352116] font-semibold tabular-nums">${Number(sc.pronunciation || 0).toFixed(1)}</strong>
          </div>
          <div class="px-3 py-2 flex items-center justify-between gap-2">
            <span class="text-[#6F7C6B]">Vocabulary</span><strong class="text-[#352116] font-semibold tabular-nums">${Number(sc.vocabulary || 0).toFixed(1)}</strong>
          </div>
          <div class="px-3 py-2 flex items-center justify-between gap-2">
            <span class="text-[#6F7C6B]">Grammar</span><strong class="text-[#352116] font-semibold tabular-nums">${Number(sc.grammar || 0).toFixed(1)}</strong>
          </div>
          <div class="px-3 py-2 flex items-center justify-between gap-2">
            <span class="text-[#6F7C6B]">Fluency</span><strong class="text-[#352116] font-semibold tabular-nums">${Number(sc.fluency || 0).toFixed(1)}</strong>
          </div>
        </div>

        ${s.feedback ? `<p class="text-xs text-[#352116] leading-relaxed">${_engEsc(s.feedback)}</p>` : ''}
        <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-xs">
          ${s.highlights ? `<div class="bg-[#EEF1ED]/70 rounded-xl p-2.5 border border-[#CFD5CE]"><strong class="text-[#3E5247]">Highlights:</strong> <span class="text-[#352116]">${_engEsc(s.highlights)}</span></div>` : ''}
          ${s.improvements ? `<div class="bg-[#FFF0E9] rounded-xl p-2.5 border border-[#E7A366]/60"><strong class="text-[#D05D0A]">Improvements:</strong> <span class="text-[#352116]">${_engEsc(s.improvements)}</span></div>` : ''}
        </div>
      </div>
    `;
  }).join('');
}

// ----------------- VOCABULARY -----------------
function onEnglishVocabSearch(val) {
  engState.vocabSearch = (val || '').trim().toLowerCase();
  renderEnglishVocabulary();
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
}

function setEnglishVocabFilter(filter) {
  engState.vocabFilter = filter;
  ['all', 'new', 'practicing', 'mastered'].forEach(f => {
    const btn = document.getElementById(`engVocabFilter_${f}`);
    if (btn) {
      const active = f === filter;
      btn.className = active
        ? 'apple-seg-btn is-active px-3 py-1 rounded-lg text-xs font-semibold bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] shadow-2xs cursor-pointer'
        : 'apple-seg-btn px-3 py-1 rounded-lg text-xs font-medium text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
    }
  });
  renderEnglishVocabulary();
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
}

function renderEnglishVocabulary() {
  const grid = document.getElementById('engVocabGrid');
  if (!grid) return;
  if (!document.getElementById('engSm2Toolbar')) {
    const tb = document.createElement('div');
    tb.id = 'engSm2Toolbar';
    tb.className = 'flex items-center justify-end gap-2 mb-2';
    tb.innerHTML = `
      <button type="button" id="engSm2ReviewBtn" onclick="openEnglishSm2Review()" class="inline-flex items-center gap-1.5 text-xs font-semibold text-[#3E5247] hover:underline cursor-pointer"><i data-lucide="layers" class="w-3.5 h-3.5"></i><span>Review due (SM-2)</span></button>
    `;
    grid.insertAdjacentElement('beforebegin', tb);
  }
  const q = engState.vocabSearch;
  const f = engState.vocabFilter;
  const statusMap = {
    new: { label: 'New', cls: 'bg-[#F2E4DC] text-[#352116] border-[#BABDB2]' },
    practicing: { label: 'Practicing', cls: 'bg-[#FFF0E9] text-[#D05D0A] border-[#E7A366]' },
    mastered: { label: 'Mastered', cls: 'bg-[#EEF1ED] text-[#3E5247] border-[#CFD5CE]' },
  };

  const items = engState.vocabulary.filter(v => {
    if (f !== 'all' && v.status !== f) return false;
    if (!q) return true;
    return `${v.word} ${v.meaning} ${v.example} ${v.context}`.toLowerCase().includes(q);
  });

  if (!items.length) {
    grid.innerHTML = '<div class="col-span-full bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-[#BABDB2] dark:border-white/10 p-8 text-center text-xs text-[#6F7C6B]">No vocabulary items match the filter.</div>';
    return;
  }

  grid.innerHTML = items.map(v => {
    const st = statusMap[v.status] || statusMap.new;
    const nextStatus = v.status === 'new' ? 'practicing' : (v.status === 'practicing' ? 'mastered' : 'new');
    return `
      <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-[#BABDB2] dark:border-white/10 p-4 shadow-2xs flex flex-col justify-between gap-3">
        <div class="space-y-2">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <h4 class="font-extrabold text-sm text-[#352116] break-words">${_engEsc(v.word)}</h4>
              ${v.phonetic ? `<p class="text-[11px] text-[#6F7C6B] font-mono">${_engEsc(v.phonetic)}</p>` : ''}
            </div>
            <button type="button" data-speak-text="${_engEsc(v.word)}" onclick="speakEnglishFromEl(this)" title="Pronounce"
              class="p-1.5 rounded-lg bg-[#FFF0E9] border border-[#BABDB2] text-[#3E5247] hover:bg-[#EEF1ED] shrink-0 cursor-pointer">
              <i data-lucide="volume-2" class="w-3.5 h-3.5"></i>
            </button>
          </div>
          <p class="text-xs font-semibold text-[#352116] leading-snug">${_engEsc(v.meaning)}</p>
          ${v.example ? `<p class="text-[11px] text-[#6F7C6B] italic leading-snug">“${_engEsc(v.example)}”</p>` : ''}
          ${v.context ? `<p class="text-[11px] text-[#D05D0A] bg-[#FFF0E9] rounded-lg px-2 py-1 border border-[#E7A366]/40">${_engEsc(v.context)}</p>` : ''}
        </div>
        <div class="flex items-center justify-between gap-2 pt-2 border-t border-[#F2E4DC]">
          <button type="button" data-eng-vocab-id="${_engEsc(v.id)}" data-eng-next-status="${_engEsc(nextStatus)}" onclick="updateEnglishVocabStatus(this.dataset.engVocabId, this.dataset.engNextStatus)" title="Click to change status"
            class="px-2.5 py-0.5 rounded-full text-[11px] font-bold border cursor-pointer ${st.cls}">
            ${st.label}
          </button>
          <div class="flex items-center gap-1">
            <button type="button" data-eng-vocab-id="${_engEsc(v.id)}" onclick="openEnglishVocabModal(this.dataset.engVocabId)" class="px-2 py-1 rounded-lg text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] hover:bg-[#FFF0E9] cursor-pointer">Edit</button>
            <button type="button" data-eng-vocab-id="${_engEsc(v.id)}" onclick="deleteEnglishVocab(this.dataset.engVocabId)" class="px-2 py-1 rounded-lg text-[11px] font-semibold text-[#D05D0A] hover:bg-[#FCEEED] cursor-pointer">Delete</button>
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
  ['due', 'unmastered', 'all'].forEach(f => {
    const btn = document.getElementById(`engFcFilter_${f}`);
    if (btn) {
      const active = f === filter;
      btn.className = active
        ? 'apple-seg-btn is-active px-3 py-1 rounded-lg text-xs font-semibold bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] shadow-2xs cursor-pointer'
        : 'apple-seg-btn px-3 py-1 rounded-lg text-xs font-medium text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
    }
  });
  if (filter === 'due') {
    _loadSm2IntoFlashcards();
    return;
  }
  document.getElementById('engSm2ReviewCard')?.classList.add('hidden');
  document.getElementById('engFlashcardContainer')?.classList.remove('hidden');
  _rebuildEnglishFlashcardOrder();
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
}

function shuffleEnglishFlashcards() {
  for (let i = engState.fcOrder.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [engState.fcOrder[i], engState.fcOrder[j]] = [engState.fcOrder[j], engState.fcOrder[i]];
  }
  engState.fcIndex = 0;
  engState.fcFlipped = false;
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
}

function flipEnglishFlashcard() {
  engState.fcFlipped = !engState.fcFlipped;
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
}

function moveEnglishFlashcard(delta) {
  if (!engState.fcOrder.length) return;
  engState.fcIndex = (engState.fcIndex + delta + engState.fcOrder.length) % engState.fcOrder.length;
  engState.fcFlipped = false;
  renderEnglishFlashcards();
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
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
  if (window.lucide) lucide.createIcons({ root: document.getElementById('section-english') || document.body });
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
    container.innerHTML = '<div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-[#BABDB2] dark:border-white/10 p-10 text-center text-xs text-[#6F7C6B]">No flashcards left to review in this filter!</div>';
    return;
  }

  if (engState.fcFilter === 'due') {
    if (actions) actions.classList.add('hidden');
    container.classList.add('hidden');
    return;
  }
  container.classList.remove('hidden');
  document.getElementById('engSm2ReviewCard')?.classList.add('hidden');
  if (actions) actions.classList.remove('hidden');
  if (engState.fcIndex >= engState.fcOrder.length) engState.fcIndex = 0;
  const card = vocabMap.get(engState.fcOrder[engState.fcIndex]);
  if (counter) counter.textContent = `${engState.fcIndex + 1} / ${engState.fcOrder.length}`;

  if (!engState.fcFlipped) {
    container.innerHTML = `
      <div onclick="flipEnglishFlashcard()" class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-3xl border-2 border-[#BABDB2] dark:border-white/10 p-8 sm:p-12 shadow-sm text-center cursor-pointer hover:border-[#3E5247] transition space-y-4 min-h-[240px] flex flex-col items-center justify-center">
        <span class="text-[11px] uppercase tracking-wider font-bold text-[#6F7C6B]">Tap to flip</span>
        <h3 class="text-2xl sm:text-3xl font-extrabold text-[#352116]">${_engEsc(card.word)}</h3>
        ${card.phonetic ? `<p class="text-sm font-mono text-[#6F7C6B]">${_engEsc(card.phonetic)}</p>` : ''}
        <button type="button" data-speak-text="${_engEsc(card.word)}" onclick="event.stopPropagation(); speakEnglishFromEl(this)"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#EEF1ED] text-[#3E5247] border border-[#CFD5CE] text-xs font-bold cursor-pointer">
          <i data-lucide="volume-2" class="w-4 h-4"></i> Listen
        </button>
      </div>
    `;
  } else {
    container.innerHTML = `
      <div onclick="flipEnglishFlashcard()" class="bg-[#FFF0E9] rounded-3xl border-2 border-[#3E5247] p-8 sm:p-10 shadow-sm text-center cursor-pointer transition space-y-3 min-h-[240px] flex flex-col items-center justify-center">
        <span class="text-[11px] uppercase tracking-wider font-bold text-[#3E5247]">${_engEsc(card.word)}</span>
        <p class="text-lg font-extrabold text-[#352116] max-w-lg">${_engEsc(card.meaning)}</p>
        ${card.example ? `<p class="text-xs italic text-[#6F7C6B] max-w-lg">“${_engEsc(card.example)}”</p>` : ''}
        ${card.context ? `<p class="text-xs text-[#D05D0A] bg-[#FFF9F6] dark:bg-[#1B1E1C] px-3 py-1.5 rounded-xl border border-[#E7A366]/60 max-w-lg">${_engEsc(card.context)}</p>` : ''}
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
  document.getElementById('engSessionDateInput').value = existing ? existing.date : (typeof window.getLocalTodayIso === 'function' ? window.getLocalTodayIso() : new Date().toLocaleDateString('en-CA'));
  document.getElementById('engSessionDurationInput').value = existing ? (existing.duration || '') : '';
  document.getElementById('engSessionTopicInput').value = existing ? (existing.topic || '') : '';
  document.getElementById('engScorePronInput').value = existing ? existing.scores?.pronunciation ?? 6 : 6;
  document.getElementById('engScoreVocabInput').value = existing ? existing.scores?.vocabulary ?? 6 : 6;
  document.getElementById('engScoreGramInput').value = existing ? existing.scores?.grammar ?? 6 : 6;
  document.getElementById('engScoreFluInput').value = existing ? existing.scores?.fluency ?? 6 : 6;
  document.getElementById('engSessionFeedbackInput').value = existing ? (existing.feedback || '') : '';
  document.getElementById('engSessionHighlightsInput').value = existing ? (existing.highlights || '') : '';
  document.getElementById('engSessionImprovementsInput').value = existing ? (existing.improvements || '') : '';
  if (title) title.textContent = existing ? 'Edit Speaking Session' : 'Log Speaking Session';
  if (typeof window.openAppModal === 'function') window.openAppModal('englishSessionModal');
  else if (modal) modal.classList.remove('hidden');
}

function closeEnglishSessionModal() {
  if (typeof window.closeAppModal === 'function') window.closeAppModal('englishSessionModal');
  else document.getElementById('englishSessionModal')?.classList.add('hidden');
}

let _submittingEngSession = false;
async function submitEnglishSession(e) {
  e.preventDefault();
  if (_submittingEngSession) return;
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
    audio_url: id ? ((engState.sessions.find(x => x.id === id) || {}).audio_url || '') : '',
  };

  const submitBtn = e.target?.querySelector?.('button[type="submit"]');
  _submittingEngSession = true;
  if (submitBtn) submitBtn.disabled = true;
  try {
    const res = id
      ? await _engApi(`/api/english/sessions/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(payload) })
      : await _engApi('/api/english/sessions', { method: 'POST', body: JSON.stringify(payload) });
    engState.sessions = res.data.sessions || [];
    engState.vocabulary = res.data.vocabulary || [];
    closeEnglishSessionModal();
    renderEnglishAll();
    _engToast(id ? 'Speaking session updated' : 'Speaking session saved!');
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
  } catch (err) {
    _engToast(err.message, 'error');
  } finally {
    _submittingEngSession = false;
    if (submitBtn) submitBtn.disabled = false;
  }
}

async function deleteEnglishSession(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Speaking Session',
    message: 'Delete this speaking session?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await _engApi(`/api/english/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
    engState.sessions = res.data.sessions || [];
    engState.vocabulary = res.data.vocabulary || [];
    renderEnglishAll();
    _engToast('Speaking session deleted');
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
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
  if (title) title.textContent = existing ? 'Edit Vocabulary' : 'Add Vocabulary';
  if (typeof window.openAppModal === 'function') window.openAppModal('englishVocabModal');
  else if (modal) modal.classList.remove('hidden');
}

function closeEnglishVocabModal() {
  if (typeof window.closeAppModal === 'function') window.closeAppModal('englishVocabModal');
  else document.getElementById('englishVocabModal')?.classList.add('hidden');
}

let _submittingEngVocab = false;
async function submitEnglishVocab(e) {
  e.preventDefault();
  if (_submittingEngVocab) return;
  const id = document.getElementById('engVocabIdInput').value.trim();
  const payload = {
    word: document.getElementById('engVocabWordInput').value.trim(),
    phonetic: document.getElementById('engVocabPhoneticInput').value.trim(),
    meaning: document.getElementById('engVocabMeaningInput').value.trim(),
    example: document.getElementById('engVocabExampleInput').value.trim(),
    context: document.getElementById('engVocabContextInput').value.trim(),
  };

  const submitBtn = e.target?.querySelector?.('button[type="submit"]');
  _submittingEngVocab = true;
  if (submitBtn) submitBtn.disabled = true;
  try {
    const res = id
      ? await _engApi(`/api/english/vocab/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(payload) })
      : await _engApi('/api/english/vocab', { method: 'POST', body: JSON.stringify(payload) });
    engState.sessions = res.data.sessions || [];
    engState.vocabulary = res.data.vocabulary || [];
    _rebuildEnglishFlashcardOrder();
    closeEnglishVocabModal();
    renderEnglishAll();
    _engToast(id ? 'Vocabulary updated' : 'Vocabulary added!');
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
  } catch (err) {
    _engToast(err.message, 'error');
  } finally {
    _submittingEngVocab = false;
    if (submitBtn) submitBtn.disabled = false;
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
    if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
  } catch (err) {
    _engToast(err.message, 'error');
  }
}

async function deleteEnglishVocab(id) {
  const ok = await window.openConfirmDialog({
    title: 'Delete Vocabulary Item',
    message: 'Delete this vocabulary item?',
    confirmText: 'Delete',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await _engApi(`/api/english/vocab/${encodeURIComponent(id)}`, { method: 'DELETE' });
    engState.vocabulary = res.data.vocabulary || [];
    _rebuildEnglishFlashcardOrder();
    renderEnglishAll();
    _engToast('Vocabulary item deleted');
  } catch (err) {
    _engToast(err.message, 'error');
  }
}

function exportEnglishBackup() {
  const blob = new Blob([JSON.stringify({ sessions: engState.sessions, vocabulary: engState.vocabulary }, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  const todayStr = typeof window.getLocalTodayIso === 'function' ? window.getLocalTodayIso() : new Date().toLocaleDateString('en-CA');
  a.download = `speakup-backup-${todayStr}.json`;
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
    _engToast('SpeakUp backup imported successfully!');
  } catch (err) {
    _engToast('Invalid backup file: ' + err.message, 'error');
  } finally {
    event.target.value = '';
  }
}

// ----------------- LIVE RECORDING & AI SPEAKING ASSESSMENT -----------------
function _formatTimer(sec) {
  const m = String(Math.floor(sec / 60)).padStart(2, '0');
  const s = String(sec % 60).padStart(2, '0');
  return `${m}:${s}`;
}

function clearFollowUpPrompt() {
  engState.activeFollowUpQuestion = '';
  const banner = document.getElementById('engFollowUpBanner');
  if (banner) banner.classList.add('hidden');
}

function toggleEnglishRecording() {
  if (engState.isRecording) {
    stopEnglishRecording();
  } else {
    startEnglishRecording();
  }
}

async function startEnglishRecording() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === 'undefined') {
    _engToast('Browser does not support MediaRecorder audio capture.', 'error');
    return;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    engState.mediaStream = stream;
    engState.recordedChunks = [];

    const mimeCandidates = [
      'audio/webm;codecs=opus',
      'audio/webm',
      'audio/ogg;codecs=opus',
      'audio/mp4',
    ];
    let chosenMime = '';
    for (const m of mimeCandidates) {
      if (MediaRecorder.isTypeSupported(m)) {
        chosenMime = m;
        break;
      }
    }

    const recorder = chosenMime ? new MediaRecorder(stream, { mimeType: chosenMime }) : new MediaRecorder(stream);
    engState.mediaRecorder = recorder;

    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) {
        engState.recordedChunks.push(ev.data);
      }
    };

    recorder.onstop = () => {
      const mime = recorder.mimeType || chosenMime || 'audio/webm';
      const blob = new Blob(engState.recordedChunks, { type: mime });
      if (engState.mediaStream) {
        engState.mediaStream.getTracks().forEach(t => t.stop());
        engState.mediaStream = null;
      }
      const audioEl = document.getElementById('engAudioPreview');
      if (audioEl) {
        if (engState.previewObjectUrl) {
          try { URL.revokeObjectURL(engState.previewObjectUrl); } catch (_) {}
        }
        engState.previewObjectUrl = URL.createObjectURL(blob);
        audioEl.src = engState.previewObjectUrl;
        audioEl.classList.remove('hidden');
      }
      submitRecordedAudio(blob, mime);
    };

    recorder.start(250);
    engState.isRecording = true;
    engState.recordSeconds = 0;

    const timerEl = document.getElementById('engRecordTimer');
    const btn = document.getElementById('engRecordBtn');
    const btnLabel = document.getElementById('engRecordBtnLabel');
    const statusEl = document.getElementById('engRecordStatus');
    if (timerEl) timerEl.textContent = '00:00';
    if (btn) btn.className = 'inline-flex items-center gap-2.5 px-6 py-3.5 rounded-2xl bg-[#C25E3A] hover:bg-[#A64B2C] text-[#FFF9F6] font-semibold text-sm shadow-sm transition cursor-pointer';
    if (btnLabel) btnLabel.innerHTML = '<span class="inline-flex items-center gap-2"><span class="w-2 h-2 rounded-full bg-white animate-pulse"></span><span>Stop &amp; Assess</span></span>';
    if (statusEl) {
      statusEl.textContent = '● Recording...';
      statusEl.className = 'text-[11px] font-bold px-3 py-1 rounded-full bg-[#FCEEED] text-[#D05D0A] border border-[#E7A366]';
    }

    engState.recordTimerId = setInterval(() => {
      engState.recordSeconds++;
      if (timerEl) timerEl.textContent = _formatTimer(engState.recordSeconds);
    }, 1000);
  } catch (err) {
    _engToast('Cannot access microphone: ' + err.message, 'error');
  }
}

function stopEnglishRecording() {
  engState.isRecording = false;
  if (engState.recordTimerId) {
    clearInterval(engState.recordTimerId);
    engState.recordTimerId = null;
  }

  const btn = document.getElementById('engRecordBtn');
  const btnLabel = document.getElementById('engRecordBtnLabel');
  const statusEl = document.getElementById('engRecordStatus');
  if (btn) btn.className = 'inline-flex items-center gap-2.5 px-6 py-3.5 rounded-2xl bg-[#3E5247] hover:bg-[#2F4037] text-[#FFF9F6] font-extrabold text-sm shadow-md transition cursor-pointer';
  if (btnLabel) btnLabel.textContent = 'Start Recording';
  if (statusEl) {
    statusEl.textContent = 'Processing...';
    statusEl.className = 'text-[11px] font-bold px-3 py-1 rounded-full bg-[#FFF0E9] text-[#D05D0A] border border-[#E7A366]';
  }

  if (engState.mediaRecorder && engState.mediaRecorder.state !== 'inactive') {
    engState.mediaRecorder.stop();
  }
}

function _abortEnglishRecordingCleanup() {
  if (!engState.isRecording && !engState.mediaStream && !engState.recordTimerId) return;
  engState.isRecording = false;
  if (engState.recordTimerId) {
    clearInterval(engState.recordTimerId);
    engState.recordTimerId = null;
  }
  if (engState.mediaRecorder) {
    try {
      engState.mediaRecorder.onstop = null;
      if (engState.mediaRecorder.state !== 'inactive') engState.mediaRecorder.stop();
    } catch (_) {}
    engState.mediaRecorder = null;
  }
  if (engState.mediaStream) {
    try { engState.mediaStream.getTracks().forEach((t) => t.stop()); } catch (_) {}
    engState.mediaStream = null;
  }
}

if (typeof window !== 'undefined' && !window.__lhEngRecCleanupBound) {
  window.__lhEngRecCleanupBound = true;
  window.addEventListener('pagehide', _abortEnglishRecordingCleanup);
  document.addEventListener('DOMContentLoaded', () => {
    const engSec = document.getElementById('section-english');
    if (engSec && typeof MutationObserver !== 'undefined') {
      new MutationObserver(() => {
        if (engSec.classList.contains('hidden')) _abortEnglishRecordingCleanup();
      }).observe(engSec, { attributes: true, attributeFilter: ['class'] });
    }
  });
}

function setEnglishPracticeMode(mode) {
  engState.practiceMode = mode === 'read' ? 'read' : 'free';
  const btnFree = document.getElementById('engModeBtn_free');
  const btnRead = document.getElementById('engModeBtn_read');
  const box = document.getElementById('engReadAloudBox');
  if (btnFree) {
    const active = engState.practiceMode === 'free';
    btnFree.className = active
      ? 'apple-seg-btn is-active inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] shadow-2xs cursor-pointer'
      : 'apple-seg-btn inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
  }
  if (btnRead) {
    const active = engState.practiceMode === 'read';
    btnRead.className = active
      ? 'apple-seg-btn is-active inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-[#FFF9F6] dark:bg-[#1B1E1C] text-[#352116] dark:text-[#F4F5F3] shadow-2xs cursor-pointer'
      : 'apple-seg-btn inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-[#6F7C6B] hover:text-[#352116] cursor-pointer';
  }
  if (box) {
    if (engState.practiceMode === 'read') box.classList.remove('hidden');
    else box.classList.add('hidden');
  }
}

async function generateEnglishPassage() {
  const btn = document.getElementById('engGenPassageBtn');
  const card = document.getElementById('engPassageCard');
  const level = document.getElementById('engPassageLevel')?.value || 'B1-B2';
  const topic = (document.getElementById('engPracticeTopicInput')?.value || '').trim();

  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<i data-lucide="loader-2" class="w-3.5 h-3.5 inline mr-1 animate-spin"></i>Generating passage...';
    if (window.lucide) lucide.createIcons({ root: btn });
  }
  try {
    const p = await _engApi('/api/english/generate-passage', {
      method: 'POST',
      body: JSON.stringify({ topic, level }),
    });
    engState.currentPassage = p;
    if (card) {
      const kws = Array.isArray(p.key_words) ? p.key_words : [];
      card.innerHTML = `
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-[#F2E4DC] pb-2">
          <h4 class="font-extrabold text-sm text-[#352116]">${_engEsc(p.title)}</h4>
          <button type="button" data-speak-text="${_engEsc(p.passage)}" onclick="speakEnglishFromEl(this)" class="inline-flex items-center gap-1.5 px-3 py-1 rounded-xl bg-[#EEF1ED] text-[#3E5247] border border-[#CFD5CE] text-xs font-semibold cursor-pointer"><i data-lucide="volume-2" class="w-3.5 h-3.5"></i><span>Listen</span></button>
        </div>
        <p class="text-sm sm:text-base text-[#352116] leading-relaxed font-medium select-text">${_engEsc(p.passage)}</p>
        ${p.focus_tip ? `<p class="text-xs text-[#6F7C6B] bg-[#FFF0E9]/60 rounded-xl px-3 py-2 border-l-2 border-[#C25E3A]/60">${_engEsc(p.focus_tip)}</p>` : ''}
        ${kws.length ? `
          <div class="flex flex-wrap gap-1.5 pt-1">
            ${kws.map(k => `
              <button type="button" data-speak-text="${_engEsc(k.word)}" onclick="speakEnglishFromEl(this)" title="${_engEsc(k.meaning)}"
                class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#FFF0E9] border border-[#BABDB2] text-[11px] text-[#352116] hover:bg-[#F2E4DC] cursor-pointer">
                <strong>${_engEsc(k.word)}</strong>
                ${k.ipa ? `<span class="font-mono text-[#6F7C6B]">${_engEsc(k.ipa)}</span>` : ''}
                <i data-lucide="volume-2" class="w-3 h-3 text-[#3E5247]"></i>
              </button>
            `).join('')}
          </div>
        ` : ''}
      `;
      card.classList.remove('hidden');
      if (window.lucide) lucide.createIcons({ root: card });
    }
  } catch (err) {
    _engToast(err.message, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<i data-lucide="sparkles" class="w-3.5 h-3.5 inline mr-1"></i>Generate Passage';
      if (window.lucide) lucide.createIcons({ root: btn });
    }
  }
}

async function retryLastEnglishAssessment() {
  if (!engState.lastRecordedBlob) return;
  await submitRecordedAudio(
    engState.lastRecordedBlob,
    engState.lastRecordedMime || 'audio/webm',
    engState.lastRecordedName || ''
  );
}

function downloadLastEnglishRecording() {
  if (!engState.lastRecordedBlob) return;
  const mime = engState.lastRecordedMime || 'audio/webm';
  const ext = mime.includes('wav') ? 'wav' : (mime.includes('ogg') ? 'ogg' : (mime.includes('mp4') || mime.includes('m4a') ? 'm4a' : (mime.includes('mpeg') || mime.includes('mp3') ? 'mp3' : 'webm')));
  const nowD = new Date();
  const stamp = `${nowD.getFullYear()}-${String(nowD.getMonth() + 1).padStart(2, '0')}-${String(nowD.getDate()).padStart(2, '0')}_${String(nowD.getHours()).padStart(2, '0')}-${String(nowD.getMinutes()).padStart(2, '0')}`;
  const fname = engState.lastRecordedName || `SpeakUp_${stamp}.${ext}`;
  const url = URL.createObjectURL(engState.lastRecordedBlob);
  const a = document.createElement('a');
  a.href = url;
  a.download = fname;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function handleEnglishAudioUpload(event) {
  const file = event.target?.files?.[0];
  if (!file) return;
  const audioEl = document.getElementById('engAudioPreview');
  if (audioEl) {
    if (engState.previewObjectUrl) {
      try { URL.revokeObjectURL(engState.previewObjectUrl); } catch (_) {}
    }
    engState.previewObjectUrl = URL.createObjectURL(file);
    audioEl.src = engState.previewObjectUrl;
    audioEl.classList.remove('hidden');
  }
  const timerEl = document.getElementById('engRecordTimer');
  if (timerEl) {
    const mb = (file.size / (1024 * 1024)).toFixed(1);
    timerEl.textContent = `${mb} MB`;
  }
  engState.recordSeconds = 0;
  try {
    await submitRecordedAudio(file, file.type || 'audio/mpeg', file.name);
  } finally {
    event.target.value = '';
  }
}

async function submitRecordedAudio(blob, mime, customFilename = '') {
  engState.lastRecordedBlob = blob;
  engState.lastRecordedMime = mime;
  engState.lastRecordedName = customFilename;
  const loadingEl = document.getElementById('engAssessLoading');
  const resultEl = document.getElementById('engAssessResult');
  const statusEl = document.getElementById('engRecordStatus');
  const retryBtn = document.getElementById('engRetryAssessBtn');
  const dlBtn = document.getElementById('engDownloadAudioBtn');
  if (loadingEl) loadingEl.classList.remove('hidden');
  if (resultEl) resultEl.classList.add('hidden');
  if (retryBtn) retryBtn.classList.remove('hidden');
  if (dlBtn) dlBtn.classList.remove('hidden');

  const ext = mime.includes('wav') ? 'wav' : (mime.includes('ogg') ? 'ogg' : (mime.includes('mp4') || mime.includes('m4a') ? 'm4a' : (mime.includes('mpeg') || mime.includes('mp3') ? 'mp3' : 'webm')));
  const uploadName = customFilename || `speaking.${ext}`;
  const form = new FormData();
  form.append('file', blob, uploadName);
  const topicInput = document.getElementById('engPracticeTopicInput');
  const effectiveTopic = (topicInput?.value || '').trim()
    || (engState.practiceMode === 'read' && engState.currentPassage?.title ? `Read-Aloud: ${engState.currentPassage.title}` : '');
  form.append('topic', effectiveTopic);
  form.append('question', engState.activeFollowUpQuestion || '');
  if (engState.practiceMode === 'read' && engState.currentPassage?.passage) {
    form.append('reference_text', engState.currentPassage.passage);
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 90000);

  try {
    const res = await fetch('/api/assess-speaking', { method: 'POST', body: form, signal: controller.signal });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || data.error || 'Assessment failed');

    engState.lastAssessment = data;
    engState.lastAssessment._durationSec = engState.recordSeconds;
    engState.lastAssessment._topic = (topicInput?.value || '').trim() || engState.activeFollowUpQuestion || 'Daily Speaking Practice';
    renderEnglishAssessment(data);
    if (statusEl) {
      statusEl.textContent = 'Assessment complete';
      statusEl.className = 'text-[11px] font-bold px-3 py-1 rounded-full bg-[#EEF1ED] text-[#3E5247] border border-[#CFD5CE]';
    }
  } catch (err) {
    const msg = err.name === 'AbortError'
      ? 'Request timed out (90s). Please click "Re-assess Recording" to try again.'
      : err.message;
    _engToast(msg, 'error');
    if (statusEl) {
      statusEl.textContent = 'Error / Timed out — click Re-assess';
      statusEl.className = 'text-[11px] font-bold px-3 py-1 rounded-full bg-[#FCEEED] text-[#D05D0A] border border-[#E7A366]';
    }
  } finally {
    clearTimeout(timeoutId);
    if (loadingEl) loadingEl.classList.add('hidden');
  }
}

function renderEnglishAssessment(r) {
  const box = document.getElementById('engAssessResult');
  if (!box || !r) return;
  const sc = r.scores || {};
  const m = r.metrics || {};
  const unclear = Array.isArray(r.unclear_words) ? r.unclear_words : [];
  const corrections = Array.isArray(r.corrections) ? r.corrections : [];
  const nat = r.native_alternatives || {};

  const feedbackText = (r.feedback || '').trim() || (r.transcript || '');
  const highlightsText = (r.highlights || '').trim() || (nat.casual || '');
  const improvementsText = (r.improvements || '').trim() || corrections.slice(0, 3).map((c, idx) => `${idx + 1}) Say '${c.fixed}' instead of '${c.original}'.`).join(' ');

  box.innerHTML = `
    <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-3xl border border-[#BABDB2] dark:border-white/10 p-4 sm:p-5 shadow-xs space-y-3.5">
      <div class="flex flex-wrap items-center justify-between gap-2.5 border-b border-[#BABDB2]/60 pb-3">
        <div class="flex items-center gap-2 flex-wrap">
          <span class="px-3 py-1 rounded-xl bg-[#3E5247] text-[#FFF9F6] text-xs font-bold tabular-nums">Avg ${Number(sc.average || 0).toFixed(1)} / 10</span>
          ${r.mode === 'read_aloud' && r.accuracy_pct !== undefined ? `<span class="apple-badge-calm px-2.5 py-1 rounded-xl bg-[#EEF1ED] border border-[#CFD5CE] text-[11px] font-semibold text-[#3E5247] tabular-nums">Match ${r.accuracy_pct}%</span>` : ''}
          <span class="apple-badge-calm px-2.5 py-1 rounded-xl bg-[#FFF0E9] border border-[#BABDB2] text-[11px] font-semibold text-[#352116] tabular-nums">${m.wpm || 0} WPM</span>
          <span class="apple-badge-calm px-2.5 py-1 rounded-xl bg-[#FFF0E9] border border-[#BABDB2] text-[11px] font-semibold text-[#D05D0A] tabular-nums">${m.hesitations || 0} hesitations</span>
          ${r.drive?.saved && _engSafeHttpUrl(r.drive.url) ? `<a href="${_engEsc(_engSafeHttpUrl(r.drive.url))}" target="_blank" rel="noopener noreferrer" class="px-2.5 py-1 rounded-xl bg-[#EEF1ED] border border-[#CFD5CE] text-[11px] font-semibold text-[#3E5247] hover:underline">Drive</a>` : ''}
        </div>
        <button type="button" onclick="saveAssessmentAsSession()" class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#3E5247] hover:bg-[#2F4037] text-[#FFF9F6] text-xs font-semibold shadow-2xs cursor-pointer"><i data-lucide="bookmark-plus" class="w-3.5 h-3.5"></i><span>Save Session</span></button>
      </div>

      <div class="grid grid-cols-2 sm:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-[#BABDB2]/40 rounded-xl border border-[#BABDB2]/50 bg-[#FFF0E9]/35 overflow-hidden text-xs">
        <div class="flex items-center justify-between gap-2 px-3 py-2">
          <span class="font-medium text-[#6F7C6B]">Pronunciation</span>
          <span class="text-sm font-semibold text-[#352116] tabular-nums">${Number(sc.pronunciation || 0).toFixed(1)}</span>
        </div>
        <div class="flex items-center justify-between gap-2 px-3 py-2">
          <span class="font-medium text-[#6F7C6B]">Vocabulary</span>
          <span class="text-sm font-semibold text-[#352116] tabular-nums">${Number(sc.vocabulary || 0).toFixed(1)}</span>
        </div>
        <div class="flex items-center justify-between gap-2 px-3 py-2">
          <span class="font-medium text-[#6F7C6B]">Grammar</span>
          <span class="text-sm font-semibold text-[#352116] tabular-nums">${Number(sc.grammar || 0).toFixed(1)}</span>
        </div>
        <div class="flex items-center justify-between gap-2 px-3 py-2">
          <span class="font-medium text-[#6F7C6B]">Fluency</span>
          <span class="text-sm font-semibold text-[#352116] tabular-nums">${Number(sc.fluency || 0).toFixed(1)}</span>
        </div>
      </div>

      ${feedbackText ? `<p class="text-xs sm:text-sm text-[#352116] leading-relaxed">${_engEsc(feedbackText)}</p>` : ''}

      <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div class="bg-[#EEF1ED]/70 rounded-2xl px-3.5 py-2.5 border border-[#CFD5CE] text-xs text-[#352116] leading-relaxed">
          <span class="font-bold text-[#3E5247]">Highlights:</span> ${_engEsc(highlightsText || 'Clear communication overall.')}
        </div>
        <div class="bg-[#FFF0E9] rounded-2xl px-3.5 py-2.5 border border-[#E7A366]/80 text-xs text-[#352116] leading-relaxed">
          <span class="font-bold text-[#D05D0A]">Improvements:</span> ${_engEsc(improvementsText || 'Keep practicing natural phrasing and steady pace.')}
        </div>
      </div>

      ${r.follow_up_question ? `
        <div class="bg-[#EEF1ED]/70 border border-[#3E5247]/25 text-[#352116] rounded-2xl px-4 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
          <div class="text-xs leading-snug">
            <span class="font-semibold uppercase tracking-wider text-[#3E5247] mr-1.5">Follow-up:</span>
            <span class="font-medium">${_engEsc(r.follow_up_question)}</span>
          </div>
          <button type="button" onclick="replyToFollowUpQuestion()" class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#FFF9F6] dark:bg-[#1B1E1C] hover:bg-white border border-[#BABDB2]/70 text-[#352116] dark:text-[#F4F5F3] text-xs font-semibold shrink-0 cursor-pointer"><i data-lucide="mic" class="w-3.5 h-3.5 text-[#3E5247]"></i><span>Reply</span></button>
        </div>
      ` : ''}

      <details class="bg-[#FFF0E9]/50 rounded-2xl border border-[#BABDB2]/70 px-3.5 py-2">
        <summary class="text-xs font-bold text-[#6F7C6B] hover:text-[#352116] cursor-pointer select-none">Transcript, Unclear Words &amp; Native Vibe</summary>
        <div class="mt-3 space-y-3 pt-2.5 border-t border-[#BABDB2]/50">
          <div class="space-y-1">
            <div class="flex items-center justify-between">
              <span class="text-[11px] font-extrabold uppercase tracking-wider text-[#6F7C6B]">Transcript</span>
              <button type="button" data-speak-text="${_engEsc(r.transcript)}" onclick="speakEnglishFromEl(this)" class="inline-flex items-center gap-1 text-[11px] font-semibold text-[#3E5247] hover:underline cursor-pointer"><i data-lucide="volume-2" class="w-3 h-3"></i><span>Play TTS</span></button>
            </div>
            <p class="text-xs text-[#352116] leading-relaxed">${_engEsc(r.transcript)}</p>
          </div>

          ${unclear.length ? `
            <div class="space-y-2">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="text-[11px] font-extrabold uppercase tracking-wider text-[#D05D0A]">Unclear Words</div>
                <div class="flex items-center gap-1.5">
                  <button type="button" onclick="saveAllUnclearWordsToFlashcards()" class="px-2.5 py-1 rounded-lg bg-[#3E5247] hover:bg-[#2F4037] text-[#FFF9F6] text-[11px] font-bold cursor-pointer">+ Save All to Flashcards</button>
                  <button type="button" onclick="switchEnglishSubTab('flashcards')" class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#FFF9F6] dark:bg-[#1B1E1C] border border-[#BABDB2] dark:border-white/10 hover:bg-[#F2E4DC] text-[#352116] dark:text-[#F4F5F3] text-[11px] font-semibold cursor-pointer"><i data-lucide="layers" class="w-3 h-3"></i><span>Practice Flashcards</span></button>
                </div>
              </div>
              <div class="grid grid-cols-1 md:grid-cols-3 gap-2">
                ${unclear.map((u, idx) => `
                  <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-xl p-2.5 border border-[#E7A366]/70 flex items-start justify-between gap-2 text-xs">
                    <div>
                      <strong class="text-[#352116]">${_engEsc(u.word)}</strong>
                      ${u.ipa ? `<span class="text-[11px] font-mono text-[#6F7C6B] ml-1">${_engEsc(u.ipa)}</span>` : ''}
                      <p class="text-[11px] text-[#6F7C6B] mt-0.5 leading-snug">${_engEsc(u.tip)}</p>
                    </div>
                    <div class="flex items-center gap-1 shrink-0">
                      <button type="button" data-speak-text="${_engEsc(u.word)}" onclick="speakEnglishFromEl(this)" class="p-1 rounded-lg bg-[#FFF0E9] border border-[#BABDB2] text-[#3E5247] cursor-pointer" title="Listen">
                        <i data-lucide="volume-2" class="w-3 h-3"></i>
                      </button>
                      <button type="button" onclick="saveUnclearWordByIndex(${idx})" class="p-1 rounded-lg bg-[#EEF1ED] border border-[#CFD5CE] text-[#3E5247] hover:bg-[#3E5247] hover:text-[#FFF9F6] cursor-pointer" title="Save to Flashcards">
                        <i data-lucide="plus" class="w-3 h-3"></i>
                      </button>
                    </div>
                  </div>
                `).join('')}
              </div>
            </div>
          ` : ''}

          ${corrections.length ? `
            <div class="space-y-1.5">
              <div class="text-[11px] font-extrabold uppercase tracking-wider text-[#352116]">Sentence Corrections</div>
              <div class="space-y-1.5">
                ${corrections.map(c => `
                  <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-xl p-2.5 border border-[#BABDB2]/70 text-xs">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span class="line-through text-[#D05D0A]">${_engEsc(c.original)}</span>
                      <span class="text-[#6F7C6B]">→</span>
                      <strong class="text-[#3E5247]">${_engEsc(c.fixed)}</strong>
                    </div>
                    <p class="text-[11px] text-[#6F7C6B] mt-0.5">${_engEsc(c.reason)}</p>
                  </div>
                `).join('')}
              </div>
            </div>
          ` : ''}

          ${(nat.casual || nat.polite) ? `
            <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              <div class="bg-[#EEF1ED]/70 rounded-xl p-2.5 border border-[#CFD5CE] text-xs space-y-1">
                <div class="flex items-center justify-between">
                  <span class="text-[11px] font-extrabold uppercase tracking-wider text-[#3E5247]">Native Vibe • Casual</span>
                  <button type="button" data-speak-text="${_engEsc(nat.casual || '')}" onclick="speakEnglishFromEl(this)" class="inline-flex items-center gap-1 text-[11px] font-semibold text-[#3E5247] cursor-pointer"><i data-lucide="volume-2" class="w-3 h-3"></i><span>Listen</span></button>
                </div>
                <p class="text-[#352116] leading-relaxed">${_engEsc(nat.casual || '')}</p>
              </div>
              <div class="bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-xl p-2.5 border border-[#BABDB2] dark:border-white/10 text-xs space-y-1">
                <div class="flex items-center justify-between">
                  <span class="text-[11px] font-extrabold uppercase tracking-wider text-[#352116]">Native Vibe • Polite</span>
                  <button type="button" data-speak-text="${_engEsc(nat.polite || '')}" onclick="speakEnglishFromEl(this)" class="inline-flex items-center gap-1 text-[11px] font-semibold text-[#3E5247] cursor-pointer"><i data-lucide="volume-2" class="w-3 h-3"></i><span>Listen</span></button>
                </div>
                <p class="text-[#352116] leading-relaxed">${_engEsc(nat.polite || '')}</p>
              </div>
            </div>
          ` : ''}
        </div>
      </details>
    </div>
  `;

  box.classList.remove('hidden');
  if (window.lucide) lucide.createIcons({ root: box });
}

function replyToFollowUpQuestion() {
  const q = engState.lastAssessment?.follow_up_question;
  if (!q) return;
  engState.activeFollowUpQuestion = q;
  const banner = document.getElementById('engFollowUpBanner');
  const txt = document.getElementById('engFollowUpBannerText');
  if (txt) txt.textContent = q;
  if (banner) banner.classList.remove('hidden');
  startEnglishRecording();
}

async function saveAssessmentAsSession() {
  const r = engState.lastAssessment;
  if (!r) return;
  const sc = r.scores || {};
  const durSec = Number(r._durationSec || 0);
  const durStr = durSec > 0 ? `${Math.floor(durSec / 60)}m ${durSec % 60}s` : '';
  const correctionsText = (r.corrections || []).slice(0, 3).map((c, idx) => `${idx + 1}) Say '${c.fixed}' instead of '${c.original}'.`).join(' ');
  const payload = {
    date: typeof window.getLocalTodayIso === 'function' ? window.getLocalTodayIso() : new Date().toLocaleDateString('en-CA'),
    topic: r._topic || 'Daily Speaking Practice',
    duration: durStr,
    scores: {
      pronunciation: Number(sc.pronunciation || 6),
      vocabulary: Number(sc.vocabulary || 6),
      grammar: Number(sc.grammar || 6),
      fluency: Number(sc.fluency || 6),
    },
    feedback: r.feedback || r.transcript || '',
    highlights: r.highlights || r.native_alternatives?.casual || '',
    improvements: r.improvements || correctionsText,
    audio_url: (r.drive && r.drive.url) ? r.drive.url : '',
  };

  try {
    const res = await _engApi('/api/english/sessions', { method: 'POST', body: JSON.stringify(payload) });
    engState.sessions = res.data.sessions || [];
    engState.vocabulary = res.data.vocabulary || [];
    renderEnglishAll();
    _engToast('Saved to Speaking Sessions!');
  } catch (err) {
    _engToast(err.message, 'error');
  }
}


async function saveUnclearWordByIndex(idx) {
  const unclear = Array.isArray(engState.lastAssessment?.unclear_words) ? engState.lastAssessment.unclear_words : [];
  const u = unclear[idx];
  if (!u || !u.word) return;
  const exists = (engState.vocabulary || []).some(v => (v.word || '').trim().toLowerCase() === u.word.trim().toLowerCase());
  if (exists) {
    _engToast(`"${u.word}" is already in your Flashcards!`);
    return;
  }
  try {
    const res = await _engApi('/api/english/vocab', {
      method: 'POST',
      body: JSON.stringify({
        word: u.word.trim(),
        phonetic: (u.ipa || '').trim(),
        meaning: (u.tip || 'Pronunciation practice').trim(),
        example: '',
        context: 'Unclear pronunciation',
        status: 'new',
      }),
    });
    engState.vocabulary = res.data?.vocabulary || engState.vocabulary;
    renderEnglishVocabulary();
    _rebuildEnglishFlashcardOrder();
    renderEnglishFlashcards();
    renderEnglishOverview();
    _engToast(`Saved "${u.word}" to Flashcards!`);
  } catch (err) {
    _engToast(err.message, 'error');
  }
}

async function saveAllUnclearWordsToFlashcards() {
  const unclear = Array.isArray(engState.lastAssessment?.unclear_words) ? engState.lastAssessment.unclear_words : [];
  if (!unclear.length) return;
  const existingSet = new Set((engState.vocabulary || []).map(v => (v.word || '').trim().toLowerCase()));
  let saved = 0;
  for (const u of unclear) {
    const w = (u.word || '').trim();
    if (!w || existingSet.has(w.toLowerCase())) continue;
    try {
      const res = await _engApi('/api/english/vocab', {
        method: 'POST',
        body: JSON.stringify({
          word: w,
          phonetic: (u.ipa || '').trim(),
          meaning: (u.tip || 'Pronunciation practice').trim(),
          example: '',
          context: 'Unclear pronunciation',
          status: 'new',
        }),
      });
      engState.vocabulary = res.data?.vocabulary || engState.vocabulary;
      existingSet.add(w.toLowerCase());
      saved++;
    } catch (_) {}
  }
  renderEnglishVocabulary();
  _rebuildEnglishFlashcardOrder();
  renderEnglishFlashcards();
  renderEnglishOverview();
  _engToast(saved > 0 ? `Saved ${saved} word(s) to Flashcards!` : 'All unclear words are already in Flashcards!');
}

let _sm2Queue = [];
let _sm2Idx = 0;

function closeSm2ReviewCard() {
  document.getElementById('engSm2ReviewCard')?.remove();
  setEnglishFlashcardFilter('all');
}

function _renderSm2Card() {
  const host = document.getElementById('engSm2ReviewCard');
  if (!host) return;
  const counter = document.getElementById('engFcCounter');
  if (!_sm2Queue.length || _sm2Idx >= _sm2Queue.length) {
    if (counter) counter.textContent = `${_sm2Queue.length} / ${_sm2Queue.length}`;
    host.innerHTML = `
      <div class="flex items-center justify-between gap-2">
        <span class="text-xs font-semibold text-[#3E5247] dark:text-[#86B09A]">All due SM-2 flashcards reviewed!</span>
        <button type="button" onclick="closeSm2ReviewCard()" class="text-xs font-semibold text-[#6F7C6B] hover:text-[#352116] dark:text-zinc-400 dark:hover:text-zinc-100 cursor-pointer">Close</button>
      </div>
    `;
    return;
  }
  if (counter) counter.textContent = `${_sm2Idx + 1} / ${_sm2Queue.length}`;
  const card = _sm2Queue[_sm2Idx];
  const cardIdAttr = _engEsc(String(card.id || ''));
  host.innerHTML = `
    <div class="flex items-center justify-between gap-2">
      <span class="text-[11px] font-semibold text-[#6F7C6B] dark:text-zinc-400 tabular-nums">Card ${_sm2Idx + 1} / ${_sm2Queue.length}</span>
      <button type="button" onclick="closeSm2ReviewCard()" class="text-xs font-semibold text-[#6F7C6B] hover:text-[#352116] dark:text-zinc-400 dark:hover:text-zinc-100 cursor-pointer">Close</button>
    </div>
    <div class="py-2 text-center space-y-1">
      <div class="text-lg font-bold text-[#352116] dark:text-zinc-100">${_engEsc(card.word || '')}</div>
      ${card.phonetic ? `<div class="text-xs font-mono text-[#6F7C6B] dark:text-zinc-400">${_engEsc(card.phonetic)}</div>` : ''}
      <div id="engSm2Meaning" class="hidden text-xs text-[#3E5247] dark:text-[#98C2AC] pt-1">${_engEsc(card.meaning || '')}${card.example ? ` — <i class="opacity-80">${_engEsc(card.example)}</i>` : ''}</div>
      <button type="button" onclick="document.getElementById('engSm2Meaning')?.classList.remove('hidden')" class="mt-1 px-2.5 py-1 rounded-lg bg-[#F4F3EF] dark:bg-zinc-800 text-[#352116] dark:text-zinc-100 text-[11px] font-semibold cursor-pointer">Show Meaning</button>
    </div>
    <div class="grid grid-cols-4 gap-1.5 pt-1">
      <button type="button" data-sm2-id="${cardIdAttr}" onclick="submitSm2Review(this.getAttribute('data-sm2-id'), 1)" class="py-1.5 rounded-xl bg-[#FCEEED] dark:bg-[#C25E3A]/20 text-[#C25E3A] dark:text-[#F09A7A] text-xs font-semibold cursor-pointer">Again</button>
      <button type="button" data-sm2-id="${cardIdAttr}" onclick="submitSm2Review(this.getAttribute('data-sm2-id'), 2)" class="py-1.5 rounded-xl bg-[#FCF5E6] dark:bg-[#B07D35]/20 text-[#9E5B13] dark:text-[#E7C27D] text-xs font-semibold cursor-pointer">Hard</button>
      <button type="button" data-sm2-id="${cardIdAttr}" onclick="submitSm2Review(this.getAttribute('data-sm2-id'), 4)" class="py-1.5 rounded-xl bg-[#EEF1ED] dark:bg-[#526F5D]/25 text-[#3E5247] dark:text-[#9EC7B1] text-xs font-semibold cursor-pointer">Good</button>
      <button type="button" data-sm2-id="${cardIdAttr}" onclick="submitSm2Review(this.getAttribute('data-sm2-id'), 5)" class="py-1.5 rounded-xl bg-[#3E5247] dark:bg-[#526F5D] text-white text-xs font-semibold cursor-pointer">Easy</button>
    </div>
  `;
}

async function _loadSm2IntoFlashcards() {
  const fcContainer = document.getElementById('engFlashcardContainer');
  const fcActions = document.getElementById('engFlashcardActions');
  const counter = document.getElementById('engFcCounter');
  if (!fcContainer) return;
  let host = document.getElementById('engSm2ReviewCard');
  if (!host) {
    host = document.createElement('div');
    host.id = 'engSm2ReviewCard';
    host.className = 'bg-[#FFF9F6] dark:bg-[#1B1E1C] rounded-2xl border border-[#BABDB2] dark:border-white/10 p-5 space-y-3 shadow-2xs';
    fcContainer.insertAdjacentElement('afterend', host);
  }
  fcContainer.classList.add('hidden');
  if (fcActions) fcActions.classList.add('hidden');
  host.classList.remove('hidden');
  host.innerHTML = '<div class="text-xs text-[#6F7C6B] py-6 text-center">Loading due flashcards...</div>';
  try {
    const res = await fetch('/api/english/vocab/due');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    _sm2Queue = Array.isArray(data.items || data.vocabulary) ? (data.items || data.vocabulary) : [];
    _sm2Idx = 0;
    if (counter) counter.textContent = `${_sm2Queue.length ? 1 : 0} / ${_sm2Queue.length}`;
    _renderSm2Card();
  } catch (e) {
    host.innerHTML = `<div class="text-xs text-[#C25E3A] py-4 text-center">Could not load SM-2 due list: ${_engEsc(e.message)}</div>`;
  }
}

async function openEnglishSm2Review() {
  switchEnglishSubTab('flashcards');
  setEnglishFlashcardFilter('due');
}

async function submitSm2Review(vocabId, quality) {
  try {
    const res = await fetch(`/api/english/vocab/${encodeURIComponent(String(vocabId))}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ quality }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    _sm2Idx += 1;
    const dueBtn = document.getElementById('engSm2ReviewBtn');
    const remaining = Math.max(0, _sm2Queue.length - _sm2Idx);
    if (dueBtn) {
      dueBtn.innerHTML = `<i data-lucide="layers" class="w-3.5 h-3.5"></i><span>${remaining > 0 ? `Review due (${remaining})` : 'Review due (SM-2)'}</span>`;
      if (window.lucide) lucide.createIcons({ root: dueBtn });
    }
    _renderSm2Card();
  } catch (e) {
    _engToast(`Review failed: ${e.message}`, 'error');
  }
}
