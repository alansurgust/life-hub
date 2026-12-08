// Health Sync Widget (Mi Band / Garmin / Apple Health -> Apple Shortcuts)
(function () {
  let _setupLoaded = false;
  let _healthHistory = [];
  let _todayDate = '';
  let _hrChartInstance = null;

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
    const sleepEl = document.getElementById('dashHealthSleep');
    const sleepWinEl = document.getElementById('dashHealthSleepWindow');
    const hrEl = document.getElementById('dashHealthHr');
    const kcalEl = document.getElementById('dashHealthKcal');
    const badgeEl = document.getElementById('dashHealthSyncBadge');

    if (!target) {
      if (badgeEl) badgeEl.textContent = 'Chưa đồng bộ';
      stepsEl.textContent = '--';
      if (barEl) barEl.style.width = '0%';
      if (sleepEl) sleepEl.textContent = '--';
      if (sleepWinEl) sleepWinEl.textContent = '';
      if (hrEl) hrEl.textContent = '--';
      if (kcalEl) kcalEl.textContent = '--';
      renderHrChart(null);
      return;
    }

    const steps = Number(target.steps || 0);
    const pct = Math.min(100, Math.round((steps / 10000) * 100));
    stepsEl.textContent = steps > 0 ? steps.toLocaleString('vi-VN') : '--';
    if (barEl) barEl.style.width = `${pct}%`;

    if (sleepEl) {
      sleepEl.textContent = target.sleep_label && target.sleep_label !== '--' ? target.sleep_label : '--';
    }
    if (sleepWinEl) {
      const bt = target.bed_time || '';
      const wt = target.wake_time || '';
      sleepWinEl.textContent = (bt || wt) ? `${bt || '--'} → ${wt || '--'}` : '';
    }
    if (hrEl) {
      const rhr = Number(target.resting_hr || target.avg_hr || 0);
      hrEl.textContent = rhr > 0 ? `${rhr} bpm` : '--';
    }
    if (kcalEl) {
      const kcal = Math.round(Number(target.active_calories || 0));
      kcalEl.textContent = kcal > 0 ? `${kcal.toLocaleString('vi-VN')} kcal` : '--';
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

      const avg = data.avg_7d || {};
      if (avgEl) {
        const avgSteps = Number(avg.steps || 0).toLocaleString('vi-VN');
        const avgSleep = avg.sleep_label && avg.sleep_label !== '--' ? avg.sleep_label : '--';
        const avgHr = Number(avg.resting_hr || 0) > 0 ? `${avg.resting_hr} bpm` : '--';
        avgEl.textContent = `Trung bình 7 ngày: ${avgSteps} bước/ngày • Ngủ ${avgSleep} • HR ${avgHr}`;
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
