# S.N.T.N.L — TODO

Last updated: 2026-07-13 — deep-review remediation arc STARTED: Chunk 1
(token scope + auth fail-closed) COMPLETE on hud-shell, gate 4977/4/0,
QA-swept; next = dispatch Chunk 2 (DB migrations + CalDAV) to Codex
(operator go required per run).

## Deep-review remediation arc (2026-07-13) — IN PROGRESS

Plan: `docs/superpowers/plans/2026-07-13-deep-review-remediation.md`
Reviews: `docs/reviews/2026-07-13-deep-code-review.md` (Codex, 18 P1/14 P2)
+ workspace `40-Maintenance/2026-07-13-sntnl-security-audit.md` (1 P1/2 P2/3 P3).

- [x] Chunk 1 — token scope + auth fail-closed — gate 4977/4/0, QA-swept.
      Fixes: sec P1-1 (bearer tokens without new `shell` scope are
      tool-gated non-admin at route + schema + execution layers), Codex
      P1-13 (`speech` scope on STT/TTS inference, cache-clear admin-only),
      Codex P1-03 (corrupt auth.json = locked recovery state, never
      first-run, never overwritten), sec P2-2 (generated-image ownership
      fail-closed via src/media_security.py), sec P3-2 (64-bit TOTP backup
      codes, constant-time compare). THREAT_MODEL gap #4 rewritten.
- [ ] Chunk 2 — DB migrations + CalDAV schema (Codex; P1-01, P1-02, P1-15, P2-11)
- [ ] Chunk 3 — session persistence honesty (Codex; P1-04/05/16/17, P2-02/12;
      incognito legacy-row purge APPROVED by operator 2026-07-13)
- [ ] Chunk 4 — agent events + cancellation (Codex; P1-06/07/08, P2-01/14)
- [ ] Chunk 5 — voice correctness incl. streaming-partials root cause
      (Codex; P1-09/10, P2-07/13); OWNER: 4070 STT redeploy at arc close
- [ ] Chunk 6 — async hygiene + shell robustness (Codex; P1-11/12/18, P2-03/04)
- [ ] CHECKPOINT after Chunk 6 (all P1s done) — reassess 7/8 with operator
- [ ] Chunk 7 — service + frontend hardening sweep (Codex; P1-14 + P2/P3 tail)
- [ ] Chunk 8 — hash-pinned requirements (local, OWNER-assisted, needs network)
- P2 notes from Chunk 1 sweep: only `shell` grants full tool access (a
  hand-edited DB scope "admin" row would be restricted — fail-closed, fine);
  mutating auth routes 500 (not friendly 503) while auth.json is damaged —
  intended lockout, cosmetic.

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
