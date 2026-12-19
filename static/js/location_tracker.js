// OwnTracks GPS Route Tracker & Map UI (Planner -> Routes)
(function () {
  let routesInitialized = false;
  let leafletLoaded = false;
  let leafletLoadingPromise = null;
  let routeMap = null;
  let routeLayerGroup = null;
  let currentRouteDate = '';

  function getTodayIsoVN() {
    if (typeof window.getLocalTodayIso === 'function') return window.getLocalTodayIso();
    const now = new Date();
    const utcMs = now.getTime() + now.getTimezoneOffset() * 60000;
    const vn = new Date(utcMs + 7 * 3600000);
    return `${vn.getUTCFullYear()}-${String(vn.getUTCMonth() + 1).padStart(2, '0')}-${String(vn.getUTCDate()).padStart(2, '0')}`;
  }

  function ensureLeaflet() {
    if (leafletLoaded && window.L) return Promise.resolve(window.L);
    if (leafletLoadingPromise) return leafletLoadingPromise;

    leafletLoadingPromise = new Promise((resolve, reject) => {
      if (!document.getElementById('leaflet-css')) {
        const link = document.createElement('link');
        link.id = 'leaflet-css';
        link.rel = 'stylesheet';
        link.href = '/static/vendor/leaflet/leaflet.css';
        link.onerror = () => {
          link.href = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css';
        };
        document.head.appendChild(link);
      }
      const script = document.createElement('script');
      script.src = '/static/vendor/leaflet/leaflet.js';
      script.onload = () => {
        leafletLoaded = true;
        resolve(window.L);
      };
      script.onerror = () => {
        const cdnScript = document.createElement('script');
        cdnScript.src = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js';
        cdnScript.onload = () => {
          leafletLoaded = true;
          resolve(window.L);
        };
        cdnScript.onerror = (e) => reject(e);
        document.head.appendChild(cdnScript);
      };
      document.head.appendChild(script);
    });
    return leafletLoadingPromise;
  }

  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatDurationVi(totalMin) {
    const total = Math.max(0, Math.round(Number(totalMin) || 0));
    const days = Math.floor(total / 1440);
    const hours = Math.floor((total % 1440) / 60);
    const mins = total % 60;
    const parts = [];
    if (days > 0) parts.push(`${days} ngày`);
    if (hours > 0) parts.push(`${hours} giờ`);
    if (mins > 0 || parts.length === 0) parts.push(`${mins} phút`);
    return parts.join(' ');
  }

  async function renderRouteMap(data) {
    const container = document.getElementById('routesMapContainer');
    if (!container) return;

    try {
      const L = await ensureLeaflet();
      if (!routeMap) {
        routeMap = L.map(container).setView([21.0045, 105.8431], 13);
        L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
          maxZoom: 19,
          attribution: '&copy; OpenStreetMap',
        }).addTo(routeMap);
        routeLayerGroup = L.layerGroup().addTo(routeMap);
      }

      setTimeout(() => {
        if (routeMap) routeMap.invalidateSize();
      }, 120);

      routeLayerGroup.clearLayers();
      const pts = data.points || [];
      const stops = data.stops || [];

      // Traffic jam/heavy hotspots overlay
      try {
        const hsRes = await fetch('/api/commute/jams');
        if (hsRes.ok) {
          const hsData = await hsRes.json();
          const hotspots = Array.isArray(hsData.jams)
            ? hsData.jams
            : (Array.isArray(hsData.hotspots) ? hsData.hotspots : []);
          hotspots.forEach((h) => {
            const hLat = Number(h.lat);
            const hLon = Number(h.lon);
            if (!Number.isFinite(hLat) || !Number.isFinite(hLon)) return;
            const cnt = Number(h.count || 0);
            const avgVel = Number(h.vel_kmh ?? h.avg_vel_kmh ?? 0).toFixed(1);
            const road = escapeHtml(h.road_name || 'Chưa rõ tên đường');
            const radius = Math.min(18, Math.max(8, 6 + cnt * 2));
            L.circleMarker([hLat, hLon], {
              radius,
              color: '#DC2626',
              weight: 1.5,
              opacity: 0.7,
              fillColor: '#EF4444',
              fillOpacity: 0.35,
            })
              .bindPopup(`Đoạn hay tắc: ${road} (${cnt} lần, TB ${avgVel} km/h)`)
              .addTo(routeLayerGroup);
          });
        }
      } catch (_) {
        // Non-blocking: route still renders if jams endpoint fails
      }

      if (pts.length === 0) {
        routeMap.setView([21.0045, 105.8431], 13);
        return;
      }

      const latlngs = pts.map((p) => [p.lat, p.lon]);
      if (latlngs.length >= 2) {
        L.polyline(latlngs, {
          color: '#526F5D',
          weight: 4,
          opacity: 0.9,
        }).addTo(routeLayerGroup);
      }

      // Start & End markers
      const first = pts[0];
      const last = pts[pts.length - 1];
      L.circleMarker([first.lat, first.lon], {
        radius: 7,
        color: '#FFFFFF',
        weight: 2,
        fillColor: '#16A34A',
        fillOpacity: 1,
      })
        .bindPopup(`<b>Bắt đầu (${escapeHtml(first.time)})</b><br>${escapeHtml(first.place_name || `${first.lat.toFixed(4)}, ${first.lon.toFixed(4)}`)}`)
        .addTo(routeLayerGroup);

      L.circleMarker([last.lat, last.lon], {
        radius: 7,
        color: '#FFFFFF',
        weight: 2,
        fillColor: '#DC2626',
        fillOpacity: 1,
      })
        .bindPopup(`<b>Vị trí cuối (${escapeHtml(last.time)})</b><br>${escapeHtml(last.place_name || `${last.lat.toFixed(4)}, ${last.lon.toFixed(4)}`)}`)
        .addTo(routeLayerGroup);

      stops.forEach((st) => {
        L.circleMarker([st.lat, st.lon], {
          radius: 6,
          color: '#3E5247',
          weight: 2,
          fillColor: '#F59E0B',
          fillOpacity: 0.9,
        })
          .bindPopup(`<b>${escapeHtml(st.place_name)}</b><br>${escapeHtml(st.start_time)} – ${escapeHtml(st.end_time)} (${formatDurationVi(st.duration_min)})`)
          .addTo(routeLayerGroup);
      });

      const bounds = L.latLngBounds(latlngs);
      routeMap.fitBounds(bounds, { padding: [30, 30], maxZoom: 16 });
    } catch (err) {
      container.innerHTML = '<div class="flex items-center justify-center h-full text-xs text-[#6F7C6B]">Không tải được bản đồ Leaflet.</div>';
    }
  }

  window.loadRoutesDay = async function (dateStr) {
    const input = document.getElementById('routesDateInput');
    const targetDate = (dateStr || (input && input.value) || currentRouteDate || getTodayIsoVN()).slice(0, 10);
    currentRouteDate = targetDate;
    if (input) input.value = targetDate;

    const stopsList = document.getElementById('routesStopsList');
    if (stopsList) {
      stopsList.innerHTML = '<div class="space-y-2"><div class="h-12 rounded-xl skeleton"></div><div class="h-12 rounded-xl skeleton"></div></div>';
    }

    try {
      const res = await fetch(`/api/location/day?date=${encodeURIComponent(targetDate)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();

      const kmEl = document.getElementById('routesKpiDayKm');
      const metaEl = document.getElementById('routesKpiDayMeta');
      const stopsEl = document.getElementById('routesKpiStops');
      const battEl = document.getElementById('routesKpiBattery');

      if (kmEl) kmEl.textContent = `${Number(data.total_km || 0).toFixed(2)} km`;
      if (metaEl) {
        const span = data.first_time && data.last_time ? ` • ${data.first_time}–${data.last_time}` : '';
        metaEl.textContent = `${data.point_count || 0} điểm GPS${span}`;
      }
      const stops = data.stops || [];
      if (stopsEl) stopsEl.textContent = `${stops.length} điểm`;
      if (battEl) battEl.textContent = data.last_battery != null ? `Pin lần cuối: ${data.last_battery}%` : 'Pin lần cuối: --';

      const stopsList = document.getElementById('routesStopsList');
      if (stopsList) {
        if (!stops.length) {
          stopsList.innerHTML = '<div class="text-xs text-[#6F7C6B]">Chưa có điểm dừng nào được ghi nhận trong ngày này.</div>';
        } else {
          stopsList.innerHTML = stops
            .map((st) => {
              const btnLookup = st.is_named
                ? ''
                : `<button type="button" onclick="resolveStopAddress(this, ${st.lat}, ${st.lon})" class="text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] cursor-pointer shrink-0">Tra địa chỉ</button>`;
              const btnSave = st.is_named
                ? ''
                : `<button type="button" onclick="savePlacePrompt(${st.lat}, ${st.lon})" class="text-[11px] font-bold text-[#3E5247] hover:underline cursor-pointer shrink-0">+ Đặt tên</button>`;
              return `
                <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#F2E4DC]/40 border border-[#BABDB2]/60">
                  <div>
                    <div class="font-bold text-[#352116]">${escapeHtml(st.place_name)}</div>
                    <div class="text-[11px] text-[#6F7C6B]">${escapeHtml(st.start_time)} – ${escapeHtml(st.end_time)} (${formatDurationVi(st.duration_min)})</div>
                  </div>
                  <div class="flex items-center gap-2.5 shrink-0">${btnLookup}${btnSave}</div>
                </div>
              `;
            })
            .join('');
        }
      }

      await renderRouteMap(data);
    } catch (e) {
      console.error('loadRoutesDay error:', e);
      if (stopsList && typeof window.renderErrorRetry === 'function') {
        window.renderErrorRetry(stopsList, 'Không tải được dữ liệu lộ trình.', () => window.loadRoutesDay(targetDate));
      }
    }
  };

  window.shiftRoutesDay = function (delta) {
    const base = currentRouteDate || getTodayIsoVN();
    const parts = base.split('-').map(Number);
    const d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] + Number(delta || 0)));
    const nextIso = `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}-${String(d.getUTCDate()).padStart(2, '0')}`;
    window.loadRoutesDay(nextIso);
  };

  window.loadRoutesStats = async function () {
    try {
      const res = await fetch('/api/location/stats?days=14');
      if (!res.ok) return;
      const data = await res.json();

      const mEl = document.getElementById('routesKpiMonthKm');
      const mMeta = document.getElementById('routesKpiMonthMeta');
      if (mEl) mEl.textContent = `${Number(data.month_km || 0).toFixed(2)} km`;
      if (mMeta) mMeta.textContent = `Tháng ${data.month || ''}`;

      const listEl = document.getElementById('routesStatsList');
      if (listEl) {
        const days = (data.days || []).slice().reverse();
        const maxKm = Math.max(1, ...days.map((x) => Number(x.km || 0)));
        listEl.innerHTML = days
          .map((d) => {
            const pct = Math.min(100, Math.round((Number(d.km || 0) / maxKm) * 100));
            return `
              <button type="button" data-route-date="${escapeHtml(d.date)}" onclick="loadRoutesDay(this.getAttribute('data-route-date'))" class="w-full text-left flex items-center gap-3 p-1.5 rounded-lg hover:bg-[#F2E4DC]/50 transition cursor-pointer">
                <span class="w-20 font-mono text-[11px] font-semibold text-[#352116] shrink-0">${escapeHtml(String(d.date || '').slice(5))}</span>
                <div class="flex-1 h-2 rounded-full bg-[#F2E4DC] overflow-hidden">
                  <div class="h-full rounded-full bg-[#3E5247]" style="width:${pct}%"></div>
                </div>
                <span class="w-16 text-right font-bold text-[11px] text-[#3E5247] tabular-nums shrink-0">${Number(d.km || 0).toFixed(1)} km</span>
              </button>
            `;
          })
          .join('');
      }
    } catch (e) {
      console.error('loadRoutesStats error:', e);
    }
  };

  window.loadRoutesSetup = async function () {
    try {
      const res = await fetch('/api/location/setup');
      if (!res.ok) return;
      const data = await res.json();
      const inp = document.getElementById('routesWebhookUrlInput');
      if (inp && data.webhook_url) inp.value = data.webhook_url;
      renderSavedPlaces(data.places || []);
    } catch (e) {
      console.error('loadRoutesSetup error:', e);
    }
  };

  function renderSavedPlaces(places) {
    const el = document.getElementById('routesSavedPlacesList');
    if (!el) return;
    if (!places.length) {
      el.innerHTML = '<div class="text-xs text-[#6F7C6B]">Chưa có địa điểm nào được lưu.</div>';
      return;
    }
    el.innerHTML = places
      .map((p) => `
        <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#F2E4DC]/40 border border-[#BABDB2]/60">
          <div class="min-w-0">
            <div class="font-bold text-[#352116] truncate">${escapeHtml(p.name)}</div>
            <div class="text-[11px] text-[#6F7C6B]">${Number(p.lat).toFixed(4)}, ${Number(p.lon).toFixed(4)} • Bán kính ${p.radius_m || 150} m</div>
          </div>
          <div class="flex items-center gap-2 shrink-0">
            <button type="button" data-place-name="${escapeHtml(p.name)}" data-lat="${Number(p.lat)}" data-lon="${Number(p.lon)}" data-radius="${Number(p.radius_m || 150)}" onclick="editSavedPlaceRadius(this.getAttribute('data-place-name'), Number(this.getAttribute('data-lat')), Number(this.getAttribute('data-lon')), Number(this.getAttribute('data-radius')))" class="text-[11px] font-semibold text-[#3E5247] hover:underline cursor-pointer">Sửa bán kính</button>
            <button type="button" data-place-id="${Number(p.id)}" data-place-name="${escapeHtml(p.name)}" onclick="deleteSavedPlace(Number(this.getAttribute('data-place-id')), this.getAttribute('data-place-name'))" class="text-[11px] font-semibold text-[#A04030] hover:underline cursor-pointer">Xóa</button>
          </div>
        </div>
      `)
      .join('');
  }

  window.loadRoutesPlaceTime = async function () {
    const el = document.getElementById('routesPlaceTimeList');
    if (!el) return;
    try {
      const res = await fetch('/api/location/place-time?days=7');
      if (!res.ok) return;
      const data = await res.json();
      const items = data.breakdown || [];
      if (!items.length) {
        el.innerHTML = '<div class="text-xs text-[#6F7C6B]">Chưa đủ dữ liệu GPS 7 ngày qua.</div>';
        return;
      }
      const maxMin = Math.max(1, ...items.map((x) => Number(x.minutes || 0)));
      el.innerHTML = items
        .slice(0, 8)
        .map((it) => {
          const pct = Math.min(100, Math.round((Number(it.minutes || 0) / maxMin) * 100));
          return `
            <div class="space-y-1">
              <div class="flex items-center justify-between text-xs">
                <span class="font-bold text-[#352116] truncate">${escapeHtml(it.place_name)}</span>
                <span class="font-semibold text-[#3E5247] shrink-0">${formatDurationVi(it.minutes)}</span>
              </div>
              <div class="w-full h-1.5 rounded-full bg-[#F2E4DC] overflow-hidden">
                <div class="h-full rounded-full bg-[#3E5247]" style="width:${pct}%"></div>
              </div>
            </div>
          `;
        })
        .join('');
    } catch (e) {
      console.error('loadRoutesPlaceTime error:', e);
    }
  };

  window.editSavedPlaceRadius = async function (name, lat, lon, curRad) {
    const formRes = await window.openFormModal({
      title: `Bán kính địa điểm — ${name}`,
      subtitle: 'Nhập bán kính mới (30 – 5000 mét).',
      submitText: 'Cập nhật',
      fields: [
        { name: 'radius', label: 'Bán kính (m)', type: 'number', inputmode: 'numeric', min: 30, max: 5000, value: String(curRad || 150), required: true }
      ]
    });
    if (!formRes) return;
    const rad = parseInt(formRes.radius, 10);
    if (!Number.isFinite(rad) || rad < 30 || rad > 5000) return;
    try {
      const res = await fetch('/api/location/places', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, lat, lon, radius_m: rad }),
      });
      if (res.ok) {
        window.loadRoutesSetup();
        window.loadRoutesDay(currentRouteDate);
        window.loadRoutesPlaceTime();
      }
    } catch (e) {
      console.error('editSavedPlaceRadius error:', e);
    }
  };

  window.deleteSavedPlace = async function (id, name) {
    const ok = await window.openConfirmDialog({
      title: 'Xóa địa điểm',
      message: `Xóa địa điểm "${name}"?`,
      confirmText: 'Xóa',
      cancelText: 'Hủy',
      danger: true
    });
    if (!ok) return;
    try {
      const res = await fetch(`/api/location/places/${id}`, { method: 'DELETE' });
      if (res.ok) {
        window.loadRoutesSetup();
        window.loadRoutesDay(currentRouteDate);
        window.loadRoutesPlaceTime();
      }
    } catch (e) {
      console.error('deleteSavedPlace error:', e);
    }
  };

  window.toggleRoutesSetup = function () {
    const card = document.getElementById('routesSetupCard');
    if (!card) return;
    card.classList.toggle('hidden');
    if (!card.classList.contains('hidden')) {
      window.loadRoutesSetup();
    }
  };

  window.copyOwnTracksUrl = async function () {
    const inp = document.getElementById('routesWebhookUrlInput');
    const btn = document.getElementById('routesCopyBtn');
    if (!inp || !inp.value) return;
    try {
      await navigator.clipboard.writeText(inp.value);
      if (btn) {
        btn.textContent = 'Đã copy!';
        setTimeout(() => { btn.textContent = 'Copy URL'; }, 1800);
      }
    } catch (_) {
      inp.select();
      document.execCommand('copy');
    }
  };

  window.resolveStopAddress = async function (btn, lat, lon) {
    if (btn) btn.textContent = 'Đang tra...';
    try {
      const res = await fetch(`/api/location/reverse?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
      if (!res.ok) return;
      const data = await res.json();
      const addr = data.address || `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
      if (btn && btn.parentElement && btn.parentElement.previousElementSibling) {
        const titleEl = btn.parentElement.previousElementSibling.querySelector('.font-bold');
        if (titleEl) titleEl.textContent = addr;
        btn.remove();
      }
    } catch (e) {
      if (btn) btn.textContent = 'Tra địa chỉ';
    }
  };

  window.savePlacePrompt = async function (lat, lon) {
    const formRes = await window.openFormModal({
      title: 'Đặt tên địa điểm',
      submitText: 'Lưu địa điểm',
      fields: [
        { name: 'name', label: 'Tên địa điểm', placeholder: 'vd: Nhà, Quán cafe, Phòng gym', required: true },
        { name: 'radius', label: 'Bán kính nhận diện (m)', type: 'number', inputmode: 'numeric', min: 30, max: 5000, value: '150' }
      ]
    });
    if (!formRes || !formRes.name.trim()) return;
    const rad = Math.max(30, Math.min(5000, parseInt(formRes.radius, 10) || 150));
    try {
      const res = await fetch('/api/location/places', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: formRes.name.trim(), lat, lon, radius_m: rad }),
      });
      if (res.ok) {
        window.loadRoutesDay(currentRouteDate);
      }
    } catch (e) {
      console.error('savePlacePrompt error:', e);
    }
  };

  window.deleteRoutesDay = async function () {
    const d = currentRouteDate || getTodayIsoVN();
    const ok = await window.openConfirmDialog({
      title: 'Xóa dữ liệu GPS',
      message: `Xóa toàn bộ điểm GPS của ngày ${d}?`,
      confirmText: 'Xóa',
      cancelText: 'Hủy',
      danger: true
    });
    if (!ok) return;
    try {
      const res = await fetch(`/api/location/day?date=${encodeURIComponent(d)}`, { method: 'DELETE' });
      if (res.ok) {
        window.loadRoutesDay(d);
        window.loadRoutesStats();
      }
    } catch (e) {
      console.error('deleteRoutesDay error:', e);
    }
  };

  window.loadCommuteSummary = async function () {
    const bannerEl = document.getElementById('commuteActiveBanner');
    const statsEl = document.getElementById('commuteStatsRow');
    const histEl = document.getElementById('commuteHistoryList');
    if (!bannerEl || !statsEl || !histEl) return;
    try {
      const [actRes, stRes, hiRes] = await Promise.all([
        fetch('/api/commute/active'),
        fetch('/api/commute/stats'),
        fetch('/api/commute/history?limit=8'),
      ]);
      const act = actRes.ok ? await actRes.json() : {};
      const st = stRes.ok ? await stRes.json() : {};
      const hi = hiRes.ok ? await hiRes.json() : {};

      const eta = act.eta || {};
      if (act.active_session) {
        const s = act.active_session;
        const stLabel = s.status === 'on_bus' ? 'Đang trên xe buýt' : 'Đang đi bộ về đích';
        bannerEl.innerHTML = `<div class="p-2.5 rounded-xl bg-[#FCF0E3] border border-[#E7A366]/60 text-[#352116] font-semibold">🚌 ${escapeHtml(stLabel)} (${escapeHtml(eta.direction_label || s.direction)}) • Còn ~${escapeHtml(eta.total_eta_min)} phút (tới ~${escapeHtml(eta.eta_clock)})</div>`;
      } else {
        const modeTxt = st.tomtom_configured ? 'TomTom Live + GPS' : 'OSRM + GPS tốc độ thực';
        bannerEl.innerHTML = `<div class="text-xs text-[#6F7C6B]">Chế độ dự đoán: <span class="font-semibold text-[#352116]">${modeTxt}</span> • Chưa có chuyến đang chạy.</div>`;
      }

      const h2h = st.home_to_hust || {};
      const h2home = st.hust_to_home || {};
      const avgWalkM = h2home.avg_walk_m || h2h.avg_walk_m || 0;
      const avgWalkMin = h2home.avg_walk_min || h2h.avg_walk_min || 0;
      statsEl.innerHTML = [
        { k: 'Tổng chuyến', v: `${st.total_completed || 0}` },
        { k: 'TB Home → HUST', v: h2h.count ? `${h2h.avg_total_min} phút` : '--' },
        { k: 'TB HUST → Home', v: h2home.count ? `${h2home.avg_total_min} phút` : '--' },
        { k: 'Đi bộ TB', v: avgWalkM ? `${avgWalkM}m (${avgWalkMin}p)` : '--' },
      ]
        .map((c) => `<div class="p-2.5 rounded-xl bg-[#F2E4DC]/40 border border-[#BABDB2]/60"><div class="text-[11px] text-[#6F7C6B]">${c.k}</div><div class="text-sm font-bold text-[#352116]">${escapeHtml(c.v)}</div></div>`)
        .join('');

      const items = Array.isArray(hi.items) ? hi.items : [];
      if (!items.length) {
        histEl.textContent = 'Chưa có chuyến xe buýt nào được ghi nhận.';
      } else {
        histEl.innerHTML = items
          .map((it) => {
            const fallbackDir = it.direction === 'home_to_hust' ? 'Home → HUST' : 'HUST → Home';
            const bp = String(it.board_place || '').trim();
            const ap = String(it.alight_place || it.arrive_place || '').trim();
            const routeLbl = (bp && ap) ? `${bp} → ${ap}` : fallbackDir;
            const lineBadge = it.bus_line ? ` <span class="px-1.5 py-0.5 rounded bg-[#EEF1ED] text-[#3E5247] text-[10px] font-bold">Bus ${escapeHtml(it.bus_line)}</span>` : '';
            const jamTxt = Number(it.jam_minutes || 0) > 0 ? ` • Tắc ${Math.round(it.jam_minutes)}p` : '';
            const walkTxt = Number(it.walk_distance_m || 0) > 0 ? ` • Đi bộ ${Math.round(it.walk_distance_m)}m (${Math.round(it.walk_duration_min || 0)}p)` : '';
            return `<div class="flex flex-wrap items-center justify-between gap-2 py-1.5 border-b border-[#BABDB2]/40 last:border-b-0"><div><span class="font-semibold text-[#352116]">${escapeHtml(it.date)} ${escapeHtml(it.board_time)}</span> · ${escapeHtml(routeLbl)}${lineBadge}</div><div class="text-[11px] text-[#6F7C6B]">Bus ${Math.round(it.bus_duration_min || 0)}p${escapeHtml(jamTxt)}${escapeHtml(walkTxt)} · <span class="font-bold text-[#352116]">${escapeHtml(it.status)}</span></div></div>`;
          })
          .join('');
      }
    } catch (e) {
      console.error('loadCommuteSummary error:', e);
    }
  };

  window.initRoutesTab = function () {
    if (!currentRouteDate) currentRouteDate = getTodayIsoVN();
    if (!routesInitialized) {
      routesInitialized = true;
    }
    window.loadRoutesSetup();
    window.loadRoutesDay(currentRouteDate);
    window.loadRoutesStats();
    window.loadRoutesPlaceTime();
    window.loadCommuteSummary();
  };
})();
