# Market + Briefing arc — 2026-07-07

## Goal

The operator's RSS Intelligence Briefing (standalone v11 script, previously
summarized by gemma-e4b on a 16GB CPU box) becomes a first-class sntnl
feature: hardened pipeline ported into the app, article qualification that
stops keyword false positives (qwen relevance gate on the 4070), two-stage
summaries that are actually good, a proper Market tab in the classic UI
(ticker watchlist, selectable stocks, at-a-glance finance metrics, charts),
and a HUD presence — the perpetually-STANDBY MARKET metric card becomes a
MARKET BRIEF button whose output renders in a glass dock panel. One brief,
one button, one voice command.

## Grounded facts (verified at HEAD e0c8f43)

- Source material: `10-Projects/Rss-Briefing /Old Briefing Scripts/briefing (v11).py`
  (998 lines; note the trailing space in the dir name). Hardened: SSRF
  allowlist + private-IP block, XML-delimited prompts w/ injection scrubbing,
  0600 sqlite, FTS5, output-dir confinement, timeouts. Weaknesses to fix:
  `apply_tags`/`check_watchlists` use bare substring matching (false
  positives); one mega-prompt (~N×2000 chars → 1000-1200 words) — was run on
  a small CPU model.
- Market backend already in-tree (sntnl-mkt/chart merges): `services/market/`
  (providers.py = account-free Yahoo chart API w/ cache; watchlist.py;
  daily_brief.py = deterministic quotes brief; terminal_chart.py) and
  `routes/market_routes.py` (GET/PUT /api/market/watchlist, GET /quotes —
  fetches per watchlist symbol, GET /chart/{symbol}[, /terminal]).
- Existing brief seam: POST /api/sntnl/brief/run → build_daily_brief() +
  publish_brief(user, content) → Second Brain note. Voice command
  'market brief' posts there (voiceCommands.js BRIEF_URL).
- LLM seam: routes/sntnl_hud_routes.py converse shows the pattern —
  _owned_enabled_endpoint / first enabled 127.0.0.1:170xx endpoint,
  _resolve_endpoint_runtime → llm_call_async(chat_url, model, messages).
  qwen2.5:7b-instruct live on the 4070 through tunnel 17012 (warm 0.4-0.7s).
  Doctrine: local-first, NO silent cloud fallback.
- HUD: static/sntnl/sntnl.html `#vital-market` metric-card (STANDBY) driven
  by static/sntnl/js/vitals.js polling /api/market/quotes. Transcript dock =
  the glass-dock pattern to copy. Voice `say` commands + dictation shipped
  tonight (d9b439a, e0c8f43).
- Data dir: ODYSSEUS_DATA_DIR (`data/` default); models.lock.json precedent
  for operator-visible JSON state; contract tests pin JS structure
  (tests/test_sntnl_voice_commands_contract.py style).

## Decisions taken (operator, 2026-07-07)

1. Feeds config: fresh market-focused default, operator-editable; no old-DB
   migration.
2. Deterministic quotes brief folds in as the lead section of the new brief
   (exact numbers stay non-LLM); one brief pipeline behind button + voice.
3. HUD output: glass dock panel + Second Brain note.
4. Market surface grows finance-app basics: ticker watchlist management,
   selectable stocks, at-a-glance metrics (indices/movers), charts.
5. Summaries/relevance run strictly on the local 170xx endpoint (qwen).

## Chunks

### Chunk 1: briefing service + quality engine (server) — ✅ DONE @ 3274524
Gate 4871/4/0. LIVE RUN VERIFIED (rig): 237 fetched → 13 past the gate →
7 categories → note published in 3m23s, article-ID citations throughout.
Seed = operator's tuned categories, 28 live-verified feeds (7/17 old were
dead). Codex + Claude seed swap.

- `services/briefing/`: port v11's fetch/extract/store pipeline (keep every
  hardening measure; sqlite at DATA_DIR/briefing.db 0600; feeds config
  seeded to DATA_DIR/briefing-feeds.json on first run — categories markets/
  macro/geopolitics/tech w/ reputable default feeds, per-category keywords).
- Qualification v2: word-boundary keyword prefilter (no substring hits) →
  qwen relevance gate: batched JSON scoring (article id → 0-10 relevance to
  category intent) via the converse endpoint-resolution seam; threshold
  configurable (default 6); scores stored.
- Summaries v2: map-reduce. Map: per-article ≤3-sentence compression
  (XML-delimited, injection-scrubbed, parallel-limited). Reduce: category
  synthesis (KEY NARRATIVE / CRITICAL DEVELOPMENTS w/ dates / SECOND-ORDER
  EFFECTS / WATCH LIST), grounded-claims-only instruction. Brief document =
  deterministic market section (build_daily_brief) + category sections.
- `routes/briefing_routes.py`: POST /api/briefing/run (async job, one at a
  time), GET /api/briefing/status, GET /api/briefing/latest, GET /list,
  GET/PUT /api/briefing/config (validated). /api/sntnl/brief/run delegates
  to the new pipeline (voice command untouched client-side).
- Tests: config seed/validation, SSRF + injection scrub regressions ported
  from v11's mitigations, qualification word-boundary + gate threshold
  (LLM mocked), map-reduce prompt construction, route auth + single-run.
- Gate: full pytest green.

### Chunk 2: Market tab (classic UI) — ✅ DONE @ b79caab
Gate 4877/4/0. Glance row, watchlist mgr (provider-probed adds), canvas
chart, briefing panel + config editor; quotes symbols= param.

- New top-level tab "Market": watchlist manager (add/remove, validates
  symbol via provider fetch), quotes grid (price/delta/sparkline, existing
  /api/market/quotes), symbol detail w/ chart (/api/market/chart/{symbol}),
  at-a-glance metrics row (SPY QQQ DIA ^VIX ^TNX BTC-USD defaults,
  provider-driven), Briefing section: latest brief rendered, RUN button,
  feeds-config editor (PUT /api/briefing/config).
- Tests: route contract pins for any new endpoints; JS contract pins.
- Gate: full pytest green.

### Chunk 3: HUD surfaces — ✅ DONE @ 7e1256a (+43d9a34 run-button rate limit)
Gate 4883/4/0, all surfaces harness-screenshot verified. Polish fixes:
colon-form symbols (KRAKEN:XBTUSD) un-blanked the watchlist strip;
**bold**/_em_ as DOM nodes.

- `#vital-market` card → MARKET BRIEF card: last-run age + status, click =
  run + open dock; vitals.js quote-polling for the card retired.
- Brief dock: glass panel (transcript-dock pattern) rendering latest brief;
  compact watchlist strip w/ deltas in dock header.
- **Terminal chart pane (operator 2026-07-07):** the terminal dock grows a
  second, dedicated MARKET pane (tab/section beside the shell — the shell
  stays interactive while you watch): renders GET
  /api/market/chart/{symbol}/terminal (Unicode chart, render_chart in
  services/market/terminal_chart.py), symbol switcher fed by the watchlist,
  auto-refresh ~45s while visible. Opened by a per-symbol "chart →
  terminal" button on the brief dock's watchlist strip and the MARKET
  BRIEF card. (Classic modal keeps its own canvas chart — the terminal
  pane is a HUD feature; /classic is a separate page.)
- Voice 'market brief' → runs new pipeline, ack spoken; brief dock opens.
- Claude polish pass after Codex structure (UI-work rule).
- Gate: full pytest + harness screenshot pass.

### Chunk 4: arc close — ✅ DONE @ b3dbccc + docs
QA sweep: P0 none, P1 none open (symbol regex + invented-dates found and
fixed in-arc: reduce prompt now carries published= attrs, cite-only-these
instruction; store verified all-fresh — the leak was model-invented dates,
NOT the lookback filter). P2 logged: threshold 6 strictness (operator
knob), confirm dated bullets on next real run, QA checklist file still
missing, 56KB brief length cosmetic. Skipped (explicit): full-line reads
of store/extractor/market.js beyond greps+contract tests; no fresh live
run post-date-fix (next operator run verifies).

- QA sweep over combined diff; docs sync (TODO/HANDOFF/plan; ARCHITECTURE
  briefing+market section); memory update.

## Deferred (explicit)

- Old article-DB migration (operator: fresh start).
- Scheduled/cron briefing runs (v11 schedule windows) — on-demand first;
  wire task_scheduler later once run cost is felt.
- Non-market briefing categories from v11 (trump/politics etc.) — config
  supports adding them; defaults stay market-focused.
- Push/notification on critical watchlist hits.
