import { openMarket, runBriefing, setMarketChartView } from './market.js';
import cookbookModule from './cookbook.js';
import settingsModule from './settings.js';

const refs = {};
let initialized = false;

function bindRefs() {
  refs.rail = document.getElementById('rail-features');
  refs.modal = document.getElementById('features-modal');
  refs.close = document.getElementById('close-features-modal');
  refs.status = document.getElementById('features-status');
  refs.entries = Array.from(document.querySelectorAll('[data-feature-action]'));
}

function setStatus(message, kind = '') {
  if (!refs.status) return;
  refs.status.textContent = message || '';
  if (kind) refs.status.dataset.state = kind;
  else delete refs.status.dataset.state;
}

function openFeatures() {
  if (!refs.modal) return;
  refs.modal.classList.remove('hidden');
  refs.rail?.classList.add('active');
  setStatus('');
}

function closeFeatures() {
  if (!refs.modal) return;
  refs.modal.classList.add('hidden');
  refs.rail?.classList.remove('active');
}

function toggleFeatures() {
  if (!refs.modal || refs.modal.classList.contains('hidden')) openFeatures();
  else closeFeatures();
}

async function runFeatureAction(action, button) {
  if (action === 'market') {
    openMarket();
    closeFeatures();
    return;
  }
  if (action === 'brief') {
    openMarket();
    button.disabled = true;
    setStatus('Running market brief...');
    try {
      await runBriefing();
      setStatus('Market brief is running in Market.');
    } catch (error) {
      setStatus(error.message || 'Market brief failed to start.', 'error');
    } finally {
      button.disabled = false;
    }
    return;
  }
  if (action === 'cookbook') {
    await cookbookModule.open();
    closeFeatures();
    return;
  }
  if (action === 'voice-settings') {
    settingsModule.open('voice');
    closeFeatures();
    return;
  }
  if (action === 'hud') {
    window.location.assign('/');
    return;
  }
  if (action === 'terminal-charts') {
    openMarket();
    setMarketChartView('terminal');
    closeFeatures();
  }
}

function wireEvents() {
  refs.rail?.addEventListener('click', toggleFeatures);
  // Tools sidebar entry (operator 2026-07-07): same open path as the rail.
  document.getElementById('tool-features-btn')?.addEventListener('click', toggleFeatures);
  refs.close?.addEventListener('click', closeFeatures);
  refs.entries.forEach((entry) => {
    entry.addEventListener('click', () => {
      runFeatureAction(entry.dataset.featureAction, entry).catch((error) => {
        setStatus(error.message || 'Feature action failed.', 'error');
        entry.disabled = false;
      });
    });
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && refs.modal && !refs.modal.classList.contains('hidden')) closeFeatures();
  });
}

function init() {
  if (initialized) return;
  bindRefs();
  if (!refs.modal || !refs.rail) return;
  initialized = true;
  wireEvents();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
else init();
