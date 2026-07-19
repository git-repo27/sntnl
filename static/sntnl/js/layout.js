const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');

function updateClearAllVisibility() {
  const clearAll = document.getElementById('clear-all');
  const resultCards = document.getElementById('result-cards');
  if (!clearAll || !resultCards) return;
  clearAll.hidden = resultCards.children.length === 0;
}

function initResultCardControls() {
  const clearAll = document.getElementById('clear-all');
  const resultCards = document.getElementById('result-cards');
  if (!clearAll || !resultCards) return;

  clearAll.addEventListener('click', () => {
    resultCards.replaceChildren();
    updateClearAllVisibility();
  });

  resultCards.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const close = target?.closest('.result-card-close');
    if (!close) return;
    close.closest('.result-card')?.remove();
    updateClearAllVisibility();
  });

  const observer = new MutationObserver(updateClearAllVisibility);
  observer.observe(resultCards, { childList: true });
  updateClearAllVisibility();
}

function initTerminalDock() {
  const dock = document.getElementById('term-dock');
  const toggle = document.getElementById('term-dock-toggle');
  if (!dock || !toggle) return;

  toggle.addEventListener('click', () => {
    const isOpen = dock.classList.toggle('is-open');
    toggle.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    const glyph = toggle.querySelector('[aria-hidden="true"]');
    if (glyph) glyph.textContent = isOpen ? '▾' : '▸';
  });
}

function initIntentPulse() {
  const deckGrid = document.getElementById('deck-grid');
  if (!deckGrid) return;

  deckGrid.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const button = target?.closest('.intent-button');
    if (!button || reducedMotionQuery.matches) return;

    button.classList.remove('is-pulsing');
    window.requestAnimationFrame(() => button.classList.add('is-pulsing'));
    window.setTimeout(() => button.classList.remove('is-pulsing'), 460);
  });
}

function initModeToggle() {
  const button = document.getElementById('mode-toggle');
  if (!button) return;

  button.addEventListener('click', () => {
    try {
      localStorage.setItem('sntnl-mode', 'focused');
    } catch (_) { /* still navigate */ }
    window.location.href = '/classic';
  });
}

// Collapsible left-rail categories: the chevron button (or the title next
// to it) folds each section body; collapsed ids persist across reloads.
const RAIL_COLLAPSE_KEY = 'sntnl-rail-collapsed';

function readCollapsedSections() {
  try {
    const raw = JSON.parse(localStorage.getItem(RAIL_COLLAPSE_KEY) || '[]');
    return new Set(Array.isArray(raw) ? raw : []);
  } catch (_) {
    return new Set();
  }
}

function initRailSections() {
  const collapsed = readCollapsedSections();
  const toggles = document.querySelectorAll('.hud-rail-left .section-toggle');
  for (const toggle of toggles) {
    const bodyId = toggle.getAttribute('aria-controls');
    const body = bodyId ? document.getElementById(bodyId) : null;
    if (!body) continue;
    const applyState = (open) => {
      body.hidden = !open;
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) {
        collapsed.delete(bodyId);
      } else {
        collapsed.add(bodyId);
      }
      try {
        localStorage.setItem(RAIL_COLLAPSE_KEY, JSON.stringify([...collapsed]));
      } catch (_) { /* session-only */ }
    };
    if (collapsed.has(bodyId)) {
      body.hidden = true;
      toggle.setAttribute('aria-expanded', 'false');
    }
    const flip = () => applyState(body.hidden);
    toggle.addEventListener('click', flip);
    // The title beside the chevron is a click target too.
    toggle.closest('.section-header')?.querySelector('h2')?.addEventListener('click', flip);
  }
}

// Publish the TRUE viewport height as a CSS variable, corrected for the
// auto-fit body zoom. Firefox resolves vh/dvh inside a zoomed body against
// a viewport that comes up short (scales with screen — read as "the page
// shifted up two squares" with a black band below); measuring reality and
// dividing by the live zoom sidesteps the unit semantics entirely.
function initFitHeight() {
  const apply = () => {
    const zoom = Number.parseFloat(getComputedStyle(document.body).zoom) || 1;
    document.documentElement.style.setProperty(
      '--fit-height',
      `${window.innerHeight / zoom}px`
    );
  };
  window.addEventListener('resize', apply);
  apply();
}

initResultCardControls();
initTerminalDock();
initIntentPulse();
initModeToggle();
initRailSections();
initFitHeight();
