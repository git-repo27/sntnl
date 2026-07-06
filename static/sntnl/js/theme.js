const STORAGE_KEY = 'sntnl-theme';
const THEMES = new Set(['amber', 'cyan']);
const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');

function normalizeTheme(value) {
  return THEMES.has(value) ? value : 'amber';
}

function savedTheme() {
  try {
    return normalizeTheme(localStorage.getItem(STORAGE_KEY));
  } catch (_) {
    return 'amber';
  }
}

function persistTheme(theme) {
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch (_) {
    return;
  }
}

function updateThemeMeta(theme) {
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute('content', theme === 'cyan' ? '#041012' : '#080704');
  }
}

function applyTheme(theme) {
  const nextTheme = normalizeTheme(theme);
  document.documentElement.dataset.sntnlTheme = nextTheme;
  updateThemeMeta(nextTheme);

  const toggle = document.getElementById('theme-toggle');
  const label = document.getElementById('theme-toggle-label');
  if (!toggle || !label) return;

  const isCyan = nextTheme === 'cyan';
  toggle.setAttribute('aria-pressed', isCyan ? 'true' : 'false');
  toggle.setAttribute('aria-label', isCyan ? 'Switch to amber theme' : 'Switch to cyan theme');
  label.textContent = isCyan ? 'CYAN' : 'AMBER';
}

window.sntnlTheme = {
  apply: (theme) => {
    const nextTheme = normalizeTheme(theme);
    persistTheme(nextTheme);
    applyTheme(nextTheme);
  },
  current: () => normalizeTheme(document.documentElement.dataset.sntnlTheme)
};

function initThemeToggle() {
  const toggle = document.getElementById('theme-toggle');
  if (!toggle) return;

  applyTheme(savedTheme());
  toggle.addEventListener('click', () => {
    const current = normalizeTheme(document.documentElement.dataset.sntnlTheme);
    const next = current === 'cyan' ? 'amber' : 'cyan';
    persistTheme(next);
    applyTheme(next);

    if (!reducedMotionQuery.matches) {
      toggle.classList.remove('is-pulsing');
      window.requestAnimationFrame(() => toggle.classList.add('is-pulsing'));
      window.setTimeout(() => toggle.classList.remove('is-pulsing'), 360);
    }
  });
}

initThemeToggle();
