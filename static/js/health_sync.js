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
  let _hypnoHoverX = null;
  let _allDaysSeriesLoaded = false;
  let _allDaysSeriesPromise = null;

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
    _healthHistory.forEach((d) => {
      if (d && d.date) byDate[d.date] = { ...(byDate[d.date] || {}), ...d };
    });

    const anchorIso = _selectedDate || _todayDate || (_healthHistory[0] && _healthHistory[0].date) || toIsoDate(new Date());
    const anchor = parseIsoDate(anchorIso);
    const fieldName = metricKey === 'sleep' ? 'sleep_minutes' : (metricKey === 'calories' ? 'active_calories' : 'steps');

    const labels = [];
    const values = [];
    const dates = [];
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
      if (!rawSeries.length && !_allDaysSeriesLoaded && typeof ensureHealthSeriesLoaded === 'function') {
        ensureHealthSeriesLoaded().then((ok) => { if (ok) renderPeriodChart(metricKey); });
      }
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
        dates.push(iso);
      }
      const seriesSum = values.reduce((a, b) => a + b, 0);
      const activeHours = values.filter((v) => v > 0).length;
      hasHourly = activeHours > 0;
      const totalDay = seriesSum > 0 ? seriesSum : Number(rec[fieldName] || 0);
      const avgHour = activeHours > 0 ? (seriesSum / activeHours) : 0;
      return { labels, values, dates, periodLabel, total: totalDay, avg: avgHour, hasHourly };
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
        dates.push(iso);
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
        dates.push(iso);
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

    return { labels, values, dates, periodLabel, total, avg, hasHourly };
  }

  const avgDashedLinePlugin = {
    id: 'healthAvgDashedLine',
    afterDatasetsDraw(chart, args, pluginOpts) {
      const cfg = (chart.options && chart.options.plugins && chart.options.plugins.avgLine) || pluginOpts;
      if (!cfg || !cfg.enabled || !(Number(cfg.value) > 0)) return;
      const yScale = chart.scales && chart.scales.y;
      const area = chart.chartArea;
      if (!yScale || !area) return;
      const yPx = yScale.getPixelForValue(Number(cfg.value));
      if (!Number.isFinite(yPx) || yPx < area.top - 4 || yPx > area.bottom + 4) return;

      const ctx = chart.ctx;
      const tokens = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
      let color = cfg.color || (tokens ? tokens.accentPrimary : '#3E5247');
      if (tokens && tokens.isDark && color === '#3E5247') color = tokens.accentPrimary;
      const labelTxt = String(cfg.label || '');
      ctx.save();
      ctx.beginPath();
      ctx.setLineDash([5, 4]);
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = color;
      ctx.moveTo(area.left, yPx);
      ctx.lineTo(area.right, yPx);
      ctx.stroke();
      ctx.setLineDash([]);

      if (labelTxt) {
        ctx.font = 'bold 10px Inter, system-ui, sans-serif';
        const tw = ctx.measureText(labelTxt).width;
        const padX = 6;
        const pillW = tw + padX * 2;
        const pillH = 16;
        const px = Math.max(area.left + 4, area.right - pillW - 4);
        const py = Math.max(area.top + 2, yPx - pillH - 3);
        ctx.fillStyle = tokens ? tokens.avgPillBg : '#FFF9F6';
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.beginPath();
        if (typeof ctx.roundRect === 'function') {
          ctx.roundRect(px, py, pillW, pillH, 6);
        } else {
          ctx.rect(px, py, pillW, pillH);
        }
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = color;
        ctx.textBaseline = 'middle';
        ctx.fillText(labelTxt, px + padX, py + pillH / 2);
      }
      ctx.restore();
    },
  };

  function renderPeriodBarChart(canvasId, existingInst, periodData, colorHex, unitLabel, isSleep) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || typeof Chart === 'undefined' || !periodData) return existingInst;
    if (existingInst) existingInst.destroy();

    const labels = periodData.labels || [];
    const values = isSleep
      ? (periodData.values || []).map((v) => Math.round((Number(v || 0) / 60) * 100) / 100)
      : (periodData.values || []);

    const avgValRaw = Number(periodData.avg || 0);
    const showAvgLine = avgValRaw > 0 && !(isSleep && _periods.sleep === 'day');
    const avgValPlot = isSleep ? Math.round((avgValRaw / 60) * 100) / 100 : avgValRaw;
    const avgText = isSleep
      ? `Avg ${formatSleepHoursShort(Math.round(avgValRaw))}`
      : `Avg ${Math.round(avgValRaw).toLocaleString('en-US')}`;
    const tokens = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;

    return new Chart(canvas.getContext('2d'), {
      type: 'bar',
      plugins: [avgDashedLinePlugin],
      data: {
        labels,
        datasets: [
          {
            data: values,
            backgroundColor: values.map((v) => (v > 0 ? colorHex : (tokens ? tokens.emptyBar : 'rgba(186, 189, 178, 0.25)'))),
            borderRadius: { topLeft: 4, topRight: 4, bottomLeft: 0, bottomRight: 0 },
            borderSkipped: false,
            maxBarThickness: labels.length > 15 ? 10 : 12,
          },
        ],
      },
      options: {
        animation: false,
        responsive: true,
        maintainAspectRatio: false,
        onHover: (evt, elements) => {
          const hasDates = Array.isArray(periodData.dates) && periodData.dates.length > 0;
          if (evt && evt.native && evt.native.target) {
            evt.native.target.style.cursor = (hasDates && elements && elements.length > 0) ? 'pointer' : 'default';
          }
        },
        onClick: (evt, elements) => {
          if (!elements || !elements.length || !Array.isArray(periodData.dates)) return;
          const idx = elements[0].index;
          const clickedDate = periodData.dates[idx];
          if (clickedDate && typeof window.selectHealthDropdownDate === 'function') {
            window.selectHealthDropdownDate(clickedDate);
          }
        },
        plugins: {
          legend: { display: false },
          avgLine: {
            enabled: showAvgLine,
            value: avgValPlot,
            label: avgText,
            color: colorHex,
          },
          tooltip: {
            backgroundColor: tokens ? tokens.tooltipBg : '#352116',
            titleColor: tokens ? tokens.tooltipTitle : '#FFF9F6',
            bodyColor: tokens ? tokens.tooltipBody : '#FFF0E9',
            borderColor: tokens ? tokens.tooltipBorder : '#BABDB2',
            borderWidth: 1,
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
            ticks: { maxTicksLimit: 12, font: { size: 10 }, color: tokens ? tokens.muted : '#6F7C6B' },
          },
          y: {
            beginAtZero: true,
            grid: { color: tokens ? tokens.gridAlpha : 'rgba(186, 189, 178, 0.35)' },
            border: { dash: [3, 3] },
            ticks: {
              font: { size: 10 },
              color: tokens ? tokens.muted : '#6F7C6B',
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

    const tokens = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
    const bedColor = tokens ? tokens.catLavender : '#6D5BA3';
    const wakeColor = tokens ? tokens.catAmber : '#B07D35';

    _sleepChartInstance = new Chart(canvas.getContext('2d'), {
      type: 'line',
      data: {
        labels: sched.map((s) => s.label),
        datasets: [
          {
            label: 'Bedtime',
            data: sched.map((s) => s.bed_rel),
            borderColor: bedColor,
            backgroundColor: bedColor,
            tension: 0.28,
            pointRadius: 4,
            spanGaps: true,
          },
          {
            label: 'Wake Time',
            data: sched.map((s) => s.wake_hour),
            borderColor: wakeColor,
            backgroundColor: wakeColor,
            tension: 0.28,
            pointRadius: 4,
            spanGaps: true,
          },
        ],
      },
      options: {
        animation: false,
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            display: true,
            labels: { boxWidth: 10, font: { size: 10 }, color: tokens ? tokens.text : '#352116' },
          },
          tooltip: {
            backgroundColor: tokens ? tokens.tooltipBg : '#352116',
            titleColor: tokens ? tokens.tooltipTitle : '#FFF9F6',
            bodyColor: tokens ? tokens.tooltipBody : '#FFF0E9',
            borderColor: tokens ? tokens.tooltipBorder : '#BABDB2',
            borderWidth: 1,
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
            ticks: { font: { size: 10 }, color: tokens ? tokens.muted : '#6F7C6B' },
          },
          y: {
            grid: { color: tokens ? tokens.gridAlpha : 'rgba(186, 189, 178, 0.35)' },
            ticks: {
              font: { size: 10 },
              color: tokens ? tokens.muted : '#6F7C6B',
              callback: (v) => fmtRelHour(v),
            },
          },
        },
      },
    });
  }

  let _hypnoRenderedRects = [];
  let _hypnoResizeObs = null;

  function renderSleepHypnogram(targetDateIso) {
    const barWrap = document.getElementById('healthSleepBarChartWrap');
    const hypnoWrap = document.getElementById('healthSleepHypnogramWrap');
    const svg = document.getElementById('healthSleepHypnoSvg');
    const box = document.getElementById('healthSleepHypnoBox');
    const tooltip = document.getElementById('healthSleepHypnoTooltip');
    const legendEl = document.getElementById('healthSleepHypnoLegend');
    const bedEl = document.getElementById('healthSleepHypnoBed');
    const wakeEl = document.getElementById('healthSleepHypnoWake');
    const lbl = document.getElementById('healthSleepPeriodLabel');
    const tot = document.getElementById('healthSleepSummaryTotal');
    const avg = document.getElementById('healthSleepSummaryAvg');
    const cmp = document.getElementById('healthSleepCompare');

    if (barWrap) barWrap.classList.add('hidden');
    if (hypnoWrap) hypnoWrap.classList.remove('hidden');

    const rec = _healthHistory.find((d) => d.date === targetDateIso)
      || _allDaysLite.find((d) => d.date === targetDateIso)
      || null;
    if (rec && !(rec.sleep_stages_obj && Array.isArray(rec.sleep_stages_obj.segments) && rec.sleep_stages_obj.segments.length) && !_allDaysSeriesLoaded && typeof ensureHealthSeriesLoaded === 'function') {
      ensureHealthSeriesLoaded().then((ok) => { if (ok) renderSleepHypnogram(targetDateIso); });
    }
    const dtObj = parseIsoDate(targetDateIso);
    if (lbl) lbl.textContent = `${dtObj.getDate()} ${MONTHS_SHORT[dtObj.getMonth()]} ${dtObj.getFullYear()}`;
    if (tot) tot.textContent = rec ? formatSleepHoursShort(rec.sleep_minutes || 0) : '0h';

    const stObj = (rec && rec.sleep_stages_obj) || {};
    const segs = Array.isArray(stObj.segments) ? stObj.segments : [];
    const deepM = Number(stObj.deep || 0);
    const lightM = Number(stObj.light || 0);
    const remM = Number(stObj.rem || 0);
    const awakeM = Number(stObj.awake || 0);

    if (avg) {
      avg.textContent = segs.length ? `Deep ${deepM}m · REM ${remM}m` : 'No stage cycle';
    }
    if (cmp) cmp.textContent = rec && rec.bed_time ? `${rec.bed_time} → ${rec.wake_time || '--'}` : 'Sleep stages';
    if (bedEl) bedEl.textContent = (rec && rec.bed_time) ? `${rec.bed_time} Fell asleep` : (segs[0] ? `${segs[0].start} Fell asleep` : '--');
    if (wakeEl) wakeEl.textContent = (rec && rec.wake_time) ? `${rec.wake_time} Woke up` : (segs.length ? `${segs[segs.length - 1].end} Woke up` : '--');

    const tokH = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
    const stColors = (tokH && tokH.isDark)
      ? { deep: '#9C8ED9', light: '#7B6DB8', rem: '#574C8A', awake: '#E07D5A' }
      : { deep: '#4A3F7A', light: '#6D5BA3', rem: '#A899DA', awake: '#C25E3A' };

    if (legendEl) {
      legendEl.innerHTML = `
        <span class="inline-flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full" style="background:${stColors.deep}"></span>Deep ${deepM > 0 ? deepM + 'm' : ''}</span>
        <span class="inline-flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full" style="background:${stColors.light}"></span>Light ${lightM > 0 ? lightM + 'm' : ''}</span>
        <span class="inline-flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full" style="background:${stColors.rem}"></span>REM ${remM > 0 ? remM + 'm' : ''}</span>
        ${awakeM > 0 ? `<span class="inline-flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full" style="background:${stColors.awake}"></span>Awake ${awakeM}m</span>` : ''}
      `;
    }

    if (!svg || !box) return;
    box.dataset.currentDate = targetDateIso;
    const w = box.clientWidth;
    const h = box.clientHeight || 160;
    if (!w || w < 20) {
      requestAnimationFrame(() => {
        if ((box.clientWidth || 0) >= 20) renderSleepHypnogram(box.dataset.currentDate || targetDateIso);
      });
    }
    const vw = Math.max(300, Math.round(w || 520));
    const vh = Math.max(140, Math.round(h));
    svg.setAttribute('width', String(vw));
    svg.setAttribute('height', String(vh));
    svg.setAttribute('viewBox', `0 0 ${vw} ${vh}`);
    svg.removeAttribute('preserveAspectRatio');
    _hypnoRenderedRects = [];

    if (!segs.length) {
      if (tooltip) tooltip.classList.add('hidden');
      svg.innerHTML = `<text x="${Math.round(vw / 2)}" y="${Math.round(vh / 2)}" text-anchor="middle" fill="#A1A1AA" font-size="11" font-weight="600">No sleep stage timeline for this day.</text>`;
      return;
    }

    const STAGE_STYLE = {
      awake: { label: 'Awake', color: stColors.awake, topPct: 0.08, botPct: 0.24 },
      rem:   { label: 'REM',   color: stColors.rem,   topPct: 0.22, botPct: 0.44 },
      light: { label: 'Light', color: stColors.light, topPct: 0.46, botPct: 0.72 },
      deep:  { label: 'Deep',  color: stColors.deep,  topPct: 0.74, botPct: 0.94 },
    };

    const padX = 8;
    const drawW = Math.max(40, vw - padX * 2);
    const totMin = segs.reduce((acc, s) => acc + Math.max(1, Number(s.duration_min || 1)), 0);
    const hasTs = segs.every((s) => Number(s.start_ts || 0) > 0 && Number(s.end_ts || 0) > Number(s.start_ts || 0));
    const minTs = hasTs ? Number(segs[0].start_ts) : 0;
    const maxTs = hasTs ? Math.max(minTs + 60, Number(segs[segs.length - 1].end_ts)) : totMin;

    const parts = [];
    [0.24, 0.46, 0.74].forEach((pct) => {
      const yy = Math.round(vh * pct) + 0.5;
      parts.push(`<line x1="${padX}" y1="${yy}" x2="${vw - padX}" y2="${yy}" stroke="rgba(186,189,178,0.5)" stroke-width="1" stroke-dasharray="3 3" shape-rendering="crispEdges" />`);
    });

    let curMin = 0;
    let prevRect = null;
    segs.forEach((seg) => {
      const st = STAGE_STYLE[seg.stage] || STAGE_STYLE.light;
      const dur = Math.max(1, Number(seg.duration_min || 1));
      let x1, x2;
      if (hasTs) {
        x1 = padX + ((Number(seg.start_ts) - minTs) / (maxTs - minTs)) * drawW;
        x2 = padX + ((Number(seg.end_ts) - minTs) / (maxTs - minTs)) * drawW;
      } else {
        x1 = padX + (curMin / totMin) * drawW;
        curMin += dur;
        x2 = padX + (curMin / totMin) * drawW;
      }
      const rx1 = Math.round(x1);
      const rx2 = Math.max(rx1 + 2, Math.round(x2));
      const bw = rx2 - rx1;
      const y1 = Math.round(vh * st.topPct);
      const y2 = Math.round(vh * st.botPct);
      const bh = Math.max(6, y2 - y1);

      if (prevRect) {
        const cyTop = Math.min(prevRect.y1, y1);
        const cyBot = Math.max(prevRect.y2, y2);
        parts.push(`<line x1="${rx1}" y1="${cyTop}" x2="${rx1}" y2="${cyBot}" stroke="${st.color}" stroke-opacity="0.45" stroke-width="1" shape-rendering="crispEdges" />`);
      }

      parts.push(`<rect x="${rx1}" y="${y1}" width="${bw}" height="${bh}" rx="2" ry="2" fill="${st.color}" shape-rendering="crispEdges" />`);
      const rectInfo = { x1: rx1, x2: rx1 + bw, y1, y2, seg, style: st };
      _hypnoRenderedRects.push(rectInfo);
      prevRect = rectInfo;
    });

    parts.push(`<line id="hypnoHoverLine" x1="0" y1="4" x2="0" y2="${vh - 4}" stroke="rgba(53,33,22,0.45)" stroke-width="1" shape-rendering="crispEdges" style="display:none" />`);
    svg.innerHTML = parts.join('');

    if (!box.dataset.hypnoBound) {
      box.dataset.hypnoBound = '1';
      if (typeof ResizeObserver !== 'undefined' && !_hypnoResizeObs) {
        _hypnoResizeObs = new ResizeObserver(() => {
          if (_periods.sleep === 'day' && (box.clientWidth || 0) >= 20 && box.dataset.currentDate) {
            renderSleepHypnogram(box.dataset.currentDate);
          }
        });
        _hypnoResizeObs.observe(box);
      }
      const handleMove = (clientX) => {
        if (!_hypnoRenderedRects.length) return;
        const bRect = box.getBoundingClientRect();
        if (!bRect.width) return;
        const curVw = Number(svg.getAttribute('width')) || bRect.width;
        const relX = Math.max(0, Math.min(curVw, ((clientX - bRect.left) / bRect.width) * curVw));
        const hit = _hypnoRenderedRects.find((r) => relX >= r.x1 && relX <= r.x2)
          || _hypnoRenderedRects.reduce((best, r) => (Math.abs((r.x1 + r.x2) / 2 - relX) < Math.abs((best.x1 + best.x2) / 2 - relX) ? r : best), _hypnoRenderedRects[0]);
        if (!hit) return;
        const hLine = document.getElementById('hypnoHoverLine');
        if (hLine) {
          hLine.setAttribute('x1', relX.toFixed(1));
          hLine.setAttribute('x2', relX.toFixed(1));
          hLine.style.display = 'block';
        }
        if (tooltip) {
          tooltip.innerHTML = `
            <div class="flex items-center gap-1.5 font-extrabold">
              <span class="w-2 h-2 rounded-full inline-block" style="background:${hit.style.color}"></span>
              <span>${hit.style.label} ${hit.seg.duration_min} mins</span>
            </div>
            <div class="text-[11px] text-[#CFCFCF] tabular-nums mt-0.5">${escapeHtmlStr(hit.seg.start)}–${escapeHtmlStr(hit.seg.end)}</div>
          `;
          tooltip.classList.remove('hidden');
          const tw = tooltip.offsetWidth || 120;
          const leftPx = Math.max(6, Math.min(bRect.width - tw - 6, relX - tw / 2));
          tooltip.style.left = `${leftPx}px`;
          tooltip.style.top = '6px';
        }
      };
      let _hypnoHideTimer = null;
      const hideHypnoHover = () => {
        const hLine = document.getElementById('hypnoHoverLine');
        if (hLine) hLine.style.display = 'none';
        if (tooltip) tooltip.classList.add('hidden');
      };
      const scheduleHypnoHide = () => {
        if (_hypnoHideTimer) clearTimeout(_hypnoHideTimer);
        _hypnoHideTimer = setTimeout(hideHypnoHover, 1200);
      };
      box.addEventListener('pointerdown', (ev) => {
        if (_hypnoHideTimer) clearTimeout(_hypnoHideTimer);
        handleMove(ev.clientX);
      });
      box.addEventListener('pointermove', (ev) => {
        if (_hypnoHideTimer) clearTimeout(_hypnoHideTimer);
        handleMove(ev.clientX);
      });
      box.addEventListener('pointerup', scheduleHypnoHide);
      box.addEventListener('pointercancel', scheduleHypnoHide);
      box.addEventListener('mouseleave', hideHypnoHover);

      const legendEl = document.getElementById('healthSleepHypnoLegend');
      if (legendEl && !legendEl.dataset.stageFilterBound) {
        legendEl.dataset.stageFilterBound = '1';
        let activeStageColor = null;
        legendEl.querySelectorAll('span.inline-flex').forEach((pill) => {
          pill.classList.add('cursor-pointer', 'px-1.5', 'py-0.5', 'rounded-md', 'transition');
          pill.addEventListener('click', () => {
            const dot = pill.querySelector('span[class*="bg-[#"]');
            const m = dot ? dot.className.match(/bg-\[(#[0-9A-Fa-f]{6})\]/) : null;
            const col = m ? m[1].toUpperCase() : null;
            activeStageColor = (activeStageColor === col) ? null : col;
            legendEl.querySelectorAll('span.inline-flex').forEach((p) => p.classList.toggle('opacity-40', Boolean(activeStageColor && p !== pill)));
            svg.querySelectorAll('rect').forEach((r) => {
              const fill = String(r.getAttribute('fill') || '').toUpperCase();
              r.setAttribute('opacity', !activeStageColor || fill === activeStageColor ? '1' : '0.18');
            });
          });
        });
      }
    }
  }

  function renderPeriodChart(metric) {
    const p = _periods[metric] || 'week';
    const off = _offsets[metric] || 0;
    const tokens = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
    const stepsCol = tokens ? tokens.catMint : '#526F5D';
    const sleepCol = tokens ? tokens.catLavender : '#6D5BA3';
    const calCol = tokens ? tokens.catCoral : '#C25E3A';

    if (metric === 'steps') {
      const pd = buildCalendarPeriodData('steps', p, off);
      _stepsChartInstance = renderPeriodBarChart('healthStepsChart', _stepsChartInstance, pd, stepsCol, 'steps', false);
      const lbl = document.getElementById('healthStepsPeriodLabel');
      const tot = document.getElementById('healthStepsSummaryTotal');
      const avg = document.getElementById('healthStepsSummaryAvg');
      const cmp = document.getElementById('healthStepsCompare');
      if (lbl) lbl.textContent = pd.periodLabel;
      if (tot) tot.textContent = `${Math.round(pd.total).toLocaleString('en-US')} steps`;
      if (avg) avg.textContent = p === 'day'
        ? (pd.hasHourly ? `${Math.round(pd.avg).toLocaleString('en-US')} steps/hr` : 'No hourly data')
        : `${Math.round(pd.avg).toLocaleString('en-US')} steps/day`;
      const prevPd = (p === 'week' || p === 'month') ? buildCalendarPeriodData('steps', p, off - 1) : null;
      _renderCompareDeltaPill(cmp, pd.avg, prevPd ? prevPd.avg : 0, p === 'week' ? 'W' : 'M');
    } else if (metric === 'sleep') {
      const barWrap = document.getElementById('healthSleepBarChartWrap');
      const hypnoWrap = document.getElementById('healthSleepHypnogramWrap');
      if (p === 'day') {
        const anchorIso = _selectedDate || _todayDate || (_healthHistory[0] && _healthHistory[0].date) || toIsoDate(new Date());
        const dt = parseIsoDate(anchorIso);
        dt.setDate(dt.getDate() + off);
        _hypnoHoverX = null;
        renderSleepHypnogram(toIsoDate(dt));
      } else {
        if (barWrap) barWrap.classList.remove('hidden');
        if (hypnoWrap) hypnoWrap.classList.add('hidden');
        if (p === 'schedule') {
          renderSleepScheduleChart();
        } else {
          const pd = buildCalendarPeriodData('sleep', p, off);
          _sleepChartInstance = renderPeriodBarChart('healthSleepChart', _sleepChartInstance, pd, sleepCol, 'hours', true);
          const lbl = document.getElementById('healthSleepPeriodLabel');
          const tot = document.getElementById('healthSleepSummaryTotal');
          const avg = document.getElementById('healthSleepSummaryAvg');
          const cmp = document.getElementById('healthSleepCompare');
          if (lbl) lbl.textContent = pd.periodLabel;
          if (tot) tot.textContent = formatSleepHoursShort(pd.total);
          if (avg) avg.textContent = `${formatSleepHoursShort(pd.avg)} / night`;
          const prevPd = (p === 'week' || p === 'month') ? buildCalendarPeriodData('sleep', p, off - 1) : null;
          _renderCompareDeltaPill(cmp, pd.avg, prevPd ? prevPd.avg : 0, p === 'week' ? 'W' : 'M');
        }
      }
    } else if (metric === 'calories') {
      const pd = buildCalendarPeriodData('calories', p, off);
      _calChartInstance = renderPeriodBarChart('healthCaloriesChart', _calChartInstance, pd, calCol, 'kcal', false);
      const lbl = document.getElementById('healthCaloriesPeriodLabel');
      const tot = document.getElementById('healthCaloriesSummaryTotal');
      const avg = document.getElementById('healthCaloriesSummaryAvg');
      const cmp = document.getElementById('healthCaloriesCompare');
      if (lbl) lbl.textContent = pd.periodLabel;
      if (tot) tot.textContent = `${Math.round(pd.total).toLocaleString('en-US')} kcal`;
      if (avg) avg.textContent = p === 'day'
        ? (pd.hasHourly ? `${Math.round(pd.avg).toLocaleString('en-US')} kcal/hr` : 'No hourly data')
        : `${Math.round(pd.avg).toLocaleString('en-US')} kcal/day`;
      const prevPd = (p === 'week' || p === 'month') ? buildCalendarPeriodData('calories', p, off - 1) : null;
      _renderCompareDeltaPill(cmp, pd.avg, prevPd ? prevPd.avg : 0, p === 'week' ? 'W' : 'M');
    }
  }

  function _renderCompareDeltaPill(el, curAvg, prevAvg, periodTag) {
    if (!el) return;
    if (!(curAvg > 0) || !(prevAvg > 0)) {
      el.classList.add('hidden');
      return;
    }
    const pct = Math.round(((curAvg - prevAvg) / prevAvg) * 100);
    const sign = pct > 0 ? '+' : '';
    const tone = pct >= 0
      ? 'bg-[#E2F0E8] dark:bg-[#526F5D]/25 text-[#2D6A4F] dark:text-[#A7D7B8]'
      : 'bg-[#FCEEE9] dark:bg-[#C25E3A]/20 text-[#A94725] dark:text-[#FDBA74]';
    el.className = `text-[11px] font-semibold px-2 py-0.5 rounded-full tabular-nums ${tone}`;
    el.textContent = `${sign}${pct}% vs prev ${periodTag}`;
  }

  const _healthExpandedCards = { steps: true, sleep: true, hr: true, calories: true };
  let _workoutDetailTab = 'overview';

  function _initHealthCalmTiles() {
    const configs = [
      { key: 'steps', cardId: 'healthCardSteps', bodySelector: '#healthStepsPeriodLabel,#healthStepsChart,#healthStepsSummaryTotal', periodWrap: '.health-pbtn-steps' },
      { key: 'sleep', cardId: 'healthCardSleep', bodySelector: '#healthSleepPeriodLabel,#healthSleepBarChartWrap,#healthSleepHypnogramWrap,#healthSleepSummaryTotal', periodWrap: '.health-pbtn-sleep' },
      { key: 'hr', cardId: 'healthCardHr', bodySelector: '#dashHealthHrChartBox', periodWrap: null },
      { key: 'calories', cardId: 'healthCardCalories', bodySelector: '#healthCaloriesPeriodLabel,#healthCaloriesChart,#healthCaloriesSummaryTotal', periodWrap: '.health-pbtn-calories' },
    ];
    configs.forEach((cfg) => {
      const card = document.getElementById(cfg.cardId);
      if (!card || card.dataset.healthCalmInit === '1') return;
      card.dataset.healthCalmInit = '1';

      // Style period buttons as .apple-segmented and sync initial active class cleanly
      let periodSegEl = null;
      if (cfg.periodWrap) {
        const firstBtn = card.querySelector(cfg.periodWrap);
        if (firstBtn && firstBtn.parentElement) {
          periodSegEl = firstBtn.parentElement;
          periodSegEl.classList.add('apple-segmented');
          const activePeriod = _periods[cfg.key] || 'week';
          periodSegEl.querySelectorAll('button').forEach((b) => {
            const isAct = b.getAttribute('data-period') === activePeriod;
            b.className = isAct
              ? `health-pbtn-${cfg.key} apple-seg-btn is-active px-2.5 py-1 rounded-lg bg-[#FFF9F6] dark:bg-white/10 text-[#352116] dark:text-[#F4F3EF] shadow-2xs cursor-pointer`
              : `health-pbtn-${cfg.key} apple-seg-btn px-2.5 py-1 rounded-lg text-[#6F7C6B] dark:text-[#A3ACA2] hover:text-[#352116] dark:hover:text-[#F4F3EF] cursor-pointer`;
          });
        }
      }

      // Wrap period selector + chart + period stepper + totals inside a collapsible detail container (open by default)
      const detailNodes = new Set();
      card.querySelectorAll(cfg.bodySelector).forEach((el) => {
        let block = el;
        while (block && block.parentElement !== card) block = block.parentElement;
        if (block && block.parentElement === card) detailNodes.add(block);
      });
      if (detailNodes.size) {
        const isOpen = _healthExpandedCards[cfg.key] !== false;
        const detailWrap = document.createElement('div');
        detailWrap.setAttribute('data-health-detail', cfg.key);
        detailWrap.className = isOpen ? 'space-y-2.5' : 'space-y-2.5 hidden';
        const ordered = Array.from(card.children).filter((ch) => detailNodes.has(ch));
        if (ordered.length) {
          card.insertBefore(detailWrap, ordered[0]);
          if (periodSegEl) {
            const segRow = document.createElement('div');
            segRow.className = 'flex items-center justify-end';
            segRow.appendChild(periodSegEl);
            detailWrap.appendChild(segRow);
          }
          ordered.forEach((ch) => detailWrap.appendChild(ch));
        }
      }

      // Hide doctor-review footer until AI review actually populates text
      const docSpan = card.querySelector('[id^="healthDoc"]');
      if (docSpan && docSpan.parentElement) {
        const txt = (docSpan.textContent || '').trim();
        if (!txt || txt === 'No review yet.' || txt === '--') {
          docSpan.parentElement.classList.add('hidden');
        }
      }

      // Add subtle toggle chip in card header
      const header = card.firstElementChild;
      if (header) {
        const isOpen = _healthExpandedCards[cfg.key] !== false;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.setAttribute('data-health-toggle', cfg.key);
        btn.setAttribute('onclick', `toggleHealthCardDetail('${cfg.key}')`);
        btn.className = 'apple-badge-calm px-2.5 py-1 rounded-full text-[11px] font-semibold bg-[#F2E4DC]/70 dark:bg-white/10 text-[#352116] dark:text-[#E7E5E0] hover:bg-[#F2E4DC] dark:hover:bg-white/15 transition cursor-pointer shrink-0';
        btn.textContent = isOpen ? 'Hide' : 'Charts ›';
        header.appendChild(btn);
      }
    });
  }

  window.toggleHealthCardDetail = function (metric, forceOpen) {
    const detail = document.querySelector(`[data-health-detail="${metric}"]`);
    const btn = document.querySelector(`[data-health-toggle="${metric}"]`);
    if (!detail) return;
    const nextOpen = typeof forceOpen === 'boolean' ? forceOpen : detail.classList.contains('hidden');
    _healthExpandedCards[metric] = nextOpen;
    detail.classList.toggle('hidden', !nextOpen);
    if (btn) btn.textContent = nextOpen ? 'Hide' : 'Charts ›';
    if (nextOpen) {
      if (metric === 'hr') {
        const chosen = _healthHistory.find((h) => h.date === _selectedDate) || _healthHistory[0];
        if (chosen) renderHrChart(chosen);
      } else {
        renderPeriodChart(metric);
      }
    }
  };

  window.setHealthCardPeriod = function (metric, period) {
    _periods[metric] = period;
    _offsets[metric] = 0;
    document.querySelectorAll(`.health-pbtn-${metric}`).forEach((btn) => {
      const isAct = btn.getAttribute('data-period') === period;
      btn.className = isAct
        ? `health-pbtn-${metric} apple-seg-btn is-active px-2.5 py-1 rounded-lg bg-[#FFF9F6] dark:bg-white/10 text-[#352116] dark:text-[#F4F3EF] shadow-2xs cursor-pointer`
        : `health-pbtn-${metric} apple-seg-btn px-2.5 py-1 rounded-lg text-[#6F7C6B] dark:text-[#A3ACA2] hover:text-[#352116] dark:hover:text-[#F4F3EF] cursor-pointer`;
    });
    const detail = document.querySelector(`[data-health-detail="${metric}"]`);
    if (detail && detail.classList.contains('hidden')) {
      window.toggleHealthCardDetail(metric, true);
    } else {
      renderPeriodChart(metric);
    }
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

    const setDocRow = (el, text) => {
      if (!el) return;
      const clean = String(text || '').trim();
      const hasReview = Boolean(clean) && clean !== '--' && clean !== 'No review yet.';
      el.textContent = hasReview ? clean : '';
      if (el.parentElement) el.parentElement.classList.toggle('hidden', !hasReview);
    };

    if (!rev) {
      if (ovEl) ovEl.textContent = 'Click Generate Review for today\'s summary.';
      if (updEl) updEl.textContent = '';
      if (recsEl) { recsEl.innerHTML = ''; recsEl.classList.add('hidden'); }
      setDocRow(sEl, '');
      setDocRow(slEl, '');
      setDocRow(hrEl, '');
      setDocRow(calEl, '');
      return;
    }

    if (ovEl) ovEl.textContent = rev.overview || '';
    if (updEl) updEl.textContent = rev.generated_at ? `• Saved ${rev.generated_at}` : '';
    if (recsEl) {
      const recs = Array.isArray(rev.recommendations) ? rev.recommendations : [];
      if (recs.length) {
        recsEl.innerHTML = recs.map((r) => `<li>${escapeHtmlStr(r)}</li>`).join('');
        recsEl.classList.remove('hidden');
      } else {
        recsEl.innerHTML = '';
        recsEl.classList.add('hidden');
      }
    }
    setDocRow(sEl, rev.steps);
    setDocRow(slEl, rev.sleep);
    setDocRow(hrEl, rev.heart_rate);
    setDocRow(calEl, rev.calories);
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
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = '<i data-lucide="stethoscope" class="w-4 h-4"></i><span>AI Review</span>';
        if (window.lucide) lucide.createIcons({ root: btn });
      }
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
    const tokens = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;

    _hrChartInstance = new Chart(canvas.getContext('2d'), {
      type: 'bar',
      data: {
        labels,
        datasets: [
          {
            label: 'Heart Rate Range (bpm)',
            data: rangeData,
            backgroundColor: tokens ? tokens.catRose : '#9B536D',
            borderRadius: 4,
            borderSkipped: false,
            minBarLength: 5,
            maxBarThickness: 12,
            barPercentage: 0.5,
            categoryPercentage: 0.85,
          },
        ],
      },
      options: {
        animation: false,
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: tokens ? tokens.tooltipBg : '#352116',
            titleColor: tokens ? tokens.tooltipTitle : '#FFF9F6',
            bodyColor: tokens ? tokens.tooltipBody : '#FFF0E9',
            borderColor: tokens ? tokens.tooltipBorder : '#BABDB2',
            borderWidth: 1,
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
            ticks: { maxTicksLimit: 12, font: { size: 10 }, color: tokens ? tokens.muted : '#6F7C6B' },
          },
          y: {
            beginAtZero: false,
            suggestedMin: 45,
            grid: { color: tokens ? tokens.gridAlpha : 'rgba(186, 189, 178, 0.35)' },
            ticks: { font: { size: 10 }, color: tokens ? tokens.muted : '#6F7C6B' },
          },
        },
      },
    });

    // HR Zones Z1-Z5 stacked breakdown (#14)
    const zonesWrap = document.getElementById('healthHrZonesBarWrap');
    if (zonesWrap) {
      const zDefs = [
        { cls: 'health-hr-zone-1', label: 'Z1 Rest', color: '#6BA3D6', min: 0, max: 99, cnt: 0 },
        { cls: 'health-hr-zone-2', label: 'Z2 Light', color: '#526F5D', min: 100, max: 119, cnt: 0 },
        { cls: 'health-hr-zone-3', label: 'Z3 Fat Burn', color: '#B07D35', min: 120, max: 139, cnt: 0 },
        { cls: 'health-hr-zone-4', label: 'Z4 Cardio', color: '#C25E3A', min: 140, max: 159, cnt: 0 },
        { cls: 'health-hr-zone-5', label: 'Z5 Peak', color: '#9B536D', min: 160, max: 300, cnt: 0 },
      ];
      pts.forEach((p) => {
        const v = Number(p.bpm || p.avg || 0);
        const z = zDefs.find((d) => v >= d.min && v <= d.max);
        if (z) z.cnt += 1;
      });
      const totalPts = Math.max(1, pts.length);
      zonesWrap.classList.remove('hidden');
      zonesWrap.innerHTML = `
        <div class="flex h-2 w-full rounded-full overflow-hidden bg-black/[0.06] dark:bg-white/[0.08]">
          ${zDefs.filter((z) => z.cnt > 0).map((z) => {
            const pct = Math.round((z.cnt / totalPts) * 100);
            return `<div class="${z.cls}" style="width:${pct}%;background:${z.color};" title="${z.label}: ${pct}% (${z.cnt} pts)"></div>`;
          }).join('')}
        </div>
        <div class="flex flex-wrap items-center gap-2.5 text-[11px] text-[#6E726E] tabular-nums">
          ${zDefs.filter((z) => z.cnt > 0).map((z) => `<span class="inline-flex items-center gap-1"><span class="w-2 h-2 rounded-full" style="background:${z.color}"></span>${z.label} ${Math.round((z.cnt / totalPts) * 100)}%</span>`).join('')}
        </div>
      `;
    }
  }

  function renderDailyScore(target) {
    const totEl = document.getElementById('healthScoreTotal');
    const lblEl = document.getElementById('healthScoreLabel');
    const stEl = document.getElementById('healthScoreSteps');
    const slEl = document.getElementById('healthScoreSleep');
    const hrEl = document.getElementById('healthScoreHr');
    const calEl = document.getElementById('healthScoreCal');
    const arcEl = document.getElementById('healthReadinessRingArc');
    const ringsStrip = document.getElementById('healthActivityRingsStrip');
    const vitalsRow = document.getElementById('healthVitalsPillsRow');
    const waterBadge = document.getElementById('healthQuickWaterBadge');

    if (waterBadge) {
      const wMl = Number((target && target.water_ml) || 0);
      waterBadge.textContent = wMl > 0 ? `${wMl.toLocaleString('en-US')} / 2,000 ml` : '0 / 2,000 ml';
    }

    const sc = target && target.daily_score ? target.daily_score : null;
    if (!sc) {
      if (totEl) totEl.textContent = '--';
      if (lblEl) lblEl.textContent = '--';
      if (stEl) stEl.textContent = '--/35';
      if (slEl) slEl.textContent = '--/35';
      if (hrEl) hrEl.textContent = '--/15';
      if (calEl) calEl.textContent = '--/15';
      if (arcEl) arcEl.setAttribute('stroke-dashoffset', '213.6');
      return;
    }

    const bd = sc.breakdown || {};
    const totalScore = Math.max(0, Math.min(100, Number(sc.total || 0)));
    if (totEl) totEl.textContent = totalScore;
    if (lblEl) lblEl.textContent = resolveEnglishScoreLabel(sc);
    if (stEl) stEl.textContent = `${bd.steps || 0}/35`;
    if (slEl) slEl.textContent = `${bd.sleep || 0}/35`;
    if (hrEl) hrEl.textContent = `${bd.hr || 0}/15`;
    if (calEl) calEl.textContent = `${bd.calories || 0}/15`;
    if (arcEl) {
      const circ = 213.6;
      arcEl.setAttribute('stroke-dashoffset', String((circ * (1 - totalScore / 100)).toFixed(1)));
      arcEl.setAttribute('stroke', totalScore >= 75 ? '#526F5D' : (totalScore >= 50 ? '#B07D35' : '#C25E3A'));
    }
    if (ringsStrip && target) {
      const stPct = Math.min(100, Math.round((Number(target.steps || 0) / 10000) * 100));
      const slPct = Math.min(100, Math.round((Number(target.sleep_minutes || 0) / 480) * 100));
      const calPct = Math.min(100, Math.round((Number(target.active_calories || 0) / (_caloriesGoal || 700)) * 100));
      ringsStrip.innerHTML = `
        <span class="inline-flex items-center gap-1"><span class="w-2 h-2 rounded-full bg-[#526F5D]"></span>Steps ${stPct}%</span>
        <span class="inline-flex items-center gap-1"><span class="w-2 h-2 rounded-full bg-[#6D5BA3]"></span>Sleep ${slPct}%</span>
        <span class="inline-flex items-center gap-1"><span class="w-2 h-2 rounded-full bg-[#C25E3A]"></span>Cal ${calPct}%</span>
      `;
    }
    if (vitalsRow && target) {
      const pills = [];
      if (Number(target.spo2 || 0) > 0) pills.push(`SpO2 ${target.spo2}%`);
      if (Number(target.hrv_ms || 0) > 0) pills.push(`HRV ${Math.round(target.hrv_ms)} ms`);
      if (Number(target.weight_kg || 0) > 0) pills.push(`${Number(target.weight_kg).toFixed(1)} kg`);
      const sleepDeficitMin = Number(target.sleep_minutes || 0) > 0 ? Math.max(0, 480 - Number(target.sleep_minutes)) : 0;
      if (sleepDeficitMin >= 30) pills.push(`Sleep debt -${formatSleepHoursShort(sleepDeficitMin)}`);
      if (pills.length) {
        vitalsRow.classList.remove('hidden');
        vitalsRow.innerHTML = pills.map((p) => `<span class="px-2 py-0.5 rounded-full bg-white/80 dark:bg-white/[0.08] text-[11px] font-semibold text-[#352116] dark:text-[#F4F5F3] tabular-nums">${escapeHtmlStr(p)}</span>`).join('');
      } else {
        vitalsRow.classList.add('hidden');
      }
    }

    // 4-segment Sleep Stage Bar (#24)
    const stageBarWrap = document.getElementById('healthSleepStageBarWrap');
    if (stageBarWrap && target) {
      const deep = Number(target.deep_sleep_min || 0);
      const light = Number(target.light_sleep_min || 0);
      const rem = Number(target.rem_sleep_min || 0);
      const awake = Number(target.awake_min || 0);
      const sumStages = deep + light + rem + awake;
      if (sumStages > 0) {
        const segs = [
          { k: 'Deep', v: deep, c: '#4A3F7A' },
          { k: 'Light', v: light, c: '#6D5BA3' },
          { k: 'REM', v: rem, c: '#A899DA' },
          { k: 'Awake', v: awake, c: '#C25E3A' },
        ].filter((s) => s.v > 0);
        stageBarWrap.classList.remove('hidden');
        stageBarWrap.innerHTML = `
          <div class="health-sleep-stage-bar flex h-2 w-full rounded-full overflow-hidden bg-black/[0.06] dark:bg-white/[0.08]">
            ${segs.map((s) => `<div style="width:${((s.v / sumStages) * 100).toFixed(1)}%;background:${s.c};" title="${s.k}: ${s.v}m (${Math.round((s.v / sumStages) * 100)}%)"></div>`).join('')}
          </div>
          <div class="flex flex-wrap items-center gap-2.5 text-[11px] text-[#6E726E] tabular-nums">
            ${segs.map((s) => `<span class="inline-flex items-center gap-1"><span class="w-2 h-2 rounded-full" style="background:${s.c}"></span>${s.k} ${Math.round((s.v / sumStages) * 100)}%</span>`).join('')}
          </div>
        `;
      } else {
        stageBarWrap.classList.add('hidden');
      }
    }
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

  function syncHealthDateDropdownUI(selEl) {
    const lblEl = document.getElementById('healthDateDropdownLabel');
    const menuEl = document.getElementById('healthDateDropdownMenu');
    if (lblEl && selEl) {
      const opt = selEl.options && selEl.selectedIndex >= 0 ? selEl.options[selEl.selectedIndex] : null;
      lblEl.textContent = opt ? opt.textContent : (selEl.value || '--');
    }
    if (menuEl && selEl) {
      const latestBtn = `<button type="button" onclick="jumpHealthLatestDay()" class="w-full text-left px-2.5 py-1.5 mb-1 rounded-xl font-bold text-[#526F5D] dark:text-[#A7D7B8] bg-[#EEF1ED] dark:bg-white/[0.08] hover:opacity-85 transition cursor-pointer">Latest with data</button>`;
      menuEl.innerHTML = latestBtn + Array.from(selEl.options || []).map((o) => {
        const active = o.value === selEl.value;
        return `<button type="button" data-health-date="${escapeHtmlStr(o.value)}" onclick="selectHealthDropdownDate(this.dataset.healthDate)" class="w-full text-left px-2.5 py-1.5 rounded-xl font-bold transition cursor-pointer ${active ? 'bg-[#3E5247] text-[#FFF9F6]' : 'text-[#352116] dark:text-[#F4F3EF] hover:bg-[#F2E4DC] dark:hover:bg-white/10'}">${escapeHtmlStr(o.textContent)}</button>`;
      }).join('');
    }
  }

  window.jumpHealthLatestDay = function () {
    const latestWithSteps = _healthHistory.find((h) => Number(h.steps || 0) > 0) || _healthHistory[0];
    if (latestWithSteps && latestWithSteps.date) {
      window.selectHealthDropdownDate(latestWithSteps.date);
    }
  };

  window.toggleHealthDateDropdown = function (ev) {
    if (ev && ev.stopPropagation) ev.stopPropagation();
    const menuEl = document.getElementById('healthDateDropdownMenu');
    if (!menuEl) return;
    menuEl.classList.toggle('hidden');
    if (!menuEl.classList.contains('hidden') && !window._healthDateOutsideBound) {
      window._healthDateOutsideBound = true;
      document.addEventListener('click', () => {
        const m = document.getElementById('healthDateDropdownMenu');
        if (m) m.classList.add('hidden');
      });
    }
  };

  window.selectHealthDropdownDate = function (dateIso) {
    const sel = document.getElementById('dashHealthDateSelect');
    const menuEl = document.getElementById('healthDateDropdownMenu');
    if (menuEl) menuEl.classList.add('hidden');
    if (!sel) return;
    sel.value = dateIso;
    window.renderSelectedHealthDay();
  };

  window.renderSelectedHealthDay = function () {
    _initHealthCalmTiles();
    const sel = document.getElementById('dashHealthDateSelect');
    if (!sel || !_healthHistory.length) return;
    const chosen = _healthHistory.find((h) => h.date === sel.value) || _healthHistory[0];
    syncHealthDateDropdownUI(sel);
    _offsets.steps = 0;
    _offsets.sleep = 0;
    _offsets.calories = 0;
    renderDayTarget(chosen);
    if (_healthExpandedCards.steps) renderPeriodChart('steps');
    if (_healthExpandedCards.sleep) renderPeriodChart('sleep');
    if (_healthExpandedCards.calories) renderPeriodChart('calories');
  };

  window.shiftSelectedHealthDay = function (delta) {
    const sel = document.getElementById('dashHealthDateSelect');
    if (!sel || !sel.options || sel.options.length === 0) return;
    // Options are sorted newest-first (index 0 = latest), so delta < 0 (prev/older) => index + 1
    const curIdx = sel.selectedIndex >= 0 ? sel.selectedIndex : 0;
    const nextIdx = delta < 0
      ? Math.min(sel.options.length - 1, curIdx + 1)
      : Math.max(0, curIdx - 1);
    if (nextIdx !== curIdx) {
      sel.selectedIndex = nextIdx;
      sel.value = sel.options[nextIdx].value;
      window.renderSelectedHealthDay();
    }
  };

  async function ensureHealthSeriesLoaded() {
    if (_allDaysSeriesLoaded) return true;
    if (_allDaysSeriesPromise) return _allDaysSeriesPromise;
    _allDaysSeriesPromise = (async () => {
      try {
        const res = await fetch('/api/health-metrics/summary?days=365&include_series=true');
        if (!res.ok) return false;
        const data = await res.json();
        if (Array.isArray(data.all_days_lite)) _allDaysLite = data.all_days_lite;
        _allDaysSeriesLoaded = true;
        return true;
      } catch (_) {
        return false;
      } finally {
        _allDaysSeriesPromise = null;
      }
    })();
    return _allDaysSeriesPromise;
  }

  function renderHealthHistoryTable() {
    const tbody = document.getElementById('healthHistoryTableBody');
    const expandBtn = document.getElementById('healthHistoryExpandBtn');
    if (!tbody) return;
    if (!_healthHistory.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="py-3 text-[#9BA59D]">No health data yet.</td></tr>';
      if (expandBtn) expandBtn.classList.add('hidden');
      return;
    }
    const expanded = Boolean(window._healthHistoryExpanded);
    const visibleRows = expanded ? _healthHistory : _healthHistory.slice(0, 7);
    if (expandBtn) {
      if (_healthHistory.length > 7) {
        expandBtn.classList.remove('hidden');
        expandBtn.textContent = expanded ? 'Show less' : `Show all (${_healthHistory.length})`;
      } else {
        expandBtn.classList.add('hidden');
      }
    }
    tbody.innerHTML = visibleRows
      .map((h) => {
        const s = Number(h.steps || 0) > 0 ? Number(h.steps).toLocaleString('en-US') : '--';
        const win = (h.bed_time || h.wake_time) ? `${h.bed_time || '--'} -> ${h.wake_time || '--'}` : '';
        const slLabel = resolveEnglishSleepLabel(h);
        const sl = (slLabel && slLabel !== '--') ? slLabel : '--';
        const hrMain = Number(h.resting_hr || h.avg_hr || 0);
        const hrRange = (h.min_hr && h.max_hr) ? `${h.min_hr}-${h.max_hr} bpm` : '';
        const hrTxt = hrMain > 0 ? `${hrMain} bpm` : '--';
        const cal = Math.round(Number(h.active_calories || 0));
        const calTxt = cal > 0 ? `${cal.toLocaleString('en-US')} kcal` : '--';
        const scVal = h.daily_score ? Number(h.daily_score.total || 0) : null;
        const scHtml = scVal !== null
          ? `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-bold bg-[#EEF1ED] text-[#3E5247]">${scVal}</span>`
          : '<span class="text-[#9BA59D]">--</span>';
        return `
          <tr class="hover:bg-[#F2E4DC]/50 dark:hover:bg-white/5 cursor-pointer transition-colors" data-health-date="${escapeHtmlStr(h.date)}" onclick="const sel=document.getElementById('dashHealthDateSelect'); if(sel){sel.value=this.dataset.healthDate; renderSelectedHealthDay();}">
            <td class="py-2.5 pr-3 font-semibold text-[#111312] dark:text-[#F4F3EF] whitespace-nowrap">${escapeHtmlStr(h.date || '--')}</td>
            <td class="py-2.5 pr-3">${scHtml}</td>
            <td class="py-2.5 pr-3 text-[#352116] dark:text-[#E7E5E0]">${s}</td>
            <td class="py-2.5 pr-3 text-[#352116] dark:text-[#E7E5E0]" title="${escapeHtmlStr(win)}">${sl}</td>
            <td class="py-2.5 pr-3 text-[#352116] dark:text-[#E7E5E0]" title="${escapeHtmlStr(hrRange)}">${hrTxt}</td>
            <td class="py-2.5 text-right text-[#6F7C6B] dark:text-[#A3ACA2]">${calTxt}</td>
          </tr>
        `;
      })
      .join('');
  }

  window.toggleHealthHistoryExpand = function () {
    window._healthHistoryExpanded = !window._healthHistoryExpanded;
    renderHealthHistoryTable();
  };

  let _healthLoadSeq = 0;

  window.loadHealthSummary = async function (forceSeriesReload = false) {
    const stepsEl = document.getElementById('dashHealthSteps');
    if (!stepsEl) return;
    const reqSeq = ++_healthLoadSeq;

    const selEl = document.getElementById('dashHealthDateSelect');
    const retryHost = document.getElementById('healthErrorRetryBanner');
    if (retryHost) retryHost.remove();
    const kpiIds = ['dashHealthSteps', 'dashHealthSleep', 'dashHealthHr', 'dashHealthKcal'];
    if (!_healthHistory.length) {
      kpiIds.forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.classList.add('skeleton', 'rounded-md');
      });
    }
    try {
      const res = await fetch('/api/health-metrics/summary?days=365');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (reqSeq !== _healthLoadSeq) return;
      kpiIds.forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.classList.remove('skeleton', 'rounded-md');
      });

      _healthHistory = Array.isArray(data.history) ? data.history : [];
      _allDaysLite = Array.isArray(data.all_days_lite) ? data.all_days_lite : _healthHistory;
      if (forceSeriesReload) {
        _allDaysSeriesLoaded = false;
        _allDaysSeriesPromise = null;
      }
      _analytics = data.analytics || null;
      _todayDate = data.today_date || '';
      _caloriesGoal = Number(data.calories_goal || 700);

      const hasRealDayData = (row) => {
        if (!row) return false;
        const steps = Number(row.steps || 0);
        const hasHr = Number(row.avg_hr || row.resting_hr || 0) > 0 || (Array.isArray(row.hr_points) && row.hr_points.length > 0);
        const hasCal = Number(row.active_calories || 0) > 0;
        return steps > 0 || (hasHr && hasCal);
      };

      const prevSelectedDate = _selectedDate || '';
      const todayRow = data.today || _healthHistory.find((h) => h.date === _todayDate) || null;
      const explicitTarget = prevSelectedDate ? _healthHistory.find((h) => h.date === prevSelectedDate) : null;
      let target = explicitTarget || todayRow || data.latest || null;
      if (!explicitTarget && !hasRealDayData(target)) {
        const latestWithSteps = _healthHistory.find((h) => Number(h.steps || 0) > 0)
          || _healthHistory.find((h) => hasRealDayData(h))
          || null;
        if (latestWithSteps) target = latestWithSteps;
      }

      if (selEl) {
        if (_healthHistory.length > 0) {
          selEl.innerHTML = _healthHistory
            .map((h) => {
              const isToday = h.date === _todayDate;
              const label = isToday
                ? (hasRealDayData(h) ? `${h.date} (Today)` : `${h.date} (No data yet)`)
                : h.date;
              return `<option value="${escapeHtmlStr(h.date)}">${escapeHtmlStr(label)}</option>`;
            })
            .join('');
          if (target && target.date) selEl.value = target.date;
          syncHealthDateDropdownUI(selEl);
        }
      }

      renderDayTarget(target);
      if (_healthExpandedCards.steps) renderPeriodChart('steps');
      if (_healthExpandedCards.sleep) renderPeriodChart('sleep');
      if (_healthExpandedCards.calories) renderPeriodChart('calories');
      if (typeof window.loadHealthWorkouts === 'function') {
        window.loadHealthWorkouts();
      }
      renderHealthHistoryTable();
      if (typeof _loadHealthV3Extras === 'function') _loadHealthV3Extras();
    } catch (e) {
      console.error('loadHealthSummary error:', e);
      kpiIds.forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.classList.remove('skeleton', 'rounded-md');
      });
      const sec = document.getElementById('section-health');
      if (sec && typeof window.renderErrorRetry === 'function') {
        let banner = document.getElementById('healthErrorRetryBanner');
        if (!banner) {
          banner = document.createElement('div');
          banner.id = 'healthErrorRetryBanner';
          banner.className = 'mb-4';
          sec.prepend(banner);
        }
        window.renderErrorRetry(banner, 'Failed to load Health summary.', () => window.loadHealthSummary());
      }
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

  let _workoutsAll = [];
  let _workoutsCalMonth = '';
  let _workoutsSelectedDate = '';
  let _workoutsSelectedId = '';
  let _workoutsConfigured = true;
  let _workoutLeafletMap = null;
  let _workoutLeafletLoading = null;
  let _workoutStreamsCache = {};
  let _workoutCharts = [];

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
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function safeHttpUrl(val) {
    const s = String(val || '').trim();
    return /^https?:\/\//i.test(s) ? s : '';
  }

  function decodeGooglePolyline(encoded) {
    if (!encoded) return [];
    const pts = [];
    let idx = 0;
    let lat = 0;
    let lng = 0;
    while (idx < encoded.length) {
      let b = 0;
      let shift = 0;
      let result = 0;
      do {
        b = encoded.charCodeAt(idx++) - 63;
        result |= (b & 0x1f) << shift;
        shift += 5;
      } while (b >= 0x20);
      lat += (result & 1) ? ~(result >> 1) : (result >> 1);
      shift = 0;
      result = 0;
      do {
        b = encoded.charCodeAt(idx++) - 63;
        result |= (b & 0x1f) << shift;
        shift += 5;
      } while (b >= 0x20);
      lng += (result & 1) ? ~(result >> 1) : (result >> 1);
      pts.push([lat / 1e5, lng / 1e5]);
    }
    return pts;
  }

  function ensureWorkoutLeaflet() {
    if (window.L) return Promise.resolve(window.L);
    if (typeof window.ensureLeaflet === 'function') return window.ensureLeaflet();
    if (_workoutLeafletLoading) return _workoutLeafletLoading;
    _workoutLeafletLoading = new Promise((resolve, reject) => {
      if (!document.getElementById('leaflet-css')) {
        const link = document.createElement('link');
        link.id = 'leaflet-css';
        link.rel = 'stylesheet';
        link.href = '/static/vendor/leaflet/leaflet.css';
        link.onerror = () => { link.href = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css'; };
        document.head.appendChild(link);
      }
      if (document.getElementById('leaflet-js')) {
        if (window.L) { resolve(window.L); return; }
        const wait = setInterval(() => {
          if (window.L) { clearInterval(wait); resolve(window.L); }
        }, 60);
        setTimeout(() => {
          clearInterval(wait);
          if (!window.L) {
            _workoutLeafletLoading = null;
            reject(new Error('Leaflet load timeout'));
          }
        }, 8000);
        return;
      }
      const script = document.createElement('script');
      script.id = 'leaflet-js';
      script.src = '/static/vendor/leaflet/leaflet.js';
      script.onload = () => resolve(window.L);
      script.onerror = () => {
        const fb = document.createElement('script');
        fb.src = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js';
        fb.onload = () => resolve(window.L);
        fb.onerror = (err) => {
          _workoutLeafletLoading = null;
          script.remove();
          reject(err);
        };
        document.head.appendChild(fb);
      };
      document.head.appendChild(script);
    });
    return _workoutLeafletLoading;
  }

  let _workoutsSportFilter = 'all';

  function _getFilteredWorkouts() {
    if (_workoutsSportFilter === 'all') return _workoutsAll;
    return _workoutsAll.filter((w) => String(w.sport_type || 'Workout') === _workoutsSportFilter);
  }

  function _renderWorkoutSportFilterBar() {
    const bar = document.getElementById('healthWorkoutsSportFilterBar');
    if (!bar) return;
    const counts = {};
    _workoutsAll.forEach((w) => {
      const sp = String(w.sport_type || 'Workout');
      counts[sp] = (counts[sp] || 0) + 1;
    });
    const sports = Object.keys(counts).sort((a, b) => counts[b] - counts[a]);
    if (sports.length <= 1) {
      bar.classList.add('hidden');
      return;
    }
    bar.classList.remove('hidden');
    const items = [['all', `All (${_workoutsAll.length})`], ...sports.map((s) => [s, `${s} (${counts[s]})`])];
    bar.innerHTML = items.map(([k, lbl]) => {
      const active = _workoutsSportFilter === k;
      return `<button type="button" data-sport="${escapeHtmlStr(k)}" onclick="setWorkoutSportFilter(this.dataset.sport)" aria-pressed="${active ? 'true' : 'false'}" class="px-2.5 py-1 rounded-full text-[11px] font-semibold transition cursor-pointer ${active ? 'bg-[#3E5247] text-white' : 'bg-[#F4F3EF] dark:bg-white/[0.08] text-[#6E726E] dark:text-[#9CA39E] hover:text-[#111312] dark:hover:text-[#F4F5F3]'}">${escapeHtmlStr(lbl)}</button>`;
    }).join('');
  }

  window.setWorkoutSportFilter = function (sport) {
    _workoutsSportFilter = sport || 'all';
    _renderWorkoutSportFilterBar();
    renderWorkoutsCalendar();
    renderSelectedDayWorkouts();
  };

  function renderWorkoutsCalendar() {
    const grid = document.getElementById('healthWorkoutsCalGrid');
    const label = document.getElementById('healthWorkoutsCalMonthLabel');
    if (!grid) return;
    _renderWorkoutSportFilterBar();

    const now = new Date();
    const targetMonth = _workoutsCalMonth || `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
    _workoutsCalMonth = targetMonth;
    const parts = targetMonth.split('-');
    const year = parseInt(parts[0], 10);
    const month = parseInt(parts[1], 10);
    if (label) label.textContent = `${String(month).padStart(2, '0')}/${year}`;

    const byDate = {};
    _getFilteredWorkouts().forEach((w) => {
      const dk = String(w.date || '').slice(0, 10);
      if (!dk) return;
      if (!byDate[dk]) byDate[dk] = [];
      byDate[dk].push(w);
    });

    const firstDay = new Date(year, month - 1, 1);
    const startOffset = (firstDay.getDay() + 6) % 7;
    const daysInMonth = new Date(year, month, 0).getDate();
    const todayKey = toIsoDate(new Date());

    let html = '';
    for (let i = 0; i < startOffset; i++) {
      html += '<div class="aspect-square w-full rounded-xl bg-transparent"></div>';
    }

    let activeDaysInMonth = 0;
    for (let d = 1; d <= daysInMonth; d++) {
      const dd = String(d).padStart(2, '0');
      const dateKey = `${year}-${String(month).padStart(2, '0')}-${dd}`;
      const list = byDate[dateKey] || [];
      const count = list.length;
      if (count > 0) activeDaysInMonth += 1;
      const isSelected = _workoutsSelectedDate === dateKey;
      const isToday = todayKey === dateKey;

      let cellClass = 'bg-[#F4F3EF] dark:bg-white/5 border-transparent text-[#111312] dark:text-[#E7E5E0] hover:bg-[#EAE8E2] dark:hover:bg-white/10 font-semibold';
      if (count >= 2) {
        cellClass = 'bg-[#2E7A80] border-[#246267] text-white font-extrabold hover:opacity-95';
      } else if (count === 1) {
        cellClass = 'bg-[#526F5D] border-[#425B4C] text-white font-bold hover:opacity-95';
      } else if (isToday) {
        cellClass = 'bg-[#D8EBE4] dark:bg-[#2A4239] border-[#526F5D] text-[#111312] dark:text-[#E7E5E0] font-extrabold';
      }

      if (isSelected) {
        cellClass += ' ring-2 ring-[#C25E3A] ring-offset-1 shadow-xs';
      }

      html += `
        <button type="button" onclick="selectWorkoutDate('${dateKey}')"
          class="aspect-square w-full rounded-xl border ${cellClass} flex flex-col items-center justify-center p-1 transition cursor-pointer">
          <span class="text-[11px] leading-none tabular-nums">${d}</span>
        </button>
      `;
    }

    grid.innerHTML = html;
    const footerEl = document.getElementById('healthWorkoutsCalFooter');
    if (footerEl) {
      footerEl.innerHTML = `
        <span>${activeDaysInMonth} active day${activeDaysInMonth === 1 ? '' : 's'} this month</span>
        <span class="font-bold text-[#3E5247]">Click a day to view</span>
      `;
    }
  }

  function renderSelectedDayWorkouts() {
    const headerEl = document.getElementById('healthWorkoutsDayHeader');
    const countEl = document.getElementById('healthWorkoutsDayCount');
    const listEl = document.getElementById('healthWorkoutsDayList');
    if (!listEl) return;

    if (headerEl) headerEl.textContent = _workoutsSelectedDate ? _workoutsSelectedDate : 'All recent';
    const filteredAll = _getFilteredWorkouts();
    const dayItems = _workoutsSelectedDate
      ? filteredAll.filter((w) => String(w.date || '').slice(0, 10) === _workoutsSelectedDate)
      : filteredAll.slice(0, 10);

    if (countEl) countEl.textContent = `${dayItems.length} session${dayItems.length === 1 ? '' : 's'}`;

    if (!dayItems.length) {
      const msg = !_workoutsConfigured
        ? 'Strava is not configured yet.'
        : (_workoutsSelectedDate ? `No workouts on ${_workoutsSelectedDate}.` : 'No workouts synced yet.');
      listEl.innerHTML = `<div class="py-3 text-xs text-[#9BA59D] text-center">${escapeHtmlStr(msg)}</div>`;
      return;
    }

    listEl.innerHTML = dayItems.map((w) => {
      const sid = String(w.strava_id || '');
      const active = sid === String(_workoutsSelectedId || '');
      const icon = sportIconName(w.sport_type);
      const cls = active
        ? 'bg-[#3E5247] text-[#FFF9F6] border-[#3E5247] shadow-xs'
        : 'bg-[#FFF9F6] dark:bg-white/5 text-[#352116] dark:text-[#F4F3EF] border-[#BABDB2]/70 dark:border-white/10 hover:bg-[#FFF0E9] dark:hover:bg-white/10';
      const subCls = active ? 'text-[#DCE5DF]' : 'text-[#6F7C6B] dark:text-[#A3ACA2]';
      const subParts = [w.start_time || '--', w.duration_label || '0m'];
      if (Number(w.distance_km || 0) > 0) subParts.push(`${Number(w.distance_km).toFixed(2)} km`);
      if (Number(w.calories || 0) > 0) subParts.push(`${Math.round(Number(w.calories))} kcal`);
      return `
        <button type="button" data-workout-id="${escapeHtmlStr(sid)}" onclick="selectWorkoutItem(this.dataset.workoutId)"
          class="w-full text-left px-3 py-2 rounded-xl border ${cls} flex items-center justify-between gap-2.5 transition cursor-pointer">
          <div class="flex items-center gap-2 min-w-0">
            <i data-lucide="${icon}" class="w-3.5 h-3.5 shrink-0"></i>
            <div class="min-w-0">
              <div class="text-xs font-extrabold truncate">${escapeHtmlStr(w.name || w.sport_type || 'Workout')}</div>
              <div class="text-[11px] ${subCls} truncate">${escapeHtmlStr(subParts.join(' · '))}</div>
            </div>
          </div>
          <span class="text-[11px] font-bold shrink-0 ${subCls}">${escapeHtmlStr(w.sport_type || 'Workout')}</span>
        </button>
      `;
    }).join('');

    if (window.lucide) {
      lucide.createIcons({ root: listEl });
    }
  }

  function destroyWorkoutCharts() {
    if (_workoutCharts.length) {
      _workoutCharts.forEach((ch) => {
        try { ch.destroy(); } catch (_) {}
      });
      _workoutCharts = [];
    }
  }

  let _workoutTrackLatLngs = [];
  let _workoutHoverMarker = null;

  function _syncWorkoutMapHoverMarker(idx, totalLen) {
    if (!_workoutLeafletMap || !_workoutTrackLatLngs.length || !window.L) return;
    const ratio = totalLen > 1 ? Math.max(0, Math.min(1, idx / (totalLen - 1))) : 0;
    const ptIdx = Math.min(_workoutTrackLatLngs.length - 1, Math.round(ratio * (_workoutTrackLatLngs.length - 1)));
    const pt = _workoutTrackLatLngs[ptIdx];
    if (!pt) return;
    if (!_workoutHoverMarker) {
      _workoutHoverMarker = window.L.circleMarker(pt, {
        radius: 6,
        color: '#FFFFFF',
        weight: 2,
        fillColor: '#C25E3A',
        fillOpacity: 1,
      }).addTo(_workoutLeafletMap);
    } else {
      _workoutHoverMarker.setLatLng(pt);
    }
  }

  function renderWorkoutAreaChart(canvasId, labels, data, colorHex, fillRgba, unit) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || !window.Chart) return;
    const tokens = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
    const ch = new window.Chart(canvas.getContext('2d'), {
      type: 'line',
      data: {
        labels,
        datasets: [{
          data,
          borderColor: colorHex,
          backgroundColor: fillRgba,
          borderWidth: 2,
          fill: true,
          tension: 0.3,
          pointRadius: 0,
          pointHitRadius: 10,
          pointStyle: 'circle',
        }],
      },
      options: {
        animation: false,
        responsive: true,
        maintainAspectRatio: false,
        onHover: (evt, elements) => {
          if (elements && elements.length > 0) {
            _syncWorkoutMapHoverMarker(elements[0].index, labels.length);
          }
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: tokens ? tokens.tooltipBg : '#18181B',
            titleColor: tokens ? tokens.tooltipTitle : '#FFFFFF',
            bodyColor: tokens ? tokens.tooltipBody : '#E4E4E7',
            borderColor: tokens ? tokens.tooltipBorder : 'rgba(255,255,255,0.1)',
            borderWidth: 1,
            usePointStyle: true,
            boxWidth: 8,
            boxHeight: 8,
            boxPadding: 5,
            callbacks: {
              labelPointStyle: () => ({ pointStyle: 'circle', rotation: 0 }),
              label: (ctx) => `${ctx.parsed.y} ${unit}`,
            },
          },
        },
        scales: {
          x: {
            ticks: { maxTicksLimit: 6, color: tokens ? tokens.muted : '#71717A', font: { size: 10 } },
            grid: { display: false },
          },
          y: {
            ticks: { maxTicksLimit: 4, color: tokens ? tokens.muted : '#71717A', font: { size: 10 } },
            grid: { color: tokens ? tokens.gridAlpha : 'rgba(24,24,27,0.06)' },
          },
        },
      },
    });
    _workoutCharts.push(ch);
  }

  function renderWorkoutStreamsCharts(streams, expectedSid) {
    if (String(_workoutsSelectedId || '') !== String(expectedSid || '')) return;
    const container = document.getElementById('healthWorkoutChartsSection');
    if (!container) return;
    destroyWorkoutCharts();

    const labels = (streams && streams.time_labels) || [];
    const spd = (streams && streams.speed_kmh) || [];
    const alt = (streams && streams.altitude) || [];
    const hr = (streams && streams.heartrate) || [];
    const splits = (streams && streams.splits_km) || [];

    if (!streams || (!spd.length && !alt.length && !hr.length && !splits.length)) {
      container.innerHTML = '<div class="rounded-xl border border-[#BABDB2]/50 bg-[#FFF0E9]/20 p-3 text-[11px] text-[#6F7C6B]">No time-series speed, elevation, or heart rate stream recorded for this activity.</div>';
      return;
    }

    let cHtml = '';
    if (spd.length) {
      cHtml += `
        <div class="rounded-xl border border-[#BABDB2]/70 bg-[#FFF0E9]/20 p-3 space-y-1.5">
          <div class="flex items-center justify-between text-[11px]">
            <span class="font-extrabold text-[#352116]">Speed Profile</span>
            <span class="text-[#6F7C6B] font-semibold">km/h</span>
          </div>
          <div class="h-32 w-full"><canvas id="workoutChartSpeed"></canvas></div>
        </div>
      `;
    }
    if (alt.length) {
      cHtml += `
        <div class="rounded-xl border border-[#BABDB2]/70 bg-[#FFF0E9]/20 p-3 space-y-1.5">
          <div class="flex items-center justify-between text-[11px]">
            <span class="font-extrabold text-[#352116]">Elevation Profile</span>
            <span class="text-[#6F7C6B] font-semibold">meters</span>
          </div>
          <div class="h-32 w-full"><canvas id="workoutChartElev"></canvas></div>
        </div>
      `;
    }
    if (hr.length) {
      cHtml += `
        <div class="rounded-xl border border-[#BABDB2]/70 bg-[#FFF0E9]/20 p-3 space-y-1.5">
          <div class="flex items-center justify-between text-[11px]">
            <span class="font-extrabold text-[#352116]">Heart Rate Profile</span>
            <span class="text-[#6F7C6B] font-semibold">bpm</span>
          </div>
          <div class="h-32 w-full"><canvas id="workoutChartHr"></canvas></div>
        </div>
      `;
    }
    if (splits.length) {
      const maxSpd = Math.max(...splits.map((s) => Number(s.avg_speed_kmh || 0)), 1);
      cHtml += `
        <div class="rounded-xl border border-[#BABDB2]/70 bg-[#FFF0E9]/20 p-3 space-y-2">
          <div class="flex items-center justify-between text-[11px]">
            <span class="font-extrabold text-[#352116]">Kilometer Splits</span>
            <span class="text-[#6F7C6B] font-semibold">Pace · Speed</span>
          </div>
          <div class="space-y-1.5">
            ${splits.map((s) => {
              const pct = Math.max(12, Math.min(100, Math.round((Number(s.avg_speed_kmh || 0) / maxSpd) * 100)));
              return `
                <div class="grid grid-cols-12 items-center gap-2 text-[11px] tabular-nums">
                  <div class="col-span-3 font-bold text-[#352116]">${escapeHtmlStr(s.label)}</div>
                  <div class="col-span-5 h-2.5 rounded-full bg-[#BABDB2]/30 overflow-hidden">
                    <div class="h-full rounded-full bg-[#2E7A80]" style="width: ${pct}%"></div>
                  </div>
                  <div class="col-span-4 text-right font-bold text-[#3E5247]">${escapeHtmlStr(s.pace_label || '--')} · ${s.avg_speed_kmh} km/h</div>
                </div>
              `;
            }).join('')}
          </div>
        </div>
      `;
    }

    container.innerHTML = cHtml;
    const wt = typeof window.getChartThemeTokens === 'function' ? window.getChartThemeTokens() : null;
    if (spd.length) renderWorkoutAreaChart('workoutChartSpeed', labels, spd, wt ? wt.catBlue : '#3B6B9B', wt && wt.isDark ? 'rgba(107,163,214,0.16)' : 'rgba(59,107,155,0.12)', 'km/h');
    if (alt.length) renderWorkoutAreaChart('workoutChartElev', labels, alt, wt ? wt.catMint : '#526F5D', wt && wt.isDark ? 'rgba(99,146,120,0.16)' : 'rgba(82,111,93,0.12)', 'm');
    if (hr.length) renderWorkoutAreaChart('workoutChartHr', labels, hr, wt ? wt.catRose : '#9B536D', wt && wt.isDark ? 'rgba(201,126,153,0.16)' : 'rgba(155,83,109,0.12)', 'bpm');
  }

  let _pendingWorkoutStreams = null;
  let _pendingWorkoutMap = null;

  function _mountPendingWorkoutStreams() {
    if (_workoutDetailTab !== 'streams') return;
    if (_pendingWorkoutStreams && _pendingWorkoutStreams.sid === String(_workoutsSelectedId || '')) {
      const { data, sid } = _pendingWorkoutStreams;
      _pendingWorkoutStreams = null;
      renderWorkoutStreamsCharts(data, sid);
    }
    if (_pendingWorkoutMap && _pendingWorkoutMap.sid === String(_workoutsSelectedId || '')) {
      const { sid, pts, startLl } = _pendingWorkoutMap;
      _pendingWorkoutMap = null;
      ensureWorkoutLeaflet().then((L) => {
        if (String(_workoutsSelectedId || '') !== sid || _workoutDetailTab !== 'streams') return;
        const mapEl = document.getElementById('healthWorkoutRouteMap');
        if (!mapEl || !L) return;
        if (_workoutLeafletMap) {
          try { _workoutLeafletMap.remove(); } catch (_) {}
          _workoutLeafletMap = null;
        }
        const center = pts.length ? pts[0] : [Number(startLl[0]), Number(startLl[1])];
        const map = L.map(mapEl, { zoomControl: true, attributionControl: false }).setView(center, 15);
        _workoutLeafletMap = map;
        L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19 }).addTo(map);
        if (pts.length > 1) {
          _workoutTrackLatLngs = pts;
          _workoutHoverMarker = null;
          const line = L.polyline(pts, { color: '#526F5D', weight: 4, opacity: 0.92 }).addTo(map);
          L.circleMarker(pts[0], { radius: 5, color: '#2D6A4F', fillColor: '#2D6A4F', fillOpacity: 1 }).addTo(map);
          L.circleMarker(pts[pts.length - 1], { radius: 5, color: '#C25E3A', fillColor: '#C25E3A', fillOpacity: 1 }).addTo(map);
          map.fitBounds(line.getBounds(), { padding: [18, 18] });
        } else if (startLl) {
          L.circleMarker([Number(startLl[0]), Number(startLl[1])], { radius: 6, color: '#526F5D', fillColor: '#526F5D', fillOpacity: 1 }).addTo(map);
        }
        setTimeout(() => { try { map.invalidateSize(); } catch (_) {} }, 120);
      }).catch((err) => {
        console.debug('Workout Leaflet map skipped:', err);
      });
    }
  }

  window.setWorkoutDetailTab = function (tab) {
    _workoutDetailTab = ['overview', 'splits', 'streams'].includes(tab) ? tab : 'overview';
    const panel = document.getElementById('healthWorkoutDetailPanel');
    if (!panel) return;
    panel.querySelectorAll('[data-workout-tab]').forEach((btn) => {
      const active = btn.getAttribute('data-workout-tab') === _workoutDetailTab;
      btn.classList.toggle('is-active', active);
      btn.classList.toggle('bg-[#FFF9F6]', active);
      btn.classList.toggle('dark:bg-white/10', active);
      btn.classList.toggle('text-[#352116]', active);
      btn.classList.toggle('dark:text-[#F4F3EF]', active);
      btn.classList.toggle('shadow-2xs', active);
      btn.classList.toggle('text-[#6F7C6B]', !active);
    });
    panel.querySelectorAll('[data-workout-pane]').forEach((pane) => {
      pane.classList.toggle('hidden', pane.getAttribute('data-workout-pane') !== _workoutDetailTab);
    });
    if (_workoutDetailTab === 'streams') {
      _mountPendingWorkoutStreams();
      _workoutCharts.forEach((ch) => { try { ch.resize(); } catch (_) {} });
      if (_workoutLeafletMap) setTimeout(() => { try { _workoutLeafletMap.invalidateSize(); } catch (_) {} }, 60);
    }
  };

  function renderWorkoutDetail(w) {
    const panel = document.getElementById('healthWorkoutDetailPanel');
    if (!panel) return;
    // Remove cramped fixed height inner scroll on desktop
    panel.classList.remove('lg:h-[620px]');
    if (panel.previousElementSibling) panel.previousElementSibling.classList.remove('lg:h-[620px]');
    destroyWorkoutCharts();
    if (_workoutLeafletMap) {
      try { _workoutLeafletMap.remove(); } catch (_) {}
      _workoutLeafletMap = null;
    }

    if (!w) {
      panel.innerHTML = '<div class="h-full min-h-[260px] flex items-center justify-center text-xs text-[#9BA59D]">Select a day and workout session on the left to inspect full details.</div>';
      return;
    }

    const icon = sportIconName(w.sport_type);
    const hasDist = Number(w.distance_km || 0) > 0;
    const hasElev = Number(w.total_elevation_gain || 0) > 0 || w.elev_high !== null || w.elev_low !== null;
    const poly = String(w.summary_polyline || '').trim();
    const mfTrack = Array.isArray(w.mi_fitness_track) ? w.mi_fitness_track : [];
    const startLl = Array.isArray(w.start_latlng) && w.start_latlng.length >= 2 ? w.start_latlng : null;
    const endLl = Array.isArray(w.end_latlng) && w.end_latlng.length >= 2 ? w.end_latlng : null;
    const hasMap = Boolean(mfTrack.length >= 2 || poly || startLl);

    const metricCard = (lbl, val, sub) => `
      <div class="rounded-xl border border-[#BABDB2]/50 dark:border-white/10 bg-[#FFF0E9]/30 dark:bg-white/5 p-3">
        <div class="text-[11px] font-semibold text-[#6F7C6B] dark:text-[#A3ACA2]">${escapeHtmlStr(lbl)}</div>
        <div class="text-base font-semibold text-[#352116] dark:text-[#F4F3EF] tabular-nums mt-0.5">${escapeHtmlStr(val)}</div>
        ${sub ? `<div class="text-[11px] text-[#6F7C6B] dark:text-[#A3ACA2] mt-0.5 tabular-nums">${escapeHtmlStr(sub)}</div>` : ''}
      </div>
    `;

    const hrVal = Number(w.avg_hr || 0) > 0 ? `${Math.round(Number(w.avg_hr))} bpm` : '--';
    const hrSubParts = [];
    if (Number(w.min_hr || 0) > 0) hrSubParts.push(`Min ${Math.round(Number(w.min_hr))}`);
    if (Number(w.max_hr || 0) > 0) hrSubParts.push(`Max ${Math.round(Number(w.max_hr))}`);
    const hrSub = hrSubParts.length ? `${hrSubParts.join(' · ')} bpm` : 'No HR recorded';

    const srcLabel = w.source === 'strava+mi_fitness'
      ? 'Strava + Mi Fitness'
      : (w.source === 'mi_fitness' ? 'Mi Fitness' : 'Strava');
    const sid = String(w.strava_id || '');
    const isStravaStreamEligible = Boolean(sid && !sid.startsWith('mifit_') && !sid.startsWith('mifit:'));

    const overviewHtml = `
      <div class="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
        ${metricCard('Moving Time', w.duration_label || '0m', `${Number(w.duration_sec || 0).toLocaleString('en-US')}s`)}
        ${metricCard('Total Elapsed', w.elapsed_label || w.duration_label || '0m', `${Number(w.elapsed_sec || w.duration_sec || 0).toLocaleString('en-US')}s`)}
        ${metricCard('Calories', Number(w.calories || 0) > 0 ? `${Math.round(Number(w.calories))} kcal` : '--', Number(w.total_calories || 0) > 0 ? `Total ${w.total_calories} kcal` : 'Active burn')}
        ${metricCard('Distance', hasDist ? `${Number(w.distance_km).toFixed(2)} km` : '--', hasDist ? `${Math.round(Number(w.distance_m || 0)).toLocaleString('en-US')} m` : (Number(w.steps || 0) > 0 ? `${w.steps.toLocaleString('en-US')} steps` : 'Indoor / stationary'))}
        ${metricCard('Pace / Speed', w.pace_label || '--', Number(w.avg_speed_kmh || 0) > 0 ? `Avg ${w.avg_speed_kmh} km/h · Max ${w.max_speed_kmh || 0} km/h` : '')}
        ${metricCard('Heart Rate', hrVal, hrSub)}
      </div>
      ${(Number(w.train_effect || 0) > 0 || Number(w.train_load || 0) > 0 || Number(w.recover_time_hr || 0) > 0) ? `
        <div class="rounded-xl border border-[#BABDB2]/50 bg-[#FFF0E9]/20 p-3 space-y-1.5">
          <div class="text-[11px] font-bold text-[#352116]">Training Analysis</div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
            <div><span class="text-[#6F7C6B] text-[11px] block">Training Effect</span><strong class="tabular-nums">${w.train_effect || '--'}</strong></div>
            <div><span class="text-[#6F7C6B] text-[11px] block">Training Load</span><strong class="tabular-nums">${w.train_load || '--'}</strong></div>
            <div><span class="text-[#6F7C6B] text-[11px] block">Recovery</span><strong class="tabular-nums">${w.recover_time_hr ? `${w.recover_time_hr}h` : '--'}</strong></div>
            <div><span class="text-[#6F7C6B] text-[11px] block">Vitality</span><strong class="tabular-nums">${w.vitality ? `+${w.vitality}` : '--'}</strong></div>
          </div>
        </div>
      ` : ''}
      ${hasElev ? `
        <div class="rounded-xl border border-[#BABDB2]/50 bg-[#FFF0E9]/20 p-3 space-y-1.5">
          <div class="text-[11px] font-bold text-[#352116]">Elevation</div>
          <div class="grid grid-cols-3 gap-2 text-xs">
            <div><span class="text-[#6F7C6B] text-[11px] block">Gain</span><strong class="tabular-nums">${Number(w.total_elevation_gain || 0)} m</strong></div>
            <div><span class="text-[#6F7C6B] text-[11px] block">High</span><strong class="tabular-nums">${w.elev_high !== null && w.elev_high !== undefined ? `${w.elev_high} m` : '--'}</strong></div>
            <div><span class="text-[#6F7C6B] text-[11px] block">Low</span><strong class="tabular-nums">${w.elev_low !== null && w.elev_low !== undefined ? `${w.elev_low} m` : '--'}</strong></div>
          </div>
        </div>
      ` : ''}
      <div class="pt-2 border-t border-[#BABDB2]/40 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#6F7C6B]">
        <span>Environment: <strong class="text-[#352116]">${w.trainer ? 'Indoor / Trainer' : 'Outdoor'}</strong></span>
        <span>Source: <strong class="text-[#352116]">${escapeHtmlStr(w.source || 'strava')}${w.device_name ? ` · ${escapeHtmlStr(w.device_name)}` : ''}</strong></span>
        <span>ID: <strong class="text-[#352116] tabular-nums">${escapeHtmlStr(w.strava_id || '--')}</strong></span>
      </div>
    `;

    let zonesHtml = '';
    if (w.hr_zones) {
      const z = w.hr_zones;
      const zList = [
        { label: 'Warm-up', sec: Number(z.warm_up || 0), color: '#8FA899' },
        { label: 'Fat-burning', sec: Number(z.fat_burning || 0), color: '#567061' },
        { label: 'Aerobic', sec: Number(z.aerobic || 0), color: '#3E5247' },
        { label: 'Anaerobic', sec: Number(z.anaerobic || 0), color: '#E7A366' },
        { label: 'Extreme', sec: Number(z.extreme || 0), color: '#D05D0A' },
      ];
      const zTot = Math.max(1, zList.reduce((acc, it) => acc + it.sec, 0));
      zonesHtml = `
        <div class="rounded-xl border border-[#BABDB2]/50 bg-[#FFF0E9]/20 p-3 space-y-2">
          <div class="flex items-center justify-between text-[11px]">
            <span class="font-bold text-[#352116]">Heart Rate Zones</span>
            <span class="text-[#6F7C6B] font-semibold">Mi Fitness</span>
          </div>
          <div class="space-y-1.5">
            ${zList.map((it) => {
              const pct = Math.round((it.sec / zTot) * 100);
              const mins = Math.round(it.sec / 60);
              const barPct = it.sec > 0 ? Math.max(4, pct) : 0;
              return `
                <div class="grid grid-cols-12 items-center gap-2 text-[11px] tabular-nums">
                  <div class="col-span-4 font-semibold text-[#352116] flex items-center gap-1.5">
                    <span class="w-2 h-2 rounded-full shrink-0" style="background:${it.color}"></span>
                    <span>${it.label}</span>
                  </div>
                  <div class="col-span-5 h-1.5 rounded-full bg-[#BABDB2]/30 overflow-hidden">
                    <div class="h-full rounded-full" style="width:${barPct}%; background:${it.color}"></div>
                  </div>
                  <div class="col-span-3 text-right font-semibold text-[#6F7C6B]">${mins}m (${pct}%)</div>
                </div>
              `;
            }).join('')}
          </div>
        </div>
      `;
    }

    const splitsPaneHtml = `
      <div id="healthWorkoutSplitsHost" class="space-y-3">
        ${zonesHtml || '<div class="rounded-xl border border-[#BABDB2]/40 p-4 text-center text-xs text-[#9BA59D]">No heart rate zone or split data yet.</div>'}
      </div>
    `;

    let mapHtml = '';
    if (hasMap) {
      const startTxt = startLl ? `${Number(startLl[0]).toFixed(5)}, ${Number(startLl[1]).toFixed(5)}` : '--';
      const endTxt = endLl ? `${Number(endLl[0]).toFixed(5)}, ${Number(endLl[1]).toFixed(5)}` : '--';
      const gmapsHref = startLl ? `https://maps.google.com/?q=${startLl[0]},${startLl[1]}` : '';
      mapHtml = `
        <div class="rounded-xl border border-[#BABDB2]/50 bg-[#FFF0E9]/20 p-3 space-y-2">
          <div class="flex items-center justify-between text-[11px]">
            <div class="flex items-center gap-2">
              <span class="font-bold text-[#352116]">Route Map</span>
              ${w.map_source ? `<span class="apple-badge-calm px-2 py-0.5 rounded-full bg-[#EEF1ED] text-[#3E5247] text-[11px] font-semibold">${w.map_source === 'mi_fitness' ? 'Mi Fitness' : 'Strava'}</span>` : ''}
            </div>
            ${gmapsHref ? `<a href="${escapeHtmlStr(gmapsHref)}" target="_blank" rel="noopener" class="font-semibold text-[#3E5247] hover:underline">Google Maps ↗</a>` : ''}
          </div>
          <div id="healthWorkoutRouteMap" class="w-full h-52 rounded-xl border border-[#BABDB2]/50 overflow-hidden bg-[#EEF1ED]"></div>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px] text-[#6F7C6B] tabular-nums">
            <div>Start: <span class="font-semibold text-[#352116]">${escapeHtmlStr(startTxt)}</span></div>
            <div>End: <span class="font-semibold text-[#352116]">${escapeHtmlStr(endTxt)}</span></div>
          </div>
        </div>
      `;
    }

    const streamsPaneHtml = `
      ${isStravaStreamEligible ? `
      <div id="healthWorkoutChartsSection" class="space-y-3">
        <div class="space-y-2"><div class="h-24 rounded-xl skeleton skeleton-shimmer"></div><div class="h-24 rounded-xl skeleton skeleton-shimmer"></div></div>
      </div>` : ''}
      ${mapHtml}
      ${(!isStravaStreamEligible && !hasMap) ? '<div class="rounded-xl border border-[#BABDB2]/40 p-4 text-center text-xs text-[#9BA59D]">No GPS route or stream telemetry recorded for this workout.</div>' : ''}
    `;

    panel.innerHTML = `
      <div class="flex flex-wrap items-start justify-between gap-3 border-b border-[#BABDB2]/50 pb-3">
        <div class="flex items-center gap-2.5 min-w-0">
          <div class="w-9 h-9 rounded-xl bg-[#EEF1ED] text-[#3E5247] flex items-center justify-center shrink-0">
            <i data-lucide="${icon}" class="w-4 h-4"></i>
          </div>
          <div class="min-w-0">
            <h5 class="text-base font-bold text-[#352116] truncate">${escapeHtmlStr(w.name || w.sport_type || 'Workout')}</h5>
            <div class="text-xs text-[#6F7C6B] flex items-center gap-2 flex-wrap tabular-nums">
              <span class="font-semibold text-[#3E5247]">${escapeHtmlStr(w.sport_type || 'Workout')}</span>
              <span>·</span>
              <span>${escapeHtmlStr([w.date, w.start_time].filter(Boolean).join(' at ') || '--')}</span>
              <span class="apple-badge-calm px-2 py-0.5 rounded-full bg-[#EEF1ED] text-[#3E5247] text-[11px] font-semibold">${escapeHtmlStr(srcLabel)}</span>
            </div>
          </div>
        </div>
        ${safeHttpUrl(w.strava_url) ? `<a href="${escapeHtmlStr(safeHttpUrl(w.strava_url))}" target="_blank" rel="noopener noreferrer" class="px-2.5 py-1 rounded-xl border border-[#BABDB2] text-[11px] font-semibold text-[#C25E3A] hover:bg-[#FCF0E3] transition shrink-0">Strava ↗</a>` : ''}
      </div>

      <div class="apple-segmented inline-flex items-center gap-1 p-1 rounded-xl bg-[#F2E4DC] border border-[#BABDB2]/70" role="tablist">
        <button type="button" data-workout-tab="overview" onclick="setWorkoutDetailTab('overview')" class="apple-seg-btn px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer">Overview</button>
        <button type="button" data-workout-tab="splits" onclick="setWorkoutDetailTab('splits')" class="apple-seg-btn px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer">Splits &amp; Zones</button>
        <button type="button" data-workout-tab="streams" onclick="setWorkoutDetailTab('streams')" class="apple-seg-btn px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer">Streams &amp; Route</button>
      </div>

      <div data-workout-pane="overview" class="space-y-3">${overviewHtml}</div>
      <div data-workout-pane="splits" class="space-y-3 hidden">${splitsPaneHtml}</div>
      <div data-workout-pane="streams" class="space-y-3 hidden">${streamsPaneHtml}</div>
    `;

    window.setWorkoutDetailTab(_workoutDetailTab);
    if (window.lucide) lucide.createIcons({ root: panel });

    _pendingWorkoutStreams = null;
    _pendingWorkoutMap = null;

    if (isStravaStreamEligible) {
      if (_workoutStreamsCache[sid]) {
        if (_workoutDetailTab === 'streams') renderWorkoutStreamsCharts(_workoutStreamsCache[sid], sid);
        else _pendingWorkoutStreams = { sid, data: _workoutStreamsCache[sid] };
      } else {
        fetch(`/api/health/workouts/${encodeURIComponent(sid)}/streams`)
          .then((r) => (r.ok ? r.json() : null))
          .then((st) => {
            if (st && String(_workoutsSelectedId || '') === sid) {
              _workoutStreamsCache[sid] = st;
              if (_workoutDetailTab === 'streams') renderWorkoutStreamsCharts(st, sid);
              else _pendingWorkoutStreams = { sid, data: st };
            }
          })
          .catch(() => {});
      }
    }

    if (hasMap) {
      const pts = mfTrack.length >= 2 ? mfTrack : (poly ? decodeGooglePolyline(poly) : []);
      _pendingWorkoutMap = { sid, pts, startLl };
      if (_workoutDetailTab === 'streams') _mountPendingWorkoutStreams();
    }
  }

  window.shiftWorkoutsCalMonth = function (delta) {
    const base = _workoutsCalMonth || toIsoDate(new Date()).slice(0, 7);
    const parts = base.split('-');
    const dt = new Date(parseInt(parts[0], 10), parseInt(parts[1], 10) - 1 + Number(delta || 0), 1);
    _workoutsCalMonth = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}`;
    renderWorkoutsCalendar();
  };

  window.selectWorkoutDate = function (dateIso) {
    _workoutsSelectedDate = dateIso;
    const dayItems = _workoutsAll.filter((w) => String(w.date || '').slice(0, 10) === dateIso);
    const first = dayItems[0] || null;
    _workoutsSelectedId = first ? String(first.strava_id || '') : '';
    renderWorkoutsCalendar();
    renderSelectedDayWorkouts();
    renderWorkoutDetail(first);
  };

  window.selectWorkoutItem = function (stravaId) {
    _workoutsSelectedId = String(stravaId || '');
    const found = _workoutsAll.find((w) => String(w.strava_id || '') === _workoutsSelectedId) || null;
    if (found && found.date) {
      _workoutsSelectedDate = String(found.date).slice(0, 10);
      _workoutsCalMonth = _workoutsSelectedDate.slice(0, 7);
    }
    renderWorkoutsCalendar();
    renderSelectedDayWorkouts();
    renderWorkoutDetail(found);
  };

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

    _workoutsConfigured = !(data && data.configured === false);
    _workoutsAll = (data && Array.isArray(data.workouts)) ? data.workouts : [];

    if (_workoutsAll.length) {
      const currentFound = _workoutsAll.find((w) => String(w.strava_id || '') === String(_workoutsSelectedId || ''));
      const chosen = currentFound || _workoutsAll[0];
      if (!_workoutsSelectedDate || !currentFound) {
        _workoutsSelectedDate = String(chosen.date || '').slice(0, 10);
        _workoutsCalMonth = _workoutsSelectedDate.slice(0, 7);
        _workoutsSelectedId = String(chosen.strava_id || '');
      }
      renderWorkoutsCalendar();
      renderSelectedDayWorkouts();
      renderWorkoutDetail(chosen);
    } else {
      const todayKey = toIsoDate(new Date());
      if (!_workoutsCalMonth) _workoutsCalMonth = todayKey.slice(0, 7);
      if (!_workoutsSelectedDate) _workoutsSelectedDate = todayKey;
      renderWorkoutsCalendar();
      renderSelectedDayWorkouts();
      renderWorkoutDetail(null);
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

  window.toggleHealthQuickLog = function () {
    const pop = document.getElementById('healthQuickLogPopover');
    if (!pop) return;
    pop.classList.toggle('hidden');
    if (!pop.classList.contains('hidden')) {
      const inp = document.getElementById('healthQuickWaterInput');
      if (inp) inp.focus();
    }
  };

  async function _loadHealthV3Extras() {
    const sec = document.getElementById('section-health');
    if (!sec) return;

    // 1. Mount compact "+ Log" toggle button inside the Health top header beside AI Review
    const docBtn = document.getElementById('healthDoctorBtn');
    if (docBtn && docBtn.parentElement && !document.getElementById('healthQuickLogToggleBtn')) {
      const toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.id = 'healthQuickLogToggleBtn';
      toggleBtn.setAttribute('onclick', 'window.toggleHealthQuickLog()');
      toggleBtn.className = 'text-xs sm:text-sm font-semibold px-3 py-2 rounded-xl border border-[#BABDB2]/80 dark:border-white/15 bg-[#FFF9F6] dark:bg-white/5 text-[#352116] dark:text-[#F4F3EF] hover:bg-[#F2E4DC]/60 dark:hover:bg-white/10 transition cursor-pointer inline-flex items-center gap-1';
      toggleBtn.textContent = '+ Log';
      docBtn.parentElement.insertBefore(toggleBtn, docBtn);
    }

    // Mount collapsible Quick Log popover directly under the full top header row
    const topCard = docBtn ? docBtn.closest('.bg-\\[\\#FFF9F6\\]') : sec.firstElementChild;
    if (topCard && !document.getElementById('healthQuickLogPopover')) {
      const pop = document.createElement('form');
      pop.id = 'healthQuickLogPopover';
      pop.className = 'hidden flex flex-wrap items-center justify-end gap-2 pt-3 border-t border-[#BABDB2]/40 dark:border-white/10 text-xs';
      pop.setAttribute('onsubmit', 'window.submitHealthQuickLog(event)');
      pop.innerHTML = `
        <input type="number" id="healthQuickWaterInput" min="0" step="50" placeholder="Water (ml)" class="w-28 bg-[#F4F3EF] dark:bg-white/5 border border-[#BABDB2]/70 dark:border-white/15 rounded-xl px-2.5 py-1.5 text-xs text-[#352116] dark:text-[#F4F3EF] tabular-nums outline-none focus:border-[#3E5247]">
        <input type="number" id="healthQuickWeightInput" min="20" max="300" step="0.1" placeholder="Weight (kg)" class="w-28 bg-[#F4F3EF] dark:bg-white/5 border border-[#BABDB2]/70 dark:border-white/15 rounded-xl px-2.5 py-1.5 text-xs text-[#352116] dark:text-[#F4F3EF] tabular-nums outline-none focus:border-[#3E5247]">
        <button type="submit" id="healthQuickLogBtn" class="px-3.5 py-1.5 rounded-xl bg-[#3E5247] text-white text-xs font-semibold hover:bg-[#2F4037] cursor-pointer">Save</button>
      `;
      const headerRow = topCard.firstElementChild;
      if (headerRow) {
        headerRow.insertAdjacentElement('afterend', pop);
      } else {
        topCard.appendChild(pop);
      }
    }

    try {
      const [anomRes, prsRes] = await Promise.allSettled([
        fetch('/api/health/anomalies'),
        fetch('/api/health/prs'),
      ]);
      const anomData = (anomRes.status === 'fulfilled' && anomRes.value.ok) ? await anomRes.value.json().catch(() => ({})) : {};
      const prsData = (prsRes.status === 'fulfilled' && prsRes.value.ok) ? await prsRes.value.json().catch(() => ({})) : {};
      const anomalies = Array.isArray(anomData.anomalies || anomData.items) ? (anomData.anomalies || anomData.items) : [];
      const prs = prsData.records || prsData.prs || prsData || {};

      // 2. Render anomaly banner ONLY when anomalies exist (no permanent green empty banner)
      let host = document.getElementById('healthV3Host');
      if (anomalies.length > 0) {
        if (!host) {
          host = document.createElement('div');
          host.id = 'healthV3Host';
          host.className = 'flex flex-wrap items-center gap-1.5 text-xs';
          if (topCard && topCard.parentElement === sec) {
            topCard.insertAdjacentElement('afterend', host);
          } else {
            sec.prepend(host);
          }
        }
        host.classList.remove('hidden');
        host.innerHTML = anomalies
          .map((a) => `<span class="px-2.5 py-1 rounded-full bg-[#FCEEED] dark:bg-[#3A2220] text-[#C25E3A] dark:text-[#F09A7B] border border-[#F2C6C2] dark:border-[#C25E3A]/30 text-[11px] font-semibold">${escapeHtmlStr(typeof a === 'string' ? a : (a.message || a.title || 'Health alert'))}</span>`)
          .join('');
      } else if (host) {
        host.innerHTML = '';
        host.classList.add('hidden');
      }

      // 3. Render PR pills calmly in the Workouts card footer
      const prPills = [];
      const bwSteps = typeof prs.best_week_steps === 'object' && prs.best_week_steps ? prs.best_week_steps.steps : prs.best_weekly_steps;
      const bdSteps = typeof prs.best_day_steps === 'object' && prs.best_day_steps ? prs.best_day_steps.steps : prs.best_steps_day;
      const lwSec = typeof prs.longest_workout === 'object' && prs.longest_workout ? prs.longest_workout.duration_sec : null;
      if (bwSteps) prPills.push(`Best 7d: ${Number(bwSteps).toLocaleString('en-US')} steps`);
      if (lwSec) prPills.push(`Longest: ${Math.round(Number(lwSec) / 60)}m`);
      else if (prs.longest_workout_min) prPills.push(`Longest: ${Math.round(Number(prs.longest_workout_min))}m`);
      if (bdSteps) prPills.push(`Peak Day: ${Number(bdSteps).toLocaleString('en-US')} steps`);

      const workoutsCard = document.getElementById('healthCardWorkouts');
      let prFooter = document.getElementById('healthWorkoutsPrFooter');
      if (workoutsCard && prPills.length > 0) {
        if (!prFooter) {
          prFooter = document.createElement('div');
          prFooter.id = 'healthWorkoutsPrFooter';
          prFooter.className = 'pt-3 border-t border-[#BABDB2]/40 dark:border-white/10 flex flex-wrap items-center gap-2 text-[11px] tabular-nums';
          workoutsCard.appendChild(prFooter);
        }
        prFooter.classList.remove('hidden');
        prFooter.innerHTML = `<span class="font-semibold text-[#6F7C6B] dark:text-[#A3ACA2]">Personal Records</span>${prPills.map((p) => `<span class="px-2 py-0.5 rounded-full bg-[#EEF1ED] dark:bg-white/10 text-[#3E5247] dark:text-[#D5E1DA] font-medium">${escapeHtmlStr(p)}</span>`).join('')}`;
      } else if (prFooter) {
        prFooter.classList.add('hidden');
      }
    } catch (_) {}
  }

  function _emitHealthMutated(detail = {}) {
    try { window.dispatchEvent(new CustomEvent('lh:health-mutated', { detail })); } catch (_) {}
  }

  window.quickAddHealthWater = async function (addMl) {
    const ml = Number(addMl || 0);
    if (!ml) return;
    const target = _healthHistory.find((h) => h.date === _selectedDate) || _healthHistory[0];
    const prevMl = Number((target && target.water_ml) || 0);
    const nextMl = Math.max(0, prevMl + ml);
    if (target) target.water_ml = nextMl;
    const badge = document.getElementById('healthQuickWaterBadge');
    if (badge) badge.textContent = `${nextMl.toLocaleString('en-US')} / 2,000 ml`;

    try {
      const res = await (window.offlineAwareFetch || fetch)('/api/health/quick-log', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ date: _selectedDate || _todayDate, add_water_ml: ml }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      _emitHealthMutated({ type: 'water', add_water_ml: ml });
      if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
      // 5s Undo toast
      const container = document.getElementById('toastContainer');
      if (container && ml > 0) {
        const toast = document.createElement('div');
        toast.className = 'sc-toast sc-toast-success pointer-events-auto flex items-center justify-between gap-3';
        toast.innerHTML = `<span class="text-xs font-medium">+${ml}ml logged (${nextMl.toLocaleString('en-US')}ml)</span>`;
        const undoBtn = document.createElement('button');
        undoBtn.type = 'button';
        undoBtn.textContent = 'Undo';
        undoBtn.className = 'px-2.5 py-1 rounded-lg bg-[#3E5247] text-white text-[11px] font-semibold cursor-pointer';
        let dismissed = false;
        const closeT = () => { if (!dismissed) { dismissed = true; toast.remove(); } };
        undoBtn.onclick = () => { closeT(); window.quickAddHealthWater(-ml); };
        toast.appendChild(undoBtn);
        container.appendChild(toast);
        setTimeout(closeT, 5000);
      }
    } catch (err) {
      if (target) target.water_ml = prevMl;
      if (badge) badge.textContent = `${prevMl.toLocaleString('en-US')} / 2,000 ml`;
      if (typeof showToast === 'function') showToast(`Water log failed: ${err.message}`, 'error');
    }
  };

  window.promptQuickHealthWeight = async function () {
    if (typeof window.openFormModal !== 'function') return;
    const target = _healthHistory.find((h) => h.date === _selectedDate) || _healthHistory[0];
    const formRes = await window.openFormModal({
      title: `Log Weight — ${_selectedDate || _todayDate}`,
      submitText: 'Save Weight',
      fields: [
        { name: 'weight_kg', label: 'Weight (kg)', type: 'number', step: '0.1', min: 20, max: 250, value: target && target.weight_kg ? String(target.weight_kg) : '', required: true },
      ],
    });
    if (!formRes) return;
    const kg = Number(formRes.weight_kg);
    if (!Number.isFinite(kg) || kg <= 0) return;
    try {
      const res = await (window.offlineAwareFetch || fetch)('/api/health/quick-log', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ date: _selectedDate || _todayDate, weight_kg: kg }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (typeof showToast === 'function') showToast(`Saved weight: ${kg.toFixed(1)} kg`, 'success');
      window.loadHealthSummary();
      _emitHealthMutated({ type: 'weight', weight_kg: kg });
      if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
    } catch (err) {
      if (typeof showToast === 'function') showToast(`Weight log failed: ${err.message}`, 'error');
    }
  };

  window.openHealthEditDayModal = async function () {
    if (typeof window.openFormModal !== 'function') return;
    const dateIso = _selectedDate || _todayDate || toIsoDate(new Date());
    const target = _healthHistory.find((h) => h.date === dateIso) || {};
    const formRes = await window.openFormModal({
      title: `Edit Health — ${dateIso}`,
      subtitle: 'Manually update daily metrics for this date.',
      submitText: 'Save Day',
      fields: [
        { name: 'steps', label: 'Steps', type: 'number', min: 0, max: 150000, value: target.steps != null ? String(target.steps) : '' },
        { name: 'sleep_minutes', label: 'Sleep (minutes)', type: 'number', min: 0, max: 1440, value: target.sleep_minutes != null ? String(target.sleep_minutes) : '' },
        { name: 'resting_hr', label: 'Resting HR (bpm)', type: 'number', min: 30, max: 200, value: target.resting_hr != null ? String(target.resting_hr) : '' },
        { name: 'active_calories', label: 'Active Calories (kcal)', type: 'number', min: 0, max: 15000, value: target.active_calories != null ? String(target.active_calories) : '' },
      ],
    });
    if (!formRes) return;
    const payload = {};
    if (formRes.steps !== '') payload.steps = Number(formRes.steps);
    if (formRes.sleep_minutes !== '') payload.sleep_minutes = Number(formRes.sleep_minutes);
    if (formRes.resting_hr !== '') payload.resting_hr = Number(formRes.resting_hr);
    if (formRes.active_calories !== '') payload.active_calories = Number(formRes.active_calories);
    try {
      const res = await fetch(`/api/health-metrics/${encodeURIComponent(dateIso)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (typeof showToast === 'function') showToast(`Updated health data for ${dateIso}`, 'success');
      await window.loadHealthSummary(true);
      _emitHealthMutated({ type: 'edit_day', date: dateIso });
      if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
    } catch (err) {
      if (typeof showToast === 'function') showToast(`Update failed: ${err.message}`, 'error');
    }
  };

  window.exportHealthCsv = function () {
    window.open('/api/health/export?format=csv&days=365', '_blank');
  };

  // Keyboard navigation on Health tab: ArrowLeft / ArrowRight / t (#17)
  if (typeof document !== 'undefined' && !window.__lhHealthKeysBound) {
    window.__lhHealthKeysBound = true;
    document.addEventListener('keydown', (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const sec = document.getElementById('section-health');
      if (!sec || sec.classList.contains('hidden')) return;
      const tag = (e.target && e.target.tagName) ? e.target.tagName.toUpperCase() : '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target && e.target.isContentEditable)) return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]:not(.hidden)')) return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); window.shiftSelectedHealthDay(-1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); window.shiftSelectedHealthDay(1); }
      else if (e.key.toLowerCase() === 't') { e.preventDefault(); window.jumpHealthLatestDay(); }
    });
  }

  let _submittingQuickHealth = false;
  window.submitHealthQuickLog = async function (e) {
    if (e && e.preventDefault) e.preventDefault();
    if (_submittingQuickHealth) return;
    const wEl = document.getElementById('healthQuickWaterInput');
    const kgEl = document.getElementById('healthQuickWeightInput');
    const waterVal = wEl && wEl.value !== '' ? Number(wEl.value) : null;
    const weightVal = kgEl && kgEl.value !== '' ? Number(kgEl.value) : null;
    if (waterVal === null && weightVal === null) return;
    const submitBtn = e && e.target && e.target.querySelector ? e.target.querySelector('button[type="submit"]') : null;
    _submittingQuickHealth = true;
    if (submitBtn) submitBtn.disabled = true;
    try {
      const payload = {};
      if (waterVal !== null) payload.water_ml = waterVal;
      if (weightVal !== null) payload.weight_kg = weightVal;
      const res = await (window.offlineAwareFetch || fetch)('/api/health/quick-log', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (wEl) wEl.value = '';
      if (kgEl) kgEl.value = '';
      const pop = document.getElementById('healthQuickLogPopover');
      if (pop) pop.classList.add('hidden');
      if (typeof showToast === 'function') showToast('Logged health entry', 'success');
      window.loadHealthSummary();
      _emitHealthMutated({ type: 'quick_log' });
      if (typeof window.scheduleAutoSync === 'function') window.scheduleAutoSync();
    } catch (err) {
      if (typeof showToast === 'function') showToast(`Quick log failed: ${err.message}`, 'error');
    } finally {
      _submittingQuickHealth = false;
      if (submitBtn) submitBtn.disabled = false;
    }
  };

  let _healthChartsDirty = false;
  function _rerenderAllHealthCharts() {
    _healthChartsDirty = false;
    renderPeriodChart('steps');
    renderPeriodChart('sleep');
    renderPeriodChart('calories');
    const chosen = _healthHistory.find((h) => h.date === _selectedDate) || _healthHistory[0];
    if (chosen) renderHrChart(chosen);
  }

  window.addEventListener('lh:themechange', () => {
    const sec = document.getElementById('section-health');
    if (sec && sec.classList.contains('hidden')) {
      _healthChartsDirty = true;
      return;
    }
    _rerenderAllHealthCharts();
  });

  function _loadHealthIfUnlocked() {
    if (document.documentElement.classList.contains('pin-prelocked') || window.__appPinLocked) return;
    window.loadHealthSummary();
  }

  window.addEventListener('app:unlocked', _loadHealthIfUnlocked);

  document.addEventListener('DOMContentLoaded', () => {
    const sec = document.getElementById('section-health');
    if (sec && typeof MutationObserver !== 'undefined') {
      new MutationObserver(() => {
        if (!sec.classList.contains('hidden')) {
          if (_healthChartsDirty) _rerenderAllHealthCharts();
          if (_workoutLeafletMap) {
            setTimeout(() => { try { _workoutLeafletMap.invalidateSize(); } catch (_) {} }, 120);
          }
        }
      }).observe(sec, { attributes: true, attributeFilter: ['class'] });
    }
    _loadHealthIfUnlocked();
  });
})();
