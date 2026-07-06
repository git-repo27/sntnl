// Command Deck: turns the six intent tiles into real agent runs and surfaces
// their results as floating cards around the core. Backend contract:
//   GET  /api/sntnl/intents                 -> { intents: [{ id, label, task_id, last_run }] }
//   POST /api/sntnl/intents/{id}/run        -> { task_id, status }
//   SSE  "intent" events (via state.js)     -> { intent_id, phase, task_id, summary? }
// Core visual + AI Wire + deck-status counts are owned by wire.js; we reuse its
// exported helpers rather than re-implementing them.

import { subscribe } from './state.js';
import { addAiWire, setIntentRunCounts, triggerCoreCompletion } from './wire.js';

const INTENTS_URL = '/api/sntnl/intents';
const ACTIVE_PHASES = new Set(['queued', 'running']);

const refs = {
  grid: document.getElementById('deck-grid'),
  resultCards: document.getElementById('result-cards'),
  cardTemplate: document.getElementById('result-card-template'),
  clearAll: document.getElementById('clear-all')
};

// intent id -> its button; intent id -> current phase.
const buttons = new Map();
const phases = new Map();
// Guards a double-click while a request is mid-flight (before the SSE phase lands).
const pending = new Set();

function recount() {
  let active = 0;
  let queued = 0;
  for (const phase of phases.values()) {
    if (phase === 'running') active += 1;
    else if (phase === 'queued') queued += 1;
  }
  // In-flight POSTs that haven't produced a phase yet still read as active.
  for (const id of pending) {
    if (!phases.has(id)) active += 1;
  }
  setIntentRunCounts({ active, queued });
}

function setButtonBusy(button, busy) {
  if (!button) return;
  button.classList.toggle('is-running', busy);
  button.disabled = busy;
  button.setAttribute('aria-busy', busy ? 'true' : 'false');
}

function labelFor(intentId) {
  const button = buttons.get(intentId);
  return button ? button.dataset.intentLabel || button.textContent.trim() : intentId;
}

function updateClearAll() {
  if (!refs.clearAll || !refs.resultCards) return;
  const count = refs.resultCards.childElementCount;
  refs.clearAll.hidden = count === 0;
  refs.clearAll.textContent = count > 0 ? `CLEAR ALL ×${count}` : 'CLEAR ALL';
}

function addResultCard(intentId, summary, { error = false } = {}) {
  if (!refs.cardTemplate || !refs.resultCards) return;
  const fragment = refs.cardTemplate.content.cloneNode(true);
  const card = fragment.querySelector('.result-card');
  const title = fragment.querySelector('.result-card-copy h3');
  const body = fragment.querySelector('.result-card-copy p');
  const close = fragment.querySelector('.result-card-close');

  if (card && error) card.classList.add('is-error');
  if (title) title.textContent = labelFor(intentId);
  if (body) {
    const text = (summary || '').trim();
    body.textContent = text
      ? (text.length > 120 ? `${text.slice(0, 120).trimEnd()}…` : text)
      : (error ? 'Run failed. Check task history.' : 'Completed with no summary.');
  }
  if (close && card) {
    close.addEventListener('click', () => {
      card.remove();
      updateClearAll();
    });
  }
  refs.resultCards.prepend(fragment);
  updateClearAll();
}

async function runIntent(intentId) {
  const button = buttons.get(intentId);
  const phase = phases.get(intentId);
  if (pending.has(intentId) || ACTIVE_PHASES.has(phase)) return; // already going

  pending.add(intentId);
  setButtonBusy(button, true);
  recount();

  try {
    const response = await fetch(`${INTENTS_URL}/${encodeURIComponent(intentId)}/run`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { Accept: 'application/json' }
    });
    if (!response.ok) {
      throw new Error(`intent run failed: ${response.status}`);
    }
    const data = await response.json().catch(() => ({}));
    // Seed a phase from the POST response so counts stay honest until SSE catches up.
    phases.set(intentId, ACTIVE_PHASES.has(data.status) ? data.status : 'running');
  } catch (error) {
    console.error('[sntnl] intent run failed', error);
    phases.delete(intentId);
    setButtonBusy(button, false);
    addResultCard(intentId, 'Could not start this intent.', { error: true });
  } finally {
    pending.delete(intentId);
    recount();
  }
}

function onIntentEvent(event) {
  if (!event || !event.intent_id) return;
  const { intent_id: intentId, phase, summary } = event;
  const button = buttons.get(intentId);
  const previous = phases.get(intentId);

  if (ACTIVE_PHASES.has(phase)) {
    phases.set(intentId, phase);
    setButtonBusy(button, true);
  } else if (phase === 'done' || phase === 'error') {
    phases.delete(intentId);
    setButtonBusy(button, false);
    // Only surface a card on the transition into a terminal phase, so a
    // reconnect snapshot doesn't spam duplicates for already-finished runs.
    if (ACTIVE_PHASES.has(previous) || pending.has(intentId)) {
      addResultCard(intentId, summary, { error: phase === 'error' });
      addAiWire(`${labelFor(intentId)} ${phase === 'error' ? 'failed' : 'ready'}`, new Date().toISOString());
      if (phase === 'done') triggerCoreCompletion();
    }
  }
  recount();
}

async function hydrate() {
  try {
    const response = await fetch(INTENTS_URL, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' }
    });
    if (!response.ok) return;
    const data = await response.json();
    for (const intent of data.intents || []) {
      const phase = intent.last_run && intent.last_run.phase;
      if (ACTIVE_PHASES.has(phase)) {
        phases.set(intent.id, phase);
        setButtonBusy(buttons.get(intent.id), true);
      }
    }
    recount();
  } catch (error) {
    console.error('[sntnl] intent hydrate failed', error);
  }
}

function init() {
  if (!refs.grid) return;
  for (const button of refs.grid.querySelectorAll('.intent-button[data-intent]')) {
    const intentId = button.dataset.intent;
    button.dataset.intentLabel = button.textContent.trim().replace(/^[•·]\s*/, '');
    buttons.set(intentId, button);
    button.addEventListener('click', () => runIntent(intentId));
  }

  if (refs.clearAll && refs.resultCards) {
    refs.clearAll.addEventListener('click', () => {
      refs.resultCards.replaceChildren();
      updateClearAll();
    });
  }

  subscribe('intent', onIntentEvent);
  hydrate();
}

init();
