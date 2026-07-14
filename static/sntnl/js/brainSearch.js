// Second Brain search (arc chunk B2): the brain rail's search box queries
// the unified B1 endpoint and renders results as the same trail rows the
// vault renders — kind chip, short title, deep link. Empty query or Escape
// hands the list back to wire.js's live trail. textContent only.

import { renderVaultTrail } from './wire.js';

const SEARCH_URL = '/api/sntnl/brain/search';
const DEBOUNCE_MS = 250;
const KIND_CHIPS = { note: 'NOTE', memory: 'MEM', document: 'DOC', session: 'CHAT', vault: 'VAULT' };

const refs = {
  input: document.getElementById('brain-search'),
  list: document.getElementById('documents-list')
};

let debounceTimer = null;
let activeQuery = '';

function clearList() {
  while (refs.list?.firstChild) refs.list.removeChild(refs.list.firstChild);
}

function renderRows(rows) {
  clearList();
  if (!rows.length) {
    const row = document.createElement('div');
    row.className = 'document-row list-empty';
    const title = document.createElement('span');
    title.textContent = 'NO MATCHES';
    row.append(title);
    refs.list?.appendChild(row);
    return;
  }
  for (const item of rows) {
    const row = document.createElement('a');
    row.className = 'document-row trail-row';
    row.href = item.link || '/notes';
    const kind = document.createElement('span');
    kind.className = 'trail-kind';
    kind.textContent = KIND_CHIPS[item.kind] || 'ITEM';
    const title = document.createElement('span');
    title.textContent = item.title || 'Untitled';
    row.append(kind, title);
    refs.list?.appendChild(row);
  }
}

async function runSearch(query) {
  activeQuery = query;
  try {
    const response = await fetch(`${SEARCH_URL}?q=${encodeURIComponent(query)}`, {
      credentials: 'same-origin'
    });
    if (!response.ok || activeQuery !== query) return false;
    const payload = await response.json();
    if (activeQuery !== query) return false; // stale response — a newer query won
    renderRows(Array.isArray(payload.results) ? payload.results : []);
    return true;
  } catch (_) {
    /* network hiccup: keep whatever is on screen */
    return false;
  }
}

export function runVoiceSearch(query) {
  const clean = String(query || '').trim();
  if (refs.input) refs.input.value = clean;
  window.clearTimeout(debounceTimer);
  debounceTimer = null;
  return runSearch(clean);
}

function restoreTrail() {
  activeQuery = '';
  renderVaultTrail();
}

function onInput() {
  window.clearTimeout(debounceTimer);
  const query = String(refs.input?.value || '').trim();
  if (query.length < 2) {
    debounceTimer = null;
    restoreTrail();
    return;
  }
  debounceTimer = window.setTimeout(() => {
    debounceTimer = null;
    runSearch(query);
  }, DEBOUNCE_MS);
}

function onKeyDown(event) {
  if (event.code !== 'Escape') return;
  event.stopPropagation(); // don't cancel a voice capture from inside the box
  if (refs.input) refs.input.value = '';
  window.clearTimeout(debounceTimer);
  debounceTimer = null;
  restoreTrail();
  refs.input?.blur();
}

if (refs.input && refs.list) {
  refs.input.addEventListener('input', onInput);
  refs.input.addEventListener('keydown', onKeyDown);
}
