# Classic (Odysseus) integration — 2026-07-07

## Goal

Everything built today becomes first-class in the classic Odysseus UI, the
way its existing apps are: an easy-access hub for the new features, market
charts that read red/green at a glance (canvas AND terminal-style, classic
AND HUD), and the voice stack (commands, George converse, dictation,
self-intro) working on classic pages — not just the HUD.

## Grounded facts

- Classic surface pattern: icon-rail buttons (#rail-cookbook, #rail-market)
  opening modals; ES modules in static/js/ loaded from static/index.html
  (nonce-injected); style.css.
- GET /api/market/chart/{symbol}/terminal already supports color=true ANSI
  output (services/market/terminal_chart.py — green/red/grid SGR codes);
  the HUD MARKET pane renders it colorless via textContent.
- Canvas chart: static/js/market.js drawChart over /api/market/chart bars.
- Voice stack is HUD-coupled: static/sntnl/js/voice.js (1100 lines; refs
  HUD DOM ids, orb core states) + voiceCommands.js (HUD panel actions) +
  server APIs that are page-agnostic (/api/stt/*, /api/sntnl/converse,
  /api/tts/synthesize, /api/briefing/run). Dictation targeting
  (resolveDictationField/insertIntoEditable) is generic already.
- Voice/STT settings classic tab exists (VOICE tab, voiceSettings).

## Chunks

### Chunk A: market visuals — red/green + terminal charts in classic
- market.js canvas candles/bars colored by direction (close>=open green,
  else red; theme-consistent tones), delta text already toned.
- Classic Market modal chart area gets a CANVAS | TERMINAL toggle; terminal
  view fetches color=true and renders via a small ANSI→DOM converter
  (span.style/class per SGR code, DOM nodes only, unknown codes stripped).
- HUD terminal MARKET pane upgrades to the same colored rendering (shared
  or duplicated converter — HUD has no module sharing with classic; keep
  one converter file per surface if imports are awkward).
- Tests: converter unit-style contract (SGR → class spans, garbage
  stripped, no innerHTML), toggle markup pins.

### Chunk B: features hub on the rail
- One rail entry (#rail-features or extend the existing rail) opening a
  compact launcher modal listing today's features with one-click access:
  Market (opens market modal), Run Market Brief (POST + status), Voice
  settings (opens VOICE tab), Cookbook (opens cookbook modal), plus link
  chips to the HUD (/) surfaces. Mirrors "easy to access apps" feel.
- Tests: markup pins + launcher action contract.

### Chunk C: voice in classic — ✅ DONE @ 257782b(+8aa2d30,a1be097)
Gate 4937/4/0; HUD live-verified on the refactored core (streaming
partials pre-release, sntnlVoiceStream seam intact). voiceCore.js shared
engine + HUD adapter + classic pill/toast/commands (aiTTSManager reused).

- Extract page-agnostic voice core (recorder + stream/POST STT + command
  match + converse + TTS ack + dictation insert) into a shared module
  consumable by classic; classic gets a minimal voice indicator (status
  pill + result toast — no orb), hold-Space + Ctrl+Space semantics
  identical; classic-appropriate command set (open market, run brief,
  search…) + converse + self-intro + dictation into any editable.
- Big chunk; own gate + harness verification.

### Chunk D: uplinks + launcher — ✅ DONE @ fe17912 (operator 2026-07-07)
Gate 4914/4/0, security-reviewed, launcher live-verified (found+started
chromadb; boot-race retry added). sntnl-up symlinked by operator.

- HUD UPLINKS section grows two live subsections:
  - ACTIVE CONTAINERS: rows from the resolved container runtime
    (resolve_container_runtime from chunk-2 hardening; `<runtime> ps`
    --format json or template), each with an × that stops that container
    (POST, admin-gated, container name validated against the ps output —
    never free-form). Confirm-on-click (two-tap: × arms, second tap stops).
  - OPEN PORTS: listening TCP sockets (psutil via the existing monitoring
    service — sntnl-mon collector) with process names; loopback vs
    non-loopback badged (non-loopback highlighted as exposure).
  - New admin-gated routes (list containers / stop container / list ports);
    polling only while the HUD section is expanded.
- One-command launch: `scripts/sntnl-up` — idempotent bring-up: start
  chromadb container if parked (resolved runtime), systemctl --user start
  sntnl.service, wait for /health-ish 302 on the app port, print status
  table (app, chroma, stt tunnel reachable, ollama tunnel reachable), then
  open the HUD (desktop app if installed, else xdg-open the URL). Plus a
  .desktop entry (deploy/sntnl.desktop) invoking it — the app-icon path.
  No sudo anywhere; everything user-scoped.

### Chunk E: system monitor overhaul — ✅ DONE @ 7e8f688 (operator 2026-07-07)
Gate 4931/4/0; kill-surface line-reviewed (snapshot-membership + pid-1/
self guards). 4070 leg dark until jobs bundle install.

- Investigate first: operator reports the SYSTEM vitals card "doesn't seem
  to be working well" — ground what /api/monitoring/snapshot actually
  returns vs what vitals.js shows before redesigning.
- SYSTEM card/panel grows: CPU% + CPU temp | GPU% + GPU temp; TOP 5
  processes by CPU and top 5 by GPU (usage % + temp where the source
  provides it), each row with a fast two-tap × kill (same arming pattern
  as chunk D's containers; pid+name validated against the live snapshot,
  never free-form; user-owned processes only, no sudo).
- HOST dropdown: THINKPAD (local psutil/monitoring service) | 4070. The
  4070 leg extends deploy/jobs-4070 server.py with a token-gated /metrics
  (psutil + nvidia-smi query: gpu util/temp, per-process GPU memory via
  nvidia-smi query-compute-apps) and a validated /kill (pid must appear in
  its own latest snapshot; jobs-server discipline). ThinkPad reaches it
  through the existing tunnel mouth only.
- ThinkPad GPU column degrades gracefully (iGPU: no per-process stats —
  show CPU-only top list + note).
- HUD resize (separate small item, conductor-owned): terminal dock gets a
  drag handle (height persisted, xterm refit, MARKET pane refetches chart
  at the new grid size).

## Decisions taken
- Operator 2026-07-07: all three chunks in scope; red/green bars everywhere.
- Chunk D added same date: containers-with-close + open-ports in UPLINKS,
  and the one-command/app-icon launcher.
- Chunk E added same date: monitor overhaul (cpu/gpu+temps, top-5 lists
  with kill, host dropdown incl. 4070 via jobs-server /metrics).
- Operator will keep feeding tweaks — each lands in this plan before code.

## Deferred
- Voice on /login (no session = no STT anyway).
- Orb/core visuals in classic (HUD identity stays HUD).

## Arc close — 2026-07-07 (same-day additions rolled in)
UX fixes @ 5b7b521: terminal collapse = minimize (END is the only session
kill), Market/Features in the Tools sidebar; ticker-stats report verified
already-complete (probe 8/8 + screenshot). Resize @ 3a35108, watchlist
EDIT @ 648288c, A+B @ be3dbc9. QA sweep: P0 none, P1 none (password-
exclusion candidate raised+withdrawn after full read), P2s: classic voice
pill needs one live operator session as acceptance; features/uplinks at
grep depth. Gate at close: 4939/4/0.
