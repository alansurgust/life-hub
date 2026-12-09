// Health Sync 4-Card Analytics & Daily Score (Mi Band / Garmin / Apple Health)
(function () {
  let _setupLoaded = false;
  let _healthHistory = [];
  let _analytics = null;
  let _todayDate = '';
  let _hrChartInstance = null;
  let _stepsChartInstance = null;
  let _sleepChartInstance = null;
  let _calChartInstance = null;

  const _periods = {
    steps: 'week',
    sleep: 'week',
    calories: 'week',
  };

  function parseTimeToNocturnalOffsetMin(hhmm) {
    if (!hhmm || !hhmm.includes(':')) return null;
    const parts = hhmm.split(':');
    const h = parseInt(parts[0], 10);
    const m = parseInt(parts[1], 10);
    if (isNaN(h) || isNaN(m)) return null;
    let total = h * 60 + m;
    if (total < 12 * 60) total += 24 * 60;
    return total - 21 * 60;
  }

  function formatSleepHoursShort(mins) {
    const m = Math.round(Number(mins || 0));
    if (m <= 0) return '0m';
    const h = Math.floor(m / 60);
    const rem = m % 60;
    if (h === 0) return `${rem}m`;
    return rem > 0 ? `${h}h ${rem}m` : `${h}h`;
  }

  function resolveEnglishSleepLabel(row) {
    if (!row) return '--';
    if (row.sleep_label_en && row.sleep_label_en !== '--') return row.sleep_label_en;
    const mins = Number(row.sleep_minutes || 0);
    if (mins > 0) return formatSleepHoursShort(mins);
    if (row.sleep_label && row.sleep_label !== '--') {
      return String(row.sleep_label).replace(/(\d+)g/g, '$1h').replace(/(\d+)p/g, '$1m');
    }
    return '--';
  }

  function resolveEnglishScoreLabel(sc) {
    if (!sc) return '--';
    if (sc.label_en) return sc.label_en;
    const map = {
      'Xuất sắc': 'Excellent',
      'Tốt': 'Good',
      'Khá': 'Fair',
      'Cần cải thiện': 'Needs Work',
    };
    return map[sc.label] || sc.label || '--';
  }

  function formatPeriodDelta(avgVal, prevAvgVal, unit, isSleep) {
    const cur = isSleep ? formatSleepHoursShort(avgVal) : `${Math.round(avgVal).toLocaleString('en-US')}${unit}`;
    if (!avgVal) return 'No data for this period';
    if (prevAvgVal > 0) {
      const pct = Math.round(((avgVal - prevAvgVal) / prevAvgVal) * 100);
      const sign = pct > 0 ? '+' : '';
      return `Avg: ${cur} (${sign}${pct}% vs prev)`;
    }
    return `Avg: ${cur}`;
  }

  function renderPeriodBarChart(canvasId, existingInst, seriesObj, colorHex, unitLabel, isSleep) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || typeof Chart === 'undefined' || !seriesObj) return existingInst;
    if (existingInst) existingInst.destroy();

    const labels = seriesObj.labels || [];
    const values = isSleep
      ? (seriesObj.values || []).map((v) => Math.round((Number(v || 0) / 60) * 100) / 100)
      : (seriesObj.values || []);

    return new Chart(canvas.getContext('2d'), {
      type: 'bar',
      data: {
        labels,
        datasets: [
          {
            data: values,
            backgroundColor: values.map((v) => (v > 0 ? colorHex : 'rgba(186, 189, 178, 0.28)')),
            borderRadius: 6,
            borderSkipped: false,
            maxBarThickness: 26,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const raw = ctx.parsed.y || 0;
                if (isSleep) {
                  const mins = Math.round(raw * 60);
                  return formatSleepHoursShort(mins);
                }
                return `${Math.round(raw).toLocaleString('en-US')} ${unitLabel}`;
              },
            },
          },
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: { maxTicksLimit: 12, font: { size: 10 }, color: '#6F7C6B' },
          },
          y: {
            beginAtZero: true,
            grid: { color: 'rgba(186, 189, 178, 0.35)' },
            ticks: {
              font: { size: 10 },
              color: '#6F7C6B',
              callback: (v) => (isSleep ? `${v}h` : v >= 1000 ? `${(v / 1000).toFixed(1)}k` : v),
            },
          },
        },
      },
    });
  }

  function renderSleepScheduleChart() {
    const canvas = document.getElementById('healthSleepChart');
    if (!canvas || typeof Chart === 'undefined') return;
    if (_sleepChartInstance) _sleepChartInstance.destroy();

    const sched = (_analytics && Array.isArray(_analytics.sleep_schedule)) ? _analytics.sleep_schedule : [];
    const cmpEl = document.getElementById('healthSleepCompare');
    if (cmpEl) {
      cmpEl.textContent = sched.length
        ? `Bedtime & Wake Time (${sched.length} days)`
        : 'No sleep schedule data';
    }

    const fmtRelHour = (val) => {
      if (val === null || val === undefined) return '--';
      let h = Number(val);
      if (h < 0) h += 24;
      const hh = Math.floor(h) % 24;
      const mm = Math.round((h - Math.floor(h)) * 60);
      return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;
    };

    _sleepChartInstance = new Chart(canvas.getContext('2d'), {
      type: 'line',
      data: {
        labels: sched.map((s) => s.label),
        datasets: [
          {
            label: 'Bedtime',
            data: sched.map((s) => s.bed_rel),
            borderColor: '#3E5247',
            backgroundColor: '#3E5247',
            tension: 0.28,
            pointRadius: 4,
            spanGaps: true,
          },
          {
            label: 'Wake Time',
            data: sched.map((s) => s.wake_hour),
            borderColor: '#D05D0A',
            backgroundColor: '#D05D0A',
            tension: 0.28,
            pointRadius: 4,
            spanGaps: true,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            display: true,
            labels: { boxWidth: 10, font: { size: 10 }, color: '#352116' },
          },
          tooltip: {
            callbacks: {
              label: (ctx) => `${ctx.dataset.label}: ${fmtRelHour(ctx.parsed.y)}`,
            },
          },
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: { font: { size: 10 }, color: '#6F7C6B' },
          },
          y: {
            grid: { color: 'rgba(186, 189, 178, 0.35)' },
            ticks: {
              font: { size: 10 },
              color: '#6F7C6B',
              callback: (v) => fmtRelHour(v),
            },
          },
        },
      },
    });
  }

  function renderPeriodChart(metric) {
    if (!_analytics) return;
    const p = _periods[metric] || 'week';

    if (metric === 'steps' && _analytics.steps) {
      const sObj = _analytics.steps[p];
      _stepsChartInstance = renderPeriodBarChart('healthStepsChart', _stepsChartInstance, sObj, '#3E5247', 'steps', false);
      const cmp = document.getElementById('healthStepsCompare');
      if (cmp && sObj) cmp.textContent = formatPeriodDelta(sObj.avg, sObj.prev_avg, ' steps', false);
    } else if (metric === 'sleep') {
      if (p === 'schedule') {
        renderSleepScheduleChart();
      } else if (_analytics.sleep_minutes) {
        const sObj = _analytics.sleep_minutes[p];
        _sleepChartInstance = renderPeriodBarChart('healthSleepChart', _sleepChartInstance, sObj, '#3E5247', 'hrs', true);
        const cmp = document.getElementById('healthSleepCompare');
        if (cmp && sObj) cmp.textContent = formatPeriodDelta(sObj.avg, sObj.prev_avg, '', true);
      }
    } else if (metric === 'calories' && _analytics.active_calories) {
      const sObj = _analytics.active_calories[p];
      _calChartInstance = renderPeriodBarChart('healthCaloriesChart', _calChartInstance, sObj, '#D05D0A', 'kcal', false);
      const cmp = document.getElementById('healthCaloriesCompare');
      if (cmp && sObj) cmp.textContent = formatPeriodDelta(sObj.avg, sObj.prev_avg, ' kcal', false);
    }
  }

  window.setHealthCardPeriod = function (metric, period) {
    _periods[metric] = period;
    const activeBg = metric === 'calories' ? 'bg-[#D05D0A]' : 'bg-[#3E5247]';
    document.querySelectorAll(`.health-pbtn-${metric}`).forEach((btn) => {
      const isAct = btn.getAttribute('data-period') === period;
      btn.className = isAct
        ? `health-pbtn-${metric} px-2.5 py-1 rounded-lg ${activeBg} text-[#FFF9F6] cursor-pointer`
        : `health-pbtn-${metric} px-2.5 py-1 rounded-lg text-[#6F7C6B] hover:text-[#352116] cursor-pointer`;
    });
    renderPeriodChart(metric);
  };

  function renderHrChart(target) {
    const boxEl = document.getElementById('dashHealthHrChartBox');
    const rangeEl = document.getElementById('dashHealthHrRangeBadge');
    const pillEl = document.getElementById('dashHealthHrRangePill');
    const minEl = document.getElementById('dashHealthHrMin');
    const maxEl = document.getElementById('dashHealthHrMax');
    const canvas = document.getElementById('dashHealthHrChart');
    if (!canvas) return;

    const pts = (target && Array.isArray(target.hr_points)) ? target.hr_points : [];
    if (!pts.length || typeof Chart === 'undefined') {
      if (_hrChartInstance) {
        _hrChartInstance.destroy();
        _hrChartInstance = null;
      }
      if (rangeEl) rangeEl.textContent = 'No detailed heart rate data';
      if (pillEl) pillEl.textContent = '--';
      if (minEl) minEl.textContent = '--';
      if (maxEl) maxEl.textContent = '--';
      if (boxEl) boxEl.classList.add('opacity-50');
      return;
    }

    if (boxEl) boxEl.classList.remove('opacity-50');
    const minHr = target.min_hr || Math.min(...pts.map((p) => p.min || p.bpm));
    const maxHr = target.max_hr || Math.max(...pts.map((p) => p.max || p.bpm));
    const avgHr = target.avg_hr || Math.round(pts.reduce((a, b) => a + b.bpm, 0) / pts.length);
    if (rangeEl) rangeEl.textContent = `Hourly (${pts.length} pts) • Avg ${avgHr} bpm`;
    if (pillEl) pillEl.textContent = `${minHr}–${maxHr} bpm`;
    if (minEl) minEl.textContent = `${minHr} bpm`;
    if (maxEl) maxEl.textContent = `${maxHr} bpm`;

    const labels = pts.map((p) => p.t);
    const rangeData = pts.map((p) => [p.min != null ? p.min : p.bpm, p.max != null ? p.max : p.bpm]);

    if (_hrChartInstance) _hrChartInstance.destroy();

    _hrChartInstance = new Chart(canvas.getContext('2d'), {
      type: 'bar',
      data: {
        labels,
        datasets: [
          {
            label: 'Heart Rate Range (bpm)',
            data: rangeData,
            backgroundColor: '#D05D0A',
            borderRadius: 6,
            borderSkipped: false,
            minBarLength: 5,
            barPercentage: 0.5,
            categoryPercentage: 0.85,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const p = pts[ctx.dataIndex];
                if (!p) return '';
                const lo = p.min != null ? p.min : p.bpm;
                const hi = p.max != null ? p.max : p.bpm;
                return lo === hi ? `${lo} bpm` : `${lo} – ${hi} bpm (Avg: ${p.bpm} bpm)`;
              },
            },
          },
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: { maxTicksLimit: 12, font: { size: 10 }, color: '#6F7C6B' },
          },
          y: {
            beginAtZero: false,
            suggestedMin: 45,
            grid: { color: 'rgba(186, 189, 178, 0.35)' },
            ticks: { font: { size: 10 }, color: '#6F7C6B' },
          },
        },
      },
    });
  }

  function renderDailyScore(target) {
    const totEl = document.getElementById('healthScoreTotal');
    const lblEl = document.getElementById('healthScoreLabel');
    const stEl = document.getElementById('healthScoreSteps');
    const slEl = document.getElementById('healthScoreSleep');
    const hrEl = document.getElementById('healthScoreHr');
    const calEl = document.getElementById('healthScoreCal');

    const sc = target && target.daily_score ? target.daily_score : null;
    if (!sc) {
      if (totEl) totEl.textContent = '--';
      if (lblEl) lblEl.textContent = '--';
      if (stEl) stEl.textContent = '--/35';
      if (slEl) slEl.textContent = '--/35';
      if (hrEl) hrEl.textContent = '--/15';
      if (calEl) calEl.textContent = '--/15';
      return;
    }

    const bd = sc.breakdown || {};
    if (totEl) totEl.textContent = sc.total;
    if (lblEl) lblEl.textContent = resolveEnglishScoreLabel(sc);
    if (stEl) stEl.textContent = `${bd.steps || 0}/35`;
    if (slEl) slEl.textContent = `${bd.sleep || 0}/35`;
    if (hrEl) hrEl.textContent = `${bd.hr || 0}/15`;
    if (calEl) calEl.textContent = `${bd.calories || 0}/15`;
  }

  function renderDayTarget(target) {
    const stepsEl = document.getElementById('dashHealthSteps');
    if (!stepsEl) return;

    const stepsPctEl = document.getElementById('dashHealthStepsPct');
    const barEl = document.getElementById('dashHealthStepsBar');
    const sleepEl = document.getElementById('dashHealthSleep');
    const sleepBadgeEl = document.getElementById('dashHealthSleepBadge');
    const sleepWinEl = document.getElementById('dashHealthSleepWindow');
    const sleepSpanEl = document.getElementById('dashHealthSleepSpan');
    const sleepBedDotEl = document.getElementById('dashHealthSleepBedDot');
    const sleepWakeDotEl = document.getElementById('dashHealthSleepWakeDot');
    const sleepStagesEl = document.getElementById('healthSleepStagesBox');
    const hrEl = document.getElementById('dashHealthHr');
    const kcalEl = document.getElementById('dashHealthKcal');
    const kcalPctEl = document.getElementById('dashHealthKcalPct');
    const kcalBarEl = document.getElementById('dashHealthKcalBar');
    const badgeEl = document.getElementById('dashHealthSyncBadge');

    renderDailyScore(target);

    if (!target) {
      if (badgeEl) badgeEl.textContent = 'Not synced';
      stepsEl.textContent = '--';
      if (stepsPctEl) stepsPctEl.textContent = '--';
      if (barEl) barEl.style.width = '0%';
      if (sleepEl) sleepEl.textContent = '--';
      if (sleepBadgeEl) sleepBadgeEl.textContent = '--';
      if (sleepWinEl) sleepWinEl.textContent = 'Bedtime → Wake: --';
      if (sleepSpanEl) { sleepSpanEl.style.left = '0%'; sleepSpanEl.style.width = '0%'; }
      if (sleepBedDotEl) sleepBedDotEl.classList.add('hidden');
      if (sleepWakeDotEl) sleepWakeDotEl.classList.add('hidden');
      if (sleepStagesEl) sleepStagesEl.textContent = '';
      if (hrEl) hrEl.textContent = '--';
      if (kcalEl) kcalEl.textContent = '--';
      if (kcalPctEl) kcalPctEl.textContent = '--';
      if (kcalBarEl) kcalBarEl.style.width = '0%';
      renderHrChart(null);
      return;
    }

    const steps = Number(target.steps || 0);
    const stepsPct = Math.round((steps / 10000) * 100);
    stepsEl.textContent = steps > 0 ? steps.toLocaleString('en-US') : '--';
    if (stepsPctEl) stepsPctEl.textContent = steps > 0 ? `${stepsPct}%` : '--';
    if (barEl) barEl.style.width = `${Math.min(100, stepsPct)}%`;

    const sleepMins = Number(target.sleep_minutes || 0);
    if (sleepEl) sleepEl.textContent = resolveEnglishSleepLabel(target);
    if (sleepBadgeEl) {
      if (sleepMins >= 420) {
        sleepBadgeEl.textContent = 'Goal ≥ 7h';
        sleepBadgeEl.className = 'text-xs font-bold px-2.5 py-0.5 rounded-full bg-[#EEF1ED] text-[#3E5247] tabular-nums';
      } else if (sleepMins > 0) {
        sleepBadgeEl.textContent = 'Under 7h';
        sleepBadgeEl.className = 'text-xs font-bold px-2.5 py-0.5 rounded-full bg-[#FCF0E3] text-[#D05D0A] tabular-nums';
      } else {
        sleepBadgeEl.textContent = '--';
      }
    }

    const bt = target.bed_time || '';
    const wt = target.wake_time || '';
    if (sleepWinEl) sleepWinEl.textContent = (bt || wt) ? `Bedtime ${bt || '--'} → Wake ${wt || '--'}` : 'No bedtime/wake data';

    const TRACK_TOTAL = 720;
    const bedOff = parseTimeToNocturnalOffsetMin(bt);
    const wakeOff = parseTimeToNocturnalOffsetMin(wt);
    if (sleepSpanEl) {
      if (bedOff !== null && wakeOff !== null && wakeOff > bedOff) {
        const leftPct = Math.max(0, Math.min(100, (bedOff / TRACK_TOTAL) * 100));
        const rightPct = Math.max(0, Math.min(100, (wakeOff / TRACK_TOTAL) * 100));
        sleepSpanEl.style.left = `${leftPct}%`;
        sleepSpanEl.style.width = `${Math.max(4, rightPct - leftPct)}%`;
        if (sleepBedDotEl) { sleepBedDotEl.style.left = `calc(${leftPct}% - 4px)`; sleepBedDotEl.classList.remove('hidden'); }
        if (sleepWakeDotEl) { sleepWakeDotEl.style.left = `calc(${rightPct}% - 4px)`; sleepWakeDotEl.classList.remove('hidden'); }
      } else {
        sleepSpanEl.style.left = '0%';
        sleepSpanEl.style.width = `${Math.min(100, Math.round((sleepMins / 480) * 100))}%`;
        if (sleepBedDotEl) sleepBedDotEl.classList.add('hidden');
        if (sleepWakeDotEl) sleepWakeDotEl.classList.add('hidden');
      }
    }

    if (sleepStagesEl) {
      const st = target.sleep_stages_obj || {};
      const hasStages = (st.deep || 0) + (st.light || 0) + (st.rem || 0) > 0;
      if (hasStages) {
        sleepStagesEl.textContent = `Stages: Deep ${st.deep || 0}m • Light ${st.light || 0}m • REM ${st.rem || 0}m • Awake ${st.awake || 0}m`;
      } else if (sleepMins > 0) {
        sleepStagesEl.textContent = 'Sleep stages: Mi Fitness syncs In Bed only to Apple Health.';
      } else {
        sleepStagesEl.textContent = '';
      }
    }

    const rhr = Number(target.resting_hr || target.avg_hr || 0);
    if (hrEl) hrEl.textContent = rhr > 0 ? `${rhr} bpm` : '--';

    const kcal = Math.round(Number(target.active_calories || 0));
    const kcalPct = Math.round((kcal / 500) * 100);
    if (kcalEl) kcalEl.textContent = kcal > 0 ? `${kcal.toLocaleString('en-US')} kcal` : '--';
    if (kcalPctEl) kcalPctEl.textContent = kcal > 0 ? `${kcalPct}%` : '--';
    if (kcalBarEl) kcalBarEl.style.width = `${Math.min(100, kcalPct)}%`;

    if (badgeEl) badgeEl.textContent = target.date === _todayDate ? 'Today' : `Date ${target.date || ''}`;

    renderHrChart(target);
  }

  window.renderSelectedHealthDay = function () {
    const sel = document.getElementById('dashHealthDateSelect');
    if (!sel || !_healthHistory.length) return;
    const chosen = _healthHistory.find((h) => h.date === sel.value) || _healthHistory[0];
    renderDayTarget(chosen);
  };

  window.loadHealthSummary = async function () {
    const stepsEl = document.getElementById('dashHealthSteps');
    if (!stepsEl) return;

    const selEl = document.getElementById('dashHealthDateSelect');
    try {
      const res = await fetch('/api/health-metrics/summary?days=365');
      if (!res.ok) return;
      const data = await res.json();

      _healthHistory = Array.isArray(data.history) ? data.history : [];
      _analytics = data.analytics || null;
      _todayDate = data.today_date || '';

      if (selEl) {
        if (_healthHistory.length > 0) {
          selEl.innerHTML = _healthHistory
            .map((h) => `<option value="${h.date}">${h.date === _todayDate ? `${h.date} (Today)` : h.date}</option>`)
            .join('');
          selEl.classList.remove('hidden');
        } else {
          selEl.classList.add('hidden');
        }
      }

      const target = data.today || data.latest;
      renderDayTarget(target);
      renderPeriodChart('steps');
      renderPeriodChart('sleep');
      renderPeriodChart('calories');

      const tbody = document.getElementById('healthHistoryTableBody');
      if (tbody) {
        if (!_healthHistory.length) {
          tbody.innerHTML = '<tr><td colspan="6" class="py-3 text-[#9BA59D]">No data available.</td></tr>';
        } else {
          tbody.innerHTML = _healthHistory
            .map((h) => {
              const s = Number(h.steps || 0) > 0 ? Number(h.steps).toLocaleString('en-US') : '--';
              const win = (h.bed_time || h.wake_time) ? ` (${h.bed_time || '--'}→${h.wake_time || '--'})` : '';
              const slLabel = resolveEnglishSleepLabel(h);
              const sl = slLabel !== '--' ? `${slLabel}${win}` : '--';
              const hrMain = Number(h.resting_hr || h.avg_hr || 0);
              const hrRange = (h.min_hr && h.max_hr) ? ` (${h.min_hr}–${h.max_hr})` : '';
              const hrTxt = hrMain > 0 ? `${hrMain} bpm${hrRange}` : '--';
              const cal = Math.round(Number(h.active_calories || 0));
              const calTxt = cal > 0 ? `${cal.toLocaleString('en-US')} kcal` : '--';
              const sc = h.daily_score ? `${h.daily_score.total}/100` : '--';
              return `
                <tr class="hover:bg-[#FFF0E9]/60 cursor-pointer" onclick="const sel=document.getElementById('dashHealthDateSelect'); if(sel){sel.value='${h.date}'; renderSelectedHealthDay();}">
                  <td class="py-2 pr-3 font-bold">${h.date || '--'}</td>
                  <td class="py-2 pr-3 font-extrabold text-[#3E5247]">${sc}</td>
                  <td class="py-2 pr-3">${s}</td>
                  <td class="py-2 pr-3">${sl}</td>
                  <td class="py-2 pr-3">${hrTxt}</td>
                  <td class="py-2">${calTxt}</td>
                </tr>
              `;
            })
            .join('');
        }
      }
    } catch (e) {
      console.error('loadHealthSummary error:', e);
    } finally {
      if (window.lucide) {
        const sec = document.getElementById('section-health');
        if (sec) lucide.createIcons({ root: sec });
      }
    }
  };

  window.toggleHealthSetupGuide = async function () {
    const panel = document.getElementById('dashHealthSetupPanel');
    if (!panel) return;
    panel.classList.toggle('hidden');
    if (!panel.classList.contains('hidden') && !_setupLoaded) {
      try {
        const res = await fetch('/api/health-metrics/setup');
        if (!res.ok) return;
        const data = await res.json();
        const urlEl = document.getElementById('dashHealthWebhookUrl');
        if (urlEl && data.webhook_url) {
          urlEl.value = data.webhook_url;
          _setupLoaded = true;
        }
      } catch (e) {
        console.error('toggleHealthSetupGuide error:', e);
      }
    }
  };

  window.copyHealthWebhookUrl = async function () {
    const urlEl = document.getElementById('dashHealthWebhookUrl');
    if (!urlEl || !urlEl.value) return;
    try {
      await navigator.clipboard.writeText(urlEl.value);
      if (typeof showToast === 'function') showToast('Copied Health Webhook URL!', 'success');
    } catch (_) {
      urlEl.select();
      document.execCommand('copy');
    }
  };

  document.addEventListener('DOMContentLoaded', () => {
    window.loadHealthSummary();
  });
})();
