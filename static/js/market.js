import markdownModule from './markdown.js';
import uiModule from './ui.js';
import { renderAnsiToDom } from './ansiDom.js';

const MARKET_QUOTES_URL = '/api/market/quotes';
const WATCHLIST_URL = '/api/market/watchlist';
const MARKET_CHART_URL = '/api/market/chart';
const MARKET_TERMINAL_CHART_WIDTH = 120;
const MARKET_TERMINAL_CHART_HEIGHT = 24;
const BRIEF_RUN_URL = '/api/briefing/run';
const BRIEF_STATUS_URL = '/api/briefing/status';
const BRIEF_LATEST_URL = '/api/briefing/latest';
const BRIEF_HISTORY_URL = '/api/briefing/briefs?limit=20';
const BRIEF_CONFIG_URL = '/api/briefing/config';

const AT_A_GLANCE_SYMBOLS = ['SPY', 'QQQ', 'DIA', '^VIX', '^TNX', 'GC=F', 'CL=F', 'BTC-USD'];
const SYMBOL_RE = /^[A-Za-z0-9.^=:-]{1,20}$/;
const POLL_MS = 1600;

const state = {
  initialized: false,
  openedOnce: false,
  watchlist: [],
  selectedSymbol: '',
  chartView: 'canvas',
  chartPayload: null,
  pollTimer: 0,
};

const refs = {};

function quotesUrlForSymbols(symbols) {
  return `${MARKET_QUOTES_URL}?symbols=${encodeURIComponent(symbols.join(','))}`;
}

function terminalChartUrlForSymbol(symbol) {
  return `${MARKET_CHART_URL}/${encodeURIComponent(symbol)}/terminal?range=6mo&interval=1d&width=${MARKET_TERMINAL_CHART_WIDTH}&height=${MARKET_TERMINAL_CHART_HEIGHT}&color=true`;
}

function bindRefs() {
  const ids = [
    'rail-market',
    'market-modal',
    'close-market-modal',
    'market-glance-grid',
    'market-glance-status',
    'market-watchlist-list',
    'market-watchlist-status',
    'market-add-form',
    'market-symbol-input',
    'market-chart-title',
    'market-chart-status',
    'market-chart-view-canvas',
    'market-chart-view-terminal',
    'market-chart-canvas',
    'market-terminal-chart',
    'market-brief-run',
    'market-brief-status',
    'market-brief-created',
    'market-brief-history',
    'market-brief-body',
    'market-config-json',
    'market-config-save',
    'market-config-status',
  ];
  ids.forEach((id) => { refs[id.replace(/-([a-z])/g, (_, ch) => ch.toUpperCase())] = document.getElementById(id); });
  refs.briefBody = refs.marketBriefBody;
}

function setStatus(el, message, kind = '') {
  if (!el) return;
  el.textContent = message || '';
  if (kind) el.dataset.state = kind;
  else delete el.dataset.state;
}

function syncChartViewControls() {
  const isTerminal = state.chartView === 'terminal';
  refs.marketChartCanvas?.toggleAttribute('hidden', isTerminal);
  refs.marketTerminalChart?.toggleAttribute('hidden', !isTerminal);
  refs.marketChartViewCanvas?.classList.toggle('active', !isTerminal);
  refs.marketChartViewTerminal?.classList.toggle('active', isTerminal);
  refs.marketChartViewCanvas?.setAttribute('aria-selected', isTerminal ? 'false' : 'true');
  refs.marketChartViewTerminal?.setAttribute('aria-selected', isTerminal ? 'true' : 'false');
}

export function setMarketChartView(view) {
  state.chartView = view === 'terminal' ? 'terminal' : 'canvas';
  syncChartViewControls();
  if (state.chartView === 'canvas' && state.chartPayload) {
    drawChart(state.chartPayload);
  }
  if (state.chartView === 'terminal' && state.selectedSymbol) {
    loadTerminalChart(state.selectedSymbol);
  }
}

function showToast(message) {
  try {
    if (uiModule?.showToast) uiModule.showToast(message);
  } catch (_) {}
}

function showError(message) {
  try {
    if (uiModule?.showError) uiModule.showError(message);
  } catch (_) {}
}

function errorMessage(data, fallback) {
  if (data && typeof data === 'object') {
    if (typeof data.detail === 'string') return data.detail;
    if (typeof data.error === 'string') return data.error;
  }
  if (typeof data === 'string' && data.trim()) return data.trim();
  return fallback;
}

async function fetchJson(url, options = {}) {
  const init = {
    credentials: 'same-origin',
    ...options,
    headers: {
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...(options.headers || {}),
    },
  };
  const response = await fetch(url, init);
  const type = response.headers.get('content-type') || '';
  const data = type.includes('application/json') ? await response.json().catch(() => ({})) : await response.text();
  if (!response.ok) {
    const err = new Error(errorMessage(data, `HTTP ${response.status}`));
    err.status = response.status;
    throw err;
  }
  return data;
}

async function postBriefRun() {
  const response = await fetch(BRIEF_RUN_URL, { method: 'POST', credentials: 'same-origin' });
  const type = response.headers.get('content-type') || '';
  const data = type.includes('application/json') ? await response.json().catch(() => ({})) : await response.text();
  if (!response.ok) {
    const err = new Error(errorMessage(data, `HTTP ${response.status}`));
    err.status = response.status;
    throw err;
  }
  return data;
}

function formatPrice(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 'n/a';
  const digits = Math.abs(num) >= 1000 ? 0 : Math.abs(num) >= 10 ? 2 : 3;
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(num);
}

function formatDelta(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 'n/a';
  const sign = num > 0 ? '+' : '';
  return `${sign}${num.toFixed(2)}%`;
}

function latestClose(quote) {
  const value = quote?.latest?.c;
  return Number.isFinite(Number(value)) ? Number(value) : null;
}

function cssVar(name, fallback) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function drawSparkline(canvas, quote) {
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const latest = latestClose(quote);
  const prev = Number.isFinite(Number(quote?.prev_close)) ? Number(quote.prev_close) : latest;
  if (latest == null || prev == null) return;

  const values = prev === latest ? [prev - 0.01, latest + 0.01] : [prev, latest];
  const min = Math.min(...values);
  const max = Math.max(...values);
  const y = (value) => h - 4 - ((value - min) / (max - min || 1)) * (h - 8);

  ctx.strokeStyle = quote.delta_pct >= 0 ? cssVar('--green', '#4ade80') : cssVar('--red', '#ef4444');
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(4, y(prev));
  ctx.lineTo(w - 4, y(latest));
  ctx.stroke();
}

function quoteTone(quote) {
  const delta = Number(quote?.delta_pct);
  if (!Number.isFinite(delta)) return 'flat';
  return delta >= 0 ? 'up' : 'down';
}

function makeQuoteTile(quote) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = `market-tile ${quoteTone(quote)}`;
  button.dataset.symbol = quote.symbol || '';

  const top = document.createElement('div');
  top.className = 'market-tile-top';
  const symbol = document.createElement('strong');
  symbol.textContent = quote.symbol || 'n/a';
  const delta = document.createElement('span');
  delta.className = 'market-delta';
  delta.textContent = quote.error ? 'ERR' : formatDelta(quote.delta_pct);
  top.append(symbol, delta);

  const price = document.createElement('div');
  price.className = 'market-price';
  price.textContent = quote.error ? quote.error : formatPrice(latestClose(quote));

  const canvas = document.createElement('canvas');
  canvas.className = 'market-sparkline';
  canvas.width = 92;
  canvas.height = 28;

  button.append(top, price, canvas);
  button.addEventListener('click', () => {
    if (quote.symbol && !quote.error) loadChart(quote.symbol);
  });
  requestAnimationFrame(() => drawSparkline(canvas, quote));
  return button;
}

function makeWatchlistRow(quote) {
  const row = document.createElement('div');
  row.className = `market-row ${quoteTone(quote)}`;

  const main = document.createElement('button');
  main.type = 'button';
  main.className = 'market-row-main';
  main.dataset.symbol = quote.symbol || '';

  const symbol = document.createElement('strong');
  symbol.textContent = quote.symbol || 'n/a';
  const price = document.createElement('span');
  price.className = 'market-row-price';
  price.textContent = quote.error ? quote.error : formatPrice(latestClose(quote));
  const delta = document.createElement('span');
  delta.className = 'market-delta';
  delta.textContent = quote.error ? 'ERR' : formatDelta(quote.delta_pct);
  const canvas = document.createElement('canvas');
  canvas.className = 'market-sparkline';
  canvas.width = 88;
  canvas.height = 26;

  main.append(symbol, price, delta, canvas);
  main.addEventListener('click', () => {
    if (quote.symbol && !quote.error) loadChart(quote.symbol);
  });

  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'market-remove';
  remove.textContent = 'x';
  remove.title = `Remove ${quote.symbol}`;
  remove.setAttribute('aria-label', `Remove ${quote.symbol}`);
  remove.addEventListener('click', () => removeSymbol(quote.symbol));

  row.append(main, remove);
  requestAnimationFrame(() => drawSparkline(canvas, quote));
  return row;
}

function renderQuotes(container, quotes, renderer) {
  if (!container) return;
  const fragment = document.createDocumentFragment();
  quotes.forEach((quote) => fragment.append(renderer(quote)));
  container.replaceChildren(fragment);
}

async function loadGlanceQuotes() {
  if (!refs.marketGlanceGrid) return;
  setStatus(refs.marketGlanceStatus, 'Loading...');
  try {
    const response = await fetch(quotesUrlForSymbols(AT_A_GLANCE_SYMBOLS), { credentials: 'same-origin' });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    renderQuotes(refs.marketGlanceGrid, data.quotes || [], makeQuoteTile);
    setStatus(refs.marketGlanceStatus, '');
  } catch (err) {
    refs.marketGlanceGrid.replaceChildren();
    setStatus(refs.marketGlanceStatus, err.message || 'Failed to load', 'error');
  }
}

async function loadWatchlist() {
  const data = await fetchJson(WATCHLIST_URL);
  state.watchlist = Array.isArray(data.symbols) ? data.symbols : [];
}

async function loadWatchlistQuotes() {
  if (!refs.marketWatchlistList) return;
  setStatus(refs.marketWatchlistStatus, 'Loading...');
  try {
    const data = await fetchJson(MARKET_QUOTES_URL);
    const quotes = data.quotes || [];
    renderQuotes(refs.marketWatchlistList, quotes, makeWatchlistRow);
    setStatus(refs.marketWatchlistStatus, '');
    const firstGood = quotes.find((quote) => quote.symbol && !quote.error);
    if (!state.selectedSymbol && firstGood) loadChart(firstGood.symbol);
  } catch (err) {
    refs.marketWatchlistList.replaceChildren();
    setStatus(refs.marketWatchlistStatus, err.message || 'Failed to load', 'error');
  }
}

async function refreshMarketData() {
  try {
    await loadWatchlist();
  } catch (err) {
    setStatus(refs.marketWatchlistStatus, err.message || 'Failed to load watchlist', 'error');
  }
  await Promise.all([loadGlanceQuotes(), loadWatchlistQuotes()]);
}

async function probeSymbol(symbol) {
  const payload = await fetchJson(`${MARKET_CHART_URL}/${encodeURIComponent(symbol)}?range=5d&interval=1d`);
  if (!Array.isArray(payload.bars) || payload.bars.length === 0) {
    throw new Error('symbol not found');
  }
}

async function addSymbol(event) {
  event.preventDefault();
  const input = refs.marketSymbolInput;
  const symbol = String(input?.value || '').trim().toUpperCase();
  if (!SYMBOL_RE.test(symbol)) {
    setStatus(refs.marketWatchlistStatus, 'Use 1-12 letters, numbers, dot, caret, equals, or dash.', 'error');
    return;
  }
  if (state.watchlist.includes(symbol)) {
    setStatus(refs.marketWatchlistStatus, `${symbol} is already in the watchlist.`);
    return;
  }
  setStatus(refs.marketWatchlistStatus, `Checking ${symbol}...`);
  try {
    await probeSymbol(symbol);
  } catch (_) {
    setStatus(refs.marketWatchlistStatus, 'symbol not found', 'error');
    return;
  }

  try {
    const data = await fetchJson(WATCHLIST_URL, {
      method: 'PUT',
      body: JSON.stringify({ symbols: [...state.watchlist, symbol] }),
    });
    state.watchlist = data.symbols || [];
    if (input) input.value = '';
    showToast(`Added ${symbol}`);
    await loadWatchlistQuotes();
  } catch (err) {
    setStatus(refs.marketWatchlistStatus, err.message || 'Failed to save watchlist', 'error');
  }
}

async function removeSymbol(symbol) {
  if (!symbol) return;
  const next = state.watchlist.filter((item) => item !== symbol);
  setStatus(refs.marketWatchlistStatus, `Removing ${symbol}...`);
  try {
    const data = await fetchJson(WATCHLIST_URL, {
      method: 'PUT',
      body: JSON.stringify({ symbols: next }),
    });
    state.watchlist = data.symbols || [];
    await loadWatchlistQuotes();
  } catch (err) {
    setStatus(refs.marketWatchlistStatus, err.message || 'Failed to update watchlist', 'error');
  }
}

function numericBar(bar) {
  const o = Number(bar?.o);
  const h = Number(bar?.h);
  const l = Number(bar?.l);
  const c = Number(bar?.c);
  if (![o, h, l, c].every(Number.isFinite)) return null;
  return { ...bar, o, h, l, c };
}

function resizeCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const cssWidth = Math.max(320, Math.floor(rect.width || 720));
  const cssHeight = Math.max(220, Math.floor(rect.height || 280));
  const width = Math.floor(cssWidth * dpr);
  const height = Math.floor(cssHeight * dpr);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, width: cssWidth, height: cssHeight };
}

function drawChart(payload) {
  const canvas = refs.marketChartCanvas;
  if (!canvas) return;
  const { ctx, width, height } = resizeCanvas(canvas);
  ctx.clearRect(0, 0, width, height);

  const bars = (payload?.bars || []).map(numericBar).filter(Boolean);
  if (!bars.length) {
    setStatus(refs.marketChartStatus, 'No chart data', 'error');
    return;
  }

  const pad = { left: 44, right: 14, top: 16, bottom: 28 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const min = Math.min(...bars.map((bar) => bar.l));
  const max = Math.max(...bars.map((bar) => bar.h));
  const span = max - min || Math.max(1, Math.abs(max) * 0.02);
  const y = (value) => pad.top + (max - value) / span * plotH;
  const x = (index) => pad.left + (bars.length === 1 ? plotW / 2 : index / (bars.length - 1) * plotW);

  ctx.strokeStyle = 'rgba(148, 163, 184, 0.22)';
  ctx.lineWidth = 1;
  ctx.font = '11px Inter, system-ui, sans-serif';
  ctx.fillStyle = cssVar('--muted', '#94a3b8');
  for (let i = 0; i <= 4; i += 1) {
    const yy = pad.top + (plotH / 4) * i;
    ctx.beginPath();
    ctx.moveTo(pad.left, yy);
    ctx.lineTo(width - pad.right, yy);
    ctx.stroke();
    const label = max - (span / 4) * i;
    ctx.fillText(formatPrice(label), 4, yy + 4);
  }

  const candleW = Math.max(2, Math.min(9, plotW / Math.max(1, bars.length) * 0.52));
  if (bars.length <= 140) {
    const MARKET_CANDLE_UP_COLOR = cssVar('--green', '#50fa7b');
    const MARKET_CANDLE_DOWN_COLOR = cssVar('--red', '#e06c75');
    bars.forEach((bar, index) => {
      const xx = x(index);
      ctx.strokeStyle = bar.c >= bar.o ? MARKET_CANDLE_UP_COLOR : MARKET_CANDLE_DOWN_COLOR;
      ctx.fillStyle = ctx.strokeStyle;
      ctx.beginPath();
      ctx.moveTo(xx, y(bar.h));
      ctx.lineTo(xx, y(bar.l));
      ctx.stroke();
      const top = y(Math.max(bar.o, bar.c));
      const bottom = y(Math.min(bar.o, bar.c));
      ctx.fillRect(xx - candleW / 2, top, candleW, Math.max(1, bottom - top));
    });
  }

  ctx.strokeStyle = cssVar('--fg', '#e5e7eb');
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  bars.forEach((bar, index) => {
    const xx = x(index);
    const yy = y(bar.c);
    if (index === 0) ctx.moveTo(xx, yy);
    else ctx.lineTo(xx, yy);
  });
  ctx.stroke();

  const firstDate = new Date(Number(bars[0].t || 0) * 1000);
  const lastDate = new Date(Number(bars[bars.length - 1].t || 0) * 1000);
  ctx.fillStyle = cssVar('--muted', '#94a3b8');
  if (Number.isFinite(firstDate.getTime())) ctx.fillText(firstDate.toLocaleDateString(), pad.left, height - 8);
  if (Number.isFinite(lastDate.getTime())) {
    const label = lastDate.toLocaleDateString();
    const w = ctx.measureText(label).width;
    ctx.fillText(label, width - pad.right - w, height - 8);
  }
}

async function loadTerminalChart(symbol) {
  if (!symbol || !refs.marketTerminalChart) return;
  refs.marketTerminalChart.textContent = `LOADING ${symbol}`;
  try {
    const payload = await fetchJson(terminalChartUrlForSymbol(symbol));
    const text = typeof payload === 'string'
      ? payload
      : typeof payload?.text === 'string'
        ? payload.text
        : 'NO CHART DATA';
    renderAnsiToDom(refs.marketTerminalChart, text);
  } catch (err) {
    refs.marketTerminalChart.textContent = err.message || 'Failed to load terminal chart';
  }
}

async function loadChart(symbol) {
  if (!symbol) return;
  state.selectedSymbol = symbol;
  state.chartPayload = null;
  if (refs.marketChartTitle) refs.marketChartTitle.textContent = symbol;
  setStatus(refs.marketChartStatus, 'Loading...');
  try {
    const payload = await fetchJson(`${MARKET_CHART_URL}/${encodeURIComponent(symbol)}?range=6mo&interval=1d`);
    state.chartPayload = payload;
    drawChart(payload);
    if (state.chartView === 'terminal') loadTerminalChart(state.selectedSymbol);
    setStatus(refs.marketChartStatus, '');
  } catch (err) {
    setStatus(refs.marketChartStatus, err.message || 'Failed to load chart', 'error');
  }
}

function renderSafeMarkdown(container, markdown) {
  if (!container) return;
  const rendered = markdownModule.processWithThinking(markdownModule.squashOutsideCode(markdown || ''));
  container.innerHTML = rendered;
  if (markdownModule.renderMermaid) markdownModule.renderMermaid(container);
}

function formatDate(value) {
  if (!value) return '';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return String(value);
  return date.toLocaleString();
}

async function loadLatestBrief() {
  if (!refs.marketBriefBody) return;
  try {
    const data = await fetchJson(BRIEF_LATEST_URL);
    refs.marketBriefCreated.textContent = data.created_at ? `Created ${formatDate(data.created_at)}` : '';
    renderSafeMarkdown(refs.briefBody, data.markdown || '');
  } catch (err) {
    refs.marketBriefCreated.textContent = '';
    refs.marketBriefBody.textContent = err.status === 404 ? 'No brief has been published.' : (err.message || 'Failed to load brief');
  }
}

async function loadBriefHistory() {
  const select = refs.marketBriefHistory;
  if (!select) return;
  try {
    const data = await fetchJson(BRIEF_HISTORY_URL);
    const briefs = Array.isArray(data.briefs) ? data.briefs : [];
    const fragment = document.createDocumentFragment();
    const empty = document.createElement('option');
    empty.value = '';
    empty.textContent = briefs.length ? 'Recent briefs' : 'No history';
    fragment.append(empty);
    briefs.forEach((brief) => {
      const option = document.createElement('option');
      option.value = brief.note_id || brief.created_at || '';
      option.textContent = `${formatDate(brief.created_at)} ${brief.title || ''}`.trim();
      fragment.append(option);
    });
    select.replaceChildren(fragment);
  } catch (_) {
    const option = document.createElement('option');
    option.value = '';
    option.textContent = 'History unavailable';
    select.replaceChildren(option);
  }
}

async function loadConfig() {
  if (!refs.marketConfigJson || refs.marketConfigJson.dataset.dirty === 'true') return;
  try {
    const data = await fetchJson(BRIEF_CONFIG_URL);
    refs.marketConfigJson.value = JSON.stringify(data, null, 2);
    setStatus(refs.marketConfigStatus, '');
    refs.marketConfigJson.dataset.dirty = 'false';
  } catch (err) {
    setStatus(refs.marketConfigStatus, err.message || 'Failed to load config', 'error');
  }
}

async function saveConfig() {
  if (!refs.marketConfigJson) return;
  let payload;
  try {
    payload = JSON.parse(refs.marketConfigJson.value || '{}');
  } catch (err) {
    setStatus(refs.marketConfigStatus, err.message, 'error');
    return;
  }

  setStatus(refs.marketConfigStatus, 'Saving...');
  try {
    const saved = await fetchJson(BRIEF_CONFIG_URL, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
    refs.marketConfigJson.value = JSON.stringify(saved, null, 2);
    refs.marketConfigJson.dataset.dirty = 'false';
    setStatus(refs.marketConfigStatus, 'Saved.');
  } catch (err) {
    setStatus(refs.marketConfigStatus, err.message || 'Save failed', 'error');
  }
}

function statusLine(data) {
  const stage = data?.state || data?.status || 'running';
  const counts = data?.counts && typeof data.counts === 'object'
    ? Object.entries(data.counts).map(([key, value]) => `${key}: ${value}`).join(' / ')
    : '';
  return counts ? `${stage} - ${counts}` : stage;
}

function stopPolling() {
  if (state.pollTimer) {
    clearTimeout(state.pollTimer);
    state.pollTimer = 0;
  }
}

async function pollBriefingStatus() {
  stopPolling();
  try {
    const data = await fetchJson(BRIEF_STATUS_URL);
    setStatus(refs.marketBriefStatus, statusLine(data));
    if (data.state === 'done') {
      if (refs.marketBriefRun) refs.marketBriefRun.disabled = false;
      await Promise.all([loadLatestBrief(), loadBriefHistory()]);
      return;
    }
    if (data.state === 'failed') {
      if (refs.marketBriefRun) refs.marketBriefRun.disabled = false;
      setStatus(refs.marketBriefStatus, data.error || statusLine(data), 'error');
      return;
    }
    state.pollTimer = window.setTimeout(pollBriefingStatus, POLL_MS);
  } catch (err) {
    if (refs.marketBriefRun) refs.marketBriefRun.disabled = false;
    setStatus(refs.marketBriefStatus, err.message || 'Status unavailable', 'error');
  }
}

export async function runBriefing() {
  if (refs.marketBriefRun) refs.marketBriefRun.disabled = true;
  setStatus(refs.marketBriefStatus, 'Starting...');
  try {
    await postBriefRun();
    await pollBriefingStatus();
    return { ok: true };
  } catch (err) {
    if (err.status === 409) {
      setStatus(refs.marketBriefStatus, err.message || 'Briefing already running');
      await pollBriefingStatus();
      return { ok: false, reason: 'already-running' };
    }
    if (refs.marketBriefRun) refs.marketBriefRun.disabled = false;
    setStatus(refs.marketBriefStatus, err.message || 'Failed to start brief', 'error');
    showError(err.message || 'Failed to start brief');
    return { ok: false, reason: 'failed' };
  }
}

async function refreshBriefing() {
  await Promise.all([loadLatestBrief(), loadBriefHistory(), loadConfig()]);
  try {
    const status = await fetchJson(BRIEF_STATUS_URL);
    if (status && !['done', 'failed', 'idle'].includes(status.state)) pollBriefingStatus();
    else setStatus(refs.marketBriefStatus, statusLine(status));
  } catch (_) {}
}

export function openMarket() {
  if (!refs.marketModal) return;
  refs.marketModal.classList.remove('hidden');
  refs.railMarket?.classList.add('active');
  if (!state.openedOnce) {
    state.openedOnce = true;
    refreshMarketData();
    refreshBriefing();
  } else {
    refreshMarketData();
  }
}

function closeMarket() {
  if (!refs.marketModal) return;
  refs.marketModal.classList.add('hidden');
  refs.railMarket?.classList.remove('active');
}

function toggleMarket() {
  if (!refs.marketModal || refs.marketModal.classList.contains('hidden')) openMarket();
  else closeMarket();
}

function wireEvents() {
  refs.railMarket?.addEventListener('click', toggleMarket);
  // Tools sidebar entry (operator 2026-07-07): same open path as the rail.
  document.getElementById('tool-market-btn')?.addEventListener('click', openMarket);
  refs.closeMarketModal?.addEventListener('click', closeMarket);
  refs.marketChartViewCanvas?.addEventListener('click', () => setMarketChartView('canvas'));
  refs.marketChartViewTerminal?.addEventListener('click', () => setMarketChartView('terminal'));
  refs.marketAddForm?.addEventListener('submit', addSymbol);
  refs.marketConfigSave?.addEventListener('click', saveConfig);
  refs.marketBriefRun?.addEventListener('click', runBriefing);
  refs.marketConfigJson?.addEventListener('input', () => { refs.marketConfigJson.dataset.dirty = 'true'; });
  window.addEventListener('resize', () => {
    if (state.chartPayload && refs.marketModal && !refs.marketModal.classList.contains('hidden')) {
      drawChart(state.chartPayload);
    }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && refs.marketModal && !refs.marketModal.classList.contains('hidden')) closeMarket();
  });
}

function init() {
  if (state.initialized) return;
  bindRefs();
  if (!refs.marketModal || !refs.railMarket) return;
  state.initialized = true;
  syncChartViewControls();
  wireEvents();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
else init();

window.sntnlMarket = {
  open: openMarket,
  close: closeMarket,
  runBriefing,
  setChartView: setMarketChartView,
  refresh: () => Promise.all([refreshMarketData(), refreshBriefing()]),
};
