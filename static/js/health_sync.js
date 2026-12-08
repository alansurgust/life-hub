// Health Sync Widget (Mi Band / Garmin / Apple Health -> Apple Shortcuts)
(function () {
  let _setupLoaded = false;

  window.loadHealthSummary = async function () {
    const stepsEl = document.getElementById('dashHealthSteps');
    if (!stepsEl) return;

    const barEl = document.getElementById('dashHealthStepsBar');
    const sleepEl = document.getElementById('dashHealthSleep');
    const hrEl = document.getElementById('dashHealthHr');
    const kcalEl = document.getElementById('dashHealthKcal');
    const badgeEl = document.getElementById('dashHealthSyncBadge');
    const avgEl = document.getElementById('dashHealthAvg7d');

    try {
      const res = await fetch('/api/health-metrics/summary?days=7');
      if (!res.ok) return;
      const data = await res.json();

      const target = data.today || data.latest;
      if (!target) {
        if (badgeEl) badgeEl.textContent = 'Chưa đồng bộ';
        stepsEl.textContent = '--';
        if (barEl) barEl.style.width = '0%';
        if (sleepEl) sleepEl.textContent = '--';
        if (hrEl) hrEl.textContent = '--';
        if (kcalEl) kcalEl.textContent = '--';
        if (avgEl) avgEl.textContent = 'Chưa có dữ liệu. Bấm "Setup iPhone" để lấy Webhook URL.';
        return;
      }

      const steps = Number(target.steps || 0);
      const pct = Math.min(100, Math.round((steps / 10000) * 100));
      stepsEl.textContent = steps > 0 ? steps.toLocaleString('vi-VN') : '--';
      if (barEl) barEl.style.width = `${pct}%`;

      if (sleepEl) {
        sleepEl.textContent = target.sleep_label && target.sleep_label !== '--' ? target.sleep_label : '--';
      }
      if (hrEl) {
        const rhr = Number(target.resting_hr || 0);
        hrEl.textContent = rhr > 0 ? `${rhr} bpm` : '--';
      }
      if (kcalEl) {
        const kcal = Math.round(Number(target.active_calories || 0));
        kcalEl.textContent = kcal > 0 ? `${kcal.toLocaleString('vi-VN')} kcal` : '--';
      }
      if (badgeEl) {
        badgeEl.textContent = data.today ? 'Hôm nay' : `Gần nhất: ${target.date || ''}`;
      }

      const avg = data.avg_7d || {};
      if (avgEl) {
        const avgSteps = Number(avg.steps || 0).toLocaleString('vi-VN');
        const avgSleep = avg.sleep_label && avg.sleep_label !== '--' ? avg.sleep_label : '--';
        const avgHr = Number(avg.resting_hr || 0) > 0 ? `${avg.resting_hr} bpm` : '--';
        avgEl.textContent = `Trung bình 7 ngày: ${avgSteps} bước/ngày • Ngủ ${avgSleep} • HR ${avgHr}`;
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
