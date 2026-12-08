// Health Sync Widget (Mi Band / Garmin / Apple Health -> Apple Shortcuts)
(function () {
  let _setupLoaded = false;
  let _healthHistory = [];
  let _todayDate = '';
  let _avg7d = {};
  let _hrChartInstance = null;

  function parseTimeToNocturnalOffsetMin(hhmm) {
    if (!hhmm || typeof hhmm !== 'string') return null;
    const m = hhmm.trim().match(/^(\d{1,2}):(\d{2})/);
    if (!m) return null;
    let totalMin = parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
    // Nocturnal window: 21:00 (1260m) -> 09:00 (+540m = 1800m, span = 720m)
    if (totalMin < 12 * 60) totalMin += 24 * 60;
    return Math.max(0, Math.min(720, totalMin - 21 * 60));
  }

  function renderMiniBarSpark(containerId, items, valueFn, goalVal, activeDate, activeClass, mutedClass) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!Array.isArray(items) || !items.length) {
      el.innerHTML = '<div class="text-[10px] text-[#9BA59D]">Chưa có dữ liệu 7 ngày</div>';
      return;
    }
    const ordered = [...items].slice(0, 7).reverse();
    const vals = ordered.map((d) => Math.max(0, Number(valueFn(d) || 0)));
    const maxVal = Math.max(goalVal || 1, ...vals, 1);
    const goalPct = goalVal ? Math.min(100, Math.round((goalVal / maxVal) * 100)) : 0;

    const barsHtml = ordered
      .map((d, idx) => {
        const v = vals[idx];
        const hPct = v > 0 ? Math.max(12, Math.round((v / maxVal) * 100)) : 6;
        const isCurrent = d.date === activeDate;
        const colorCls = isCurrent ? activeClass : mutedClass;
        const titleTxt = `${d.date || ''}: ${Math.round(v).toLocaleString('vi-VN')}`;
        return `<div class="flex-1 h-full flex items-end" title="${titleTxt}"><div class="w-full rounded-t-sm ${colorCls} transition-all" style="height: ${hPct}%"></div></div>`;
      })
      .join('');

    const refLine = goalVal
      ? `<div class="pointer-events-none absolute inset-x-0 border-t border-dashed border-[#6F7C6B]/40" style="bottom: ${goalPct}%"></div>`
      : '';

    el.innerHTML = refLine + barsHtml;
  }

  function renderHrSparkline(target, history) {
    const el = document.getElementById('dashHealthHrSpark');
    if (!el) return;

    let series = [];
    if (target && Array.isArray(target.hr_points) && target.hr_points.length >= 2) {
      series = target.hr_points.map((p) => Number(p.bpm || p.max || p.min || 0)).filter((v) => v > 0);
    } else if (Array.isArray(history) && history.length >= 2) {
      series = [...history]
        .slice(0, 7)
        .reverse()
        .map((h) => Number(h.resting_hr || h.avg_hr || 0))
        .filter((v) => v > 0);
    }

    if (series.length < 2) {
      el.innerHTML = '<span class="text-[10px] text-[#9BA59D]">Chưa đủ điểm nhịp tim</span>';
      return;
    }

    const w = 180;
    const h = 30;
    const pad = 3;
    const minV = Math.min(...series);
    const maxV = Math.max(...series);
    const span = maxV - minV || 1;

    const coords = series.map((v, i) => {
      const x = pad + (i / (series.length - 1)) * (w - pad * 2);
      const y = h - pad - ((v - minV) / span) * (h - pad * 2);
      return [Number(x.toFixed(1)), Number(y.toFixed(1))];
    });

    const linePts = coords.map(([x, y]) => `${x},${y}`).join(' ');
    const areaPts = `${coords[0][0]},${h} ${linePts} ${coords[coords.length - 1][0]},${h}`;

    el.innerHTML = `
      <svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" class="w-full h-full overflow-visible">
        <defs>
          <linearGradient id="healthHrGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#D05D0A" stop-opacity="0.22" />
            <stop offset="100%" stop-color="#D05D0A" stop-opacity="0.0" />
          </linearGradient>
        </defs>
        <polygon points="${areaPts}" fill="url(#healthHrGrad)" />
        <polyline fill="none" stroke="#D05D0A" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="${linePts}" />
      </svg>
    `;
  }

  function renderHrChart(target) {
    const boxEl = document.getElementById('dashHealthHrChartBox');
    const rangeEl = document.getElementById('dashHealthHrRangeBadge');
    const canvas = document.getElementById('dashHealthHrChart');
    if (!boxEl || !canvas) return;

    const pts = (target && Array.isArray(target.hr_points)) ? target.hr_points : [];
    if (!pts.length || typeof Chart === 'undefined') {
      boxEl.classList.add('hidden');
      if (_hrChartInstance) {
        _hrChartInstance.destroy();
        _hrChartInstance = null;
      }
      return;
    }

    boxEl.classList.remove('hidden');
    if (rangeEl) {
      const minHr = target.min_hr || Math.min(...pts.map((p) => p.min || p.bpm));
      const maxHr = target.max_hr || Math.max(...pts.map((p) => p.max || p.bpm));
      const avgHr = target.avg_hr || Math.round(pts.reduce((a, b) => a + b.bpm, 0) / pts.length);
      rangeEl.textContent = `Min ${minHr} • Avg ${avgHr} • Max ${maxHr} bpm (${pts.length} giờ)`;
    }

    const labels = pts.map((p) => p.t);
    const rangeData = pts.map((p) => [p.min != null ? p.min : p.bpm, p.max != null ? p.max : p.bpm]);

    if (_hrChartInstance) {
      _hrChartInstance.destroy();
    }

    _hrChartInstance = new Chart(canvas.getContext('2d'), {
      type: 'bar',
      data: {
        labels,
        datasets: [
          {
            label: 'Biên độ nhịp tim (bpm)',
            data: rangeData,
            backgroundColor: '#D05D0A',
            borderColor: '#D05D0A',
            borderWidth: 0,
            borderRadius: 6,
            borderSkipped: false,
            minBarLength: 5,
            barPercentage: 0.45,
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
                return lo === hi
                  ? `${lo} bpm`
                  : `${lo} – ${hi} bpm (TB: ${p.bpm} bpm)`;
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

  function renderDayTarget(target) {
    const stepsEl = document.getElementById('dashHealthSteps');
    if (!stepsEl) return;

    const barEl = document.getElementById('dashHealthStepsBar');
    const stepsPctEl = document.getElementById('dashHealthStepsPct');
    const stepsFooterEl = document.getElementById('dashHealthStepsFooter');

    const sleepEl = document.getElementById('dashHealthSleep');
    const sleepBadgeEl = document.getElementById('dashHealthSleepBadge');
    const sleepWinEl = document.getElementById('dashHealthSleepWindow');
    const sleepSpanEl = document.getElementById('dashHealthSleepSpan');
    const sleepBedDotEl = document.getElementById('dashHealthSleepBedDot');
    const sleepWakeDotEl = document.getElementById('dashHealthSleepWakeDot');
    const sleepFooterEl = document.getElementById('dashHealthSleepFooter');

    const hrEl = document.getElementById('dashHealthHr');
    const hrRangePillEl = document.getElementById('dashHealthHrRangePill');
    const hrAvgSubEl = document.getElementById('dashHealthHrAvgSub');
    const hrFooterEl = document.getElementById('dashHealthHrFooter');

    const kcalEl = document.getElementById('dashHealthKcal');
    const kcalPctEl = document.getElementById('dashHealthKcalPct');
    const kcalBarEl = document.getElementById('dashHealthKcalBar');
    const kcalFooterEl = document.getElementById('dashHealthKcalFooter');

    const badgeEl = document.getElementById('dashHealthSyncBadge');

    if (!target) {
      if (badgeEl) badgeEl.textContent = 'Chưa đồng bộ';
      stepsEl.textContent = '--';
      if (barEl) barEl.style.width = '0%';
      if (stepsPctEl) stepsPctEl.textContent = '--';
      if (stepsFooterEl) stepsFooterEl.textContent = 'TB 7 ngày: --';

      if (sleepEl) sleepEl.textContent = '--';
      if (sleepBadgeEl) sleepBadgeEl.textContent = '--';
      if (sleepWinEl) sleepWinEl.textContent = '--';
      if (sleepSpanEl) { sleepSpanEl.style.left = '0%'; sleepSpanEl.style.width = '0%'; }
      if (sleepBedDotEl) sleepBedDotEl.classList.add('hidden');
      if (sleepWakeDotEl) sleepWakeDotEl.classList.add('hidden');
      if (sleepFooterEl) sleepFooterEl.textContent = 'TB 7 ngày: --';

      if (hrEl) hrEl.textContent = '--';
      if (hrRangePillEl) hrRangePillEl.textContent = '--';
      if (hrAvgSubEl) hrAvgSubEl.textContent = '';
      if (hrFooterEl) hrFooterEl.textContent = 'TB 7 ngày: --';
      renderHrSparkline(null, []);

      if (kcalEl) kcalEl.textContent = '--';
      if (kcalPctEl) kcalPctEl.textContent = '--';
      if (kcalBarEl) kcalBarEl.style.width = '0%';
      if (kcalFooterEl) kcalFooterEl.textContent = 'TB 7 ngày: --';

      renderMiniBarSpark('dashHealthStepsSpark', [], () => 0, 10000, '', 'bg-[#3E5247]', 'bg-[#BABDB2]/80');
      renderMiniBarSpark('dashHealthKcalSpark', [], () => 0, 500, '', 'bg-[#D05D0A]', 'bg-[#D05D0A]/40');
      renderHrChart(null);
      return;
    }

    const activeDate = target.date || '';

    // 1. Steps Card
    const steps = Number(target.steps || 0);
    const stepsPct = Math.round((steps / 10000) * 100);
    const stepsBarPct = Math.min(100, stepsPct);
    stepsEl.textContent = steps > 0 ? steps.toLocaleString('vi-VN') : '--';
    if (barEl) barEl.style.width = `${stepsBarPct}%`;
    if (stepsPctEl) stepsPctEl.textContent = steps > 0 ? `${stepsPct}%` : '--';
    renderMiniBarSpark('dashHealthStepsSpark', _healthHistory, (d) => d.steps, 10000, activeDate, 'bg-[#3E5247]', 'bg-[#BABDB2]/80');
    if (stepsFooterEl) {
      const avgSteps = Number(_avg7d.steps || 0);
      if (avgSteps > 0 && steps > 0) {
        const deltaPct = Math.round(((steps - avgSteps) / avgSteps) * 100);
        const sign = deltaPct >= 0 ? '+' : '';
        stepsFooterEl.textContent = `${sign}${deltaPct}% vs TB 7 ngày (${avgSteps.toLocaleString('vi-VN')})`;
      } else {
        stepsFooterEl.textContent = avgSteps > 0 ? `TB 7 ngày: ${avgSteps.toLocaleString('vi-VN')}` : 'TB 7 ngày: --';
      }
    }

    // 2. Sleep Card
    const sleepMin = Number(target.sleep_minutes || 0);
    if (sleepEl) {
      sleepEl.textContent = target.sleep_label && target.sleep_label !== '--' ? target.sleep_label : '--';
    }
    if (sleepBadgeEl) {
      if (sleepMin > 0) {
        const goodSleep = sleepMin >= 420;
        sleepBadgeEl.textContent = goodSleep ? 'Đạt ≥7h' : 'Thiếu ngủ';
        sleepBadgeEl.className = goodSleep
          ? 'text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#3E5247]/15 text-[#3E5247] tabular-nums'
          : 'text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#D05D0A]/15 text-[#D05D0A] tabular-nums';
      } else {
        sleepBadgeEl.textContent = '--';
      }
    }
    if (sleepWinEl) {
      const bt = target.bed_time || '';
      const wt = target.wake_time || '';
      sleepWinEl.textContent = (bt || wt) ? `${bt || '--'} → ${wt || '--'}` : 'Mục tiêu: 8h 00m';
    }
    const bedOff = parseTimeToNocturnalOffsetMin(target.bed_time);
    const wakeOff = parseTimeToNocturnalOffsetMin(target.wake_time);
    if (sleepSpanEl) {
      if (bedOff !== null && wakeOff !== null && wakeOff > bedOff) {
        const leftPct = (bedOff / 720) * 100;
        const widthPct = Math.max(4, ((wakeOff - bedOff) / 720) * 100);
        sleepSpanEl.style.left = `${leftPct.toFixed(1)}%`;
        sleepSpanEl.style.width = `${Math.min(100 - leftPct, widthPct).toFixed(1)}%`;
        if (sleepBedDotEl) {
          sleepBedDotEl.style.left = `calc(${leftPct.toFixed(1)}% - 4px)`;
          sleepBedDotEl.classList.remove('hidden');
        }
        if (sleepWakeDotEl) {
          sleepWakeDotEl.style.left = `calc(${Math.min(100, leftPct + widthPct).toFixed(1)}% - 4px)`;
          sleepWakeDotEl.classList.remove('hidden');
        }
      } else {
        const pct8h = sleepMin > 0 ? Math.min(100, Math.round((sleepMin / 480) * 100)) : 0;
        sleepSpanEl.style.left = '0%';
        sleepSpanEl.style.width = `${pct8h}%`;
        if (sleepBedDotEl) sleepBedDotEl.classList.add('hidden');
        if (sleepWakeDotEl) sleepWakeDotEl.classList.add('hidden');
      }
    }
    if (sleepFooterEl) {
      const avgSleep = _avg7d.sleep_label && _avg7d.sleep_label !== '--' ? _avg7d.sleep_label : '--';
      sleepFooterEl.textContent = `TB 7 ngày: ${avgSleep}`;
    }

    // 3. Heart Rate Card
    const rhr = Number(target.resting_hr || target.avg_hr || 0);
    if (hrEl) {
      hrEl.textContent = rhr > 0 ? `${rhr} bpm` : '--';
    }
    if (hrRangePillEl) {
      const minHr = Number(target.min_hr || 0);
      const maxHr = Number(target.max_hr || 0);
      hrRangePillEl.textContent = minHr > 0 && maxHr > 0 ? `${minHr}–${maxHr} bpm` : '--';
    }
    if (hrAvgSubEl) {
      const avgHr = Number(target.avg_hr || 0);
      hrAvgSubEl.textContent = target.resting_hr && avgHr > 0 ? `TB: ${avgHr} bpm` : '';
    }
    renderHrSparkline(target, _healthHistory);
    if (hrFooterEl) {
      const avgRhr = Number(_avg7d.resting_hr || 0);
      hrFooterEl.textContent = avgRhr > 0 ? `TB 7 ngày: ${avgRhr} bpm` : 'TB 7 ngày: --';
    }

    // 4. Active Calories Card
    const kcal = Math.round(Number(target.active_calories || 0));
    const kcalPct = Math.round((kcal / 500) * 100);
    const kcalBarPct = Math.min(100, kcalPct);
    if (kcalEl) {
      kcalEl.textContent = kcal > 0 ? `${kcal.toLocaleString('vi-VN')} kcal` : '--';
    }
    if (kcalPctEl) {
      kcalPctEl.textContent = kcal > 0 ? `${kcalPct}%` : '--';
    }
    if (kcalBarEl) {
      kcalBarEl.style.width = `${kcalBarPct}%`;
    }
    renderMiniBarSpark('dashHealthKcalSpark', _healthHistory, (d) => d.active_calories, 500, activeDate, 'bg-[#D05D0A]', 'bg-[#D05D0A]/40');
    if (kcalFooterEl) {
      const kcalDays = _healthHistory.map((h) => Number(h.active_calories || 0)).filter((v) => v > 0);
      const avgKcal = kcalDays.length ? Math.round(kcalDays.reduce((a, b) => a + b, 0) / kcalDays.length) : 0;
      if (avgKcal > 0 && kcal > 0) {
        const deltaKcal = Math.round(((kcal - avgKcal) / avgKcal) * 100);
        const sign = deltaKcal >= 0 ? '+' : '';
        kcalFooterEl.textContent = `${sign}${deltaKcal}% vs TB 7 ngày (${avgKcal.toLocaleString('vi-VN')} kcal)`;
      } else {
        kcalFooterEl.textContent = avgKcal > 0 ? `TB 7 ngày: ${avgKcal.toLocaleString('vi-VN')} kcal` : 'TB 7 ngày: --';
      }
    }

    if (badgeEl) {
      badgeEl.textContent = target.date === _todayDate ? 'Hôm nay' : `Ngày ${target.date || ''}`;
    }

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

    const avgEl = document.getElementById('dashHealthAvg7d');
    const selEl = document.getElementById('dashHealthDateSelect');

    try {
      const res = await fetch('/api/health-metrics/summary?days=7');
      if (!res.ok) return;
      const data = await res.json();

      _healthHistory = Array.isArray(data.history) ? data.history : [];
      _todayDate = data.today_date || '';
      _avg7d = data.avg_7d || {};

      if (selEl) {
        if (_healthHistory.length > 0) {
          selEl.innerHTML = _healthHistory
            .map((h) => `<option value="${h.date}">${h.date === _todayDate ? `${h.date} (Hôm nay)` : h.date}</option>`)
            .join('');
          selEl.classList.remove('hidden');
        } else {
          selEl.classList.add('hidden');
        }
      }

      const target = data.today || data.latest;
      renderDayTarget(target);

      if (!target) {
        if (avgEl) avgEl.textContent = 'Chưa có dữ liệu. Bấm "Setup iPhone" để lấy Webhook URL.';
        return;
      }

      const avg = _avg7d;
      if (avgEl) {
        const avgSteps = Number(avg.steps || 0).toLocaleString('vi-VN');
        const avgSleep = avg.sleep_label && avg.sleep_label !== '--' ? avg.sleep_label : '--';
        const avgHr = Number(avg.resting_hr || 0) > 0 ? `${avg.resting_hr} bpm` : '--';
        avgEl.textContent = `Trung bình 7 ngày: ${avgSteps} bước/ngày • Ngủ ${avgSleep} • HR ${avgHr}`;
      }

      if (window.lucide) {
        const sec = document.getElementById('section-health');
        if (sec) lucide.createIcons({ root: sec });
      }

      const tbody = document.getElementById('healthHistoryTableBody');
      if (tbody) {
        if (!_healthHistory.length) {
          tbody.innerHTML = '<tr><td colspan="5" class="py-3 text-[#9BA59D]">Chưa có dữ liệu.</td></tr>';
        } else {
          tbody.innerHTML = _healthHistory
            .map((h) => {
              const s = Number(h.steps || 0) > 0 ? Number(h.steps).toLocaleString('vi-VN') : '--';
              const win = (h.bed_time || h.wake_time) ? ` (${h.bed_time || '--'}→${h.wake_time || '--'})` : '';
              const sl = (h.sleep_label && h.sleep_label !== '--') ? `${h.sleep_label}${win}` : '--';
              const hrMain = Number(h.resting_hr || h.avg_hr || 0);
              const hrRange = (h.min_hr && h.max_hr) ? ` (${h.min_hr}–${h.max_hr})` : '';
              const hrTxt = hrMain > 0 ? `${hrMain} bpm${hrRange}` : '--';
              const cal = Math.round(Number(h.active_calories || 0));
              const calTxt = cal > 0 ? `${cal.toLocaleString('vi-VN')} kcal` : '--';
              return `
                <tr class="hover:bg-[#FFF0E9]/60 cursor-pointer" onclick="const sel=document.getElementById('dashHealthDateSelect'); if(sel){sel.value='${h.date}'; renderSelectedHealthDay();}">
                  <td class="py-2 pr-3 font-bold">${h.date || '--'}</td>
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
      if (typeof showToast === 'function') {
        showToast('Đã copy Health Webhook URL!', 'success');
      }
    } catch (_) {
      urlEl.select();
      document.execCommand('copy');
    }
  };

  document.addEventListener('DOMContentLoaded', () => {
    window.loadHealthSummary();
  });
})();
