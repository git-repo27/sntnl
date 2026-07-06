const STATE_URL = '/api/sntnl/state';
const EVENTS_URL = '/api/sntnl/events';
const SSE_EVENTS = ['heartbeat', 'jobs', 'agent', 'tasks', 'documents', 'intent'];
const INITIAL_RETRY_MS = 1000;
const MAX_RETRY_MS = 15000;
const DOWN_AFTER_MS = 15000;

const listeners = new Map();

let snapshot = null;
let source = null;
let reconnectTimer = 0;
let downTimer = 0;
let retryDelayMs = INITIAL_RETRY_MS;
let disconnectStartedAt = 0;
let started = false;
let stopped = false;

function emit(type, payload) {
  const bucket = listeners.get(type);
  if (!bucket) return;
  for (const handler of Array.from(bucket)) {
    try {
      handler(payload);
    } catch (error) {
      console.error('[sntnl] listener failed', error);
    }
  }
}

function emitConnection(status) {
  emit('connection', {
    status,
    retryDelayMs,
    t: new Date().toISOString()
  });
}

function clearTimer(timerId) {
  if (timerId) {
    window.clearTimeout(timerId);
  }
}

function clearReconnectTimer() {
  clearTimer(reconnectTimer);
  reconnectTimer = 0;
}

function clearDownTimer() {
  clearTimer(downTimer);
  downTimer = 0;
}

function parseEventData(event) {
  try {
    return JSON.parse(event.data || '{}');
  } catch (_) {
    return {};
  }
}

function recordSse(type, data) {
  emit('sse', {
    type,
    data,
    receivedAt: new Date().toISOString()
  });
}

function applyPartial(type, data) {
  if (!snapshot) return;
  if (type === 'jobs') {
    snapshot = { ...snapshot, jobs: data };
    return;
  }
  if (type === 'agent') {
    snapshot = { ...snapshot, agent: data };
    return;
  }
  if (type === 'heartbeat' && Number.isFinite(Number(data.uptime_s))) {
    snapshot = {
      ...snapshot,
      uptime_s: Number(data.uptime_s),
      server_time: data.t || snapshot.server_time
    };
  }
}

function scheduleDownStatus() {
  clearDownTimer();
  downTimer = window.setTimeout(() => {
    if (!source || source.readyState !== EventSource.OPEN) {
      emitConnection('down');
    }
  }, DOWN_AFTER_MS);
}

function scheduleReconnect() {
  if (stopped || reconnectTimer) return;
  if (!disconnectStartedAt) {
    disconnectStartedAt = Date.now();
  }
  const disconnectedFor = Date.now() - disconnectStartedAt;
  emitConnection(disconnectedFor >= DOWN_AFTER_MS ? 'down' : 'retry');
  scheduleDownStatus();

  const delay = retryDelayMs;
  retryDelayMs = Math.min(MAX_RETRY_MS, Math.round(retryDelayMs * 1.7));
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = 0;
    connectEvents();
  }, delay);
}

function closeSource() {
  if (source) {
    source.close();
    source = null;
  }
}

function handleSseEvent(type, event) {
  const data = parseEventData(event);
  recordSse(type, data);
  applyPartial(type, data);
  emit(type, data);

  if (type === 'tasks' || type === 'documents') {
    refreshSnapshot(type).catch(() => {});
  }
}

function connectEvents() {
  if (stopped) return;
  clearReconnectTimer();

  if (!('EventSource' in window)) {
    emitConnection('down');
    return;
  }

  closeSource();
  source = new EventSource(EVENTS_URL, { withCredentials: true });

  source.addEventListener('open', () => {
    disconnectStartedAt = 0;
    retryDelayMs = INITIAL_RETRY_MS;
    clearDownTimer();
    emitConnection('online');
  });

  source.addEventListener('error', () => {
    closeSource();
    scheduleReconnect();
  });

  for (const type of SSE_EVENTS) {
    source.addEventListener(type, (event) => handleSseEvent(type, event));
  }
}

export function subscribe(type, handler) {
  if (!listeners.has(type)) {
    listeners.set(type, new Set());
  }
  listeners.get(type).add(handler);
  return () => listeners.get(type)?.delete(handler);
}

export function getSnapshot() {
  return snapshot;
}

export async function refreshSnapshot(reason = 'manual') {
  const response = await fetch(STATE_URL, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' }
  });
  if (!response.ok) {
    const error = new Error(`SNTNL state fetch failed: ${response.status}`);
    emit('state-error', { reason, status: response.status });
    throw error;
  }
  snapshot = await response.json();
  emit('state', snapshot);
  return snapshot;
}

export function startState() {
  if (started) return;
  started = true;
  stopped = false;
  refreshSnapshot('load').catch(() => {});
  connectEvents();
}

export function stopState() {
  stopped = true;
  clearReconnectTimer();
  clearDownTimer();
  closeSource();
}
