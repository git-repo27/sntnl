import {
  startState,
  subscribe
} from './state.js';

import {
  destroyCore,
  initCore,
  pulse,
  setAccentFromCSS,
  setCoreState
} from './core.js';

const DOT = '\u00b7';
const MAX_AI_WIRE = 20;
const MAX_READOUT = 50;
const MAX_SPARK_POINTS = 36;
const RUNNER_STALE_MS = 15000;
const EXECUTING_MS = 760;
const HOST_REFRESH_MS = 20000;

const timeFormatter = new Intl.DateTimeFormat(undefined, {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit'
});

const refs = {
  vitalSystem: document.getElementById('vital-system'),
  vitalAgent: document.getElementById('vital-ai-window'),
  vitalJobs: document.getElementById('vital-jobs'),
  directivesList: document.getElementById('directives-list'),
  documentsList: document.getElementById('documents-list'),
  uplinksList: document.getElementById('uplinks-list'),
  uplinksProviders: document.getElementById('uplinks-providers'),
  uplinkContainers: document.getElementById('uplinks-containers'),
  uplinkContainersToggle: document.getElementById('uplinks-containers-toggle'),
  uplinkContainersBody: document.getElementById('uplinks-containers-body'),
  uplinkPorts: document.getElementById('uplinks-ports'),
  uplinkPortsToggle: document.getElementById('uplinks-ports-toggle'),
  uplinkPortsBody: document.getElementById('uplinks-ports-body'),
  aiWireList: document.querySelector('#ai-wire .intel-list'),
  deckStatus: document.getElementById('deck-status'),
  termReadout: document.getElementById('term-readout'),
  termDock: document.getElementById('term-dock'),
  themeToggle: document.getElementById('theme-toggle'),
  coreCanvas: document.getElementById('core-canvas'),
  pills: {
    core: document.getElementById('pill-core'),
    link: document.getElementById('pill-link'),
    runner: document.getElementById('pill-runner'),
    alive: document.getElementById('pill-alive')
  }
};

const state = {
  snapshotSeen: false,
  jobs: null,
  agent: { active_sessions: [], statuses: {} },
  previousJobs: new Map(),
  previousAgentStatuses: new Map(),
  seenAgentSessions: new Set(),
  aiWire: [],
  readout: [],
  jobsSpark: [],
  agentSpark: [],
  lastHeartbeatAt: 0,
  linkStatus: 'retry',
  coreReady: false,
  coreInitError: false,
  coreTimer: 0,
  tasks: [],
  documents: [],
  brain: [],
  intentRuns: { active: 0, queued: 0 },
  // Monitored host (mirrors system.js): containers/ports follow it.
  host: 'thinkpad'
};

const uplinkPanels = {
  containers: {
    section: refs.uplinkContainers,
    toggle: refs.uplinkContainersToggle,
    body: refs.uplinkContainersBody,
    timer: 0,
    expanded: false,
    loading: false,
    armed: new Map()
  },
  ports: {
    section: refs.uplinkPorts,
    toggle: refs.uplinkPortsToggle,
    body: refs.uplinkPortsBody,
    timer: 0,
    expanded: false,
    loading: false,
    armed: new Map(),
    open: new Set(),
    identified: new Map()
  }
};

function metric(card) {
  if (!card) return {};
  return {
    value: card.querySelector('.metric-value'),
    delta: card.querySelector('.metric-delta'),
    sparkline: card.querySelector('.sparkline')
  };
}

function setText(node, value) {
  if (node) {
    node.textContent = value;
  }
}

function parseDate(value) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return date;
}

function relativeTime(value) {
  const date = parseDate(value);
  if (!date) return 'pending';
  const seconds = Math.round((date.getTime() - Date.now()) / 1000);
  const abs = Math.abs(seconds);
  if (abs < 5) return 'now';
  let compact;
  if (abs < 60) compact = `${abs}s`;
  else if (abs < 3600) compact = `${Math.round(abs / 60)}m`;
  else if (abs < 86400) compact = `${Math.round(abs / 3600)}h`;
  else compact = `${Math.round(abs / 86400)}d`;
  return seconds < 0 ? `${compact} ago` : `in ${compact}`;
}

function formatDuration(seconds) {
  const total = Math.max(0, Number(seconds) || 0);
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days > 0) return `${days}D ${hours}H`;
  if (hours > 0) return `${hours}H ${minutes}M`;
  return `${minutes}M`;
}

function twoDigits(value) {
  return String(Math.max(0, Number(value) || 0)).padStart(2, '0');
}

function terminalStatus(status) {
  return ['done', 'failed', 'error', 'stopped', 'completed'].includes(String(status || '').toLowerCase());
}

function activeStatus(status) {
  return String(status || '').toLowerCase() === 'running';
}

function setPill(name, label, className) {
  const pill = refs.pills[name];
  if (!pill) return;
  pill.classList.remove('is-online', 'is-retry', 'is-down', 'is-stale');
  pill.classList.add(className);
  const led = pill.querySelector('[data-led]');
  pill.textContent = '';
  if (led) {
    pill.appendChild(led);
    pill.append(` ${label}`);
  } else {
    pill.textContent = label;
  }
}

function renderSparkline(svg, values) {
  if (!svg) return;
  svg.replaceChildren();
  if (!values.length) return;
  const width = 120;
  const height = 32;
  const max = Math.max(1, ...values);
  const min = Math.min(0, ...values);
  const span = Math.max(1, max - min);
  const points = values.map((value, index) => {
    const x = values.length === 1 ? width : (index / (values.length - 1)) * width;
    const y = height - (((value - min) / span) * (height - 4)) - 2;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const polyline = document.createElementNS(svg.namespaceURI, 'polyline');
  polyline.setAttribute('points', points.join(' '));
  svg.appendChild(polyline);
}

function appendSpark(buffer, value, svg) {
  buffer.push(Math.max(0, Number(value) || 0));
  while (buffer.length > MAX_SPARK_POINTS) {
    buffer.shift();
  }
  renderSparkline(svg, buffer);
}

function renderSystem(uptimeS) {
  // The vital-system card's value/delta/sparkline are owned by vitals.js
  // (live CPU/RAM from the monitoring collector). Here we only drive the
  // ALIVE pill from app uptime, which arrives on every heartbeat.
  if (Number.isFinite(Number(uptimeS))) {
    setPill('alive', `ALIVE ${DOT} ONLINE`, 'is-online');
  } else {
    setPill('alive', `ALIVE ${DOT} BOOT`, 'is-stale');
  }
}

function completedJobsFromRecent(jobs) {
  const recent = Array.isArray(jobs?.recent) ? jobs.recent : [];
  const cutoff = Date.now() - 86400000;
  return recent.filter((job) => {
    if (!terminalStatus(job.status)) return false;
    const ended = parseDate(job.ended_at);
    return ended && ended.getTime() >= cutoff;
  }).length;
}

function jobLabel(job) {
  const id = job.id ? String(job.id).slice(0, 8) : 'job';
  const command = (job.command || '').trim();
  if (command) {
    return `JOB ${id} ${job.status || 'done'}: ${command.slice(0, 54)}`;
  }
  return `JOB ${id} ${job.status || 'done'}`;
}

export function addAiWire(label, when) {
  state.aiWire.unshift({
    label,
    when: when || new Date().toISOString()
  });
  state.aiWire = state.aiWire.slice(0, MAX_AI_WIRE);
  renderAiWire();
}

function trackJobCompletions(jobs) {
  const nextJobs = new Map();
  for (const job of Array.isArray(jobs?.recent) ? jobs.recent : []) {
    if (!job.id) continue;
    const previous = state.previousJobs.get(job.id);
    if (previous && !terminalStatus(previous.status) && terminalStatus(job.status)) {
      addAiWire(jobLabel(job), job.ended_at);
    }
    nextJobs.set(job.id, job);
  }
  state.previousJobs = nextJobs;
}

function renderJobs(jobs, options = {}) {
  state.jobs = jobs || { active: 0, queued: 0, recent: [] };
  if (!options.initial) {
    trackJobCompletions(state.jobs);
  } else {
    state.previousJobs = new Map(
      (Array.isArray(state.jobs.recent) ? state.jobs.recent : [])
        .filter((job) => job.id)
        .map((job) => [job.id, job])
    );
  }

  const { value, delta, sparkline } = metric(refs.vitalJobs);
  const active = Number(state.jobs.active) || 0;
  const queued = Number(state.jobs.queued) || 0;
  const completed24h = Number.isFinite(Number(state.jobs.completed_24h))
    ? Number(state.jobs.completed_24h)
    : completedJobsFromRecent(state.jobs);

  setText(value, twoDigits(completed24h));
  setText(delta, `${active} ACTIVE ${DOT} ${queued} QUEUED`);
  appendSpark(state.jobsSpark, active + queued, sparkline);
  renderDeckStatus();
}

function renderAgentVital() {
  const { value, delta, sparkline } = metric(refs.vitalAgent);
  const active = Array.isArray(state.agent.active_sessions)
    ? state.agent.active_sessions.length
    : 0;
  setText(value, `${active}/${state.seenAgentSessions.size}`);
  setText(delta, `${active} ACTIVE ${DOT} SINCE LOAD`);
  appendSpark(state.agentSpark, active, sparkline);
}

function agentLabel(sessionId, status) {
  return `AGENT ${String(sessionId).slice(0, 8)} ${String(status || 'done').toUpperCase()}`;
}

export function triggerCoreCompletion() {
  window.clearTimeout(state.coreTimer);
  pulse();
  setCoreState('executing');
  state.coreTimer = window.setTimeout(() => {
    if (state.linkStatus !== 'online') {
      setCoreState('idle');
      return;
    }
    const active = Array.isArray(state.agent.active_sessions)
      ? state.agent.active_sessions.length
      : 0;
    setCoreState(active > 0 ? 'thinking' : 'idle');
  }, EXECUTING_MS);
}

function updateCoreForAgent(completed) {
  if (state.linkStatus !== 'online') {
    setCoreState('idle');
    return;
  }
  const active = Array.isArray(state.agent.active_sessions)
    ? state.agent.active_sessions.length
    : 0;
  if (completed) {
    triggerCoreCompletion();
    return;
  }
  setCoreState(active > 0 ? 'thinking' : 'idle');
}

function renderAgent(agent, options = {}) {
  state.agent = agent || { active_sessions: [], statuses: {} };
  const statuses = state.agent.statuses || {};
  let completed = false;

  for (const [sessionId, status] of Object.entries(statuses)) {
    state.seenAgentSessions.add(sessionId);
    const previous = state.previousAgentStatuses.get(sessionId);
    if (!options.initial && previous && activeStatus(previous) && terminalStatus(status)) {
      addAiWire(agentLabel(sessionId, status), new Date().toISOString());
      completed = true;
    }
  }

  state.previousAgentStatuses = new Map(Object.entries(statuses));
  renderAgentVital();
  renderDeckStatus();
  updateCoreForAgent(completed);
}

function renderDeckStatus() {
  const activeJobs = Number(state.jobs?.active) || 0;
  const queued = Number(state.jobs?.queued) || 0;
  const activeIntents = Number(state.intentRuns.active) || 0;
  const queuedIntents = Number(state.intentRuns.queued) || 0;
  const activeAgents = Array.isArray(state.agent?.active_sessions)
    ? state.agent.active_sessions.length
    : 0;
  const activeTotal = activeJobs + activeAgents + activeIntents;
  const queuedTotal = queued + queuedIntents;
  const mode = activeTotal > 0 ? 'ACTIVE' : 'IDLE';
  setText(refs.deckStatus, `${mode} ${DOT} ${activeTotal} ACT ${DOT} ${queuedTotal} QUE`);
}

export function setIntentRunCounts(counts = {}) {
  state.intentRuns = {
    active: Math.max(0, Number(counts.active) || 0),
    queued: Math.max(0, Number(counts.queued) || 0)
  };
  renderDeckStatus();
}

function clearNode(node) {
  if (node) {
    node.replaceChildren();
  }
}

function renderEmptyList(container, text, className = '') {
  if (!container) return;
  const item = document.createElement('li');
  if (className) item.className = className;
  item.textContent = text;
  container.appendChild(item);
}

function renderTasks(tasks) {
  clearNode(refs.directivesList);
  const rows = Array.isArray(tasks) ? tasks : [];
  if (!rows.length) {
    renderEmptyList(refs.directivesList, 'NO SCHEDULED DIRECTIVES', 'list-empty');
    return;
  }
  for (const task of rows) {
    const item = document.createElement('li');
    const mark = document.createElement('span');
    mark.className = 'check-mark';
    mark.setAttribute('aria-hidden', 'true');
    const copy = document.createElement('span');
    const title = document.createElement('strong');
    title.textContent = task.name || 'Untitled Task';
    const meta = document.createElement('small');
    const status = String(task.status || 'unknown').toUpperCase();
    meta.textContent = `${status} ${DOT} ${task.next_run ? relativeTime(task.next_run) : 'no run scheduled'}`;
    copy.append(title, meta);
    item.append(mark, copy);
    refs.directivesList.appendChild(item);
  }
}

const VAULT_TRAIL_MAX = 8;

// Second-brain trail (goal #5): documents + notes + memories merged by
// recency; each row deep-links into its classic surface.
export function renderVaultTrail() {
  clearNode(refs.documentsList);
  const trail = [];
  for (const doc of Array.isArray(state.documents) ? state.documents : []) {
    trail.push({ kind: 'DOC', title: doc.title || 'Untitled', updated: doc.updated, link: '/library' });
  }
  for (const item of Array.isArray(state.brain) ? state.brain : []) {
    trail.push({
      kind: item.kind === 'memory' ? 'MEM' : 'NOTE',
      title: item.title || 'Untitled',
      updated: item.updated,
      link: item.link || (item.kind === 'memory' ? '/memory' : '/notes')
    });
  }
  trail.sort((a, b) => (parseDate(b.updated)?.getTime() || 0) - (parseDate(a.updated)?.getTime() || 0));
  const rows = trail.slice(0, VAULT_TRAIL_MAX);
  if (!rows.length) {
    const row = document.createElement('div');
    row.className = 'document-row list-empty';
    const title = document.createElement('span');
    title.textContent = 'VAULT EMPTY';
    row.append(title);
    refs.documentsList?.appendChild(row);
    return;
  }
  for (const item of rows) {
    const row = document.createElement('a');
    row.className = 'document-row trail-row';
    row.href = item.link;
    const kind = document.createElement('span');
    kind.className = 'trail-kind';
    kind.textContent = item.kind;
    const title = document.createElement('span');
    title.textContent = item.title;
    const time = document.createElement('time');
    if (item.updated) {
      time.dateTime = item.updated;
    }
    time.textContent = relativeTime(item.updated);
    row.append(kind, title, time);
    refs.documentsList?.appendChild(row);
  }
}

function renderAiWire() {
  clearNode(refs.aiWireList);
  if (!state.aiWire.length) {
    renderEmptyList(refs.aiWireList, 'NO COMPLETIONS OBSERVED', 'list-empty');
    return;
  }
  for (const entry of state.aiWire) {
    const item = document.createElement('li');
    const label = document.createElement('span');
    label.textContent = entry.label;
    const time = document.createElement('time');
    time.dateTime = entry.when;
    time.textContent = relativeTime(entry.when);
    item.append(label, time);
    refs.aiWireList?.appendChild(item);
  }
}

function renderReadout() {
  clearNode(refs.termReadout);
  for (const entry of state.readout) {
    const line = document.createElement('div');
    line.className = 'term-readout-line';
    const at = document.createElement('time');
    at.dateTime = entry.receivedAt;
    at.textContent = timeFormatter.format(parseDate(entry.receivedAt) || new Date());
    const text = document.createElement('span');
    text.textContent = `${entry.type} ${JSON.stringify(entry.data)}`;
    line.append(at, text);
    refs.termReadout?.appendChild(line);
  }
  if (refs.termDock?.classList.contains('is-open')) {
    refs.termReadout?.scrollTo({ top: refs.termReadout.scrollHeight });
  }
}

function addReadout(entry) {
  state.readout.push(entry);
  while (state.readout.length > MAX_READOUT) {
    state.readout.shift();
  }
  renderReadout();
}

function updateRunnerPill() {
  const fresh = state.lastHeartbeatAt > 0 && Date.now() - state.lastHeartbeatAt <= RUNNER_STALE_MS;
  setPill('runner', `RUNNER ${DOT} ${fresh ? 'ALIVE' : 'STALE'}`, fresh ? 'is-online' : 'is-stale');
}

function updateLink(status) {
  state.linkStatus = status;
  const label = status === 'online' ? 'ONLINE' : status === 'down' ? 'DOWN' : 'RETRY';
  const className = status === 'online' ? 'is-online' : status === 'down' ? 'is-down' : 'is-retry';
  setPill('link', `LINK ${DOT} ${label}`, className);
  if (status !== 'online') {
    setCoreState('idle');
  } else {
    updateCoreForAgent(false);
  }
}

function updateCorePill() {
  if (state.coreInitError) {
    setPill('core', `CORE ${DOT} DOWN`, 'is-down');
    return;
  }
  const running = state.coreReady && !document.hidden;
  const runningLabel = state.coreMode === '2d' ? '2D' : 'RUNNING';
  setPill('core', `CORE ${DOT} ${running ? runningLabel : 'PAUSED'}`, running ? 'is-online' : 'is-stale');
}

function setPanelExpanded(panel, expanded) {
  panel.expanded = expanded;
  panel.section?.classList.toggle('is-collapsed', !expanded);
  panel.section?.classList.toggle('is-expanded', expanded);
  panel.toggle?.setAttribute('aria-expanded', expanded ? 'true' : 'false');
  if (panel.body) {
    panel.body.hidden = !expanded;
  }
}

function startUplinkPanel(kind) {
  const panel = uplinkPanels[kind];
  if (!panel || panel.expanded) return;
  setPanelExpanded(panel, true);
  loadUplinkPanel(kind);
  panel.timer = window.setInterval(() => loadUplinkPanel(kind), HOST_REFRESH_MS);
}

function stopUplinkPanel(kind) {
  const panel = uplinkPanels[kind];
  if (!panel) return;
  setPanelExpanded(panel, false);
  if (panel.timer) {
    window.clearInterval(panel.timer);
    panel.timer = 0;
  }
  if (kind === 'containers') {
    clearContainerArms();
  }
  if (kind === 'ports') {
    clearPortArms();
  }
}

function renderUplinkMessage(panel, text, danger = false) {
  if (!panel?.body || !panel.expanded) return;
  clearNode(panel.body);
  const row = document.createElement('div');
  row.className = danger ? 'uplink-host-row is-exposed' : 'uplink-host-row list-empty';
  const label = document.createElement('span');
  label.textContent = text;
  row.append(label);
  panel.body.appendChild(row);
}

function clearContainerArms() {
  const panel = uplinkPanels.containers;
  for (const timer of panel.armed.values()) {
    window.clearTimeout(timer);
  }
  panel.armed.clear();
}

function disarmContainerStop(row, button, name) {
  const panel = uplinkPanels.containers;
  const timer = panel.armed.get(name);
  if (timer) {
    window.clearTimeout(timer);
  }
  panel.armed.delete(name);
  button.dataset.armed = '';
  button.disabled = false;
  button.textContent = '\u00d7';
  row.classList.remove('is-armed');
}

async function stopContainerFromRow(row, button, status, name) {
  const panel = uplinkPanels.containers;
  const timer = panel.armed.get(name);
  if (timer) {
    window.clearTimeout(timer);
  }
  panel.armed.delete(name);
  button.dataset.armed = '';
  button.disabled = true;
  row.classList.remove('is-armed');
  row.classList.add('is-stopping');
  status.textContent = 'STOPPING\u2026';
  try {
    const response = await fetch(`/api/host/containers/${encodeURIComponent(name)}/stop`, {
      method: 'POST',
      credentials: 'same-origin'
    });
    if (!response.ok) {
      throw new Error(`STOP FAILED ${response.status}`);
    }
    await loadUplinkPanel('containers', { force: true });
  } catch (error) {
    status.textContent = error instanceof TypeError
      ? `STOP FAILED ${DOT} LINK DOWN`
      : (error?.message || 'STOP FAILED');
    row.classList.remove('is-stopping');
    row.classList.add('is-exposed');
    button.disabled = false;
    button.textContent = '\u00d7';
  }
}

function handleContainerStop(row, button, status, name) {
  if (button.dataset.armed === 'true') {
    stopContainerFromRow(row, button, status, name);
    return;
  }
  row.classList.add('is-armed');
  button.dataset.armed = 'true';
  button.textContent = 'CONFIRM';
  const timer = window.setTimeout(() => disarmContainerStop(row, button, name), 3000);
  uplinkPanels.containers.armed.set(name, timer);
}

function renderContainerRow(container) {
  const name = String(container?.name || '').trim();
  if (!name) return null;
  const row = document.createElement('div');
  row.className = 'uplink-host-row';

  const main = document.createElement('span');
  main.className = 'uplink-host-main';
  const title = document.createElement('span');
  title.className = 'uplink-host-name';
  title.textContent = name;
  const separator = document.createElement('span');
  separator.className = 'uplink-host-dot';
  separator.textContent = DOT;
  const status = document.createElement('span');
  status.className = 'uplink-host-status';
  status.textContent = String(container?.status || 'UNKNOWN');
  main.append(title, separator, status);
  row.title = `${name} ${DOT} ${status.textContent}`;

  // Remote hosts are display-only: stop/close controls act locally only.
  if (state.host !== '4070') {
    const button = document.createElement('button');
    button.className = 'uplink-stop-button';
    button.type = 'button';
    button.setAttribute('aria-label', `Stop ${name}`);
    button.textContent = '\u00d7';
    button.addEventListener('click', () => handleContainerStop(row, button, status, name));
    row.append(main, button);
    return row;
  }

  row.append(main);
  return row;
}

function renderContainers(payload) {
  const panel = uplinkPanels.containers;
  if (!panel.body || !panel.expanded) return;
  clearContainerArms();
  clearNode(panel.body);
  if (state.host === '4070' && payload?.available === false) {
    renderUplinkMessage(panel, `4070 OFFLINE${payload?.reason ? ` ${DOT} ${String(payload.reason).toUpperCase()}` : ''}`, true);
    return;
  }
  if (!payload?.runtime) {
    renderUplinkMessage(panel, 'NO CONTAINER RUNTIME');
    return;
  }
  const rows = Array.isArray(payload?.containers) ? payload.containers : [];
  if (!rows.length) {
    renderUplinkMessage(panel, 'NO ACTIVE CONTAINERS');
    return;
  }
  for (const container of rows) {
    const row = renderContainerRow(container);
    if (row) {
      panel.body.appendChild(row);
    }
  }
}

function clearPortArms() {
  const panel = uplinkPanels.ports;
  for (const timer of panel.armed.values()) {
    window.clearTimeout(timer);
  }
  panel.armed.clear();
}

function disarmPortClose(row, button, key) {
  const panel = uplinkPanels.ports;
  const timer = panel.armed.get(key);
  if (timer) {
    window.clearTimeout(timer);
  }
  panel.armed.delete(key);
  button.dataset.armed = '';
  button.disabled = false;
  button.textContent = '\u00d7';
  row.classList.remove('is-armed');
}

async function closePortFromRow(row, button, status, portNumber, key) {
  const panel = uplinkPanels.ports;
  const timer = panel.armed.get(key);
  if (timer) {
    window.clearTimeout(timer);
  }
  panel.armed.delete(key);
  button.dataset.armed = '';
  button.disabled = true;
  row.classList.remove('is-armed');
  row.classList.add('is-stopping');
  status.textContent = 'CLOSING\u2026';
  try {
    const response = await fetch(`/api/host/ports/${encodeURIComponent(portNumber)}/close`, {
      method: 'POST',
      credentials: 'same-origin'
    });
    if (!response.ok) {
      throw new Error(`CLOSE FAILED ${response.status}`);
    }
    await loadUplinkPanel('ports', { force: true });
  } catch (error) {
    status.textContent = error instanceof TypeError
      ? `CLOSE FAILED ${DOT} LINK DOWN`
      : (error?.message || 'CLOSE FAILED');
    row.classList.remove('is-stopping');
    row.classList.add('is-exposed');
    button.disabled = false;
    button.textContent = '\u00d7';
  }
}

function handlePortClose(row, button, status, portNumber, key) {
  if (button.dataset.armed === 'true') {
    closePortFromRow(row, button, status, portNumber, key);
    return;
  }
  row.classList.add('is-armed');
  button.dataset.armed = 'true';
  button.textContent = 'CONFIRM';
  const timer = window.setTimeout(() => disarmPortClose(row, button, key), 3000);
  uplinkPanels.ports.armed.set(key, timer);
}

function renderPortDetail(port, pid, hint) {
  const detail = document.createElement('div');
  detail.className = 'uplink-port-detail';
  const lines = [
    ['ADDR', `${String(port?.address || '?')}:${Number(port?.port) || 0}`],
    ['OWNER', pid
      ? `${String(port.process || 'unknown')} (pid ${pid})`
      : 'system \u2014 owner not visible to an unprivileged scan'],
    ['CMD', port?.cmd ? String(port.cmd) : '\u2014'],
    ['SERVICE', hint || '\u2014'],
    ['SCOPE', port?.loopback
      ? 'loopback \u2014 local only'
      : 'EXPOSED \u2014 reachable off-host']
  ];
  for (const [key, value] of lines) {
    const line = document.createElement('span');
    line.className = 'uplink-port-detail-line';
    const label = document.createElement('span');
    label.className = 'uplink-detail-key';
    label.textContent = key;
    const content = document.createElement('span');
    content.className = 'uplink-detail-value';
    if (key === 'SCOPE' && !port?.loopback) {
      content.classList.add('is-danger');
    }
    content.textContent = value;
    line.append(label, content);
    detail.appendChild(line);
  }
  return detail;
}

function renderPortRow(port) {
  const portNumber = Number(port?.port) || 0;
  const pid = port?.pid ?? null;
  const hint = port?.hint ? String(port.hint) : '';
  const row = document.createElement('div');
  row.className = 'uplink-host-row';

  const main = document.createElement('button');
  main.type = 'button';
  main.className = 'uplink-host-main uplink-port-toggle';
  const title = document.createElement('span');
  title.className = 'uplink-host-name';
  title.textContent = `:${portNumber}`;
  const separator = document.createElement('span');
  separator.className = 'uplink-host-dot';
  separator.textContent = DOT;
  const status = document.createElement('span');
  status.className = 'uplink-host-status';
  if (pid) {
    status.textContent = `${String(port.process || hint || 'unknown')} (${pid})`;
  } else {
    // An unprivileged scan cannot see root/system socket owners \u2014 say so
    // instead of "unknown", with a well-known-service hint when we have one.
    status.textContent = hint ? `SYSTEM ${DOT} ${hint}` : 'SYSTEM';
  }
  main.append(title, separator, status);
  // Hover always reveals the untruncated row, plus the command line when known.
  const fullLabel = `:${portNumber} ${DOT} ${status.textContent}`;
  row.title = port?.cmd ? `${fullLabel}\n${String(port.cmd)}` : fullLabel;
  row.append(main);

  if (!port.loopback) {
    row.classList.add('is-exposed');
    const badge = document.createElement('span');
    badge.className = 'uplink-badge is-danger';
    badge.textContent = 'EXPOSED';
    row.append(badge);
  }

  // Identified system owners and remote hosts are display-only: the app
  // cannot signal root processes or another machine's, so a close button
  // there would be a lie.
  if (pid && !port.identified && state.host !== '4070') {
    const button = document.createElement('button');
    button.className = 'uplink-stop-button';
    button.type = 'button';
    button.setAttribute('aria-label', `Close port ${portNumber} (terminates pid ${pid})`);
    button.textContent = '\u00d7';
    const key = `${portNumber}:${pid}`;
    button.addEventListener('click', () => handlePortClose(row, button, status, portNumber, key));
    row.append(button);
  }

  // Click the row main to expand full details; survives the 20s re-render
  // via the panel's open-key set.
  const detail = renderPortDetail(port, pid, hint);
  const detailKey = `${portNumber}:${String(port?.address || '')}`;
  const open = uplinkPanels.ports.open.has(detailKey);
  detail.hidden = !open;
  main.setAttribute('aria-expanded', open ? 'true' : 'false');
  main.addEventListener('click', () => {
    const opening = detail.hidden;
    detail.hidden = !opening;
    main.setAttribute('aria-expanded', opening ? 'true' : 'false');
    if (opening) {
      uplinkPanels.ports.open.add(detailKey);
    } else {
      uplinkPanels.ports.open.delete(detailKey);
    }
  });
  row.append(detail);
  return row;
}

async function identifyPorts(input, statusEl) {
  // Read once, clear immediately — the password is never stored anywhere.
  const password = input.value;
  input.value = '';
  if (!password) {
    statusEl.textContent = 'PASSWORD REQUIRED';
    return;
  }
  statusEl.textContent = 'SCANNING…';
  try {
    const response = await fetch('/api/host/ports/identify', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password })
    });
    if (response.status === 403) {
      statusEl.textContent = 'WRONG PASSWORD';
      return;
    }
    if (response.status === 429) {
      statusEl.textContent = 'TOO MANY TRIES · WAIT A MINUTE';
      return;
    }
    if (!response.ok) {
      throw new Error(`IDENTIFY FAILED ${response.status}`);
    }
    const payload = await response.json();
    const panel = uplinkPanels.ports;
    for (const port of Array.isArray(payload?.ports) ? payload.ports : []) {
      if (port?.identified && port.pid) {
        panel.identified.set(`${Number(port.port) || 0}:${String(port.address || '')}`, {
          pid: port.pid,
          process: port.process || 'unknown'
        });
      }
    }
    renderPorts(payload);
  } catch (error) {
    statusEl.textContent = error instanceof TypeError
      ? `HOST LINK DOWN ${DOT} RETRYING`
      : (error?.message || 'IDENTIFY FAILED');
  }
}

function renderPortsUnlockRow() {
  const wrap = document.createElement('div');
  wrap.className = 'uplink-unlock-row';
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'uplink-stop-button uplink-unlock-button';
  // After a successful identify, an unresolved row means a NEW port appeared
  // since the scan — flag it instead of the generic label.
  button.textContent = uplinkPanels.ports.identified.size
    ? `NEW PORTS ${DOT} UNLOCK TO IDENTIFY`
    : `UNLOCK ${DOT} IDENTIFY OWNERS`;
  const statusEl = document.createElement('span');
  statusEl.className = 'uplink-unlock-status';
  button.addEventListener('click', () => {
    const input = document.createElement('input');
    input.type = 'password';
    input.className = 'uplink-unlock-input';
    input.placeholder = 'SYSTEM PASSWORD';
    input.autocomplete = 'off';
    input.setAttribute('aria-label', 'System password for one identify scan');
    const go = document.createElement('button');
    go.type = 'button';
    go.className = 'uplink-stop-button';
    go.textContent = 'GO';
    go.addEventListener('click', () => identifyPorts(input, statusEl));
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        identifyPorts(input, statusEl);
      } else if (event.key === 'Escape') {
        input.value = '';
        wrap.replaceChildren(button, statusEl);
        statusEl.textContent = '';
      }
    });
    wrap.replaceChildren(input, go, statusEl);
    statusEl.textContent = '';
    input.focus();
  });
  wrap.append(button, statusEl);
  return wrap;
}

function renderPorts(payload) {
  const panel = uplinkPanels.ports;
  if (!panel.body || !panel.expanded) return;
  clearPortArms();
  clearNode(panel.body);
  if (payload?.available === false) {
    if (state.host === '4070') {
      renderUplinkMessage(panel, `4070 OFFLINE${payload?.reason ? ` ${DOT} ${String(payload.reason).toUpperCase()}` : ''}`, true);
    } else {
      renderUplinkMessage(panel, 'PORT SCAN UNAVAILABLE');
    }
    return;
  }
  const rows = Array.isArray(payload?.ports) ? payload.ports : [];
  if (!rows.length) {
    renderUplinkMessage(panel, 'NO LISTENING PORTS');
    return;
  }
  for (const port of rows) {
    // Owners identified by an earlier unlock scan survive the 20s re-poll
    // (memory only — cleared with the page).
    if (!port.pid) {
      const known = panel.identified.get(`${Number(port.port) || 0}:${String(port.address || '')}`);
      if (known) {
        port.pid = known.pid;
        port.process = known.process;
        port.identified = true;
      }
    }
  }
  // Unlock (sudo identify) is a local-machine affordance only.
  if (state.host !== '4070' && rows.some((port) => !port.pid)) {
    panel.body.appendChild(renderPortsUnlockRow());
  }
  for (const port of rows) {
    panel.body.appendChild(renderPortRow(port));
  }
}

async function loadUplinkPanel(kind, options = {}) {
  const panel = uplinkPanels[kind];
  if (!panel || !panel.expanded) return;
  if (panel.loading && !options.force) return;
  panel.loading = true;
  const hostParam = state.host === '4070' ? '?host=4070' : '';
  try {
    if (kind === 'containers') {
      const response = await fetch(`/api/host/containers${hostParam}`, { credentials: 'same-origin' });
      if (!response.ok) {
        throw new Error(`CONTAINERS ${response.status}`);
      }
      const payload = await response.json();
      if (panel.expanded) {
        renderContainers(payload);
      }
      return;
    }
    const response = await fetch(`/api/host/ports${hostParam}`, { credentials: 'same-origin' });
    if (!response.ok) {
      throw new Error(`PORTS ${response.status}`);
    }
    const payload = await response.json();
    if (panel.expanded) {
      renderPorts(payload);
    }
  } catch (error) {
    // fetch network failures are TypeErrors carrying browser-speak
    // ("NetworkError when attempting…") — show HUD language instead.
    const detail = error instanceof TypeError
      ? `HOST LINK DOWN ${DOT} RETRYING`
      : (error?.message || 'HOST LINK FAILED');
    renderUplinkMessage(panel, detail, true);
  } finally {
    panel.loading = false;
  }
}

// Follow the monitored host chosen in the SYSTEM VITALS header: per-host
// UI state resets and expanded panels refetch against the new host.
document.addEventListener('sntnl-host-change', (event) => {
  state.host = event?.detail?.host === '4070' ? '4070' : 'thinkpad';
  clearPortArms();
  clearContainerArms();
  uplinkPanels.ports.identified.clear();
  uplinkPanels.ports.open.clear();
  for (const kind of ['containers', 'ports']) {
    if (uplinkPanels[kind].expanded) {
      loadUplinkPanel(kind, { force: true });
    }
  }
});

function initUplinkPanels() {
  for (const kind of Object.keys(uplinkPanels)) {
    const panel = uplinkPanels[kind];
    panel.toggle?.addEventListener('click', () => {
      if (panel.expanded) {
        stopUplinkPanel(kind);
      } else {
        startUplinkPanel(kind);
      }
    });
  }
}

function renderProviders(providers) {
  const container = refs.uplinksProviders || refs.uplinksList;
  if (!container) return;
  clearNode(container);
  const rows = Array.isArray(providers) ? providers : [];
  if (!rows.length) {
    const row = document.createElement('div');
    row.className = 'audio-row list-empty';
    row.textContent = 'NO LINKED PROVIDERS';
    container.appendChild(row);
    return;
  }
  for (const provider of rows) {
    const row = document.createElement('div');
    row.className = 'audio-row';
    const name = document.createElement('span');
    name.textContent = String(provider.label || provider.provider || 'UNKNOWN')
      .toUpperCase()
      .replace('SUBSCRIPTION', 'SUB');
    const status = document.createElement('span');
    status.textContent = provider.last_refresh
      ? `LINKED · ${relativeTime(provider.last_refresh)}`
      : 'LINKED';
    row.append(name, status);
    container.appendChild(row);
  }
}

function applySnapshot(snapshot) {
  const initial = !state.snapshotSeen;
  state.snapshotSeen = true;
  state.tasks = Array.isArray(snapshot?.tasks) ? snapshot.tasks : [];
  state.documents = Array.isArray(snapshot?.documents) ? snapshot.documents : [];
  state.brain = Array.isArray(snapshot?.brain) ? snapshot.brain : [];
  renderSystem(snapshot?.uptime_s);
  renderJobs(snapshot?.jobs, { initial });
  renderAgent(snapshot?.agent, { initial });
  renderTasks(state.tasks);
  renderVaultTrail();
  renderProviders(snapshot?.providers);
}

function rerenderRelativeLists() {
  renderTasks(state.tasks);
  renderVaultTrail();
  renderAiWire();
}

function initCoreGlue() {
  if (!refs.coreCanvas) {
    state.coreInitError = true;
    updateCorePill();
    return;
  }

  try {
    const coreHandle = initCore(refs.coreCanvas);
    state.coreMode = coreHandle.mode;
    state.coreReady = true;
    window.sntnlCoreStatus = {
      isRunning: () => state.coreReady && !document.hidden
    };
  } catch (error) {
    state.coreInitError = true;
    console.error('[sntnl] core init failed', error);
  }

  updateCorePill();
  document.addEventListener('visibilitychange', updateCorePill);
  refs.themeToggle?.addEventListener('click', () => {
    window.requestAnimationFrame(() => setAccentFromCSS());
  });
  window.addEventListener('beforeunload', () => {
    destroyCore();
    state.coreReady = false;
  });
}

subscribe('state', (snapshot) => {
  applySnapshot(snapshot);
});

subscribe('heartbeat', (heartbeat) => {
  state.lastHeartbeatAt = Date.now();
  renderSystem(heartbeat.uptime_s);
  updateRunnerPill();
});

subscribe('jobs', (jobs) => renderJobs(jobs, { initial: false }));
subscribe('agent', (agent) => renderAgent(agent, { initial: false }));
subscribe('connection', ({ status }) => updateLink(status));
subscribe('sse', addReadout);
subscribe('state-error', () => updateLink('down'));

initCoreGlue();
initUplinkPanels();
renderAiWire();
renderSystem(null);
updateRunnerPill();
updateLink('retry');
startState();

window.setInterval(updateRunnerPill, 2000);
window.setInterval(rerenderRelativeLists, 30000);
