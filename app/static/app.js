/* Parish Finder frontend — no build step required. */

const KIND_LABELS = { mass: 'Mass', confession: 'Confession', adoration: 'Adoration' };
const KIND_COLORS = { mass: '#2f6fb2', confession: '#b98636', adoration: '#7a4fb3' };
const DAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

const state = {
  lat: 43.041828,
  lon: -87.903944,
  label: 'Downtown Milwaukee, WI',
  radius: 10,
  kinds: new Set(['mass', 'confession', 'adoration']),
  day: '',
  after: '',
  before: '',
  results: [],
};

// GitHub Pages build data. Server mode leaves this null and uses /api/*.
const STATIC_CONFIG = window.PARISH_FINDER_STATIC || null;
const staticData = {
  ready: false,
  parishes: [],
  sources: [],
  coverage: null,
  places: [],
  byId: new Map(),
};

const el = (id) => document.getElementById(id);
let map;
let markerLayer;
let deferredPrompt = null;
let suggestTimer = null;

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function showToast(message) {
  const toast = el('toast');
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => { toast.hidden = true; }, 4000);
}

function parseClock(value) {
  if (!value || !value.trim()) return null;
  const match = value.match(/^\s*(\d{1,2})(?::(\d{2}))?\s*$/);
  if (!match) return null;
  const hour = Number(match[1]);
  const minute = Number(match[2] || 0);
  if (hour > 23 || minute > 59) return null;
  return hour * 60 + minute;
}

function haversineMiles(lat1, lon1, lat2, lon2) {
  const rad = (value) => (value * Math.PI) / 180;
  const phi1 = rad(lat1);
  const phi2 = rad(lat2);
  const dPhi = rad(lat2 - lat1);
  const dLambda = rad(lon2 - lon1);
  const a = Math.sin(dPhi / 2) ** 2
    + Math.cos(phi1) * Math.cos(phi2) * Math.sin(dLambda / 2) ** 2;
  return 2 * 3958.7613 * Math.asin(Math.min(1, Math.sqrt(a)));
}

function weekdayIndex(parish) {
  const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: parish.timezone || 'America/Chicago',
      weekday: 'short',
    }).formatToParts(new Date());
    const value = parts.find((part) => part.type === 'weekday').value;
    const index = weekdays.indexOf(value);
    if (index >= 0) return index;
  } catch (_) { /* fall through to the browser's local weekday */ }
  const day = new Date().getDay();
  return day === 0 ? 6 : day - 1;
}

function staticSearch(params) {
  const lat = Number(params.get('lat'));
  const lon = Number(params.get('lon'));
  const radius = Math.min(100, Math.max(0.1, Number(params.get('radius')) || 10));
  const kinds = (params.get('kinds') || 'mass,confession,adoration')
    .split(',').map((kind) => kind.trim()).filter(Boolean);
  const rawDay = params.get('day');
  const day = rawDay === null || rawDay === '' ? null : Number(rawDay);
  const after = parseClock(params.get('after'));
  const before = parseClock(params.get('before'));
  const label = params.get('label') || '';
  const query = (params.get('q') || '').trim().toLowerCase();

  const nearby = [];
  for (const parish of staticData.parishes) {
    const distance = haversineMiles(lat, lon, parish.latitude, parish.longitude);
    if (distance > radius) continue;
    const haystack = `${parish.name} ${parish.address || ''} ${parish.city || ''} ${parish.postal_code || ''}`;
    if (query && !haystack.toLowerCase().includes(query)) continue;
    nearby.push([parish, distance]);
  }
  nearby.sort((left, right) => left[1] - right[1]);

  const results = [];
  for (const [parish, distance] of nearby) {
    const today = weekdayIndex(parish);
    const matching = parish.entries.filter((entry) =>
      kinds.includes(entry.kind)
      && (day === null || entry.day_index === day)
      && (after === null || entry.start_minutes >= after)
      && (before === null || entry.start_minutes <= before)
    );
    if (!matching.length) continue; // filters apply to the result list, not just the times
    matching.sort((left, right) => {
      const leftOffset = (left.day_index - today + 7) % 7;
      const rightOffset = (right.day_index - today + 7) % 7;
      return leftOffset - rightOffset || left.start_minutes - right.start_minutes;
    });
    const verified = matching
      .map((entry) => entry.last_verified_at)
      .filter(Boolean)
      .sort();
    results.push({
      id: parish.id,
      external_id: parish.external_id,
      name: parish.name,
      address: parish.address,
      city: parish.city,
      state: parish.state,
      postal_code: parish.postal_code,
      latitude: parish.latitude,
      longitude: parish.longitude,
      phone: parish.phone,
      website: parish.website,
      diocese: parish.diocese,
      source_key: parish.source_key,
      source_name: parish.source_name,
      timezone: parish.timezone,
      source_url: parish.source_url,
      last_checked_at: verified.length ? verified[verified.length - 1] : parish.last_seen_at,
      distance_miles: Math.round(distance * 100) / 100,
      kinds: [...new Set(matching.map((entry) => entry.kind))].sort(),
      next_entries: matching.slice(0, 5).map((entry) => ({
        ...entry,
        day_offset: (entry.day_index - today + 7) % 7,
      })),
    });
  }

  return {
    center_lat: lat,
    center_lon: lon,
    center_label: label,
    radius_miles: radius,
    kinds,
    day_index: day,
    after_minutes: after,
    before_minutes: before,
    total: results.length,
    results,
    generated_at: new Date().toISOString(),
  };
}

async function loadStaticData() {
  const base = new URL(STATIC_CONFIG.dataBase || 'data/', document.baseURI);
  const read = async (name) => {
    const response = await fetch(new URL(name, base), { headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error(`Could not load ${name}`);
    return response.json();
  };
  const [parishes, sources, coverage, gazetteer] = await Promise.all([
    read('parishes.json'), read('sources.json'), read('coverage.json'), read('places.json'),
  ]);
  staticData.parishes = parishes;
  staticData.sources = sources;
  staticData.coverage = coverage;
  staticData.places = [...gazetteer];

  const seenCities = new Set();
  for (const parish of parishes) {
    if (!parish.city || seenCities.has(parish.city.toLowerCase())) continue;
    seenCities.add(parish.city.toLowerCase());
    const label = parish.state ? `${parish.city}, ${parish.state}` : parish.city;
    staticData.places.push({
      label,
      subtitle: 'Parish community',
      lat: parish.latitude,
      lon: parish.longitude,
      type: 'city',
    });
  }
  for (const parish of parishes) {
    staticData.places.push({
      label: parish.name,
      subtitle: parish.address || parish.city || '',
      lat: parish.latitude,
      lon: parish.longitude,
      type: 'parish',
    });
  }
  staticData.byId = new Map(parishes.map((parish) => [String(parish.id), parish]));
  staticData.ready = true;
}

async function api(path) {
  if (!STATIC_CONFIG) {
    const response = await fetch(path, { headers: { Accept: 'application/json' } });
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.detail || `Request failed (${response.status})`);
    }
    return response.json();
  }
  if (!staticData.ready) await loadStaticData();
  const [pathname, search = ''] = path.split('?');
  const params = new URLSearchParams(search);
  if (pathname === '/api/sources') return staticData.sources;
  if (pathname === '/api/coverage') return staticData.coverage;
  if (pathname === '/api/places') {
    const needle = (params.get('q') || '').trim().toLowerCase();
    return staticData.places.filter((place) =>
      !needle || place.label.toLowerCase().includes(needle)
      || place.subtitle.toLowerCase().includes(needle)
    ).slice(0, 15);
  }
  if (pathname.startsWith('/api/parishes/')) {
    const parish = staticData.byId.get(pathname.split('/').pop());
    if (!parish) throw new Error('Parish not found');
    return parish;
  }
  if (pathname === '/api/search') return staticSearch(params);
  throw new Error(`Unsupported request: ${pathname}`);
}

async function loadSources() {
  const chip = el('sourceChip');
  try {
    const data = await api('/api/sources');
    if (!data.length) { chip.textContent = 'No sources enabled'; return; }
    const labels = [...new Set(data.map((item) => item.state || item.name))];
    const preview = labels.slice(0, 8).join(' / ')
      + (labels.length > 8 ? ` / +${labels.length - 8} more` : '');
    chip.textContent = data.length === 1
      ? data[0].name
      : `${data.length} dioceses · ${preview}`;
    chip.title = data.map((item) => `${item.name} (${item.parish_count} parishes)`).join('\n');
    try {
      const coverage = await api('/api/coverage');
      chip.title += `\nTimed coverage: ${coverage.states_covered}/${coverage.target_states} states`;
      chip.title += `\n${coverage.states_meeting_target}/${coverage.target_states} states have ${coverage.target_per_state}+ indexed parishes`;
      if (coverage.states_meeting_target === coverage.target_states) {
        chip.textContent += ` · ${coverage.target_states} states @ ${coverage.target_per_state}+`;
      }
    } catch (_) { /* coverage is optional */ }
  } catch (_) {
    chip.textContent = 'Parish Finder';
  }
}

function queryString() {
  const params = new URLSearchParams({
    lat: state.lat,
    lon: state.lon,
    label: state.label,
    radius: state.radius,
    kinds: [...state.kinds].join(','),
  });
  if (state.day !== '') params.set('day', state.day);
  if (state.after) params.set('after', state.after);
  if (state.before) params.set('before', state.before);
  return params.toString();
}

function dayText(entry) {
  const offset = entry.day_offset ?? 0;
  if (offset === 0) return 'Today';
  if (offset === 1) return 'Tomorrow';
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return date.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
}

function verifiedText(timestamp) {
  if (!timestamp) return 'Verification date unknown';
  const days = Math.floor((Date.now() - new Date(timestamp).getTime()) / 86400000);
  if (days <= 0) return 'Checked today';
  if (days === 1) return 'Checked yesterday';
  return `Checked ${days} days ago`;
}

function overrideDateText(value) {
  const date = new Date(`${value}T12:00:00`);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
}

function initMap() {
  // On small screens the page scrolls past the map; don't trap the wheel in Leaflet.
  const compact = window.matchMedia('(max-width: 860px)').matches;
  map = L.map('map', { scrollWheelZoom: !compact }).setView([state.lat, state.lon], 12);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '&copy; OpenStreetMap contributors',
    maxZoom: 19,
  }).addTo(map);
  markerLayer = L.layerGroup().addTo(map);
}

function renderMarkers(results) {
  markerLayer.clearLayers();
  const bounds = [];
  for (const parish of results) {
    const kind = parish.kinds[0] || 'mass';
    const marker = L.circleMarker([parish.latitude, parish.longitude], {
      radius: 9,
      color: '#ffffff',
      weight: 2,
      fillColor: KIND_COLORS[kind] || KIND_COLORS.mass,
      fillOpacity: 0.95,
    });
    const first = parish.next_entries[0];
    const summary = first ? `${dayText(first)} · ${escapeHtml(first.start_time)}` : 'No matching times';
    marker.bindPopup(
      `<div class="map-popup"><strong>${escapeHtml(parish.name)}</strong>${summary}<br>` +
      `<button class="link-button" data-detail="${parish.id}">View all times</button></div>`
    );
    marker.on('click', () => openDetail(parish.id));
    marker.addTo(markerLayer);
    bounds.push([parish.latitude, parish.longitude]);
  }
  bounds.push([state.lat, state.lon]);
  if (bounds.length > 1) {
    map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
  } else {
    map.setView([state.lat, state.lon], 12);
  }
}

function renderResults(data) {
  state.results = data.results;
  el('resultCount').textContent =
    `${data.total} matching ${data.total === 1 ? 'parish' : 'parishes'} within ${data.radius_miles} mi`;
  el('centerLabel').textContent = `near ${data.center_label}`;
  const jump = el('jumpToResults');
  if (jump) jump.textContent = `View ${data.total} ${data.total === 1 ? 'result' : 'results'} ↓`;

  const banner = el('statusBanner');
  const stale = data.results.some((parish) => {
    if (!parish.last_checked_at) return true;
    return Date.now() - new Date(parish.last_checked_at).getTime() > 7 * 86400000;
  });
  if (data.total && stale) {
    banner.textContent = 'Some times may be out of date. Always confirm on the parish website before you travel.';
    banner.hidden = false;
  } else {
    banner.hidden = true;
  }

  const list = el('resultsList');
  list.innerHTML = '';
  if (!data.total) {
    const li = document.createElement('li');
    li.className = 'empty';
    li.innerHTML = `No parishes matched these filters within ${data.radius_miles} mi. ` +
      'Try a larger radius, another day, or a different time window. ' +
      'Times come from diocesan directories and can change, so check the parish site before traveling.';
    list.append(li);
  }

  for (const parish of data.results) {
    const li = document.createElement('li');
    li.className = 'card';
    const tags = parish.kinds.map((kind) =>
      `<span class="tag ${kind}">${escapeHtml(KIND_LABELS[kind] || kind)}</span>`).join('');
    const times = parish.next_entries.map((entry) => `
      <li>
        <span class="day">${escapeHtml(dayText(entry))}</span>
        <span class="time">${escapeHtml(entry.start_time)}${entry.end_time ? '–' + escapeHtml(entry.end_time) : ''}</span>
        <span class="lang">${escapeHtml(KIND_LABELS[entry.kind] || entry.kind)}${entry.language ? ' · ' + escapeHtml(entry.language) : ''}</span>
      </li>`).join('');
    li.innerHTML = `
      <div class="card-head">
        <h3>${escapeHtml(parish.name)}</h3>
        <span class="distance">${parish.distance_miles.toFixed(1)} mi</span>
      </div>
      <p class="address">${escapeHtml(parish.address || parish.city || '')}</p>
      <p class="source-label">${escapeHtml(parish.source_name || parish.diocese || '')}</p>
      <div class="kind-tags">${tags}</div>
      ${times ? `<ul class="times">${times}</ul>` : ''}
      <div class="card-actions">
        <button class="link-button" data-detail="${parish.id}">All times</button>
        <a class="link-button" target="_blank" rel="noopener"
           href="https://www.google.com/maps/dir/?api=1&destination=${parish.latitude},${parish.longitude}">Directions</a>
        ${parish.phone ? `<a class="link-button" href="tel:${escapeHtml(parish.phone)}">Call</a>` : ''}
      </div>`;
    list.append(li);
  }

  renderMarkers(data.results);
}

async function doSearch() {
  const count = el('resultCount');
  count.textContent = 'Finding parishes…';
  try {
    const data = await api(`/api/search?${queryString()}`);
    renderResults(data);
  } catch (error) {
    count.textContent = 'Search unavailable';
    showToast(error.message);
  }
}

async function openDetail(id) {
  const drawer = el('detailDrawer');
  try {
    const parish = await api(`/api/parishes/${id}`);
    const groups = { mass: [], confession: [], adoration: [] };
    for (const entry of parish.entries) {
      (groups[entry.kind] || (groups[entry.kind] = [])).push(entry);
    }

    let html = `<h2>${escapeHtml(parish.name)}</h2>
      <p class="drawer-address">${escapeHtml(parish.address || '')}</p>
      <div class="drawer-meta">
        ${parish.phone ? `<a href="tel:${escapeHtml(parish.phone)}">${escapeHtml(parish.phone)}</a>` : ''}
        ${parish.website ? `<a href="${escapeHtml(parish.website)}" target="_blank" rel="noopener">Parish website ↗</a>` : ''}
        <a href="https://www.google.com/maps/dir/?api=1&destination=${parish.latitude},${parish.longitude}">Directions ↗</a>
      </div>`;

    for (const [kind, entries] of Object.entries(groups)) {
      if (!entries.length) continue;
      const byDay = new Map();
      for (const entry of entries) {
        if (!byDay.has(entry.day_index)) byDay.set(entry.day_index, []);
        byDay.get(entry.day_index).push(entry);
      }
      html += `<section class="schedule-group ${kind}"><h3>${escapeHtml(KIND_LABELS[kind] || kind)}</h3>`;
      for (const [dayIndex, dayEntries] of [...byDay.entries()].sort((a, b) => a[0] - b[0])) {
        html += `<div class="schedule-day"><strong>${DAY_NAMES[dayIndex]}</strong>`;
        for (const entry of dayEntries) {
          html += `<div class="schedule-entry">
            ${escapeHtml(entry.start_time)}${entry.end_time ? ' – ' + escapeHtml(entry.end_time) : ''}
            ${entry.language ? ` · ${escapeHtml(entry.language)}` : ''}
            ${entry.note ? `<span class="note">${escapeHtml(entry.note)}</span>` : ''}
          </div>`;
        }
        html += '</div>';
      }
      html += '</section>';
    }

    if (parish.overrides && parish.overrides.length) {
      html += '<section class="schedule-group"><h3>Date-specific times</h3>';
      for (const item of parish.overrides) {
        html += `<div class="schedule-entry">
          <strong>${escapeHtml(overrideDateText(item.override_date))}</strong> ·
          ${escapeHtml(KIND_LABELS[item.kind] || item.kind)} ·
          ${escapeHtml(item.start_time)}${item.end_time ? ' – ' + escapeHtml(item.end_time) : ''}
          ${item.note ? `<span class="note">${escapeHtml(item.note)}</span>` : ''}
        </div>`;
      }
      html += '</section>';
    }

    html += `<div class="source-note">
      ${escapeHtml(verifiedText(parish.last_checked_at))}.<br>
      Source: ${parish.source_url ? `<a href="${escapeHtml(parish.source_url)}" target="_blank" rel="noopener">${escapeHtml(parish.source_name || parish.diocese || 'diocesan page')} ↗</a>` : 'unknown'}.<br>
      ${parish.source_key === 'state_seed' ? 'This parish is a geographic coverage seed; its times have not been indexed yet.<br>' : ''}
      Schedules change (especially around holidays). Please confirm with the parish before you go.
    </div>`;

    el('detailContent').innerHTML = html;
    drawer.hidden = false;
    document.body.classList.add('drawer-open');
  } catch (error) {
    showToast(error.message);
  }
}

function closeDetail() {
  el('detailDrawer').hidden = true;
  document.body.classList.remove('drawer-open');
}

function renderSuggestions(items) {
  const list = el('placeSuggestions');
  list.innerHTML = '';
  if (!items.length) { list.hidden = true; return; }
  for (const item of items) {
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('role', 'option');
    button.innerHTML = `${escapeHtml(item.label)}<small>${escapeHtml(item.subtitle)}</small>`;
    button.addEventListener('click', () => {
      state.lat = item.lat;
      state.lon = item.lon;
      state.label = item.label;
      el('placeInput').value = item.label;
      list.hidden = true;
      doSearch();
    });
    li.append(button);
    list.append(li);
  }
  list.hidden = false;
}

function setupEvents() {
  el('searchForm').addEventListener('submit', (event) => {
    event.preventDefault();
    el('placeSuggestions').hidden = true;
    doSearch();
  });

  el('kindChips').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-kind]');
    if (!button) return;
    const kind = button.dataset.kind;
    if (state.kinds.has(kind)) state.kinds.delete(kind);
    else state.kinds.add(kind);
    if (!state.kinds.size) state.kinds.add(kind); // never leave zero filters
    button.classList.toggle('active', state.kinds.has(kind));
    doSearch();
  });

  for (const [id, key] of [['daySelect', 'day'], ['afterTime', 'after'], ['beforeTime', 'before'], ['radiusSelect', 'radius']]) {
    el(id).addEventListener('change', (event) => {
      state[key] = event.target.value;
      if (key === 'radius') state.radius = Number(event.target.value);
      doSearch();
    });
  }

  el('placeInput').addEventListener('input', (event) => {
    const query = event.target.value.trim();
    clearTimeout(suggestTimer);
    if (!query) { el('placeSuggestions').hidden = true; return; }
    suggestTimer = setTimeout(async () => {
      try {
        renderSuggestions(await api(`/api/places?q=${encodeURIComponent(query)}`));
      } catch (error) {
        showToast(error.message);
      }
    }, 180);
  });

  document.addEventListener('click', (event) => {
    if (!event.target.closest('.autocomplete')) el('placeSuggestions').hidden = true;
    const detailButton = event.target.closest('[data-detail]');
    if (detailButton) openDetail(detailButton.dataset.detail);
    if (event.target === el('detailDrawer')) closeDetail();
  });

  el('closeDrawer').addEventListener('click', closeDetail);
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeDetail();
  });

  el('locateBtn').addEventListener('click', () => {
    if (!navigator.geolocation) { showToast('Location is not supported by this browser.'); return; }
    navigator.geolocation.getCurrentPosition(
      (position) => {
        state.lat = Number(position.coords.latitude.toFixed(5));
        state.lon = Number(position.coords.longitude.toFixed(5));
        state.label = 'my location';
        el('placeInput').value = 'My location';
        doSearch();
      },
      () => showToast('Location permission was denied. Search by city or ZIP instead.'),
      { timeout: 10000 }
    );
  });

  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    deferredPrompt = event;
    el('installBtn').hidden = false;
  });
  el('installBtn').addEventListener('click', async () => {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
    el('installBtn').hidden = true;
  });
}

async function init() {
  if (STATIC_CONFIG) {
    try {
      await loadStaticData();
    } catch (error) {
      showToast(`Could not load offline data: ${error.message}`);
    }
  }
  initMap();
  setupEvents();
  loadSources();
  doSearch();
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register(new URL('sw.js', document.baseURI).href).catch(() => {});
  }
}

init();
