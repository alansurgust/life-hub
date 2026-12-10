// Health Sync 4-Card Analytics (Mi Fitness Style W/M/Y), 700 kcal Goal & Saved AI Doctor Reviews
(function () {
  let _setupLoaded = false;
  let _healthHistory = [];
  let _allDaysLite = [];
  let _analytics = null;
  let _todayDate = '';
  let _selectedDate = '';
  let _caloriesGoal = 700;
  let _hrChartInstance = null;
  let _stepsChartInstance = null;
  let _sleepChartInstance = null;
  let _calChartInstance = null;

  const _periods = {
    steps: 'week',
    sleep: 'week',
    calories: 'week',
  };

  const _offsets = {
    steps: 0,
    sleep: 0,
    calories: 0,
  };

  const MONTHS_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const DAYS_MON_FIRST = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

  function parseIsoDate(iso) {
    const parts = String(iso || '').split('-');
    if (parts.length !== 3) return new Date();
    return new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
  }

  function toIsoDate(dt) {
    const y = dt.getFullYear();
    const m = String(dt.getMonth() + 1).padStart(2, '0');
    const d = String(dt.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }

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
    if (m <= 0) return '0h';
    const h = Math.floor(m / 60);
    const rem = m % 60;
    return rem > 0 ? `${h}h ${rem}m` : `${h}h`;
  }

  function resolveEnglishSleepLabel(row) {
    if (!row) return '--';
    if (row.sleep_label_en) return row.sleep_label_en;
    const mins = Number(row.sleep_minutes || 0);
    return mins > 0 ? formatSleepHoursShort(mins) : '--';
  }

  function resolveEnglishScoreLabel(sc) {
    if (!sc) return '--';
    if (sc.label_en) return sc.label_en;
    const map = { 'Xuất sắc': 'Excellent', 'Tốt': 'Good', 'Khá': 'Fair', 'Cần cải thiện': 'Needs Work' };
    return map[sc.label] || sc.label || '--';
  }

  function buildCalendarPeriodData(metricKey, period, offsetSteps) {
    const byDate = {};
    _allDaysLite.forEach((d) => {
      if (d && d.date) byDate[d.date] = d;
    });

    const anchorIso = _selectedDate || _todayDate || (_healthHistory[0] && _healthHistory[0].date) || toIsoDate(new Date());
    const anchor = parseIsoDate(anchorIso);
    const fieldName = metricKey === 'sleep' ? 'sleep_minutes' : (metricKey === 'calories' ? 'active_calories' : 'steps');

    const labels = [];
    const values = [];
    let periodLabel = '--';
    let hasHourly = false;

    if (period === 'day') {
      const targetDt = new Date(anchor);
      targetDt.setDate(anchor.getDate() + offsetSteps);
      const iso = toIsoDate(targetDt);
      periodLabel = `${targetDt.getDate()} ${MONTHS_SHORT[targetDt.getMonth()]} ${targetDt.getFullYear()}`;
      const rec = byDate[iso] || _healthHistory.find((r) => r.date === iso) || {};
      const rawSeries = metricKey === 'calories'
        ? (rec.calories_series || rec.calories_points || [])
        : (rec.steps_series || rec.steps_points || []);
      const hourMap = {};
      if (Array.isArray(rawSeries)) {
        rawSeries.forEach((pt) => {
          const h = pt && pt.hour !== undefined ? Number(pt.hour) : parseInt(String((pt && pt.time) || '').split(':')[0], 10);
          const v = pt && pt.value !== undefined ? Number(pt.value) : 0;
          if (!isNaN(h) && h >= 0 && h <= 23 && v > 0) hourMap[h] = v;
        });
      }
      for (let h = 0; h < 24; h++) {
        labels.push(String(h).padStart(2, '0'));
        values.push(hourMap[h] || 0);
      }
      const seriesSum = values.reduce((a, b) => a + b, 0);
      const activeHours = values.filter((v) => v > 0).length;
      hasHourly = activeHours > 0;
      const totalDay = seriesSum > 0 ? seriesSum : Number(rec[fieldName] || 0);
      const avgHour = activeHours > 0 ? (seriesSum / activeHours) : 0;
      return { labels, values, periodLabel, total: totalDay, avg: avgHour, hasHourly };
    } else if (period === 'week') {
      const dow = anchor.getDay();
      const diffToMon = dow === 0 ? -6 : 1 - dow;
      const mon = new Date(anchor);
      mon.setDate(anchor.getDate() + diffToMon + offsetSteps * 7);
      const sun = new Date(mon);
      sun.setDate(mon.getDate() + 6);

      if (mon.getMonth() === sun.getMonth()) {
        periodLabel = `${mon.getDate()}–${sun.getDate()} ${MONTHS_SHORT[sun.getMonth()]} ${sun.getFullYear()}`;
      } else {
        periodLabel = `${mon.getDate()} ${MONTHS_SHORT[mon.getMonth()]} – ${sun.getDate()} ${MONTHS_SHORT[sun.getMonth()]} ${sun.getFullYear()}`;
      }

      for (let i = 0; i < 7; i++) {
        const cur = new Date(mon);
        cur.setDate(mon.getDate() + i);
        const iso = toIsoDate(cur);
        labels.push(DAYS_MON_FIRST[i]);
        values.push(Number((byDate[iso] && byDate[iso][fieldName]) || 0));
      }
    } else if (period === 'month') {
      const targetMonth = new Date(anchor.getFullYear(), anchor.getMonth() + offsetSteps, 1);
      const yr = targetMonth.getFullYear();
      const mo = targetMonth.getMonth();
      const daysInMo = new Date(yr, mo + 1, 0).getDate();
      periodLabel = `${MONTHS_SHORT[mo]} ${yr}`;

      for (let d = 1; d <= daysInMo; d++) {
        const iso = `${yr}-${String(mo + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
        labels.push(String(d));
        values.push(Number((byDate[iso] && byDate[iso][fieldName]) || 0));
      }
    } else if (period === 'year') {
      const yr = anchor.getFullYear() + offsetSteps;
      periodLabel = `${yr}`;
      let totalYear = 0;
      let recordedDaysCount = 0;
      for (let m = 0; m < 12; m++) {
        const ym = `${yr}-${String(m + 1).padStart(2, '0')}`;
        const mVals = _allDaysLite
          .filter((r) => String(r.date || '').startsWith(ym))
          .map((r) => Number(r[fieldName] || 0))
          .filter((v) => v > 0);
        const sumM = mVals.reduce((a, b) => a + b, 0);
        totalYear += sumM;
        recordedDaysCount += mVals.length;
        labels.push(MONTHS_SHORT[m]);
        if (metricKey === 'sleep') {
          const avgM = mVals.length ? (sumM / mVals.length) : 0;
          values.push(Math.round(avgM * 10) / 10);
        } else {
          values.push(Math.round(sumM * 10) / 10);
        }
      }
      const dailyAvg = recordedDaysCount > 0 ? (totalYear / recordedDaysCount) : 0;
      return { labels, values, periodLabel, total: totalYear, avg: dailyAvg, hasHourly: false };
    }

    const nonZero = values.filter((v) => v > 0);
    const total = values.reduce((a, b) => a + b, 0);
    const avg = nonZero.length ? (total / nonZero.length) : 0;

    return { labels, values, periodLabel, total, avg, hasHourly };
  }

  function renderPeriodBarChart(canvasId, existingInst, periodData, colorHex, unitLabel, isSleep) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || typeof Chart === 'undefined' || !periodData) return existingInst;
    if (existingInst) existingInst.destroy();

    const labels = periodData.labels || [];
    const values = isSleep
      ? (periodData.values || []).map((v) => Math.round((Number(v || 0) / 60) * 100) / 100)
      : (periodData.values || []);

    return new Chart(canvas.getContext('2d'), {
      type: 'bar',
      data: {
        labels,
        datasets: [
          {
            data: values,
            backgroundColor: values.map((v) => (v > 0 ? colorHex : 'rgba(186, 189, 178, 0.25)')),
            borderRadius: { topLeft: 6, topRight: 6, bottomLeft: 0, bottomRight: 0 },
            borderSkipped: false,
            maxBarThickness: labels.length > 15 ? 12 : 24,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            usePointStyle: true,
            boxWidth: 8,
            boxHeight: 8,
            boxPadding: 5,
            callbacks: {
              labelPointStyle: () => ({ pointStyle: 'circle', rotation: 0 }),
              label: (ctx) => {
                const raw = ctx.parsed.y || 0;
                if (isSleep) return formatSleepHoursShort(Math.round(raw * 60));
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
            border: { dash: [3, 3] },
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
    const lblEl = document.getElementById('healthSleepPeriodLabel');
    const totEl = document.getElementById('healthSleepSummaryTotal');
    const avgEl = document.getElementById('healthSleepSummaryAvg');

    if (cmpEl) cmpEl.textContent = sched.length ? `Bedtime & wake-up across ${sched.length} days` : 'No schedule data yet';
    if (lblEl) lblEl.textContent = sched.length ? `Last ${sched.length} nights` : 'Schedule';
    if (totEl) totEl.textContent = `${sched.length} nights`;
    if (avgEl) avgEl.textContent = sched.length ? `${sched[sched.length - 1].bed_time || '--'} → ${sched[sched.length - 1].wake_time || '--'}` : '--';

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
            usePointStyle: true,
            boxWidth: 8,
            boxHeight: 8,
            boxPadding: 5,
            callbacks: {
              labelPointStyle: () => ({ pointStyle: 'circle', rotation: 0 }),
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
    const p = _periods[metric] || 'week';
    const off = _offsets[metric] || 0;

    if (metric === 'steps') {
      const pd = buildCalendarPeriodData('steps', p, off);
      _stepsChartInstance = renderPeriodBarChart('healthStepsChart', _stepsChartInstance, pd, '#3E5247', 'steps', false);
      const lbl = document.getElementById('healthStepsPeriodLabel');
      const tot = document.getElementById('healthStepsSummaryTotal');
      const avg = document.getElementById('healthStepsSummaryAvg');
      const cmp = document.getElementById('healthStepsCompare');
      if (lbl) lbl.textContent = pd.periodLabel;
      if (tot) tot.textContent = `${Math.round(pd.total).toLocaleString('en-US')} steps`;
      if (avg) avg.textContent = p === 'day'
        ? (pd.hasHourly ? `${Math.round(pd.avg).toLocaleString('en-US')} steps/hr` : 'No hourly data')
        : `${Math.round(pd.avg).toLocaleString('en-US')} steps/day`;
      if (cmp) cmp.textContent = p === 'day'
        ? (pd.hasHourly ? `Hourly breakdown (${pd.periodLabel})` : 'Daily total only (enable Group by: Hour in Shortcut)')
        : (pd.avg > 0 ? `Avg: ${Math.round(pd.avg).toLocaleString('en-US')} steps/day` : 'No data in period');
    } else if (metric === 'sleep') {
      if (p === 'schedule') {
        renderSleepScheduleChart();
      } else {
        const pd = buildCalendarPeriodData('sleep', p, off);
        _sleepChartInstance = renderPeriodBarChart('healthSleepChart', _sleepChartInstance, pd, '#3E5247', 'hours', true);
        const lbl = document.getElementById('healthSleepPeriodLabel');
        const tot = document.getElementById('healthSleepSummaryTotal');
        const avg = document.getElementById('healthSleepSummaryAvg');
        const cmp = document.getElementById('healthSleepCompare');
        if (lbl) lbl.textContent = pd.periodLabel;
        if (tot) tot.textContent = formatSleepHoursShort(pd.total);
        if (avg) avg.textContent = `${formatSleepHoursShort(pd.avg)} / night`;
        if (cmp) cmp.textContent = pd.avg > 0 ? `Avg: ${formatSleepHoursShort(pd.avg)}` : 'No data in period';
      }
    } else if (metric === 'calories') {
      const pd = buildCalendarPeriodData('calories', p, off);
      _calChartInstance = renderPeriodBarChart('healthCaloriesChart', _calChartInstance, pd, '#D05D0A', 'kcal', false);
      const lbl = document.getElementById('healthCaloriesPeriodLabel');
      const tot = document.getElementById('healthCaloriesSummaryTotal');
      const avg = document.getElementById('healthCaloriesSummaryAvg');
      const cmp = document.getElementById('healthCaloriesCompare');
      if (lbl) lbl.textContent = pd.periodLabel;
      if (tot) tot.textContent = `${Math.round(pd.total).toLocaleString('en-US')} kcal`;
      if (avg) avg.textContent = p === 'day'
        ? (pd.hasHourly ? `${Math.round(pd.avg).toLocaleString('en-US')} kcal/hr` : 'No hourly data')
        : `${Math.round(pd.avg).toLocaleString('en-US')} kcal/day`;
      if (cmp) cmp.textContent = p === 'day'
        ? (pd.hasHourly ? `Hourly breakdown (${pd.periodLabel})` : 'Daily total only (enable Group by: Hour in Shortcut)')
        : (pd.avg > 0 ? `Avg: ${Math.round(pd.avg).toLocaleString('en-US')} kcal/day` : 'No data in period');
    }
  }

  window.setHealthCardPeriod = function (metric, period) {
    _periods[metric] = period;
    _offsets[metric] = 0;
    const activeBg = metric === 'calories' ? 'bg-[#D05D0A]' : 'bg-[#3E5247]';
    document.querySelectorAll(`.health-pbtn-${metric}`).forEach((btn) => {
      const isAct = btn.getAttribute('data-period') === period;
      btn.className = isAct
        ? `health-pbtn-${metric} px-2.5 py-1 rounded-lg ${activeBg} text-[#FFF9F6] cursor-pointer`
        : `health-pbtn-${metric} px-2.5 py-1 rounded-lg text-[#6F7C6B] hover:text-[#352116] cursor-pointer`;
    });
    renderPeriodChart(metric);
  };

  window.shiftHealthPeriod = function (metric, delta) {
    _offsets[metric] = (_offsets[metric] || 0) + delta;
    renderPeriodChart(metric);
  };

  function renderDoctorReview(target) {
    const rev = target && target.ai_review_obj ? target.ai_review_obj : null;
    const ovEl = document.getElementById('healthDoctorOverview');
    const updEl = document.getElementById('healthDoctorUpdatedAt');
    const recsEl = document.getElementById('healthDoctorRecs');
    const sEl = document.getElementById('healthDocSteps');
    const slEl = document.getElementById('healthDocSleep');
    const hrEl = document.getElementById('healthDocHr');
    const calEl = document.getElementById('healthDocCalories');

    if (!rev) {
      if (ovEl) ovEl.textContent = 'Click Generate Review for today\'s summary.';
      if (updEl) updEl.textContent = '';
      if (recsEl) { recsEl.innerHTML = ''; recsEl.classList.add('hidden'); }
      const ph = 'No review yet.';
      if (sEl) sEl.textContent = ph;
      if (slEl) slEl.textContent = ph;
      if (hrEl) hrEl.textContent = ph;
      if (calEl) calEl.textContent = ph;
      return;
    }

    if (ovEl) ovEl.textContent = rev.overview || '';
    if (updEl) updEl.textContent = rev.generated_at ? `• Saved ${rev.generated_at}` : '';
    if (recsEl) {
      const recs = Array.isArray(rev.recommendations) ? rev.recommendations : [];
      if (recs.length) {
        recsEl.innerHTML = recs.map((r) => `<li>${r}</li>`).join('');
        recsEl.classList.remove('hidden');
      } else {
        recsEl.innerHTML = '';
        recsEl.classList.add('hidden');
      }
    }
    if (sEl) sEl.textContent = rev.steps || '--';
    if (slEl) slEl.textContent = rev.sleep || '--';
    if (hrEl) hrEl.textContent = rev.heart_rate || '--';
    if (calEl) calEl.textContent = rev.calories || '--';
  }

  window.generateDoctorReviewForSelectedDay = async function () {
    const btn = document.getElementById('healthDoctorBtn');
    const dateArg = _selectedDate || (_healthHistory[0] && _healthHistory[0].date) || '';
    if (!dateArg) return;
    if (btn) { btn.disabled = true; btn.textContent = 'Analyzing...'; }
    try {
      const res = await fetch(`/api/health-metrics/doctor-review?date=${encodeURIComponent(dateArg)}`, { method: 'POST' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const idx = _healthHistory.findIndex((h) => h.date === dateArg);
      if (idx >= 0 && data.review) {
        _healthHistory[idx].ai_review_obj = data.review;
        renderDoctorReview(_healthHistory[idx]);
      }
      if (typeof showToast === 'function') showToast(`Saved Doctor Review for ${dateArg}`, 'success');
    } catch (e) {
      console.error('generateDoctorReview error:', e);
      if (typeof showToast === 'function') showToast('Could not generate doctor review', 'error');
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = 'Generate Review'; }
    }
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
      if (rangeEl) rangeEl.textContent = 'No hourly heart rate data yet';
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
            usePointStyle: true,
            boxWidth: 8,
            boxHeight: 8,
            boxPadding: 5,
            callbacks: {
              labelPointStyle: () => ({ pointStyle: 'circle', rotation: 0 }),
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

    _selectedDate = (target && target.date) ? target.date : _todayDate;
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
    renderDoctorReview(target);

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
    if (sleepWinEl) sleepWinEl.textContent = (bt || wt) ? `${bt || '--'} → ${wt || '--'}` : '--';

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
        sleepStagesEl.textContent = `Deep ${st.deep || 0}m · Light ${st.light || 0}m · REM ${st.rem || 0}m`;
        sleepStagesEl.classList.remove('hidden');
      } else {
        sleepStagesEl.textContent = '';
        sleepStagesEl.classList.add('hidden');
      }
    }

    const rhr = Number(target.resting_hr || target.avg_hr || 0);
    if (hrEl) hrEl.textContent = rhr > 0 ? `${rhr} bpm` : '--';

    const kcal = Math.round(Number(target.active_calories || 0));
    const kcalPct = Math.round((kcal / _caloriesGoal) * 100);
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
    _offsets.steps = 0;
    _offsets.sleep = 0;
    _offsets.calories = 0;
    renderDayTarget(chosen);
    renderPeriodChart('steps');
    renderPeriodChart('sleep');
    renderPeriodChart('calories');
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
      _allDaysLite = Array.isArray(data.all_days_lite) ? data.all_days_lite : _healthHistory;
      _analytics = data.analytics || null;
      _todayDate = data.today_date || '';
      _caloriesGoal = Number(data.calories_goal || 700);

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
      if (typeof window.loadHealthWorkouts === 'function') {
        window.loadHealthWorkouts();
      }

      const tbody = document.getElementById('healthHistoryTableBody');
      if (tbody) {
        if (!_healthHistory.length) {
          tbody.innerHTML = '<tr><td colspan="6" class="py-3 text-[#9BA59D]">No health data yet.</td></tr>';
        } else {
          tbody.innerHTML = _healthHistory
            .map((h) => {
              const s = Number(h.steps || 0) > 0 ? Number(h.steps).toLocaleString('en-US') : '--';
              const win = (h.bed_time || h.wake_time) ? ` (${h.bed_time || '--'}→${h.wake_time || '--'})` : '';
              const slLabel = resolveEnglishSleepLabel(h);
              const sl = (slLabel && slLabel !== '--') ? `${slLabel}${win}` : '--';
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

  function sportIconName(sportType) {
    const s = String(sportType || '').toLowerCase();
    if (s.includes('run')) return 'zap';
    if (s.includes('walk') || s.includes('hike')) return 'footprints';
    if (s.includes('swim')) return 'waves';
    if (s.includes('ride') || s.includes('cycl') || s.includes('bike')) return 'bike';
    return 'dumbbell';
  }

  function escapeHtmlStr(val) {
    return String(val || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function renderHealthWorkoutsPayload(data) {
    const wk = (data && data.week_summary) || {};
    const mo = (data && data.month_summary) || {};
    const wkCountEl = document.getElementById('healthWorkoutsWeekCount');
    const wkDurEl = document.getElementById('healthWorkoutsWeekDur');
    const moCountEl = document.getElementById('healthWorkoutsMonthCount');
    const moDurEl = document.getElementById('healthWorkoutsMonthDur');
    if (wkCountEl) wkCountEl.textContent = `${Number(wk.count || 0)} sessions`;
    if (wkDurEl) wkDurEl.textContent = wk.duration_label || '0m';
    if (moCountEl) moCountEl.textContent = `${Number(mo.count || 0)} sessions`;
    if (moDurEl) moDurEl.textContent = mo.duration_label || '0m';

    const listEl = document.getElementById('healthWorkoutsList');
    if (!listEl) return;
    const items = (data && Array.isArray(data.workouts)) ? data.workouts : [];
    if (!items.length) {
      const msg = (data && data.configured === false)
        ? 'Strava is not configured yet.'
        : 'No workouts synced yet. Click "Sync Strava" to import.';
      listEl.innerHTML = `<div class="py-3 text-xs text-[#9BA59D]">${msg}</div>`;
    } else {
      listEl.innerHTML = items.slice(0, 10).map((w) => {
        const icon = sportIconName(w.sport_type);
        const dtTxt = [w.date, w.start_time].filter(Boolean).join(' · ');
        const metaParts = [w.duration_label || '0m'];
        if (Number(w.distance_km || 0) > 0) metaParts.push(`${Number(w.distance_km).toFixed(2)} km`);
        if (Number(w.avg_hr || 0) > 0) metaParts.push(`${Math.round(Number(w.avg_hr))} bpm`);
        if (Number(w.calories || 0) > 0) metaParts.push(`${Math.round(Number(w.calories))} kcal`);
        return `
          <div class="py-2.5 flex items-center justify-between gap-3 text-xs">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-7 h-7 rounded-xl bg-[#EEF1ED] text-[#3E5247] flex items-center justify-center shrink-0">
                <i data-lucide="${icon}" class="w-3.5 h-3.5"></i>
              </div>
              <div class="min-w-0">
                <div class="font-extrabold text-[#352116] truncate">${escapeHtmlStr(w.name || w.sport_type || 'Workout')}</div>
                <div class="text-[11px] text-[#6F7C6B] flex items-center gap-1.5 flex-wrap">
                  <span class="font-semibold text-[#3E5247]">${escapeHtmlStr(w.sport_type || 'Workout')}</span>
                  <span>·</span>
                  <span>${escapeHtmlStr(dtTxt || '--')}</span>
                </div>
              </div>
            </div>
            <div class="text-right font-bold text-[#352116] tabular-nums shrink-0">
              ${escapeHtmlStr(metaParts.join(' · '))}
            </div>
          </div>
        `;
      }).join('');
    }

    if (window.lucide) {
      const card = document.getElementById('healthCardWorkouts');
      if (card) lucide.createIcons({ root: card });
    }
  }

  window.loadHealthWorkouts = async function () {
    try {
      const res = await fetch('/api/health/workouts');
      if (!res.ok) return;
      const data = await res.json();
      renderHealthWorkoutsPayload(data);
    } catch (e) {
      console.error('loadHealthWorkouts error:', e);
    }
  };

  window.syncStravaWorkoutsNow = async function () {
    const btn = document.getElementById('healthStravaSyncBtn');
    const origHtml = btn ? btn.innerHTML : '';
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<span>Syncing...</span>';
    }
    try {
      const res = await fetch('/api/health/workouts/sync', { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (typeof showToast === 'function') showToast(data.detail || 'Strava sync failed', 'error');
        return;
      }
      renderHealthWorkoutsPayload(data);
      const synced = Number((data.sync && data.sync.synced) || 0);
      if (typeof showToast === 'function') showToast(`Synced ${synced} Strava workout(s)!`, 'success');
    } catch (e) {
      console.error('syncStravaWorkoutsNow error:', e);
      if (typeof showToast === 'function') showToast('Strava sync error', 'error');
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = origHtml;
        if (window.lucide) lucide.createIcons({ root: btn });
      }
    }
  };

  document.addEventListener('DOMContentLoaded', () => {
    window.loadHealthSummary();
  });
})();
