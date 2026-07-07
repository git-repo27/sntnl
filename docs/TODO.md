# S.N.T.N.L — TODO

Last updated: 2026-07-07 ~11:30 — cookbook hardening chunks 1-3 ALL
shipped (main == hud-shell == 9d7fdf7 + docs), voice streaming fix
shipped, 4070 converse stack installed by operator (ollama 0.31.1 pinned
qwen2.5:7b-instruct, tunnel 17012 live, digest verified 3 ways); next =
arc-close QA sweep + operator jobs-4070 install + endpoint row.

## Classic integration arc (2026-07-07) — COMPLETE

Plan: `docs/superpowers/plans/2026-07-07-sntnl-classic-integration.md`
Chunks A+B (be3dbc9), watchlist EDIT (648288c), resize (3a35108), D
(fe17912), E (7e8f688), C voice-everywhere (257782b), UX minimize+Tools
(5b7b521). QA-swept (P0/P1 none). Cleanup same day: Rss-Briefing archived
(652KB keepers), vault media → _assets/, codex/scratch pruned 319→20.

- [ ] OWNER: one live /classic voice session (hold Space, Ctrl+Space into
      the chat box) = acceptance for the classic voice pill.
- [ ] OWNER: hard-refresh /classic if any tile ever looks empty (stats
      verified complete server+UI 2026-07-07).

## Market + Briefing arc (2026-07-07) — COMPLETE

Plan: `docs/superpowers/plans/2026-07-07-sntnl-market-briefing-arc.md`
All 4 chunks shipped (3274524, b79caab, 7e1256a, b3dbccc, 43d9a34);
QA-swept; service live. Also shipped same morning: terminal ANSI-dark +
glass bg (a588abf), hardcoded self-intro say-command (d9b439a), dictate
into any editable (e0c8f43).

- [ ] Read the next real MARKET BRIEF run: bullets must cite true
      published dates (post-fix verification) and judge threshold 6
      strictness (config knob in the Market tab editor).
- [ ] OWNER: tune feeds/watchlists in the Market tab config editor as
      desired; defaults = your old config, live-verified feeds only.

## Cookbook hardening arc (2026-07-07)

Plan: `docs/superpowers/plans/2026-07-07-sntnl-model-cookbook-hardening.md`

- [x] Chunk 1 — digest pins + tensor-safe policy — d71d1aa, gate 4819/4/0
- [x] Chunk 2 — podman-first container runtime — 0e6699b, gate 4837/4/0
- [x] Chunk 3 — 4070 target via tunnel job runner + pin-before-pull —
      9d7fdf7, gate 4857/4/0. Ollama pinning is now resolve-BEFORE-pull
      (no TOFU); `name@sha256:` pull syntax verified BROKEN on real
      ollama 0.31.1 and replaced with manifest-hash verification.
- [ ] OWNER: install deploy/jobs-4070 on the 4070 (Mode B; install.sh
      prints the token scp recipe) — until then the 4070 download target
      shows unavailable in the cookbook.
- [ ] QA sweep over the combined hardening diff (chunks 1-3) at arc close.
- [ ] Standard doc set completion: BLUEPRINT.md / TOOLCHAIN.md /
      QA-SWEEP-CHECKLIST.md don't exist yet for this project (TODO+HANDOFF
      created 2026-07-07); backfill them from real state at the arc-close
      docs pass, not as filler.

## Voice latency arc — remaining

- [x] Streaming partials "silently fail" — root-caused (operator-side hop
      black-holes the WS upgrade; app code verified healthy end-to-end) +
      1.5s connect watchdog fix — 8c243d9, gate 4820/4/0.
- [x] OWNER: 4070 converse step — DONE 2026-07-07 (George live; verified
      drop-in `-R 17012:127.0.0.1:11434` + ThinkPad Model-Endpoint row
      `http://127.0.0.1:17012` ("4070 LOCAL") → converse loop live.
- [ ] OWNER: next voice use in your own Firefox — check the browser console
      for `[voice] streaming unavailable...` / `window.sntnlVoiceStream`;
      that names the hop that breaks streaming on your setup (harness
      Firefox streams partials live, so the app is fine).
- [ ] ARCHITECTURE.md voice section refresh (deferred from the voice arc).
- [ ] 10 anthropic-subscription review follow-ups (pre-existing, from
      [[project-sntnl-resume]] merge-as-was).
