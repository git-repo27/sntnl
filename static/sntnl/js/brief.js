const BRIEF_RUN_URL = '/api/briefing/run';
const BRIEF_STATUS_URL = '/api/briefing/status';
const BRIEF_LATEST_URL = '/api/briefing/latest';
const WATCHLIST_URL = '/api/market/watchlist';
const MARKET_QUOTES_URL = '/api/market/quotes';

const STATUS_POLL_MS = 1600;
const AGE_REFRESH_MS = 60000;
const RUN_CLICK_COOLDOWN_MS = 2500;

const refs = {
  card: document.getElementById('vital-market'),
  age: document.getElementById('brief-card-age'),
  state: document.getElementById('brief-card-state'),
  counts: document.getElementById('brief-card-counts'),
  refresh: document.getElementById('brief-card-refresh'),
  dock: document.getElementById('brief-dock'),
  panel: document.getElementById('brief-dock-panel'),
  close: document.getElementById('brief-dock-close'),
  created: document.getElementById('brief-dock-created'),
  watchlist: document.getElementById('brief-dock-watchlist'),
  watchInput: document.getElementById('brief-watch-input'),
  watchEdit: document.getElementById('brief-watch-edit'),
  body: document.getElementById('brief-dock-body')
};

const state = {
  latest: null,
  hasBrief: false,
  running: false,
  lastRunClickAt: 0,
  watchEditing: false,
  statusTimer: 0,
  ageTimer: 0,
  watchlist: []
};

function setText(node, value) {
  if (node) node.textContent = value;
}

function formatDate(value) {
  if (!value) return 'NEVER';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return String(value).toUpperCase();
  return date.toLocaleString();
}

function formatAge(value) {
  if (!value) return 'NEVER';
  const date = new Date(value);
  const ms = Date.now() - date.getTime();
  if (!Number.isFinite(ms)) return 'NEVER';
  if (ms < 60000) return 'NOW';
  const minutes = Math.floor(ms / 60000);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 14) return `${days}d ago`;
  return date.toLocaleDateString();
}

function formatPrice(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return '--';
  const digits = Math.abs(num) >= 1000 ? 0 : Math.abs(num) >= 10 ? 2 : 3;
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(num);
}

function formatDelta(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return '--';
  const sign = num > 0 ? '+' : '';
  return `${sign}${num.toFixed(2)}%`;
}

function latestClose(quote) {
  const value = Number(quote?.latest?.c);
  return Number.isFinite(value) ? value : null;
}

function isRunningState(value) {
  const name = String(value || '').toLowerCase();
  return Boolean(name && !['idle', 'done', 'failed'].includes(name));
}

function statusLine(data) {
  const stage = String(data?.state || data?.status || 'running').toUpperCase();
  const counts = data?.counts && typeof data.counts === 'object'
    ? Object.entries(data.counts)
      .filter(([, value]) => value !== null && value !== undefined && value !== '')
      .map(([key, value]) => `${key} ${value}`)
      .join(' / ')
    : '';
  return counts ? `${stage} - ${counts}` : stage;
}

function updateCardFromLatest() {
  setText(refs.age, formatAge(state.latest?.created_at));
  refs.card?.classList.toggle('is-standby', !state.hasBrief && !state.running);
  if (!state.running) {
    setText(refs.state, state.hasBrief ? 'READY' : 'READY TO RUN');
    setText(refs.counts, state.hasBrief ? 'CLICK TO OPEN / RERUN' : 'NO BRIEF');
  }
}

function updateCardFromStatus(data) {
  state.running = isRunningState(data?.state);
  refs.card?.classList.toggle('is-standby', false);
  setText(refs.state, state.running ? statusLine(data) : String(data?.state || 'idle').toUpperCase());
  setText(refs.counts, statusLine(data));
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
  const type = response.headers.get('content-type') || '';
  const data = type.includes('application/json') ? await response.json().catch(() => ({})) : await response.text();
  if (!response.ok) {
    const err = new Error(typeof data?.detail === 'string' ? data.detail : `HTTP ${response.status}`);
    err.status = response.status;
    throw err;
  }
  return data;
}

async function postBriefRun() {
  return fetch(BRIEF_RUN_URL, { method: 'POST', credentials: 'same-origin' });
}

async function fetchBriefStatus() {
  const response = await fetch(BRIEF_STATUS_URL, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' }
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const err = new Error(typeof data?.detail === 'string' ? data.detail : `HTTP ${response.status}`);
    err.status = response.status;
    throw err;
  }
  return data;
}

function stopStatusPolling() {
  if (state.statusTimer) {
    window.clearTimeout(state.statusTimer);
    state.statusTimer = 0;
  }
}

function clearBriefBody(message) {
  if (!refs.body) return;
  const p = document.createElement('p');
  p.textContent = message;
  refs.body.replaceChildren(p);
}

function appendInlineText(node, text) {
  // **bold** from the model output becomes a <strong> DOM node — everything
  // else stays plain text nodes (no innerHTML anywhere on this path).
  const parts = String(text).split(/(\*\*[^*]+\*\*)/);
  parts.forEach((part) => {
    if (/^\*\*[^*]+\*\*$/.test(part)) {
      const strong = document.createElement('strong');
      strong.textContent = part.slice(2, -2);
      node.appendChild(strong);
    } else if (part) {
      node.appendChild(document.createTextNode(part));
    }
  });
}

function appendParagraph(container, line) {
  const p = document.createElement('p');
  const emLine = /^_(.+)_$/.exec(line);
  if (emLine) {
    const em = document.createElement('em');
    appendInlineText(em, emLine[1]);
    p.appendChild(em);
  } else {
    appendInlineText(p, line);
  }
  container.appendChild(p);
}

function appendListItem(container, line, listRef) {
  let list = listRef.current;
  if (!list) {
    list = document.createElement('ul');
    listRef.current = list;
    container.appendChild(list);
  }
  const item = document.createElement('li');
  appendInlineText(item, line.replace(/^[-*]\s+/, '').replace(/^\d+[.)]\s+/, '').trim());
  list.appendChild(item);
}

function renderBriefMarkdown(container, markdown) {
  if (!container) return;
  const fragment = document.createDocumentFragment();
  const listRef = { current: null };
  String(markdown || '')
    .split(/\r?\n/)
    .forEach((rawLine) => {
      const line = rawLine.trim();
      if (!line) {
        listRef.current = null;
        return;
      }
      if (/^#{1,4}\s+/.test(line)) {
        listRef.current = null;
        const heading = document.createElement(line.startsWith('###') ? 'h4' : 'h3');
        heading.textContent = line.replace(/^#{1,4}\s+/, '').trim();
        fragment.appendChild(heading);
        return;
      }
      if (/^([-*]|\d+[.)])\s+/.test(line)) {
        appendListItem(fragment, line, listRef);
        return;
      }
      listRef.current = null;
      appendParagraph(fragment, line);
    });
  if (!fragment.childNodes.length) {
    clearBriefBody('No brief content.');
    return;
  }
  container.replaceChildren(fragment);
}

async function loadLatestBrief({ open = false } = {}) {
  try {
    const data = await fetchJson(BRIEF_LATEST_URL);
    state.latest = data;
    state.hasBrief = Boolean(data?.markdown || data?.created_at || data?.note_id);
    setText(refs.created, data.created_at ? `CREATED ${formatDate(data.created_at)}` : 'CREATED UNKNOWN');
    renderBriefMarkdown(refs.body, data.markdown || '');
    updateCardFromLatest();
    if (open) openBriefDock();
    return data;
  } catch (err) {
    state.latest = null;
    state.hasBrief = false;
    setText(refs.created, 'NEVER');
    clearBriefBody(err.status === 404 ? 'No market brief has been published.' : (err.message || 'Brief unavailable.'));
    updateCardFromLatest();
    return null;
  }
}

function quotesUrlForSymbols(symbols) {
  return `${MARKET_QUOTES_URL}?symbols=${encodeURIComponent(symbols.join(','))}`;
}

function quoteTone(quote) {
  const delta = Number(quote?.delta_pct);
  if (!Number.isFinite(delta)) return '';
  return delta >= 0 ? 'is-up' : 'is-down';
}

function openSymbolChart(symbol) {
  window.sntnlTerminalDock?.open?.();
  window.sntnlMarketPane?.show?.(symbol);
}

function renderWatchlistStrip(quotes) {
  if (!refs.watchlist) return;
  const fragment = document.createDocumentFragment();
  quotes.forEach((quote) => {
    const symbol = String(quote?.symbol || '').trim();
    if (!symbol) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `brief-watch-symbol ${quoteTone(quote)}`.trim();
    button.title = `Open ${symbol} terminal chart`;
    button.dataset.symbol = symbol;

    const sym = document.createElement('strong');
    sym.textContent = symbol;
    const price = document.createElement('span');
    price.textContent = formatPrice(latestClose(quote));
    const delta = document.createElement('span');
    delta.className = 'brief-watch-delta';
    delta.textContent = formatDelta(quote?.delta_pct);
    const chart = document.createElement('span');
    chart.textContent = 'chart';

    button.append(sym, price, delta, chart);
    button.addEventListener('click', () => {
      if (state.watchEditing) {
        removeWatchSymbol(symbol);
      } else {
        openSymbolChart(symbol);
      }
    });
    fragment.appendChild(button);
  });
  if (!fragment.childNodes.length) {
    const empty = document.createElement('span');
    empty.className = 'brief-watch-empty';
    empty.textContent = 'WATCHLIST UNAVAILABLE';
    fragment.appendChild(empty);
  }
  refs.watchlist.replaceChildren(fragment);
}

async function refreshWatchlistStrip() {
  try {
    const listResponse = await fetch(WATCHLIST_URL, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' }
    });
    if (!listResponse.ok) throw new Error(String(listResponse.status));
    const list = await listResponse.json();
    state.watchlist = Array.isArray(list.symbols) ? list.symbols.filter(Boolean) : [];
    const quoteSymbols = state.watchlist.length ? state.watchlist : ['SPY', 'QQQ', 'DIA'];
    const quotesResponse = await fetch(quotesUrlForSymbols(quoteSymbols), {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' }
    });
    if (!quotesResponse.ok) throw new Error(String(quotesResponse.status));
    const quoteData = await quotesResponse.json();
    renderWatchlistStrip(Array.isArray(quoteData.quotes) ? quoteData.quotes : []);
  } catch (_) {
    renderWatchlistStrip([]);
  }
}

async function pollBriefingStatus() {
  stopStatusPolling();
  try {
    const data = await fetchBriefStatus();
    updateCardFromStatus(data);
    if (isRunningState(data?.state)) {
      state.statusTimer = window.setTimeout(pollBriefingStatus, STATUS_POLL_MS);
      return;
    }
    stopStatusPolling();
    state.running = false;
    if (String(data?.state || '').toLowerCase() === 'done') {
      await Promise.all([loadLatestBrief({ open: true }), refreshWatchlistStrip()]);
      return;
    }
    updateCardFromLatest();
  } catch (err) {
    state.running = false;
    stopStatusPolling();
    setText(refs.state, 'STATUS UNAVAILABLE');
    setText(refs.counts, err.message || 'BRIEF STATUS ERROR');
  }
}

async function runBriefing() {
  // Rate limit (operator 2026-07-07): local-model runs must not multiclick —
  // one in-flight run, and a cooldown between click-triggered starts.
  const now = Date.now();
  if (state.running || now - state.lastRunClickAt < RUN_CLICK_COOLDOWN_MS) return;
  state.lastRunClickAt = now;
  state.running = true;
  refs.card?.setAttribute('aria-busy', 'true');
  setText(refs.state, 'STARTING');
  setText(refs.counts, 'RUN REQUESTED');
  try {
    const response = await postBriefRun();
    if (!response.ok && response.status !== 409) {
      throw new Error(`HTTP ${response.status}`);
    }
    await pollBriefingStatus();
  } catch (err) {
    if (err?.status === 409) {
      await pollBriefingStatus();
      return;
    }
    state.running = false;
    stopStatusPolling();
    setText(refs.state, 'RUN FAILED');
    setText(refs.counts, err.message || 'UNABLE TO START');
  } finally {
    refs.card?.removeAttribute('aria-busy');
  }
}

async function checkActiveRun() {
  try {
    const data = await fetchBriefStatus();
    if (isRunningState(data?.state)) {
      updateCardFromStatus(data);
      stopStatusPolling();
      state.statusTimer = window.setTimeout(pollBriefingStatus, STATUS_POLL_MS);
    }
  } catch (_) {}
}

async function refreshBrief() {
  await Promise.all([loadLatestBrief(), refreshWatchlistStrip()]);
  await checkActiveRun();
}

function isBriefDockOpen() {
  return Boolean(refs.dock && !refs.dock.hidden);
}

function openBriefDock() {
  if (!refs.dock) return;
  refs.dock.hidden = false;
  refs.dock.classList.add('is-open');
  refreshWatchlistStrip();
}

function closeBriefDock() {
  if (!refs.dock) return;
  refs.dock.classList.remove('is-open');
  refs.dock.hidden = true;
}

function onCardClick(event) {
  if (event.target === refs.refresh || event.target?.closest?.('[data-brief-action="run"]')) {
    event.preventDefault();
    runBriefing();
    return;
  }
  if (state.running) {
    openBriefDock();
    return;
  }
  if (state.hasBrief) {
    openBriefDock();
    return;
  }
  runBriefing();
}

function startAgeRefresh() {
  if (state.ageTimer) return;
  state.ageTimer = window.setInterval(updateCardFromLatest, AGE_REFRESH_MS);
}

window.sntnlBriefDock = {
  open: openBriefDock,
  close: closeBriefDock,
  isOpen: () => isBriefDockOpen(),
  refresh: refreshBrief
};

// At-a-glance watchlist management (operator 2026-07-07): EDIT toggles an
// add-symbol input and turns strip chips into one-click removals. Adds are
// probed against the quotes provider before the list is saved.
const WATCH_SYMBOL_RE = /^[A-Za-z0-9.^=:-]{1,20}$/;

function setWatchEditing(on) {
  state.watchEditing = Boolean(on);
  if (refs.watchInput) {
    refs.watchInput.hidden = !state.watchEditing;
    if (state.watchEditing) refs.watchInput.focus();
    else refs.watchInput.value = '';
  }
  if (refs.watchEdit) refs.watchEdit.textContent = state.watchEditing ? 'DONE' : 'EDIT';
  refs.dock?.classList.toggle('is-watch-editing', state.watchEditing);
}

function watchNotice(message) {
  if (!refs.watchInput) return;
  refs.watchInput.value = '';
  const previous = refs.watchInput.placeholder;
  refs.watchInput.placeholder = message;
  window.setTimeout(() => { refs.watchInput.placeholder = previous; }, 2200);
}

async function saveWatchlist(symbols) {
  const response = await fetch(WATCHLIST_URL, {
    method: 'PUT',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ symbols })
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  await refreshWatchlistStrip();
}

async function addWatchSymbol(raw) {
  const symbol = String(raw || '').trim().toUpperCase();
  if (!symbol) return;
  if (!WATCH_SYMBOL_RE.test(symbol)) {
    watchNotice('INVALID SYMBOL');
    return;
  }
  if (state.watchlist.some((existing) => String(existing).toUpperCase() === symbol)) {
    watchNotice('ALREADY LISTED');
    return;
  }
  try {
    const probe = await fetchJson(quotesUrlForSymbols([symbol]));
    const quote = Array.isArray(probe.quotes) ? probe.quotes[0] : null;
    if (!quote || quote.error) {
      watchNotice('SYMBOL NOT FOUND');
      return;
    }
    await saveWatchlist([...state.watchlist, symbol]);
  } catch (_) {
    watchNotice('ADD FAILED');
  }
}

async function removeWatchSymbol(symbol) {
  try {
    await saveWatchlist(state.watchlist.filter(
      (existing) => String(existing).toUpperCase() !== String(symbol).toUpperCase()
    ));
  } catch (_) {
    watchNotice('REMOVE FAILED');
  }
}

function initBrief() {
  if (!refs.card) return;
  refs.card.addEventListener('click', onCardClick);
  refs.close?.addEventListener('click', closeBriefDock);
  refs.watchEdit?.addEventListener('click', () => setWatchEditing(!state.watchEditing));
  refs.watchInput?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      addWatchSymbol(refs.watchInput.value);
    } else if (event.key === 'Escape') {
      setWatchEditing(false);
    }
  });
  updateCardFromLatest();
  refreshBrief();
  startAgeRefresh();
  window.addEventListener('beforeunload', stopStatusPolling);
}

initBrief();
