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
  targetSelect: document.getElementById('term-target')
};

const state = {
  terminal: null,
  fit: null,
  socket: null,
  resizeObserver: null,
  reconnectTimer: 0,
  reconnectDelayMs: INITIAL_RECONNECT_MS,
  reconnectAllowed: false,
  view: 'readout',
  fitFrame: 0,
  target: '',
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
    // True ANSI-dark palette: TUI output keeps real reds/greens/blues
    // instead of the old all-amber remap.
    black: '#0a0a0a',
    brightBlack: '#5c5852',
    red: '#ff5f56',
    brightRed: '#ff8078',
    green: '#5af78e',
    brightGreen: '#8affab',
    yellow: '#f3f99d',
    brightYellow: '#fffdc2',
    blue: '#57c7ff',
    brightBlue: '#8fd8ff',
    magenta: '#ff6ac1',
    brightMagenta: '#ff92d0',
    cyan: '#9aedfe',
    brightCyan: '#c5f5ff',
    white: cssVar('--text', '#e9dcc0'),
    brightWhite: cssVar('--text-hi', '#fff4d8')
  };
}

function setStatus(label, className = '') {
  if (!refs.status) return;
  refs.status.classList.remove('is-connected', 'is-retry', 'is-disconnected', 'is-error');
  if (className) refs.status.classList.add(className);
  refs.status.textContent = label;
}

function isDockOpen() {
  return Boolean(refs.dock?.classList.contains('is-open'));
}

function websocketUrl() {
  const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const base = `${scheme}//${window.location.host}/api/sntnl/term`;
  return state.target ? `${base}?target=${encodeURIComponent(state.target)}` : base;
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
    state.target = refs.targetSelect.value;
    const label = refs.targetSelect.selectedOptions[0]?.textContent || 'LOCAL';
    writeSystemLine(`[switching to ${label}]`);
    state.reconnectDelayMs = INITIAL_RECONNECT_MS;
    if (state.socket) {
      const previous = state.socket;
      state.socket = null;
      try { previous.close(); } catch (_) { /* already closing */ }
    }
    if (isDockOpen() && state.view === 'terminal') {
      connectSocket();
    }
  });
}

function setView(view) {
  state.view = view === 'market' ? 'market' : view === 'terminal' ? 'terminal' : 'readout';
  if (refs.dock) refs.dock.dataset.termView = state.view;
  if (refs.readout) refs.readout.hidden = state.view !== 'readout';
  if (refs.mount) refs.mount.hidden = state.view !== 'terminal';
  if (refs.marketPane) refs.marketPane.hidden = state.view !== 'market';

  refs.readoutButton?.classList.toggle('is-active', state.view === 'readout');
  refs.terminalButton?.classList.toggle('is-active', state.view === 'terminal');
  refs.marketButton?.classList.toggle('is-active', state.view === 'market');
  refs.readoutButton?.setAttribute('aria-selected', state.view === 'readout' ? 'true' : 'false');
  refs.terminalButton?.setAttribute('aria-selected', state.view === 'terminal' ? 'true' : 'false');
  refs.marketButton?.setAttribute('aria-selected', state.view === 'market' ? 'true' : 'false');

  if (state.view === 'terminal') {
    stopMarketRefresh();
    ensureTerminal();
    connectSocket();
    requestFit();
    window.requestAnimationFrame(() => state.terminal?.focus());
  } else if (state.view === 'market') {
    loadMarketPane();
  } else {
    stopMarketRefresh();
  }
}

function applyTheme() {
  if (state.terminal) {
    state.terminal.options.theme = terminalTheme();
  }
}

function ensureTerminal() {
  if (state.terminal || !refs.mount) return;

  state.terminal = new Terminal({
    allowProposedApi: false,
    allowTransparency: true,
    convertEol: false,
    cursorBlink: true,
    fontFamily: cssVar('--font-mono', '"SNTNL Fira Code", monospace'),
    fontSize: 12,
    lineHeight: 1.12,
    scrollback: 4000,
    theme: terminalTheme()
  });
  state.fit = new FitAddon();
  state.terminal.loadAddon(state.fit);
  state.terminal.open(refs.mount);
  state.terminal.onData((data) => {
    sendFrame({ type: 'input', data });
  });
  state.terminal.onResize(({ cols, rows }) => {
    sendFrame({ type: 'resize', rows, cols });
  });
  state.terminal.writeln('SNTNL LOCAL TERMINAL');

  if ('ResizeObserver' in window) {
    state.resizeObserver = new ResizeObserver(() => requestFit());
    state.resizeObserver.observe(refs.panel || refs.mount);
  } else {
    window.addEventListener('resize', requestFit);
  }
}

function requestFit() {
  if (state.fitFrame) return;
  state.fitFrame = window.requestAnimationFrame(() => {
    state.fitFrame = 0;
    fitTerminal();
  });
}

function fitTerminal() {
  if (!state.terminal || !state.fit || !refs.mount || refs.mount.hidden || !isDockOpen()) {
    return;
  }
  try {
    state.fit.fit();
    sendResize();
  } catch (error) {
    console.debug('[sntnl] terminal fit failed', error);
  }
}

function sendResize() {
  if (!state.terminal) return;
  sendFrame({
    type: 'resize',
    rows: state.terminal.rows,
    cols: state.terminal.cols
  });
}

function sendFrame(frame) {
  if (!state.socket || state.socket.readyState !== WebSocket.OPEN) {
    return;
  }
  state.socket.send(JSON.stringify(frame));
}

function writeSystemLine(text) {
  if (!state.terminal) return;
  state.terminal.writeln(`\x1b[2m${text}\x1b[0m`);
}

function clearReconnectTimer() {
  if (state.reconnectTimer) {
    window.clearTimeout(state.reconnectTimer);
    state.reconnectTimer = 0;
  }
}

function scheduleReconnect() {
  if (!state.reconnectAllowed || !isDockOpen() || state.reconnectTimer) {
    return;
  }
  setStatus('RETRY', 'is-retry');
  const delay = state.reconnectDelayMs;
  state.reconnectDelayMs = Math.min(MAX_RECONNECT_MS, Math.round(delay * 1.7));
  state.reconnectTimer = window.setTimeout(() => {
    state.reconnectTimer = 0;
    connectSocket();
  }, delay);
}

function connectSocket() {
  ensureTerminal();
  if (!state.terminal) return;
  if (state.socket && [WebSocket.CONNECTING, WebSocket.OPEN].includes(state.socket.readyState)) {
    return;
  }

  clearReconnectTimer();
  state.reconnectAllowed = true;
  setStatus('CONNECTING', 'is-retry');

  const socket = new WebSocket(websocketUrl());
  state.socket = socket;

  socket.addEventListener('open', () => {
    if (socket !== state.socket) return;
    state.reconnectDelayMs = INITIAL_RECONNECT_MS;
    setStatus('CONNECTED', 'is-connected');
    writeSystemLine('[connected]');
    requestFit();
    sendResize();
  });

  socket.addEventListener('message', (event) => {
    if (socket !== state.socket) return;
    let frame = null;
    try {
      frame = JSON.parse(event.data);
    } catch (_) {
      return;
    }
    if (frame?.type === 'output' && typeof frame.data === 'string') {
      state.terminal.write(frame.data);
    }
  });

  socket.addEventListener('close', (event) => {
    if (socket !== state.socket) return;
    state.socket = null;
    const refused = event.code === 4401;
    const unsupported = event.code === 1011;
    const retryable = state.reconnectAllowed && isDockOpen() && !TERMINAL_CLOSE_CODES.has(event.code);

    if (refused) {
      setStatus('REFUSED', 'is-error');
      writeSystemLine('[access refused]');
      return;
    }
    if (unsupported) {
      setStatus('UNSUPPORTED', 'is-error');
      writeSystemLine('[terminal unsupported]');
      return;
    }

    setStatus(retryable ? 'DISCONNECTED' : 'IDLE', retryable ? 'is-disconnected' : '');
    writeSystemLine(retryable ? '[disconnected]' : '[session closed]');
    if (retryable) {
      scheduleReconnect();
    }
  });

  socket.addEventListener('error', () => {
    if (socket === state.socket) {
      setStatus('DISCONNECTED', 'is-disconnected');
    }
  });
}

function closeSocket() {
  clearReconnectTimer();
  stopMarketRefresh();
  state.reconnectAllowed = false;
  if (!state.socket) {
    setStatus('IDLE');
    return;
  }
  if ([WebSocket.CONNECTING, WebSocket.OPEN].includes(state.socket.readyState)) {
    state.socket.close(1000, 'dock closed');
  } else {
    state.socket = null;
    setStatus('IDLE');
  }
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
    if (!clean || !state.socket || state.socket.readyState !== WebSocket.OPEN) {
      return false;
    }
    sendFrame({ type: 'input', data: clean });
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
      try { state.fit?.fit(); } catch (_) {}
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
    try { state.fit?.fit(); } catch (_) {}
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
  setStatus('IDLE');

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
    closeSocket();
    if (state.terminal) state.terminal.writeln('\r\n[session ended]');
    setStatus('ENDED', 'is-disconnected');
  });

  const themeObserver = new MutationObserver(applyTheme);
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-sntnl-theme', 'style']
  });

  initDockResize();
  window.addEventListener('beforeunload', closeSocket);
}

window.sntnlMarketPane = { show: showMarketPane };

initTerminalDock();
initTargets();
