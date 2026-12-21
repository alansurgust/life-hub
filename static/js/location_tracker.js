// OwnTracks GPS Route Tracker & Map UI (Planner -> Routes)
(function () {
  let routesInitialized = false;
  let leafletLoaded = false;
  let leafletLoadingPromise = null;
  let routeMap = null;
  let routeLayerGroup = null;
  let currentRouteDate = '';
  let routeRenderToken = 0;
  let osrmCooldownUntil = 0;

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
      if (document.getElementById('leaflet-js')) {
        const wait = setInterval(() => {
          if (window.L) {
            clearInterval(wait);
            leafletLoaded = true;
            resolve(window.L);
          }
        }, 50);
        setTimeout(() => {
          clearInterval(wait);
          if (!window.L) {
            leafletLoadingPromise = null;
            reject(new Error('Leaflet load timeout'));
          }
        }, 8000);
        return;
      }
      const script = document.createElement('script');
      script.id = 'leaflet-js';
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

  function formatPlaceDisplayName(name) {
    const raw = String(name || '').trim();
    if (/^home$/i.test(raw)) return 'Home (Hà Nội)';
    return raw;
  }

  function formatDurationShort(totalMin) {
    const total = Math.max(0, Math.round(Number(totalMin) || 0));
    const days = Math.floor(total / 1440);
    const hours = Math.floor((total % 1440) / 60);
    const mins = total % 60;
    const parts = [];
    if (days > 0) parts.push(`${days}d`);
    if (hours > 0) parts.push(`${hours}h`);
    if (mins > 0 || parts.length === 0) parts.push(`${mins}m`);
    return parts.join(' ');
  }

  function renderRoutesSkeletons(count = 3, heightCls = 'h-11') {
    return `<div class="space-y-2">${Array.from({ length: count }).map(() => `<div class="${heightCls} rounded-xl skeleton skeleton-shimmer"></div>`).join('')}</div>`;
  }

  function renderRoutesEmpty(text) {
    return `<div class="py-5 text-center text-xs text-[#9BA59D]">${escapeHtml(text)}</div>`;
  }

  async function renderRouteMap(data) {
    const container = document.getElementById('routesMapContainer');
    if (!container) return;
    const myToken = ++routeRenderToken;

    try {
      const L = await ensureLeaflet();
      if (myToken !== routeRenderToken) return;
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
        if (myToken !== routeRenderToken) return;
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
            const road = escapeHtml(h.road_name || 'Unknown road');
            const radius = Math.min(18, Math.max(8, 6 + cnt * 2));
            L.circleMarker([hLat, hLon], {
              radius,
              color: '#DC2626',
              weight: 1.5,
              opacity: 0.7,
              fillColor: '#EF4444',
              fillOpacity: 0.35,
            })
              .bindPopup(`Congestion hotspot: ${road} (${cnt}×, avg ${avgVel} km/h)`)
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

      const latlngs = pts.map((p) => [Number(p.lat), Number(p.lon)]).filter(([la, lo]) => Number.isFinite(la) && Number.isFinite(lo));
      const _haversineMeters = (a, b) => {
        const R = 6371000;
        const dLat = ((b[0] - a[0]) * Math.PI) / 180;
        const dLon = ((b[1] - a[1]) * Math.PI) / 180;
        const s1 = Math.sin(dLat / 2);
        const s2 = Math.sin(dLon / 2);
        const h = s1 * s1 + Math.cos((a[0] * Math.PI) / 180) * Math.cos((b[0] * Math.PI) / 180) * s2 * s2;
        return 2 * R * Math.atan2(Math.sqrt(h), Math.sqrt(Math.max(0, 1 - h)));
      };

      // Collapse stationary GPS jitter clusters (within 70m) into single clean points
      const cleanedPts = [];
      let clusterPts = [];
      const flushCluster = () => {
        if (!clusterPts.length) return;
        const avgLat = clusterPts.reduce((s, p) => s + p[0], 0) / clusterPts.length;
        const avgLon = clusterPts.reduce((s, p) => s + p[1], 0) / clusterPts.length;
        cleanedPts.push({ lat: avgLat, lon: avgLon, stationary: clusterPts.length >= 3, count: clusterPts.length });
        clusterPts = [];
      };
      for (const ll of latlngs) {
        if (!clusterPts.length) {
          clusterPts.push(ll);
          continue;
        }
        const anchor = clusterPts[0];
        if (_haversineMeters(anchor, ll) <= 70) {
          clusterPts.push(ll);
        } else {
          flushCluster();
          clusterPts.push(ll);
        }
      }
      flushCluster();

      // Render collapsed stationary dwell dots cleanly
      cleanedPts.forEach((cp) => {
        if (cp.stationary && cleanedPts.length > 1) {
          L.circleMarker([cp.lat, cp.lon], {
            radius: 4.5,
            color: '#3E5247',
            weight: 1.5,
            fillColor: '#526F5D',
            fillOpacity: 0.75,
          }).addTo(routeLayerGroup);
        }
      });

      const drawRouteCoords = cleanedPts.map((p) => [p.lat, p.lon]);
      if (drawRouteCoords.length >= 2) {
        let matchedCoords = null;
        try {
          window._routeSnapCache = window._routeSnapCache || {};
          const cacheKey = `${data.date || ''}:${drawRouteCoords.length}:${drawRouteCoords[0][0].toFixed(4)},${drawRouteCoords[0][1].toFixed(4)}:${drawRouteCoords[drawRouteCoords.length - 1][0].toFixed(4)},${drawRouteCoords[drawRouteCoords.length - 1][1].toFixed(4)}`;
          if (window._routeSnapCache[cacheKey]) {
            matchedCoords = window._routeSnapCache[cacheKey];
          } else if (Date.now() >= osrmCooldownUntil) {
            // Deduplicate consecutive near-identical coords (< 15m) and cap at 50 waypoints
            const deduped = [];
            for (const c of drawRouteCoords) {
              if (!deduped.length || _haversineMeters(deduped[deduped.length - 1], c) >= 15) {
                deduped.push(c);
              }
            }
            if (deduped.length >= 2) {
              const maxPts = 50;
              const step = Math.max(1, Math.ceil(deduped.length / maxPts));
              const sampled = deduped.filter((_, i) => i === 0 || i === deduped.length - 1 || i % step === 0);
              const coordStr = sampled.map(([la, lo]) => `${lo.toFixed(6)},${la.toFixed(6)}`).join(';');
              const radiuses = sampled.map(() => '45').join(';');
              const osrmUrl = `https://router.project-osrm.org/match/v1/driving/${coordStr}?geometries=geojson&overview=full&tidy=true&radiuses=${radiuses}`;
              const ctrl = new AbortController();
              const timer = setTimeout(() => ctrl.abort(), 3500);
              try {
                const mRes = await fetch(osrmUrl, { signal: ctrl.signal });
                if (myToken !== routeRenderToken) return;
                if (mRes.ok) {
                  const mJson = await mRes.json();
                  if (mJson.code === 'Ok' && Array.isArray(mJson.matchings) && mJson.matchings.length) {
                    const snapped = [];
                    mJson.matchings.forEach((mg) => {
                      const coords = mg?.geometry?.coordinates || [];
                      coords.forEach(([lo, la]) => snapped.push([la, lo]));
                    });
                    if (snapped.length >= 2) {
                      matchedCoords = snapped;
                      window._routeSnapCache[cacheKey] = snapped;
                    }
                  }
                } else if (mRes.status === 400 || mRes.status === 429 || mRes.status >= 500) {
                  osrmCooldownUntil = Date.now() + 60000;
                }
              } finally {
                clearTimeout(timer);
              }
            }
          }
        } catch (_) {
          // Graceful fallback to clustered polyline with 60s cooldown
          osrmCooldownUntil = Date.now() + 60000;
        }
        if (myToken !== routeRenderToken) return;

        const polyCoords = (matchedCoords && matchedCoords.length >= 2) ? matchedCoords : drawRouteCoords;
        L.polyline(polyCoords, {
          color: '#526F5D',
          weight: 4,
          opacity: 0.9,
          lineJoin: 'round',
          lineCap: 'round',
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
        .bindPopup(`<b>Start (${escapeHtml(first.time)})</b><br>${escapeHtml(first.place_name ? formatPlaceDisplayName(first.place_name) : `${first.lat.toFixed(4)}, ${first.lon.toFixed(4)}`)}`)
        .addTo(routeLayerGroup);

      L.circleMarker([last.lat, last.lon], {
        radius: 7,
        color: '#FFFFFF',
        weight: 2,
        fillColor: '#DC2626',
        fillOpacity: 1,
      })
        .bindPopup(`<b>Last point (${escapeHtml(last.time)})</b><br>${escapeHtml(last.place_name ? formatPlaceDisplayName(last.place_name) : `${last.lat.toFixed(4)}, ${last.lon.toFixed(4)}`)}`)
        .addTo(routeLayerGroup);

      stops.forEach((st) => {
        L.circleMarker([st.lat, st.lon], {
          radius: 6,
          color: '#3E5247',
          weight: 2,
          fillColor: '#F59E0B',
          fillOpacity: 0.9,
        })
          .bindPopup(`<b>${escapeHtml(formatPlaceDisplayName(st.place_name))}</b><br>${escapeHtml(st.start_time)} – ${escapeHtml(st.end_time)} (${formatDurationShort(st.duration_min)})`)
          .addTo(routeLayerGroup);
      });

      const bounds = L.latLngBounds(latlngs);
      routeMap.fitBounds(bounds, { padding: [30, 30], maxZoom: 16 });
    } catch (err) {
      container.innerHTML = '<div class="flex items-center justify-center h-full text-xs text-[#6F7C6B]">Could not load Leaflet map.</div>';
    }
  }

  window.loadRoutesDay = async function (dateStr) {
    const input = document.getElementById('routesDateInput');
    const targetDate = (dateStr || (input && input.value) || currentRouteDate || getTodayIsoVN()).slice(0, 10);
    currentRouteDate = targetDate;
    if (input) input.value = targetDate;

    const stopsList = document.getElementById('routesStopsList');
    if (stopsList) {
      stopsList.innerHTML = renderRoutesSkeletons(2, 'h-12');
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
        const span = data.first_time && data.last_time ? ` · ${data.first_time}–${data.last_time}` : '';
        metaEl.className = 'text-xs text-[#6F7C6B] mt-1 tabular-nums';
        metaEl.textContent = `${data.point_count || 0} GPS pts${span}`;
      }
      const stops = data.stops || [];
      if (stopsEl) stopsEl.textContent = `${stops.length}`;
      if (battEl) {
        battEl.className = 'text-xs text-[#6F7C6B] mt-1 tabular-nums';
        battEl.textContent = data.last_battery != null ? `Battery: ${data.last_battery}%` : 'Battery: --';
      }

      if (stopsList) {
        if (!stops.length) {
          stopsList.innerHTML = renderRoutesEmpty('No stops recorded for this day.');
        } else {
          stopsList.innerHTML = `<div class="apple-inset-group divide-y divide-[#BABDB2]/40">${stops
            .map((st) => {
              const btnLookup = st.is_named
                ? ''
                : `<button type="button" onclick="resolveStopAddress(this, ${st.lat}, ${st.lon})" class="text-[11px] font-semibold text-[#6F7C6B] hover:text-[#352116] cursor-pointer shrink-0">Look up</button>`;
              const btnSave = st.is_named
                ? ''
                : `<button type="button" onclick="savePlacePrompt(${st.lat}, ${st.lon})" class="text-[11px] font-bold text-[#3E5247] hover:underline cursor-pointer shrink-0">+ Save</button>`;
              return `
                <div class="apple-inset-row flex items-center justify-between gap-2 py-2.5 px-2">
                  <div class="min-w-0">
                    <div class="font-semibold text-[#352116] dark:text-[#F4F3EF] truncate">${escapeHtml(formatPlaceDisplayName(st.place_name))}</div>
                    <div class="text-[11px] text-[#6F7C6B] tabular-nums">${escapeHtml(st.start_time)} – ${escapeHtml(st.end_time)} · ${formatDurationShort(st.duration_min)}</div>
                  </div>
                  <div class="flex items-center gap-2.5 shrink-0">${btnLookup}${btnSave}</div>
                </div>
              `;
            })
            .join('')}</div>`;
        }
      }

      await renderRouteMap(data);
    } catch (e) {
      console.error('loadRoutesDay error:', e);
      if (stopsList && typeof window.renderErrorRetry === 'function') {
        window.renderErrorRetry(stopsList, 'Could not load route data.', () => window.loadRoutesDay(targetDate));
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
    const listEl = document.getElementById('routesStatsList');
    if (listEl) listEl.innerHTML = renderRoutesSkeletons(4, 'h-7');
    try {
      const res = await fetch('/api/location/stats?days=14');
      if (!res.ok) {
        if (listEl) listEl.innerHTML = renderRoutesEmpty('Could not load 14-day history.');
        return;
      }
      const data = await res.json();

      const mEl = document.getElementById('routesKpiMonthKm');
      const mMeta = document.getElementById('routesKpiMonthMeta');
      if (mEl) mEl.textContent = `${Number(data.month_km || 0).toFixed(2)} km`;
      if (mMeta) {
        mMeta.className = 'text-xs text-[#6F7C6B] mt-1 tabular-nums';
        mMeta.textContent = data.month ? `Month ${data.month}` : '14 days';
      }

      if (listEl) {
        const days = (data.days || []).slice().reverse();
        if (!days.length) {
          listEl.innerHTML = renderRoutesEmpty('No 14-day distance history yet.');
          return;
        }
        const maxKm = Math.max(1, ...days.map((x) => Number(x.km || 0)));
        listEl.innerHTML = days
          .map((d) => {
            const pct = Math.min(100, Math.round((Number(d.km || 0) / maxKm) * 100));
            return `
              <button type="button" data-route-date="${escapeHtml(d.date)}" onclick="loadRoutesDay(this.getAttribute('data-route-date'))" class="w-full text-left flex items-center gap-3 p-1.5 rounded-lg hover:bg-[#F2E4DC]/50 dark:hover:bg-white/5 transition cursor-pointer tabular-nums">
                <span class="w-16 font-mono text-[11px] font-semibold text-[#352116] dark:text-[#F4F3EF] shrink-0">${escapeHtml(String(d.date || '').slice(5))}</span>
                <div class="flex-1 h-1.5 rounded-full bg-[#F2E4DC] dark:bg-white/10 overflow-hidden">
                  <div class="h-full rounded-full bg-[#3E5247] dark:bg-[#7A9A86]" style="width:${pct}%"></div>
                </div>
                <span class="w-16 text-right font-semibold text-[11px] text-[#3E5247] dark:text-[#B8CCC0] shrink-0">${Number(d.km || 0).toFixed(1)} km</span>
              </button>
            `;
          })
          .join('');
      }
    } catch (e) {
      console.error('loadRoutesStats error:', e);
      if (listEl) listEl.innerHTML = renderRoutesEmpty('Could not load 14-day history.');
    }
  };

  window.loadRoutesSetup = async function () {
    const savedEl = document.getElementById('routesSavedPlacesList');
    if (savedEl) savedEl.innerHTML = renderRoutesSkeletons(3, 'h-10');
    try {
      const res = await fetch('/api/location/setup');
      if (!res.ok) {
        if (savedEl) savedEl.innerHTML = renderRoutesEmpty('Could not load saved places.');
        return;
      }
      const data = await res.json();
      const inp = document.getElementById('routesWebhookUrlInput');
      if (inp && data.webhook_url) inp.value = data.webhook_url;
      renderSavedPlaces(data.places || []);
    } catch (e) {
      console.error('loadRoutesSetup error:', e);
      if (savedEl) savedEl.innerHTML = renderRoutesEmpty('Could not load saved places.');
    }
  };

  window.downloadOwntracksConfig = async function () {
    try {
      const res = await fetch('/api/location/owntracks-config');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const otrcPayload = (data && typeof data.config === 'object' && data.config) ? data.config : data;
      const fname = (data && data.filename) ? String(data.filename) : 'lifehub.otrc';
      const blob = new Blob([JSON.stringify(otrcPayload, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      if (typeof showToast === 'function') showToast('Downloaded OwnTracks .otrc config', 'success');
    } catch (e) {
      if (typeof showToast === 'function') showToast(`Could not export .otrc: ${e.message}`, 'error');
    }
  };

  function renderSavedPlaces(places) {
    const el = document.getElementById('routesSavedPlacesList');
    if (!el) return;
    // Place Export .otrc cleanly beside the "Saved Places" card heading
    const cardEl = el.parentElement;
    const headingEl = cardEl ? Array.from(cardEl.children).find((ch) => /^H[1-6]$/.test(ch.tagName)) : null;
    if (headingEl && !document.getElementById('routesExportOtrcBtn')) {
      const headerWrap = document.createElement('div');
      headerWrap.className = 'flex items-center justify-between gap-2';
      cardEl.insertBefore(headerWrap, headingEl);
      headerWrap.appendChild(headingEl);
      const exportBtn = document.createElement('button');
      exportBtn.type = 'button';
      exportBtn.id = 'routesExportOtrcBtn';
      exportBtn.setAttribute('onclick', 'window.downloadOwntracksConfig && window.downloadOwntracksConfig()');
      exportBtn.className = 'text-[11px] font-semibold text-[#6F7C6B] dark:text-[#A3ACA2] hover:text-[#352116] dark:hover:text-[#F4F3EF] hover:underline cursor-pointer shrink-0';
      exportBtn.textContent = 'Export .otrc';
      headerWrap.appendChild(exportBtn);
    }
    if (!places.length) {
      el.innerHTML = renderRoutesEmpty('No saved places yet.');
      return;
    }
    el.innerHTML = `<div class="apple-inset-group divide-y divide-[#BABDB2]/40 dark:divide-white/10">${places
      .map((p) => `
        <details class="apple-inset-row group py-2 px-1">
          <summary class="flex items-center justify-between gap-2 cursor-pointer list-none select-none">
            <div class="min-w-0">
              <div class="font-semibold text-[#352116] dark:text-[#F4F3EF] truncate">${escapeHtml(formatPlaceDisplayName(p.name))}</div>
            </div>
            <div class="flex items-center gap-2 shrink-0 text-[11px] text-[#6F7C6B] tabular-nums">
              <span class="apple-badge-calm px-2 py-0.5 rounded-full bg-[#F2E4DC]/60 dark:bg-white/10 dark:text-[#D5E1DA]">${p.radius_m || 150} m</span>
              <span class="text-[10px] opacity-70 group-open:rotate-90 transition-transform">›</span>
            </div>
          </summary>
          <div class="apple-inset-detail mt-2 pt-2 border-t border-[#BABDB2]/30 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#6F7C6B]">
            <span class="font-mono tabular-nums">${Number(p.lat).toFixed(4)}, ${Number(p.lon).toFixed(4)}</span>
            <div class="flex items-center gap-3">
              <button type="button" data-place-name="${escapeHtml(p.name)}" data-lat="${Number(p.lat)}" data-lon="${Number(p.lon)}" data-radius="${Number(p.radius_m || 150)}" onclick="editSavedPlaceRadius(this.getAttribute('data-place-name'), Number(this.getAttribute('data-lat')), Number(this.getAttribute('data-lon')), Number(this.getAttribute('data-radius')))" class="font-semibold text-[#3E5247] hover:underline cursor-pointer">Edit Radius</button>
              <button type="button" data-place-id="${Number(p.id)}" data-place-name="${escapeHtml(p.name)}" onclick="deleteSavedPlace(Number(this.getAttribute('data-place-id')), this.getAttribute('data-place-name'))" class="font-semibold text-[#C25E3A] hover:underline cursor-pointer">Delete</button>
            </div>
          </div>
        </details>
      `)
      .join('')}</div>`;
  }

  window.loadRoutesPlaceTime = async function () {
    const el = document.getElementById('routesPlaceTimeList');
    if (!el) return;
    el.innerHTML = renderRoutesSkeletons(4, 'h-7');
    try {
      const res = await fetch('/api/location/place-time?days=7');
      if (!res.ok) {
        el.innerHTML = renderRoutesEmpty('Could not load place-time breakdown.');
        return;
      }
      const data = await res.json();
      const items = data.breakdown || [];
      if (!items.length) {
        el.innerHTML = renderRoutesEmpty('Not enough GPS data in the last 7 days.');
        return;
      }
      const maxMin = Math.max(1, ...items.map((x) => Number(x.minutes || 0)));
      el.innerHTML = items
        .slice(0, 8)
        .map((it) => {
          const pct = Math.min(100, Math.round((Number(it.minutes || 0) / maxMin) * 100));
          return `
            <div class="space-y-1">
              <div class="flex items-center justify-between text-xs gap-2">
                <span class="font-semibold text-[#352116] dark:text-[#F4F3EF] truncate">${escapeHtml(formatPlaceDisplayName(it.place_name))}</span>
                <span class="font-semibold text-[#3E5247] dark:text-[#B8CCC0] shrink-0 tabular-nums">${formatDurationShort(it.minutes)}</span>
              </div>
              <div class="w-full h-1.5 rounded-full bg-[#F2E4DC] dark:bg-white/10 overflow-hidden">
                <div class="h-full rounded-full bg-[#3E5247] dark:bg-[#7A9A86]" style="width:${pct}%"></div>
              </div>
            </div>
          `;
        })
        .join('');
    } catch (e) {
      console.error('loadRoutesPlaceTime error:', e);
      el.innerHTML = renderRoutesEmpty('Could not load place-time breakdown.');
    }
  };

  window.editSavedPlaceRadius = async function (name, lat, lon, curRad) {
    const formRes = await window.openFormModal({
      title: `Place Radius — ${name}`,
      subtitle: 'Enter a new radius (30 – 5000 meters).',
      submitText: 'Update',
      fields: [
        { name: 'radius', label: 'Radius (m)', type: 'number', inputmode: 'numeric', min: 30, max: 5000, value: String(curRad || 150), required: true }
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
      title: 'Delete Place',
      message: `Delete saved place "${name}"?`,
      confirmText: 'Delete',
      cancelText: 'Cancel',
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
        btn.textContent = 'Copied!';
        setTimeout(() => { btn.textContent = 'Copy URL'; }, 1800);
      }
    } catch (_) {
      inp.select();
      document.execCommand('copy');
    }
  };

  window.resolveStopAddress = async function (btn, lat, lon) {
    if (btn) btn.textContent = 'Looking up...';
    try {
      const res = await fetch(`/api/location/reverse?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
      if (!res.ok) {
        if (btn) btn.textContent = 'Look up';
        return;
      }
      const data = await res.json();
      const addr = data.address || `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
      if (btn && btn.parentElement && btn.parentElement.previousElementSibling) {
        const titleEl = btn.parentElement.previousElementSibling.querySelector('.font-semibold, .font-bold');
        if (titleEl) titleEl.textContent = addr;
        btn.remove();
      }
    } catch (e) {
      if (btn) btn.textContent = 'Look up';
    }
  };

  window.savePlacePrompt = async function (lat, lon) {
    const formRes = await window.openFormModal({
      title: 'Save Place',
      submitText: 'Save',
      fields: [
        { name: 'name', label: 'Place name', placeholder: 'e.g. Home, Cafe, Gym', required: true },
        { name: 'radius', label: 'Detection radius (m)', type: 'number', inputmode: 'numeric', min: 30, max: 5000, value: '150' }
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
      title: 'Clear GPS Data',
      message: `Delete all GPS points for ${d}?`,
      confirmText: 'Clear',
      cancelText: 'Cancel',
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
    bannerEl.innerHTML = '<div class="h-8 rounded-xl skeleton skeleton-shimmer"></div>';
    histEl.innerHTML = renderRoutesSkeletons(3, 'h-9');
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
        const stLabel = s.status === 'on_bus' ? 'On Bus' : 'Walking to destination';
        const etaMinTxt = eta.total_eta_min != null ? `~${escapeHtml(eta.total_eta_min)}m left` : 'ETA updating';
        const etaClkTxt = eta.eta_clock ? ` (ETA ${escapeHtml(eta.eta_clock)})` : '';
        bannerEl.innerHTML = `<div class="p-2.5 rounded-xl bg-[#FCF0E3] dark:bg-[#3A2C1D] border border-[#E7A366]/60 dark:border-[#E7A366]/35 text-[#352116] dark:text-[#F4E6D6] font-semibold tabular-nums">${escapeHtml(stLabel)} (${escapeHtml(eta.direction_label || s.direction)}) · ${etaMinTxt}${etaClkTxt}</div>`;
      } else {
        const modeTxt = st.tomtom_configured ? 'TomTom Live + GPS' : 'OSRM + Live GPS speed';
        bannerEl.innerHTML = `<div class="text-xs text-[#6F7C6B] dark:text-[#A3ACA2]">Routing mode: <span class="font-semibold text-[#352116] dark:text-[#F4F3EF]">${modeTxt}</span> · Idle</div>`;
      }

      const h2h = st.home_to_hust || {};
      const h2home = st.hust_to_home || {};
      const avgWalkM = h2home.avg_walk_m || h2h.avg_walk_m || 0;
      const avgWalkMin = h2home.avg_walk_min || h2h.avg_walk_min || 0;
      statsEl.className = 'grid grid-cols-2 sm:grid-cols-4 rounded-xl bg-[#F4F3EF] dark:bg-white/5 divide-y sm:divide-y-0 sm:divide-x divide-[#BABDB2]/40 dark:divide-white/10 text-xs overflow-hidden';
      statsEl.innerHTML = [
        { k: 'Trips', v: `${st.total_completed || 0}` },
        { k: 'Avg Home → HUST', v: h2h.count ? `${h2h.avg_total_min}m` : '--' },
        { k: 'Avg HUST → Home', v: h2home.count ? `${h2home.avg_total_min}m` : '--' },
        { k: 'Avg Walk', v: avgWalkM ? `${avgWalkM}m (${avgWalkMin}m)` : '--' },
      ]
        .map((c) => `<div class="px-3 py-2.5"><div class="text-[11px] text-[#6F7C6B] dark:text-[#A3ACA2]">${c.k}</div><div class="text-sm font-bold text-[#352116] dark:text-[#F4F3EF] tabular-nums mt-0.5">${escapeHtml(c.v)}</div></div>`)
        .join('');

      const items = Array.isArray(hi.items) ? hi.items : [];
      if (!items.length) {
        histEl.innerHTML = renderRoutesEmpty('No bus trips recorded yet.');
      } else {
        histEl.innerHTML = `<div class="apple-inset-group divide-y divide-[#BABDB2]/40 dark:divide-white/10">${items
          .map((it) => {
            const fallbackDir = it.direction === 'home_to_hust' ? 'Home → HUST' : 'HUST → Home';
            const bp = formatPlaceDisplayName(it.board_place);
            const ap = formatPlaceDisplayName(it.alight_place || it.arrive_place);
            const routeLbl = (bp && ap) ? `${bp} → ${ap}` : fallbackDir;
            const lineBadge = it.bus_line ? ` <span class="apple-badge-calm px-1.5 py-0.5 rounded bg-[#EEF1ED] dark:bg-white/10 text-[#3E5247] dark:text-[#D5E1DA] text-[10px] font-semibold">Bus ${escapeHtml(it.bus_line)}</span>` : '';
            const jamTxt = Number(it.jam_minutes || 0) > 0 ? ` · Delay ${Math.round(it.jam_minutes)}m` : '';
            const walkTxt = Number(it.walk_distance_m || 0) > 0 ? ` · Walk ${Math.round(it.walk_distance_m)}m (${Math.round(it.walk_duration_min || 0)}m)` : '';
            return `<div class="apple-inset-row flex flex-wrap items-center justify-between gap-2 py-2 px-1 tabular-nums"><div><span class="font-semibold text-[#352116] dark:text-[#F4F3EF]">${escapeHtml(it.date)} ${escapeHtml(it.board_time)}</span> · ${escapeHtml(routeLbl)}${lineBadge}</div><div class="text-[11px] text-[#6F7C6B] dark:text-[#A3ACA2]">Bus ${Math.round(it.bus_duration_min || 0)}m${escapeHtml(jamTxt)}${escapeHtml(walkTxt)} · <span class="font-semibold text-[#352116] dark:text-[#F4F3EF]">${escapeHtml(it.status)}</span></div></div>`;
          })
          .join('')}</div>`;
      }
    } catch (e) {
      console.error('loadCommuteSummary error:', e);
      bannerEl.innerHTML = '<div class="text-xs text-[#6F7C6B] dark:text-[#A3ACA2]">Commute status unavailable.</div>';
      histEl.innerHTML = renderRoutesEmpty('Could not load commute history.');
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
