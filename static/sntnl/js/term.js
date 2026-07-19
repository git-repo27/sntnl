import { Terminal } from '../../lib/xterm/xterm.mjs';
import { FitAddon } from '../../lib/xterm/addon-fit.mjs';
import { renderAnsiToDom } from './ansiDom.js';

const INITIAL_RECONNECT_MS = 1000;
const MAX_RECONNECT_MS = 8000;
const TERMINAL_CLOSE_CODES = new Set([1000, 1001, 1008, 1011, 4401]);
const TARGETS_URL = '/api/sntnl/term/targets';
const MARKET_WATCHLIST_URL = '/api/market/watchlist';
const MARKET_CHART_BASE_URL = '/api/market/chart';
const MARKET_REFRESH_MS = 45000;
const DEFAULT_MARKET_SYMBOL = 'SPY';
// Matches the server's DEFAULT_MAX_SESSIONS (services/terminal): the PTY
// manager refuses a 5th concurrent session, so the UI stops at 4 tabs.
const MAX_TABS = 4;
const PALETTE_KEY = 'sntnl-term-palette';

// Palettes are FONT-ONLY (operator 2026-07-19): they recolor the foreground
// and the 16 ANSI slots while every palette keeps the dock's transparent
// glass ground. Values verified against Gogh's themes.json (Dissonance,
// Github Dark, Dark Pastel). Colors: 8 normal + 8 bright ANSI in order.
const PALETTES = {
  sntnl: { label: 'SNTNL', colors: null },
  dissonance: {
    label: 'DISSONANCE',
    foreground: '#ffffff',
    colors: [
      '#000000', '#dc322f', '#56db3a', '#ff8400', '#0084d4', '#b729d9', '#ccccff', '#ffffff',
      '#d6dbe5', '#dc322f', '#56db3a', '#ff8400', '#0084d4', '#b729d9', '#ccccff', '#ffffff'
    ]
  },
  github: {
    label: 'GITHUB',
    foreground: '#c9d1d9',
    colors: [
      '#000000', '#f78166', '#56d364', '#e3b341', '#6ca4f8', '#db61a2', '#2b7489', '#ffffff',
      '#4d4d4d', '#f78166', '#56d364', '#e3b341', '#6ca4f8', '#db61a2', '#2b7489', '#ffffff'
    ]
  },
  'dark-pastel': {
    label: 'DARK PASTEL',
    foreground: '#ffffff',
    colors: [
      '#000000', '#ff5555', '#55ff55', '#ffff55', '#5555ff', '#ff55ff', '#55ffff', '#bbbbbb',
      '#555555', '#ff5555', '#55ff55', '#ffff55', '#5555ff', '#ff55ff', '#55ffff', '#ffffff'
    ]
  },
  tango: {
    label: 'TANGO',
    foreground: '#d3d7cf',
    colors: [
      '#2e3436', '#cc0000', '#4e9a06', '#c4a000', '#3465a4', '#75507b', '#06989a', '#d3d7cf',
      '#555753', '#ef2929', '#8ae234', '#fce94f', '#729fcf', '#ad7fa8', '#34e2e2', '#eeeeec'
    ]
  },
  linux: {
    label: 'LINUX',
    foreground: '#aaaaaa',
    colors: [
      '#000000', '#aa0000', '#00aa00', '#aa5500', '#0000aa', '#aa00aa', '#00aaaa', '#aaaaaa',
      '#555555', '#ff5555', '#55ff55', '#ffff55', '#5555ff', '#ff55ff', '#55ffff', '#ffffff'
    ]
  },
  xterm: {
    label: 'XTERM',
    foreground: '#e5e5e5',
    colors: [
      '#000000', '#cd0000', '#00cd00', '#cdcd00', '#0000ee', '#cd00cd', '#00cdcd', '#e5e5e5',
      '#7f7f7f', '#ff0000', '#00ff00', '#ffff00', '#5c5cff', '#ff00ff', '#00ffff', '#ffffff'
    ]
  },
  'solarized-dark': {
    label: 'SOLARIZED DARK',
    foreground: '#839496',
    colors: [
      '#073642', '#dc322f', '#859900', '#b58900', '#268bd2', '#d33682', '#2aa198', '#eee8d5',
      '#002b36', '#cb4b16', '#586e75', '#657b83', '#839496', '#6c71c4', '#93a1a1', '#fdf6e3'
    ]
  }
};

const refs = {
  dock: document.getElementById('term-dock'),
  toggle: document.getElementById('term-dock-toggle'),
  panel: document.getElementById('term-dock-panel'),
  mount: document.getElementById('term-xterm'),
  readout: document.getElementById('term-readout'),
  marketPane: document.getElementById('term-market'),
  marketSymbols: document.getElementById('term-market-symbols'),
  marketChart: document.getElementById('term-market-chart'),
  status: document.getElementById('term-socket-status'),
  sessionEnd: document.getElementById('term-session-end'),
  readoutButton: document.getElementById('term-view-readout'),
  terminalButton: document.getElementById('term-view-terminal'),
  marketButton: document.getElementById('term-view-market'),
  targetSelect: document.getElementById('term-target'),
  tabs: document.getElementById('term-tabs'),
  palette: document.getElementById('term-palette')
};

const state = {
  sessions: [],
  activeSessionId: 0,
  sessionSeq: 0,
  resizeObserver: null,
  view: 'readout',
  fitFrame: 0,
  palette: 'sntnl',
  marketSymbol: DEFAULT_MARKET_SYMBOL,
  marketWatchlist: [],
  marketRefreshTimer: 0,
  resizing: false
};

function cssVar(name, fallback) {
  const value = window.getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function terminalTheme() {
  return {
    // Transparent: the dock's translucent shade provides the dark ground so
    // the orb's diffuse glow stays visible behind the text (operator
    // 2026-07-07 — background only; terminal behavior untouched).
    background: 'rgba(2, 2, 1, 0)',
    foreground: cssVar('--text', '#e9dcc0'),
    cursor: cssVar('--accent', '#e8b34a'),
    cursorAccent: cssVar('--bg-deep', '#020201'),
    selectionBackground: cssVar('--accent-soft', 'rgba(232, 179, 74, 0.18)'),
    // Dark ANSI set (operator 2026-07-19): deep saturated normals with
    // restrained brights — TUI output reads inked, not neon.
    black: '#0a0a0a',
    brightBlack: '#5c5852',
    red: '#b3403a',
    brightRed: '#d95f55',
    green: '#4e9a06',
    brightGreen: '#73b455',
    yellow: '#b58900',
    brightYellow: '#d3ab4a',
    blue: '#3465a4',
    brightBlue: '#6e9fd4',
    magenta: '#75507b',
    brightMagenta: '#a07fb8',
    cyan: '#2aa198',
    brightCyan: '#4db6ac',
    white: cssVar('--text', '#e9dcc0'),
    brightWhite: cssVar('--text-hi', '#fff4d8')
  };
}

function paletteTheme(id) {
  const palette = PALETTES[id] || PALETTES.sntnl;
  if (!palette.colors) {
    return terminalTheme();
  }
  const [black, red, green, yellow, blue, magenta, cyan, white,
    brightBlack, brightRed, brightGreen, brightYellow,
    brightBlue, brightMagenta, brightCyan, brightWhite] = palette.colors;
  return {
    // Font-only: every palette keeps the dock's transparent glass ground —
    // only the foreground and ANSI slots change.
    background: 'rgba(2, 2, 1, 0)',
    foreground: palette.foreground,
    cursor: palette.foreground,
    cursorAccent: cssVar('--bg-deep', '#020201'),
    selectionBackground: cssVar('--accent-soft', 'rgba(232, 179, 74, 0.18)'),
    black, red, green, yellow, blue, magenta, cyan, white,
    brightBlack, brightRed, brightGreen, brightYellow,
    brightBlue, brightMagenta, brightCyan, brightWhite
  };
}

function activeSession() {
  return state.sessions.find((session) => session.id === state.activeSessionId) || null;
}

function setStatus(session, label, className = '') {
  if (session) {
    session.status = { label, className };
    if (session.id !== state.activeSessionId) return;
  }
  if (!refs.status) return;
  refs.status.classList.remove('is-connected', 'is-retry', 'is-disconnected', 'is-error');
  if (className) refs.status.classList.add(className);
  refs.status.textContent = label;
}

function renderActiveStatus() {
  const session = activeSession();
  if (session) {
    setStatus(null, session.status.label, session.status.className);
  } else {
    setStatus(null, 'IDLE');
  }
}

function isDockOpen() {
  return Boolean(refs.dock?.classList.contains('is-open'));
}

function websocketUrl(target) {
  const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const base = `${scheme}//${window.location.host}/api/sntnl/term`;
  return target ? `${base}?target=${encodeURIComponent(target)}` : base;
}

function targetLabelFor(targetId) {
  if (!targetId || !refs.targetSelect) return 'LOCAL';
  const option = [...refs.targetSelect.options].find((entry) => entry.value === targetId);
  return (option?.textContent || 'SSH').toUpperCase();
}

// SSH targets (sub-project E): operator-configured names only; the select
// stays hidden when none are configured.
async function initTargets() {
  if (!refs.targetSelect) return;
  let targets = [];
  try {
    const response = await fetch(TARGETS_URL, { credentials: 'same-origin' });
    if (response.ok) {
      const payload = await response.json();
      targets = Array.isArray(payload.targets) ? payload.targets : [];
    }
  } catch (_) { /* keep local-only */ }
  if (!targets.length) return;
  for (const target of targets) {
    if (!target || typeof target.id !== 'string') continue;
    const option = document.createElement('option');
    option.value = target.id;
    option.textContent = String(target.label || target.id).toUpperCase();
    refs.targetSelect.appendChild(option);
  }
  refs.targetSelect.hidden = false;
  refs.targetSelect.addEventListener('change', () => {
    // Retarget the ACTIVE tab; new tabs adopt whatever is selected here.
    const session = activeSession();
    if (!session) return;
    session.target = refs.targetSelect.value;
    const label = targetLabelFor(session.target);
    session.label = label;
    writeSystemLine(session, `[switching to ${label}]`);
    session.reconnectDelayMs = INITIAL_RECONNECT_MS;
    if (session.socket) {
      const previous = session.socket;
      session.socket = null;
      try { previous.close(); } catch (_) { /* already closing */ }
    }
    if (isDockOpen() && state.view === 'terminal') {
      connectSocket(session);
    }
    renderTabs();
  });
}

function setView(view) {
  state.view = view === 'market' ? 'market' : view === 'terminal' ? 'terminal' : 'readout';
  if (refs.dock) refs.dock.dataset.termView = state.view;
  if (refs.readout) refs.readout.hidden = state.view !== 'readout';
  if (refs.mount) refs.mount.hidden = state.view !== 'terminal';
  if (refs.marketPane) refs.marketPane.hidden = state.view !== 'market';
  if (refs.tabs) refs.tabs.hidden = state.view !== 'terminal';
  if (refs.palette) refs.palette.hidden = state.view !== 'terminal';

  refs.readoutButton?.classList.toggle('is-active', state.view === 'readout');
  refs.terminalButton?.classList.toggle('is-active', state.view === 'terminal');
  refs.marketButton?.classList.toggle('is-active', state.view === 'market');
  refs.readoutButton?.setAttribute('aria-selected', state.view === 'readout' ? 'true' : 'false');
  refs.terminalButton?.setAttribute('aria-selected', state.view === 'terminal' ? 'true' : 'false');
  refs.marketButton?.setAttribute('aria-selected', state.view === 'market' ? 'true' : 'false');

  if (state.view === 'terminal') {
    stopMarketRefresh();
    let session = activeSession() || state.sessions[0] || createSession();
    if (session) {
      if (state.activeSessionId !== session.id) {
        activateSession(session.id);
      }
      connectSocket(session);
    }
    renderTabs();
    requestFit();
    window.requestAnimationFrame(() => activeSession()?.terminal?.focus());
  } else if (state.view === 'market') {
    loadMarketPane();
  } else {
    stopMarketRefresh();
  }
}

function applyTheme() {
  for (const session of state.sessions) {
    if (session.terminal) {
      session.terminal.options.theme = paletteTheme(state.palette);
    }
  }
}

function createSession() {
  if (!refs.mount || state.sessions.length >= MAX_TABS) return null;
  const id = ++state.sessionSeq;
  const mount = document.createElement('div');
  mount.className = 'term-session-mount';
  refs.mount.appendChild(mount);
  const target = refs.targetSelect?.value || '';
  const session = {
    id,
    mount,
    target,
    label: targetLabelFor(target),
    terminal: null,
    fit: null,
    socket: null,
    reconnectTimer: 0,
    reconnectDelayMs: INITIAL_RECONNECT_MS,
    reconnectAllowed: false,
    status: { label: 'IDLE', className: '' }
  };

  session.terminal = new Terminal({
    allowProposedApi: false,
    allowTransparency: true,
    convertEol: false,
    cursorBlink: true,
    fontFamily: cssVar('--font-mono', '"SNTNL Fira Code", monospace'),
    fontSize: 16,
    // +2px row height (operator pass): 16px * 1.25 = 20px cells.
    lineHeight: 1.25,
    scrollback: 4000,
    theme: paletteTheme(state.palette)
  });
  session.fit = new FitAddon();
  session.terminal.loadAddon(session.fit);
  session.terminal.open(mount);
  session.terminal.onData((data) => {
    sendFrame(session, { type: 'input', data });
  });
  session.terminal.onResize(({ cols, rows }) => {
    sendFrame(session, { type: 'resize', rows, cols });
  });
  session.terminal.writeln('SNTNL LOCAL TERMINAL');

  // Initial-open clipping fix: xterm measures cells before the Fira Code
  // webfont finishes loading, so the first grid uses fallback metrics and
  // the top row/cursor renders cut until a resize re-measures. Re-fit and
  // repaint once the real font is ready.
  if (document.fonts?.load) {
    document.fonts.load('16px "SNTNL Fira Code"').then(() => {
      if (!session.terminal) return;
      requestFit();
      session.terminal.refresh(0, session.terminal.rows - 1);
    }).catch(() => {});
  }

  state.sessions.push(session);
  if (!state.activeSessionId) {
    state.activeSessionId = id;
    mount.classList.add('is-active');
  }
  renderTabs();
  return session;
}

function activateSession(id) {
  if (!state.sessions.some((session) => session.id === id)) return;
  state.activeSessionId = id;
  for (const session of state.sessions) {
    session.mount.classList.toggle('is-active', session.id === id);
  }
  renderTabs();
  renderActiveStatus();
  requestFit();
  window.requestAnimationFrame(() => activeSession()?.terminal?.focus());
}

function destroySession(session) {
  closeSocket(session);
  try { session.terminal?.dispose(); } catch (_) { /* already gone */ }
  session.terminal = null;
  session.fit = null;
  session.mount.remove();
  state.sessions = state.sessions.filter((entry) => entry.id !== session.id);
  if (state.activeSessionId === session.id) {
    state.activeSessionId = 0;
    const next = state.sessions[state.sessions.length - 1];
    if (next) {
      activateSession(next.id);
      if (isDockOpen() && state.view === 'terminal') connectSocket(next);
    } else if (isDockOpen() && state.view === 'terminal') {
      const fresh = createSession();
      if (fresh) {
        activateSession(fresh.id);
        connectSocket(fresh);
      }
    }
  }
  renderTabs();
  renderActiveStatus();
}

function renderTabs() {
  if (!refs.tabs) return;
  const fragment = document.createDocumentFragment();
  for (const session of state.sessions) {
    const wrap = document.createElement('span');
    wrap.className = 'term-tab-wrap';
    wrap.classList.toggle('is-active', session.id === state.activeSessionId);

    const tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'term-tab';
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-selected', session.id === state.activeSessionId ? 'true' : 'false');
    tab.textContent = `${session.id} ${session.label === 'LOCAL' ? '' : '· ' + session.label}`.trim();
    tab.addEventListener('click', () => activateSession(session.id));

    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'term-tab-close';
    close.setAttribute('aria-label', `Close terminal ${session.id}`);
    close.textContent = '×';
    close.addEventListener('click', () => destroySession(session));

    wrap.append(tab, close);
    fragment.appendChild(wrap);
  }

  const add = document.createElement('button');
  add.type = 'button';
  add.className = 'term-tab-new';
  add.textContent = '+';
  add.setAttribute('aria-label', 'New terminal tab');
  add.disabled = state.sessions.length >= MAX_TABS;
  add.title = add.disabled ? `Server cap: ${MAX_TABS} sessions` : 'New terminal tab';
  add.addEventListener('click', () => {
    const session = createSession();
    if (session) {
      activateSession(session.id);
      connectSocket(session);
    }
  });
  fragment.appendChild(add);

  refs.tabs.replaceChildren(fragment);
}

function requestFit() {
  if (state.fitFrame) return;
  state.fitFrame = window.requestAnimationFrame(() => {
    state.fitFrame = 0;
    fitTerminal();
  });
}

function fitTerminal() {
  const session = activeSession();
  if (!session?.terminal || !session.fit || !refs.mount || refs.mount.hidden || !isDockOpen()) {
    return;
  }
  try {
    session.fit.fit();
    sendResize(session);
  } catch (error) {
    console.debug('[sntnl] terminal fit failed', error);
  }
}

function sendResize(session) {
  if (!session?.terminal) return;
  sendFrame(session, {
    type: 'resize',
    rows: session.terminal.rows,
    cols: session.terminal.cols
  });
}

function sendFrame(session, frame) {
  if (!session?.socket || session.socket.readyState !== WebSocket.OPEN) {
    return;
  }
  session.socket.send(JSON.stringify(frame));
}

function writeSystemLine(session, text) {
  if (!session?.terminal) return;
  session.terminal.writeln(`\x1b[2m${text}\x1b[0m`);
}

function clearReconnectTimer(session) {
  if (session.reconnectTimer) {
    window.clearTimeout(session.reconnectTimer);
    session.reconnectTimer = 0;
  }
}

function scheduleReconnect(session) {
  if (!session.reconnectAllowed || !isDockOpen() || session.reconnectTimer) {
    return;
  }
  setStatus(session, 'RETRY', 'is-retry');
  const delay = session.reconnectDelayMs;
  session.reconnectDelayMs = Math.min(MAX_RECONNECT_MS, Math.round(delay * 1.7));
  session.reconnectTimer = window.setTimeout(() => {
    session.reconnectTimer = 0;
    connectSocket(session);
  }, delay);
}

function connectSocket(session) {
  if (!session?.terminal) return;
  if (session.socket && [WebSocket.CONNECTING, WebSocket.OPEN].includes(session.socket.readyState)) {
    return;
  }

  clearReconnectTimer(session);
  session.reconnectAllowed = true;
  setStatus(session, 'CONNECTING', 'is-retry');

  const socket = new WebSocket(websocketUrl(session.target));
  session.socket = socket;

  socket.addEventListener('open', () => {
    if (socket !== session.socket) return;
    session.reconnectDelayMs = INITIAL_RECONNECT_MS;
    setStatus(session, 'CONNECTED', 'is-connected');
    writeSystemLine(session, '[connected]');
    requestFit();
    sendResize(session);
  });

  socket.addEventListener('message', (event) => {
    if (socket !== session.socket) return;
    let frame = null;
    try {
      frame = JSON.parse(event.data);
    } catch (_) {
      return;
    }
    if (frame?.type === 'output' && typeof frame.data === 'string') {
      session.terminal.write(frame.data);
    }
  });

  socket.addEventListener('close', (event) => {
    if (socket !== session.socket) return;
    session.socket = null;
    const refused = event.code === 4401;
    const unsupported = event.code === 1011;
    const capacity = event.code === 1013;
    const retryable = session.reconnectAllowed && isDockOpen() && !TERMINAL_CLOSE_CODES.has(event.code) && !capacity;

    if (refused) {
      setStatus(session, 'REFUSED', 'is-error');
      writeSystemLine(session, '[access refused]');
      return;
    }
    if (unsupported) {
      setStatus(session, 'UNSUPPORTED', 'is-error');
      writeSystemLine(session, '[terminal unsupported]');
      return;
    }
    if (capacity) {
      setStatus(session, 'CAPACITY', 'is-error');
      writeSystemLine(session, `[server session cap reached — close a tab first]`);
      return;
    }

    setStatus(session, retryable ? 'DISCONNECTED' : 'IDLE', retryable ? 'is-disconnected' : '');
    writeSystemLine(session, retryable ? '[disconnected]' : '[session closed]');
    if (retryable) {
      scheduleReconnect(session);
    }
  });

  socket.addEventListener('error', () => {
    if (socket === session.socket) {
      setStatus(session, 'DISCONNECTED', 'is-disconnected');
    }
  });
}

function closeSocket(session) {
  if (!session) return;
  clearReconnectTimer(session);
  session.reconnectAllowed = false;
  if (!session.socket) {
    setStatus(session, 'IDLE');
    return;
  }
  if ([WebSocket.CONNECTING, WebSocket.OPEN].includes(session.socket.readyState)) {
    session.socket.close(1000, 'dock closed');
  } else {
    session.socket = null;
    setStatus(session, 'IDLE');
  }
}

function closeAllSessions() {
  stopMarketRefresh();
  for (const session of state.sessions) {
    closeSocket(session);
  }
}

function initPalette() {
  if (!refs.palette) return;
  for (const [id, palette] of Object.entries(PALETTES)) {
    const option = document.createElement('option');
    option.value = id;
    option.textContent = palette.label;
    refs.palette.appendChild(option);
  }
  const saved = window.localStorage.getItem(PALETTE_KEY);
  if (saved && PALETTES[saved]) {
    state.palette = saved;
  }
  refs.palette.value = state.palette;
  applyTheme();
  refs.palette.addEventListener('change', () => {
    state.palette = PALETTES[refs.palette.value] ? refs.palette.value : 'sntnl';
    window.localStorage.setItem(PALETTE_KEY, state.palette);
    applyTheme();
  });
}

function normalizeMarketSymbol(symbol) {
  const clean = String(symbol || '').trim().toUpperCase();
  return clean || state.marketSymbol || DEFAULT_MARKET_SYMBOL;
}

const DOCK_HEIGHT_KEY = 'sntnl-term-dock-height';
const DOCK_MIN_H = 140;

function marketChartGrid() {
  // Grid follows the visible pane so a taller/wider dock means a genuinely
  // bigger chart (more rows/bars), not a scaled one. Cell ≈ 12px mono.
  const pane = document.getElementById('term-market');
  const rect = pane && !pane.hidden ? pane.getBoundingClientRect() : null;
  const cols = rect ? Math.floor((rect.width - 24) / 7.3) : 120;
  const rows = rect ? Math.floor((rect.height - 46) / 15) : 24;
  return {
    width: Math.max(40, Math.min(400, cols || 120)),
    height: Math.max(8, Math.min(60, rows || 24))
  };
}

function chartUrlForSymbol(symbol) {
  const encoded = encodeURIComponent(normalizeMarketSymbol(symbol));
  const grid = marketChartGrid();
  return `${MARKET_CHART_BASE_URL}/${encoded}/terminal?range=6mo&interval=1d&width=${grid.width}&height=${grid.height}&color=true`;
}

function stopMarketRefresh() {
  if (state.marketRefreshTimer) {
    window.clearInterval(state.marketRefreshTimer);
    state.marketRefreshTimer = 0;
  }
}

function startMarketRefresh() {
  stopMarketRefresh();
  if (state.view !== 'market' || !isDockOpen()) return;
  state.marketRefreshTimer = window.setInterval(() => {
    if (state.view !== 'market' || !isDockOpen()) {
      stopMarketRefresh();
      return;
    }
    loadMarketChart();
  }, MARKET_REFRESH_MS);
}

function renderMarketSymbols() {
  if (!refs.marketSymbols) return;
  const symbols = state.marketWatchlist.length ? state.marketWatchlist : [state.marketSymbol || DEFAULT_MARKET_SYMBOL];
  const fragment = document.createDocumentFragment();
  symbols.forEach((symbol) => {
    const clean = normalizeMarketSymbol(symbol);
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'term-market-symbol';
    button.classList.toggle('is-active', clean === state.marketSymbol);
    button.dataset.symbol = clean;
    button.textContent = clean;
    button.addEventListener('click', () => {
      state.marketSymbol = clean;
      renderMarketSymbols();
      loadMarketChart();
      startMarketRefresh();
    });
    fragment.appendChild(button);
  });
  refs.marketSymbols.replaceChildren(fragment);
}

async function loadMarketWatchlist() {
  if (!refs.marketSymbols) return;
  try {
    const response = await fetch(MARKET_WATCHLIST_URL, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' }
    });
    if (!response.ok) throw new Error(String(response.status));
    const payload = await response.json();
    const symbols = Array.isArray(payload.symbols) ? payload.symbols.filter(Boolean).map(normalizeMarketSymbol) : [];
    state.marketWatchlist = [...new Set([state.marketSymbol, ...symbols].filter(Boolean))];
  } catch (_) {
    state.marketWatchlist = state.marketSymbol ? [state.marketSymbol] : [DEFAULT_MARKET_SYMBOL];
  }
  renderMarketSymbols();
}

async function loadMarketChart() {
  if (!refs.marketChart) return;
  refs.marketChart.textContent = `LOADING ${state.marketSymbol}`;
  try {
    const response = await fetch(chartUrlForSymbol(state.marketSymbol), {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' }
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    const text = typeof payload.text === 'string' ? payload.text : 'NO CHART DATA';
    renderAnsiToDom(refs.marketChart, text);
  } catch (error) {
    refs.marketChart.textContent = `MARKET CHART UNAVAILABLE: ${error.message || 'ERROR'}`;
  }
}

async function loadMarketPane() {
  state.marketSymbol = normalizeMarketSymbol(state.marketSymbol);
  await loadMarketWatchlist();
  await loadMarketChart();
  startMarketRefresh();
}

function showMarketPane(symbol) {
  state.marketSymbol = normalizeMarketSymbol(symbol);
  setDockOpen(true);
  setView('market');
}

function setDockOpen(open) {
  if (!refs.toggle) return;
  if (isDockOpen() === Boolean(open)) return;
  refs.toggle.click();
}

window.sntnlTerminalDock = {
  open: () => setDockOpen(true),
  close: () => setDockOpen(false),
  isOpen: () => isDockOpen(),
  // Voice dictation lands here as terminal input — text only, no newline:
  // the operator always presses Enter themselves, nothing auto-executes.
  paste: (text) => {
    const clean = String(text || '').replace(/[\r\n]+/g, ' ').trim();
    const session = activeSession();
    if (!clean || !session?.socket || session.socket.readyState !== WebSocket.OPEN) {
      return false;
    }
    sendFrame(session, { type: 'input', data: clean });
    return true;
  }
};

function pageZoom() {
  // The HUD auto-fit sets CSS zoom; rects report screen px while the height
  // var is CSS px — divide rect measurements by the zoom to stay consistent.
  const bodyZoom = parseFloat(getComputedStyle(document.body).zoom) || 1;
  const rootZoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
  return bodyZoom * rootZoom || 1;
}

function applyDockHeight(px) {
  const dock = document.querySelector('.term-dock');
  if (!dock) return;
  const max = Math.floor(window.innerHeight * 0.8);
  const height = Math.max(DOCK_MIN_H, Math.min(max, Math.round(px)));
  dock.style.setProperty('--term-dock-height', `${height}px`);
}

function initDockResize() {
  const handle = document.getElementById('term-dock-resize');
  const panel = document.getElementById('term-dock-panel');
  if (!handle || !panel) return;
  const saved = Number(window.localStorage.getItem(DOCK_HEIGHT_KEY));
  if (Number.isFinite(saved) && saved >= DOCK_MIN_H) applyDockHeight(saved);
  let startY = 0;
  let startH = 0;
  let refitTimer = 0;
  const onMove = (event) => {
    if (!state.resizing) return;
    applyDockHeight(startH + (startY - event.clientY) / pageZoom());
    window.clearTimeout(refitTimer);
    refitTimer = window.setTimeout(() => {
      try { activeSession()?.fit?.fit(); } catch (_) {}
    }, 80);
  };
  const onUp = () => {
    if (!state.resizing) return;
    state.resizing = false;
    document.body.classList.remove('is-dock-resizing');
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    // Save the target var, not the rect — the height is still animating
    // (180ms transition) when pointerup fires.
    const dock = document.querySelector('.term-dock');
    const target = parseInt(dock?.style.getPropertyValue('--term-dock-height'), 10);
    if (Number.isFinite(target) && target >= DOCK_MIN_H) {
      window.localStorage.setItem(DOCK_HEIGHT_KEY, String(target));
    }
    try { activeSession()?.fit?.fit(); } catch (_) {}
    // A new grid means a new chart — refetch rather than stretch.
    if (state.view === 'market') loadMarketChart();
  };
  handle.addEventListener('pointerdown', (event) => {
    event.preventDefault();
    state.resizing = true;
    startY = event.clientY;
    startH = panel.getBoundingClientRect().height / pageZoom();
    document.body.classList.add('is-dock-resizing');
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  });
}

function initTerminalDock() {
  if (!refs.dock || !refs.toggle || !refs.mount || !refs.readout) return;

  setView('readout');
  setStatus(null, 'IDLE');

  refs.readoutButton?.addEventListener('click', () => setView('readout'));
  refs.terminalButton?.addEventListener('click', () => setView('terminal'));
  refs.marketButton?.addEventListener('click', () => setView('market'));

  refs.toggle.addEventListener('click', () => {
    window.requestAnimationFrame(() => {
      if (isDockOpen()) {
        setView(state.view === 'market' ? 'market' : 'terminal');
      } else {
        // Minimize, not close (operator 2026-07-07): the shell session and
        // socket stay alive while the dock is collapsed — reopening resumes
        // exactly where you left it. END (#term-session-end) is the only
        // control that terminates the session.
        stopMarketRefresh();
      }
    });
  });

  refs.sessionEnd?.addEventListener('click', () => {
    const session = activeSession();
    if (!session) return;
    closeSocket(session);
    if (session.terminal) session.terminal.writeln('\r\n[session ended]');
    setStatus(session, 'ENDED', 'is-disconnected');
  });

  const themeObserver = new MutationObserver(applyTheme);
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-sntnl-theme', 'style']
  });

  if ('ResizeObserver' in window) {
    state.resizeObserver = new ResizeObserver(() => requestFit());
    state.resizeObserver.observe(refs.panel || refs.mount);
  } else {
    window.addEventListener('resize', requestFit);
  }

  initPalette();
  initDockResize();
  window.addEventListener('beforeunload', closeAllSessions);
}

window.sntnlMarketPane = { show: showMarketPane };

initTerminalDock();
initTargets();
