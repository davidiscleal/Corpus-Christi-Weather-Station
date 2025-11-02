// ======================= Corpus Weather Station - app.js (compat v9) =======================
// Works with old & new backends. Auto-discovers SSE + history endpoints and normalizes fields.
// ===========================================================================================

// ------- Config -------
const BASE = location.origin; // e.g., http://127.0.0.1:8000
const STREAM_CANDIDATES = [
  `${BASE}/api/stream`,
  `${BASE}/stream`,
  `${BASE}/api/events`,
  `${BASE}/api/sse`
];
const RECENT_CANDIDATES = [
  (n = 500) => `${BASE}/api/readings?limit=${n}`,
  (n = 500) => `${BASE}/api/history?limit=${n}`
];

const WINDOW_PRESETS = {
  "1m": 60_000,
  "5m": 300_000,
  "30m": 1_800_000,
  "1h": 3_600_000,
  "24h": 86_400_000,
};

// Temperature axis control
const TEMP_AXIS_MS = 4 * 60 * 1000; // last 4 minutes
const TEMP_HALF_SPAN = 5;           // ±5 °C around median

// Light intensity mapping: 0 lux -> 100%, 3600 lux -> 0% (clamped)
const LUX_MAX_FOR_0PCT = 3600;

// Ultrasonic rules (frontend filter mirrors backend)
const ULTRA_MIN_CM = 2.0;
const ULTRA_MAX_CM = 30.0;   // widened to show up to 30 cm
const FLOOD_CM     = 7.5;    // === FLOOD === trigger threshold

// ------- State -------
let currentWindowMs = WINDOW_PRESETS["5m"];
let paused = false;
let backlog = [];               // holds points while paused
let es = null;
let chosenStreamUrl = null;
let chosenRecentFn = null;

let nextRedraw = 0;
const REDRAW_INTERVAL_MS = 200;

const points = []; // [{t, temp_c, humidity, lux, light_pct, water_cm, rssi, node_id, iso, flags}]
let lastTs = 0;    // newest accepted timestamp (ms)
let warnedBadTs = false;

// === FLOOD === latching alert state (persists via localStorage)
const LATCH_KEY = "floodLatch.v1";
let floodLatched = false;
let floodInfo = null; // {ts, iso, node_id, water_cm}

// ------- DOM refs -------
const pauseBtn   = document.getElementById("pauseBtn");
const lastTimeEl = document.getElementById("lastTime");
const lastNodeEl = document.getElementById("lastNode");
const lastRssiEl = document.getElementById("lastRssi");
const connDot    = document.getElementById("conn-dot");
const connText   = document.getElementById("conn-text");

// === FLOOD === banner refs
const floodBanner = document.getElementById("floodBanner");
const floodText   = document.getElementById("floodText");
const ackFloodBtn = document.getElementById("ackFlood");

// -------- Timestamp normalization ----------
function coerceMsFromUnknownEpoch(raw) {
  const x = Number(raw);
  if (!Number.isFinite(x)) return NaN;

  const now = Date.now();
  const MIN_MS = Date.UTC(2000, 0, 1);
  const MAX_MS = Date.UTC(2100, 0, 1);

  const candidates = [
    x,           // ms
    x * 1000,    // s -> ms
    x / 1000,    // µs -> ms
    x / 1e6,     // ns -> ms
    x / 10,      // accidental zero
    x / 100,     // two zeros
    x / 1e4      // four zeros
  ].map(v => Math.round(v));

  let best = NaN, bestDelta = Infinity;
  for (const ms of candidates) {
    if (ms >= MIN_MS && ms <= MAX_MS) {
      const d = Math.abs(ms - now);
      if (d < bestDelta) { best = ms; bestDelta = d; }
    }
  }
  return best;
}

function pickNum(...vals) {
  for (const v of vals) {
    const k = Number(v);
    if (Number.isFinite(k)) return k;
  }
  return null;
}

function normalizedPointFrom(r) {
  if (!r || typeof r !== "object") return null;

  // --- Timestamp: prefer ISO, else numeric epoch-ish
  let t = NaN;
  if (typeof r.iso === 'string') {
    const parsed = Date.parse(r.iso);
    if (Number.isFinite(parsed)) t = parsed;
  }
  if (!Number.isFinite(t)) {
    const epochish = (r.ts != null ? r.ts : (r.ms ?? r.time ?? r.iso));
    t = coerceMsFromUnknownEpoch(epochish);
  }
  if (!Number.isFinite(t)) {
    if (!warnedBadTs) {
      console.warn('Dropped reading with unfixable timestamp:', r);
      warnedBadTs = true;
    }
    return null;
  }

  // --- Temperature (°C)
  const temp_c = pickNum(r.temp_c, r.tempC, r.temperature_c, r.temperatureC, r.temp);

  // --- Humidity (%RH)
  const humidity = pickNum(r.humidity, r.hum, r.humidity_pct, r.humidityPct);

  // --- Lux (raw)
  const lux = pickNum(r.lux, r.light, r.illum, r.lux_raw, r.luxRaw);

  // --- Light percentage (derived)
  let light_pct = null;
  if (lux != null) {
    let pct = ((LUX_MAX_FOR_0PCT - lux) / LUX_MAX_FOR_0PCT) * 100;
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    light_pct = pct;
  }

  // --- Water distance: prefer cm, else convert from mm
  let water_cm = pickNum(r.water_cm, r.waterCm);
  if (water_cm == null) {
    const water_mm = pickNum(r.water_mm, r.waterMm, r.water_distance_mm, r.waterDistanceMm);
    if (water_mm != null) water_cm = water_mm / 10.0; // 281.4 mm -> 28.14 cm
  }

  // Drop out-of-range (after conversion)
  if (water_cm != null) {
    if (water_cm < ULTRA_MIN_CM || water_cm > ULTRA_MAX_CM) {
      water_cm = null;
    }
  }

  // --- Node + RSSI + flags
  const rssi = pickNum(r.rssi, r.signal, r.signal_dbm, r.signalDbm);
  const node_id = r.node_id ?? r.node ?? r.id ?? null;
  const flags = r.flags || {};

  return { t, temp_c, humidity, lux, light_pct, water_cm, rssi, node_id, iso: (typeof r.iso === 'string' ? r.iso : null), flags };
}

// Purge absurd timestamps already in memory
function purgeBadPointsInPlace() {
  const MIN_MS = Date.UTC(2000, 0, 1);
  const MAX_MS = Date.UTC(2100, 0, 1);
  for (let i = points.length - 1; i >= 0; i--) {
    const t = points[i].t;
    if (!Number.isFinite(t) || t < MIN_MS || t > MAX_MS) {
      points.splice(i, 1);
    }
  }
  lastTs = points.length ? points[points.length - 1].t : 0;
}

// ------- Window buttons -------
document.querySelectorAll(".seg-btn").forEach(btn => {
  btn.addEventListener("click", async () => {
    const prev = currentWindowMs;
    document.querySelectorAll(".seg-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    currentWindowMs = WINDOW_PRESETS[btn.dataset.win];
    if (currentWindowMs > prev) { await catchUpRecent(); }
    pruneToWindow();
    redrawAll();
  });
});

// Pause/Resume
pauseBtn.addEventListener("click", async () => {
  if (!paused) {
    paused = true; pauseBtn.textContent = "Resume";
  } else {
    paused = false; pauseBtn.textContent = "Pause";
    if (backlog.length) { backlog.sort((a,b)=>a.t-b.t).forEach(p => addPoint(p)); backlog = []; }
    await catchUpRecent(); pruneToWindow(); redrawAll();
  }
});

// ------- Chart.js setup -------
const commonOpts = {
  responsive: true, maintainAspectRatio: false, normalized: true, parsing: false, animation: false,
  interaction: { mode: 'nearest', intersect: false },
  plugins: { legend: { display: false }, tooltip: { intersect: false, mode: 'index' } },
  scales: {
    x: { type: 'time', time: { unit: 'minute' }, ticks: { color: '#9aa3b2' }, grid: { color: 'rgba(255,255,255,0.06)' } },
    y: { ticks: { color: '#d2d7e2' }, grid: { color: 'rgba(255,255,255,0.06)' } }
  }
};

function makeChart(canvasId, label) {
  const ctx = document.getElementById(canvasId).getContext('2d');
  return new Chart(ctx, {
    type: 'line',
    data: { datasets: [{ label, data: [], tension: 0.25, pointRadius: 0, borderWidth: 2, spanGaps: true }] },
    options: structuredClone(commonOpts)
  });
}

const tempChart  = makeChart('tempChart',  'Temperature (°C)');
const humChart   = makeChart('humChart',   'Humidity (%RH)');
const luxChart   = makeChart('luxChart',   'Light Intensity (%)');
const waterChart = makeChart('waterChart', 'Distance to Water (cm)');

// ------- Helpers -------
function formatNiceTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  const y = d.getFullYear();
  const m = String(d.getMonth()+1).padStart(2,'0');
  const day = String(d.getDate()).padStart(2,'0');
  const hh = String(d.getHours()).padStart(2,'0');
  const mm = String(d.getMinutes()).padStart(2,'0');
  const ss = String(d.getSeconds()).padStart(2,'0');
  return `${y}-${m}-${day} ${hh}:${mm}:${ss}`;
}

const MIN_KEEP_MS = 30 * 60 * 1000;
function pruneToWindow() {
  const keepMs = Math.max(currentWindowMs, MIN_KEEP_MS);
  const tNow = points.length ? points[points.length - 1].t : Date.now();
  const cutoff = tNow - keepMs;
  while (points.length && points[0].t < cutoff) points.shift();
}

function addPoint(p) {
  if (!p || !Number.isFinite(p.t)) return;
  if (p.t > lastTs) { points.push(p); lastTs = p.t; }
  else if (p.t === lastTs && points.length) { points[points.length - 1] = p; }
}

// Rolling median for temperature band
function rollingMedianTemp(xMax) {
  const start = xMax - TEMP_AXIS_MS;
  const vals = points.filter(p => p.t >= start && Number.isFinite(p.temp_c)).map(p => p.temp_c).sort((a,b) => a - b);
  if (!vals.length) return null;
  const mid = Math.floor(vals.length / 2);
  return (vals.length % 2) ? vals[mid] : (vals[mid - 1] + vals[mid]) / 2;
}

function setConnected(ok) {
  if (ok) {
    connDot.classList.remove('dot-red'); connDot.classList.add('dot-green'); connText.textContent = 'Live';
  } else {
    connDot.classList.remove('dot-green'); connDot.classList.add('dot-red'); connText.textContent = 'Disconnected';
  }
}

// --- y autoscale with padding + keep-last-range fallback
const lastYRange = new Map();
function applyAutoY(chart, values) {
  const v = values.filter(Number.isFinite);
  if (v.length >= 2) {
    let min = Math.min(...v), max = Math.max(...v);
    const pad = (min === max) ? Math.max(0.5, Math.abs(min) * 0.02) : (max - min) * 0.05;
    chart.options.scales.y.min = min - pad;
    chart.options.scales.y.max = max + pad;
    lastYRange.set(chart, {min: chart.options.scales.y.min, max: chart.options.scales.y.max});
  } else if (v.length === 1) {
    const pad = Math.max(0.5, Math.abs(v[0]) * 0.02);
    chart.options.scales.y.min = v[0] - pad;
    chart.options.scales.y.max = v[0] + pad;
    lastYRange.set(chart, {min: chart.options.scales.y.min, max: chart.options.scales.y.max});
  } else {
    const prev = lastYRange.get(chart);
    chart.options.scales.y.min = prev ? prev.min : undefined;
    chart.options.scales.y.max = prev ? prev.max : undefined;
  }
}

// === FLOOD === latching UI helpers
function showFloodBanner(info) {
  floodLatched = true;
  floodInfo = info || floodInfo;
  document.body.dataset.flood = "1";
  const tsStr = info?.iso ? ` at ${formatNiceTime(info.iso)}` : '';
  const where = info?.node_id ? ` (node ${info.node_id})` : '';
  const val   = Number.isFinite(info?.water_cm) ? ` — measured ${info.water_cm.toFixed(1)} cm` : '';
  floodText.textContent = `Water distance ≤ ${FLOOD_CM} cm detected${where}${tsStr}${val}.`;
  floodBanner.classList.remove('hidden');
  // persist
  try { localStorage.setItem(LATCH_KEY, JSON.stringify({ latched: true, info: floodInfo })); } catch {}
}

function clearFloodBanner() {
  floodLatched = false;
  floodInfo = null;
  document.body.dataset.flood = "0";
  floodBanner.classList.add('hidden');
  try { localStorage.removeItem(LATCH_KEY); } catch {}
}

// Reset button
if (ackFloodBtn) {
  ackFloodBtn.addEventListener('click', () => {
    clearFloodBanner();
  });
}

// ------- Data + Render -------
function redrawAll() {
  purgeBadPointsInPlace();

  const now = Date.now();
  const xMin = now - currentWindowMs;
  const xMax = now;

  const dataInWindow = points.filter(p => p.t >= xMin && p.t <= xMax);

  tempChart.data.datasets[0].data  = dataInWindow.map(p => ({ x: p.t, y: p.temp_c }));
  humChart.data.datasets[0].data   = dataInWindow.map(p => ({ x: p.t, y: p.humidity }));
  luxChart.data.datasets[0].data   = dataInWindow.map(p => ({ x: p.t, y: p.light_pct }));
  waterChart.data.datasets[0].data = dataInWindow.map(p => ({ x: p.t, y: p.water_cm }));

  [tempChart, humChart, luxChart, waterChart].forEach(ch => {
    ch.options.scales.x.min = xMin; ch.options.scales.x.max = xMax;
  });

  // Temperature: fixed band around recent median
  const med = rollingMedianTemp(xMax);
  if (med != null) {
    tempChart.options.scales.y.min = med - TEMP_HALF_SPAN;
    tempChart.options.scales.y.max = med + TEMP_HALF_SPAN;
  } else {
    applyAutoY(tempChart, dataInWindow.map(p => p.temp_c));
  }

  // Humidity autoscale
  applyAutoY(humChart, dataInWindow.map(p => p.humidity));

  // Light chart fixed 0–100%
  luxChart.options.scales.y.min = 0; luxChart.options.scales.y.max = 100;

  // Water chart fixed bounds 2–30 cm
  waterChart.options.scales.y.min = ULTRA_MIN_CM;
  waterChart.options.scales.y.max = ULTRA_MAX_CM;

  tempChart.update('none'); humChart.update('none'); luxChart.update('none'); waterChart.update('none');
}

function scheduleRedraw() {
  const now = performance.now();
  if (now >= nextRedraw) { nextRedraw = now + REDRAW_INTERVAL_MS; redrawAll(); }
}

// ------- Endpoint discovery -------
async function probeRecent() {
  for (const makeUrl of RECENT_CANDIDATES) {
    try {
      const url = makeUrl(1);
      const resp = await fetch(url, { method: 'GET' });
      if (resp.ok) {
        const txt = await resp.text();
        if (txt && (txt.trim().startsWith('[') || txt.trim().startsWith('{'))) {
          chosenRecentFn = makeUrl;
          return true;
        }
      }
    } catch { /* try the next */ }
  }
  return false;
}

function tryOpenEventSource(url) {
  return new Promise(resolve => {
    let resolved = false;
    const test = new EventSource(url);

    const cleanup = (result) => {
      if (resolved) return;
      resolved = true;
      try { test.close(); } catch {}
      resolve(result);
    };

    test.addEventListener('open', () => cleanup({ ok: true, url }));
    const firstMsg = () => cleanup({ ok: true, url });
    test.addEventListener('reading', firstMsg, { once: true });
    test.addEventListener('message', firstMsg, { once: true });
    test.onerror = () => cleanup({ ok: false });
    setTimeout(() => cleanup({ ok: false }), 1500);
  });
}

async function probeStream() {
  for (const url of STREAM_CANDIDATES) {
    const res = await tryOpenEventSource(url);
    if (res.ok) { chosenStreamUrl = res.url; return true; }
  }
  return false;
}

// ------- Networking -------
async function catchUpRecent() {
  if (!chosenRecentFn) return;
  try {
    const resp = await fetch(chosenRecentFn(500));
    if (!resp.ok) return;
    const arr = await resp.json();
    const rows = Array.isArray(arr) ? arr : (Array.isArray(arr.items) ? arr.items : []);
    rows.reverse().forEach(r => { const p = normalizedPointFrom(r); if (p) addPoint(p); });
  } catch { /* ignore */ }
}

function connectStream() {
  if (!chosenStreamUrl) return;
  if (es) { try { es.close(); } catch {} es = null; }

  es = new EventSource(chosenStreamUrl);
  es.addEventListener('open', () => setConnected(true));

  const onAnyReading = (e) => {
    let raw; try { raw = JSON.parse(e.data); } catch { return; }
    const p = normalizedPointFrom(raw);
    if (!p) return;

    if (paused) { backlog.push(p); return; }

    addPoint(p);
    pruneToWindow();

    if (p.iso) lastTimeEl.textContent = formatNiceTime(p.iso);
    lastNodeEl.textContent = p.node_id ?? '—';
    lastRssiEl.textContent = (p.rssi ?? '—');

    // === FLOOD === latch when water_cm <= threshold
    const below = Number.isFinite(p.water_cm) && p.water_cm <= FLOOD_CM;
    if (below && !floodLatched) {
      showFloodBanner({ ts: p.t, iso: p.iso, node_id: p.node_id, water_cm: p.water_cm });
    }
    // Keep body data-attr red while latched; otherwise follow the live condition
    if (!floodLatched) {
      document.body.dataset.flood = below ? "1" : "0";
    }

    scheduleRedraw();
  };

  es.addEventListener('reading', onAnyReading);
  es.addEventListener('message', onAnyReading);
  es.onerror = () => setConnected(false);
}

// ------- Boot -------
(function restoreFloodLatch() {
  try {
    const saved = JSON.parse(localStorage.getItem(LATCH_KEY) || "null");
    if (saved?.latched) {
      floodLatched = true;
      floodInfo = saved.info || null;
      showFloodBanner(floodInfo || {});
    }
  } catch {}
})();

(async function init() {
  await probeRecent();
  await catchUpRecent();

  pruneToWindow();
  redrawAll();

  const ok = await probeStream();
  if (ok) connectStream();
  else { setConnected(false); console.warn("No SSE endpoint found among:", STREAM_CANDIDATES); }
})();
