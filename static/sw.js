// static/sw.js — Odysseus PWA Service Worker
// Strategy:
//   - HTML (navigation): stale-while-revalidate. Instant open from cache,
//     background refresh so the next open has latest HTML.
//   - JS/CSS (/static/*.js|.css): network-first, cache fallback for offline.
//     (So code/style edits show up on a normal reload, no manual cache clear.)
//   - Other static assets (images/fonts/libs): cache-first with bg refresh.
//   - API / non-GET: never cached.
// Bump CACHE_NAME whenever the precache list or SW logic changes.
const CACHE_NAME = 'odysseus-v338';

// Core shell precached on install so repeat opens are instant without any
// network wait. Keep this list in sync with both app shells and their module,
// stylesheet, font, manifest, and icon dependency closures.
const PRECACHE = [
  '/',
  // Active S.N.T.N.L HUD shell. The first page load happens before this worker
  // controls the client, so explicitly cache its dependency graph on install.
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/icon-maskable-512.png',
  '/static/fonts/FiraCode-Regular.woff2',
  '/static/fonts/FiraCode-SemiBold.woff2',
  '/static/lib/xterm/xterm.css',
  '/static/lib/xterm/xterm.mjs',
  '/static/lib/xterm/addon-fit.mjs',
  '/static/lib/codemirror/codemirror.css',
  '/static/lib/codemirror/codemirror.js',
  '/static/lib/codemirror/mode/python/python.js',
  '/static/lib/codemirror/mode/javascript/javascript.js',
  '/static/lib/codemirror/mode/markdown/markdown.js',
  '/static/lib/codemirror/mode/shell/shell.js',
  '/static/lib/codemirror/mode/xml/xml.js',
  '/static/lib/codemirror/mode/css/css.js',
  '/static/lib/codemirror/mode/htmlmixed/htmlmixed.js',
  '/static/lib/codemirror/mode/clike/clike.js',
  '/static/lib/codemirror/mode/yaml/yaml.js',
  '/static/lib/codemirror/addon/edit/matchbrackets.js',
  '/static/lib/codemirror/addon/selection/active-line.js',
  '/static/sntnl/sntnl.css',
  '/static/sntnl/js/ansiDom.js',
  '/static/sntnl/js/audioReactive.js',
  '/static/sntnl/js/brainSearch.js',
  '/static/sntnl/js/brief.js',
  '/static/sntnl/js/clock.js',
  '/static/sntnl/js/code.js',
  '/static/sntnl/js/core.js',
  '/static/sntnl/js/core2d.js',
  '/static/sntnl/js/deck.js',
  '/static/sntnl/js/layout.js',
  '/static/sntnl/js/state.js',
  '/static/sntnl/js/system.js',
  '/static/sntnl/js/term.js',
  '/static/sntnl/js/theme.js',
  '/static/sntnl/js/vitals.js',
  '/static/sntnl/js/voice.js',
  '/static/sntnl/js/voiceCommands.js',
  '/static/sntnl/js/voiceSettings.js',
  '/static/sntnl/js/wire.js',
  // Classic workspace shell.
  '/static/style.css',
  '/static/app.js',
  '/static/js/storage.js',
  '/static/js/ui.js',
  '/static/js/markdown.js',
  '/static/js/dragSort.js',
  '/static/js/sessions.js',
  '/static/js/memory.js',
  '/static/js/skills.js',
  '/static/js/tourHints.js',
  '/static/js/fileHandler.js',
  '/static/js/voiceRecorder.js',
  '/static/js/models.js',
  '/static/js/rag.js',
  '/static/js/presets.js',
  '/static/js/search.js',
  '/static/js/spinner.js',
  '/static/js/tts-ai.js',
  '/static/js/document.js',
  '/static/js/gallery.js',
  '/static/js/chatRenderer.js',
  '/static/js/codeRunner.js',
  '/static/js/chatStream.js',
  '/static/js/chat.js',
  '/static/js/cookbook.js',
  '/static/js/search-chat.js',
  '/static/js/compare/index.js',
  '/static/js/theme.js',
  '/static/js/censor.js',
  '/static/js/settings.js',
  '/static/js/admin.js',
  '/static/js/init.js',
  '/static/js/slashCommands.js',
  '/static/js/emailInbox.js',
  '/static/js/emailLibrary/utils.js',
  '/static/js/emailLibrary/signatureFold.js',
  '/static/js/emailLibrary/state.js',
  '/static/js/notes.js',
  '/static/js/tasks.js',
  '/static/js/calendar.js',
  '/static/js/calendar/utils.js',
  '/static/js/calendar/reminders.js',
  '/static/js/group.js',
  '/static/js/keyboard-shortcuts.js',
  '/static/js/sidebar-layout.js',
  '/static/js/section-management.js',
  '/static/lib/highlight.min.js',
];

// Keep every cache write inside a promise owned by waitUntil() or
// respondWith(). A bare write launched from a fetch callback can be
// terminated as soon as the response is returned, leaving a partial cache.
async function _cacheOk(cache, key, response) {
  if (response && response.ok) {
    try { await cache.put(key, response.clone()); } catch (_) {}
  }
  return response;
}

self.addEventListener('install', (e) => {
  e.waitUntil(
    caches.open(CACHE_NAME).then(cache =>
      // addAll is atomic — if any item fails, none are cached. Use individual
      // puts so a single 404 can't block the whole install.
      Promise.all(
        PRECACHE.map(async url => {
          try {
            const res = await fetch(url, { cache: 'reload' });
            await _cacheOk(cache, url, res);
          } catch (_) {}
        })
      )
    )
  );
  self.skipWaiting();
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);

  // Never touch API calls or non-GET.
  if (url.pathname.startsWith('/api/') || e.request.method !== 'GET') return;

  // HTML navigation: stale-while-revalidate the app shell — but ONLY for the
  // SPA root. Other navigations (e.g. a deep-linked /static/*.html page) must
  // go to the network/static handlers below; otherwise every navigation was
  // served the app index, replacing the page the user actually asked for.
  if (e.request.mode === 'navigate' && url.pathname === '/') {
    const cachePromise = caches.open(CACHE_NAME);
    const refreshPromise = cachePromise.then(cache =>
      fetch(e.request).then(res => _cacheOk(cache, '/', res))
    );
    // A cached response returns immediately, so explicitly extend the event
    // until its background refresh (including cache.put) has completed.
    e.waitUntil(refreshPromise.catch(() => undefined));
    e.respondWith(cachePromise.then(cache => cache.match('/')).then(async cached => {
      if (cached) return cached;
      try { return await refreshPromise; }
      catch (_) { return Response.error(); }
    }));
    return;
  }

  // JS/CSS: network-first — always try the network so code/style edits show up
  // on a normal reload; fall back to cache only when offline.
  if (url.pathname.startsWith('/static/') && /\.(js|css)(\?|$)/.test(url.pathname + url.search)) {
    e.respondWith(
      fetch(e.request).then(async res => {
        const cache = await caches.open(CACHE_NAME);
        // This write is awaited by the response promise itself.
        return _cacheOk(cache, e.request, res);
      }).catch(() => caches.match(e.request))
    );
    return;
  }

  // Other static assets (images, fonts, libs): cache-first with background refresh.
  if (url.pathname.startsWith('/static/')) {
    const cachePromise = caches.open(CACHE_NAME);
    const refreshPromise = cachePromise.then(cache =>
      fetch(e.request).then(res => _cacheOk(cache, e.request, res))
    );
    e.waitUntil(refreshPromise.catch(() => undefined));
    e.respondWith(cachePromise.then(cache => cache.match(e.request)).then(async cached => {
      if (cached) return cached;
      try { return await refreshPromise; }
      catch (_) { return Response.error(); }
    }));
    return;
  }
});
