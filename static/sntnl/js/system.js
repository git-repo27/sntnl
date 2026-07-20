const LOCAL_METRICS_URL = '/api/monitoring/snapshot';
const REMOTE_METRICS_URL = '/api/host/4070/metrics';
const SYSTEM_REFRESH_MS = 10000;
const CARD_REFRESH_MS = 3000;
const MAX_POINTS = 36;
const DOT = '\u00b7';
const DEG = '\u00b0';
const IGPU_NOTE = 'iGPU \u2014 no per-process GPU stats';

const prefersReducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches || false;

const refs = {
  card: document.getElementById('vital-system'),
  dock: document.getElementById('system-dock'),
  panel: document.getElementById('system-dock-panel'),
  close: document.getElementById('system-dock-close'),
  status: document.getElementById('system-dock-status'),
  hostSelect: document.getElementById('system-host-select'),
  vitalsHostSelect: document.getElementById('vitals-host-select'),
  summaryCpu: document.getElementById('system-summary-cpu'),
  summaryMemory: document.getElementById('system-summary-memory'),
  summaryGpu: document.getElementById('system-summary-gpu'),
  topCpu: document.getElementById('system-top-cpu'),
  topGpu: document.getElementById('system-top-gpu'),
  note: document.getElementById('system-note')
};

const state = {
  host: 'thinkpad',
  refreshTimer: 0,
  cardTimer: 0,
  armed: new Map(),
  cardSpark: [],
  latestLocal: null
};

function cardParts() {
  if (!refs.card) return {};
  return {
    value: refs.card.querySelector('.metric-value'),
    delta: refs.card.querySelector('.metric-delta'),
    tag: refs.card.querySelector('.standby-tag'),
    spark: refs.card.querySelector('.sparkline')
  };
}

function setText(node, value) {
  if (node) node.textContent = value;
}

function setStandby(on) {
  refs.card?.classList.toggle('is-standby', Boolean(on));
  const { tag } = cardParts();
  if (tag) tag.hidden = !on;
}

function asNumber(value) {
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

function percent(value) {
  const num = asNumber(value);
  return num === null ? null : `${Math.round(num)}%`;
}

function temp(value) {
  const num = asNumber(value);
  return num === null ? null : `${Math.round(num)}${DEG}`;
}

function usageText(row, field = 'cpu_percent') {
  if (field === 'used_memory_mb') {
    const used = asNumber(row?.used_memory_mb);
    return used === null ? '--' : `${Math.round(used)} MB`;
  }
  return percent(row?.[field]) || '--';
}

function normalizeGpu(gpu) {
  return {
    percent: asNumber(gpu?.percent),
    temp_c: asNumber(gpu?.temp_c)
  };
}

function normalizeLocalPayload(payload) {
  const sample = payload?.sample || {};
  const cpu = sample.cpu || {};
  const memory = sample.memory || {};
  return {
    available: payload?.available !== false && Boolean(payload?.sample),
    host: 'thinkpad',
    cpu: {
      percent: asNumber(cpu.percent),
      temp_c: asNumber(cpu.temp_c ?? sample.cpu_temp_c)
    },
    memory: {
      percent: asNumber(memory.percent)
    },
    gpu: normalizeGpu(sample.gpu),
    top_cpu: Array.isArray(sample.top_cpu) ? sample.top_cpu : [],
    top_gpu: [],
    note: IGPU_NOTE
  };
}

function normalizeRemotePayload(payload) {
  return {
    available: payload?.available !== false,
    host: '4070',
    reason: payload?.reason || '',
    cpu: {
      percent: asNumber(payload?.cpu?.percent),
      temp_c: asNumber(payload?.cpu?.temp_c)
    },
    memory: {
      percent: asNumber(payload?.memory?.percent)
    },
    gpu: normalizeGpu(payload?.gpu),
    top_cpu: Array.isArray(payload?.top_cpu) ? payload.top_cpu : [],
    top_gpu: Array.isArray(payload?.top_gpu) ? payload.top_gpu : [],
    note: ''
  };
}

function pushPoint(buffer, value) {
  const num = asNumber(value);
  if (num === null) return;
  buffer.push(num);
  if (buffer.length > MAX_POINTS) buffer.shift();
}

function drawSpark(svg, buffer) {
  if (!svg) return;
  while (svg.firstChild) svg.removeChild(svg.firstChild);
  if (buffer.length < 2) return;
  const width = 120;
  const height = 32;
  const min = Math.min(...buffer);
  const max = Math.max(...buffer);
  const span = max - min || 1;
  const step = width / (buffer.length - 1);
  const points = buffer.map((value, index) => {
    const x = (index * step).toFixed(1);
    const y = (height - 2 - ((value - min) / span) * (height - 4)).toFixed(1);
    return `${x},${y}`;
  });
  const line = document.createElementNS(svg.namespaceURI, 'polyline');
  line.setAttribute('points', points.join(' '));
  svg.appendChild(line);
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, {
    credentials: 'same-origin',
    ...options,
    headers: {
      Accept: 'application/json',
      ...(options.headers || {})
    }
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const err = new Error(typeof data?.detail === 'string' ? data.detail : `HTTP ${response.status}`);
    err.status = response.status;
    throw err;
  }
  return data;
}

function renderCard(metrics) {
  const { value, delta, spark } = cardParts();
  if (!metrics?.available) {
    setStandby(true);
    setText(value, 'STBY');
    setText(delta, 'UNAVAILABLE');
    return;
  }

  setStandby(false);
  const cpuPercent = percent(metrics.cpu.percent);
  setText(value, cpuPercent || '--');
  const segments = [];
  const mem = percent(metrics.memory.percent);
  const cpuTemp = temp(metrics.cpu.temp_c);
  const gpuTemp = temp(metrics.gpu.temp_c);
  if (mem) segments.push(`RAM ${mem}`);
  if (cpuTemp) segments.push(`CPU ${cpuTemp}`);
  if (gpuTemp) segments.push(`GPU ${gpuTemp}`);
  setText(delta, segments.length ? segments.join(` ${DOT} `) : 'NO TEMP DATA');
  pushPoint(state.cardSpark, metrics.cpu.percent);
  if (!prefersReducedMotion) drawSpark(spark, state.cardSpark);
}

async function loadCardMetrics() {
  if (!refs.card) return null;
  try {
    if (state.host === '4070') {
      const payload = await fetchJson(REMOTE_METRICS_URL);
      const metrics = normalizeRemotePayload(payload);
      renderCard(metrics);
      return metrics;
    }
    const payload = await fetchJson(LOCAL_METRICS_URL);
    const metrics = normalizeLocalPayload(payload);
    state.latestLocal = metrics;
    renderCard(metrics);
    return metrics;
  } catch (_) {
    renderCard({ available: false });
    return null;
  }
}

// Single source of truth for the monitored host: the SYSTEM VITALS header
// select and the system-dock select stay in sync, the vitals card re-polls,
// and host-scoped surfaces (containers/ports) hear about it via the event.
function setHost(host) {
  const next = host === '4070' ? '4070' : 'thinkpad';
  if (state.host === next) return;
  state.host = next;
  if (refs.hostSelect) refs.hostSelect.value = next;
  if (refs.vitalsHostSelect) refs.vitalsHostSelect.value = next;
  clearArmed();
  state.cardSpark.length = 0;
  loadCardMetrics();
  if (isSystemDockOpen()) {
    loadDockMetrics();
  }
  document.dispatchEvent(new CustomEvent('sntnl-host-change', { detail: { host: next } }));
}

// Seam for other surfaces (CODE panel host picker) to drive the same
// single-source-of-truth host instead of forking their own state.
window.sntnlSetHost = setHost;
window.sntnlGetHost = () => state.host;

function summaryText(label, metric, withTemp = true) {
  const parts = [label];
  const pct = percent(metric?.percent);
  const tmp = withTemp ? temp(metric?.temp_c) : null;
  parts.push(pct || '--');
  if (tmp) parts.push(tmp);
  return parts.join(' ');
}

function set4070Offline(on, reason = '') {
  const option = refs.hostSelect?.querySelector('option[value="4070"]');
  if (option) option.textContent = on ? '4070 OFFLINE' : '4070';
  refs.hostSelect?.classList.toggle('is-offline', Boolean(on && state.host === '4070'));
  refs.vitalsHostSelect?.classList.toggle('is-offline', Boolean(on && state.host === '4070'));
  if (on && state.host === '4070') {
    setText(refs.status, `4070 OFFLINE${reason ? ` ${DOT} ${String(reason).toUpperCase()}` : ''}`);
  }
}

function renderSummary(metrics) {
  setText(refs.summaryCpu, summaryText('CPU', metrics?.cpu));
  setText(refs.summaryMemory, summaryText('RAM', metrics?.memory, false));
  setText(refs.summaryGpu, summaryText('GPU', metrics?.gpu));
}

function emptyRow(message) {
  const row = document.createElement('div');
  row.className = 'system-empty-row';
  row.textContent = message;
  return row;
}

function clearArmed() {
  for (const timer of state.armed.values()) {
    window.clearTimeout(timer);
  }
  state.armed.clear();
}

function disarmProcessKill(row, button, pid) {
  const key = `${state.host}:${pid}`;
  const timer = state.armed.get(key);
  if (timer) window.clearTimeout(timer);
  state.armed.delete(key);
  row.classList.remove('is-armed');
  button.dataset.armed = '';
  button.textContent = '\u00d7';
  button.setAttribute('aria-label', `Kill process ${pid}`);
}

async function confirmProcessKill(row, button, pid) {
  const host = state.host;
  const key = `${host}:${pid}`;
  const timer = state.armed.get(key);
  if (timer) window.clearTimeout(timer);
  state.armed.delete(key);
  button.dataset.armed = '';
  row.classList.remove('is-armed');
  row.classList.add('is-killing');
  button.disabled = true;
  button.textContent = '...';
  try {
    let response;
    if (host === '4070') {
      response = await fetch('/api/host/4070/kill', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ pid })
      });
    } else {
      response = await fetch(`/api/host/processes/${encodeURIComponent(String(pid))}/kill`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { Accept: 'application/json' }
      });
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    await loadDockMetrics();
  } catch (err) {
    row.classList.remove('is-killing');
    row.classList.add('is-error');
    button.disabled = false;
    button.textContent = 'ERR';
    button.title = err.message || 'Kill failed';
    window.setTimeout(() => disarmProcessKill(row, button, pid), 1500);
  }
}

function armProcessKill(row, button, pid) {
  if (button.dataset.armed === 'true') {
    confirmProcessKill(row, button, pid);
    return;
  }
  const key = `${state.host}:${pid}`;
  const previous = state.armed.get(key);
  if (previous) window.clearTimeout(previous);
  row.classList.add('is-armed');
  button.dataset.armed = 'true';
  button.textContent = 'CONFIRM';
  button.setAttribute('aria-label', `Confirm kill process ${pid}`);
  const timer = window.setTimeout(() => disarmProcessKill(row, button, pid), 3000);
  state.armed.set(key, timer);
}

function processRow(row, usageField) {
  const pid = Number(row?.pid);
  const wrapper = document.createElement('div');
  wrapper.className = 'system-process-row';

  const pidCell = document.createElement('span');
  pidCell.className = 'system-process-pid';
  pidCell.textContent = Number.isFinite(pid) ? String(pid) : '--';

  const nameCell = document.createElement('span');
  nameCell.className = 'system-process-name';
  nameCell.textContent = String(row?.name || row?.process_name || pid || '--');

  const usageCell = document.createElement('span');
  usageCell.className = 'system-process-usage';
  usageCell.textContent = usageText(row, usageField);

  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'system-kill-button';
  button.textContent = '\u00d7';
  button.disabled = !Number.isFinite(pid);
  button.setAttribute('aria-label', `Kill process ${pid}`);
  button.addEventListener('click', () => armProcessKill(wrapper, button, pid));

  wrapper.append(pidCell, nameCell, usageCell, button);
  return wrapper;
}

function renderTable(container, rows, usageField, emptyMessage) {
  if (!container) return;
  const fragment = document.createDocumentFragment();
  const safeRows = Array.isArray(rows) ? rows.slice(0, 5) : [];
  safeRows.forEach((row) => {
    fragment.appendChild(processRow(row, usageField));
  });
  if (!fragment.childNodes.length) {
    fragment.appendChild(emptyRow(emptyMessage));
  }
  container.replaceChildren(fragment);
}

function renderMetrics(metrics) {
  clearArmed();
  if (!metrics?.available) {
    renderSummary({ cpu: {}, memory: {}, gpu: {} });
    renderTable(refs.topCpu, [], 'cpu_percent', '4070 OFFLINE');
    renderTable(refs.topGpu, [], 'used_memory_mb', '4070 OFFLINE');
    setText(refs.note, metrics?.reason ? `4070 ${String(metrics.reason).toUpperCase()}` : '4070 OFFLINE');
    set4070Offline(true, metrics?.reason || 'not installed');
    return;
  }

  set4070Offline(false);
  setText(refs.status, metrics.host === '4070' ? '4070 ONLINE' : 'THINKPAD');
  renderSummary(metrics);
  renderTable(refs.topCpu, metrics.top_cpu, 'cpu_percent', 'NO CPU PROCESSES');
  if (metrics.host === '4070') {
    renderTable(refs.topGpu, metrics.top_gpu, 'used_memory_mb', 'NO GPU PROCESSES');
    setText(refs.note, '');
  } else {
    renderTable(refs.topGpu, [], 'used_memory_mb', IGPU_NOTE);
    setText(refs.note, IGPU_NOTE);
  }
}

async function loadDockMetrics() {
  try {
    if (state.host === '4070') {
      const payload = await fetchJson(REMOTE_METRICS_URL);
      renderMetrics(normalizeRemotePayload(payload));
      return;
    }
    const payload = await fetchJson(LOCAL_METRICS_URL);
    const metrics = normalizeLocalPayload(payload);
    state.latestLocal = metrics;
    renderMetrics(metrics);
  } catch (err) {
    renderMetrics({ available: false, reason: err.message || 'unavailable' });
  }
}

function openSystemDock() {
  if (!refs.dock) return;
  refs.dock.hidden = false;
  refs.dock.classList.add('is-open');
  if (!state.refreshTimer) {
    loadDockMetrics();
    state.refreshTimer = window.setInterval(loadDockMetrics, SYSTEM_REFRESH_MS);
  }
}

function closeSystemDock() {
  if (!refs.dock) return;
  refs.dock.classList.remove('is-open');
  refs.dock.hidden = true;
  clearArmed();
  if (state.refreshTimer) {
    window.clearInterval(state.refreshTimer);
    state.refreshTimer = 0;
  }
}

function isSystemDockOpen() {
  return Boolean(refs.dock && !refs.dock.hidden);
}

function startCardPolling() {
  if (state.cardTimer) return;
  loadCardMetrics();
  state.cardTimer = window.setInterval(() => {
    if (!document.hidden) loadCardMetrics();
  }, CARD_REFRESH_MS);
}

function initSystem() {
  if (!refs.card) return;
  refs.card.addEventListener('click', openSystemDock);
  refs.close?.addEventListener('click', closeSystemDock);
  refs.hostSelect?.addEventListener('change', () => {
    setHost(refs.hostSelect.value);
  });
  refs.vitalsHostSelect?.addEventListener('change', () => {
    setHost(refs.vitalsHostSelect.value);
  });
  window.addEventListener('beforeunload', closeSystemDock);
  startCardPolling();
}

window.sntnlSystemDock = {
  open: openSystemDock,
  close: closeSystemDock,
  isOpen: () => isSystemDockOpen(),
  refresh: loadDockMetrics
};

initSystem();
