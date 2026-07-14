# Deep-Review Remediation Arc — 2026-07-13

## Goal

Fix everything that matters from the two 2026-07-13 reviews of sntnl
(branch `hud-shell`, clean tree, main == hud-shell):

- **Codex deep code review** — `docs/reviews/2026-07-13-deep-code-review.md`
  (0 P0 / 18 P1 / 14 P2 / 1 P3, all confirmed against code paths)
- **Security + privacy audit** (Opus dev-security agents) —
  `~/ai-workspace/40-Maintenance/2026-07-13-sntnl-security-audit.md`
  (0 P0 / 1 P1 / 2 P2 / 3 P3; evidence in
  `~/ai-workspace/logs/security-evidence/2026-07-13-sntnl/`)

Conductor spot-checked 4 high-impact findings against the code before
planning (sec P1-1 token scope, Codex P1-02 migration drop, P1-03 auth
fail-open, P1-07 duplicate ui_control) — all 4 confirmed. The reviews are
credible.

User-visible outcome: no silent data loss (chats, tasks, endpoints), no
zombie shell/tool processes after Stop, honest voice/UI feedback, a phone
"chat" token that can no longer run shell commands, and a server that
doesn't freeze under routine load.

## Grounded facts (verified this session)

- Repo `~/ai-workspace/10-Projects/sntnl`, branch `hud-shell` == `main`,
  tree clean except untracked `docs/reviews/`. HEAD 369eb7c.
- Gate = full pytest suite; last recorded green 4857 passed / 4 skipped /
  0 failed. Focused-subset runs during the review passed 131 + 138.
- Service runs live as `sntnl.service` on port 7000. Restart only as a
  deliberate ship step, never mid-chunk.
- `mint_token` (`companion/pairing.py:83`) mints `scopes="chat"` owned by
  an admin; the agent tool gate (`src/tool_execution.py:696,702`) keys
  only on `_owner_is_admin(owner)`; `routes/chat_routes.py` contains zero
  `api_token_scopes` references. (sec P1-1 confirmed.)
- `_migrate_model_endpoints` (`core/database.py:802`) drops the table when
  `base_url` is missing. (P1-02 confirmed.)
- `AuthManager._load` (`core/auth.py:121-141`) catches any exception and
  sets `_config = {}` — corrupt auth.json == first-run. (P1-03 confirmed.)
- `agent_loop.py:3713` emits `ui_control` standalone AND embeds `ui_event`
  in `tool_output`; `chat.js:2555` and `chat.js:2602` both call
  `handleUIControl`. (P1-07 confirmed.)
- `deploy/stt-4070/server.py` (P1-10) runs on the 4070 — code fix lands in
  this repo; redeploy to the 4070 is an operator/Mode-B step.
- Doc set: this adopted project keeps its established docs (root
  `ARCHITECTURE.md`/`SECURITY.md`/`THREAT_MODEL.md`, `docs/HANDOFF.md`,
  `docs/TODO.md`); no template scaffold is created for this arc.

## Chunk order rationale

Security first (the one finding with a path to host compromise), then the
data-loss class (migrations, sessions), then behavior correctness (agent
events, voice — includes the root cause of the open streaming-partials
bug), then robustness (async hygiene, shell), then hardening/polish.
Chunks are disjoint by file seam except where noted; execute serially.

## Status (2026-07-13 night)

Chunks 1-7 COMPLETE on hud-shell @ 399f603, each independently gate-verified
(final 5103/4/0), arc QA-swept P0/P1 none — ALL 19 P1s fixed. Chunk 1 local
(534a3ce, parallel session); chunks 2-7 Codex sol/ultra (2c172c6, 3a770ee,
f5072c4, 13bb9f3, 4993443, 399f603) under the operator's 2026-07-13 no-gates
authorization. REMAINING: Chunk 8 (operator-assisted) + arc close (service
restart, live smoke, 4070 STT redeploy). Tracking: docs/TODO.md + HANDOFF.md.

## Chunks

### Chunk 1: Token scope + auth fail-closed (SECURITY) — ✅ COMPLETE 2026-07-13
Gate 4977/4/0, QA-swept (P0/P1: none). Implemented locally (Claude), TDD.
New scopes: `shell` (full agent capability, deliberate mint) + `speech`
(server STT/TTS). `restricted_token` threads chat_stream → agent loop →
execution gates. Corrupt auth.json locks setup AND all auth.json writes.
New `src/media_security.py`. All acceptance criteria below met; tests in
tests/test_scoped_token_tool_gate.py, test_speech_route_authz.py,
test_auth_fail_closed.py, test_generated_image_fail_closed.py,
test_totp_failclosed.py.

Findings: **sec P1-1**, **Codex P1-13**, **Codex P1-03**, **sec P2-2**, **sec P3-2**

- Thread token scope into tool gating: a bearer token whose scopes lack an
  explicit `admin`/`shell` scope is treated as non-admin for tool decisions
  (`can_use_bash=False`, `_ADMIN_TOOLS` blocked) regardless of owner admin
  status. Seam: `routes/chat_routes.py` (owner/privileges resolution),
  `src/tool_execution.py` / `src/tool_security.py` (gate), pass an
  effective-privilege object rather than a bare owner string.
  - AC: with a companion "chat" token, `mode=agent` chat cannot execute
    `bash`/`python`/`write_file`; cookie-authenticated admin sessions are
    unchanged. Regression test for both.
- Speech routes scope/authz (P1-13): STT transcribe/VAD + TTS synthesize
  require an appropriate scope (or reject bearer tokens); TTS cache clear
  requires admin.
  - AC: a chat-scoped token gets 403 on those routes; test added.
- Auth fail-closed (P1-03): distinguish missing vs corrupt/unreadable
  `auth.json`; corrupt → explicit locked recovery state, `/api/auth/setup`
  NOT exposed.
  - AC: test — truncated auth.json ⇒ setup rejected, error logged.
- Generated-image ownership fail-closed (sec P2-2, `app.py:467-507`):
  exception or unverifiable ownership ⇒ 404.
  - AC: test with a raising ownership lookup returns 404.
- TOTP backup codes (sec P3-2): `token_hex(8)`+, `secrets.compare_digest`.
- Update `THREAT_MODEL.md` gap #4 to state the pre-fix reality and the new
  scope-gating behavior.
- Gate: full pytest green + the new regression tests.

### Chunk 2: Database migrations + CalDAV schema
Findings: **P1-01**, **P1-02**, **P1-15**, **P2-11**

- Rewrite legacy `scheduled_tasks` migration (`core/database.py`): single
  transaction, full current schema copied (incl. `character_id`,
  `max_steps`, `email_results`), child FKs rebuilt, run history preserved.
  - AC: upgrade fixture with legacy schema + task_runs rows keeps all rows;
    `PRAGMA foreign_key_list(task_runs)` targets `scheduled_tasks`.
- `_migrate_model_endpoints`: copy rows mapping `url`→`base_url` instead of
  DROP TABLE.
  - AC: upgrade fixture with 2+ endpoints preserves URLs/keys/flags.
- CalDAV events (P1-15): surrogate PK + unique `(calendar_id, uid)`;
  tombstones and lookups scoped the same way; migration for existing rows.
  - AC: two calendars syncing the same event UID both succeed.
- Import hygiene (P2-11): `core/__init__` side-effect-free; `init_db()`
  called only from app startup lifecycle.
  - AC: `python -c "import core.atomic_io"` opens no database.
- Gate: full pytest green + new upgrade-fixture tests.

### Chunk 3: Session persistence honesty
Findings: **P1-04**, **P1-05**, **P1-16**, **P1-17**, **P2-02**, **P2-12**

- Incognito (P1-04): real transient flag, in-memory-only message path,
  owner-scoped inactivity-lease purge that excludes active sessions; scrub
  legacy `Nobody`/`Incognito` rows once.
  - AC: incognito turn writes zero `chat_messages` rows; a live incognito
    chat survives another user's `/api/sessions` call.
- Sidebar from DB (P1-05): owner-scoped paginated query lists sessions;
  cache only hydrates the selected chat.
  - AC: 101st-oldest chat still listed after restart.
- Auth/session file writes (P1-16 + P2-12): serialize mutate+snapshot+
  write+replace per destination; unique temp names; secure 0600 mode for
  `auth.json`/`sessions.json`.
  - AC: concurrent-login test keeps both sessions; created files are 0600.
- Persistence failure surfacing (P1-17): commit failure propagates to the
  stream (bounded retry, then explicit unsaved marker).
  - AC: forced DB error yields a visible error event, not a silent turn.
- Compact endpoint dedup (P2-02): one handler, tested through the
  assembled app router; the loser deleted.
- Gate: full pytest green + new concurrency/incognito tests.

### Chunk 4: Agent event protocol + cancellation
Findings: **P1-06**, **P1-07**, **P1-08**, **P2-01**, **P2-14**

- Tool-task cancellation (P1-06): child `_tool_task` owned in try/finally,
  cancelled and awaited when the run is cancelled.
  - AC: test — cancel during a slow tool ⇒ tool task is cancelled/awaited.
- `ui_control` dedup (P1-07): one canonical delivery (or stable event ID +
  client-side dedup); email-reply draft no longer duplicates.
- AI UI command drift (P1-08): route AI UI actions through the same
  functions real clicks use; drop unsupported commands; shared name
  contract; failure returns failure (no false success).
- Event whitelist (P2-01): forward `agent_prep`, `tool_progress`,
  `budget_exceeded`; one shared allowlist used by producer, proxy, and a
  contract test.
- Replay/subscriber bounds (P2-14): byte/event caps, bounded subscriber
  queues, coalesce replace-style deltas.
- Gate: full pytest green + an event-contract test enumerating the shared
  allowlist.

### Chunk 5: Voice correctness (fixes the open streaming-partials bug)
Findings: **P1-10**, **P1-09**, **P2-07**, **P2-13**

- 4070 STT worker (P1-10, `deploy/stt-4070/server.py`): inference off the
  event loop, stale-partial coalescing/cancellation, final-frame priority,
  no full-buffer reprocess per partial. Repo-side fix + unit test with a
  fake slow model; **redeploy to 4070 = operator step at arc close**.
  - AC: simulated long utterance — final result returned within watchdog
    budget; partial jobs coalesced.
- Browser-provider drift (P1-09): separate browser-capable vs
  server-capable flags in STT/TTS stats; HUD/shared core either implements
  Web Speech or shows the provider unavailable; server-only routes reject
  browser mode with a clear 503.
  - AC: selecting Browser STT/TTS in the HUD no longer produces 500s.
- TTS caches (P2-07): capped LRU/TTL server-side; client key includes
  provider/voice/speed + strong digest; evicted blob URLs revoked.
- Voice ack honesty (P2-13): commands await `{ok,...}` and speak failure
  on non-OK.
- Gate: full pytest green; live voice acceptance is deferred to the arc
  close on-device pass.

### Chunk 6: Async hygiene + shell/terminal robustness
Findings: **P1-11**, **P1-12**, **P1-18**, **P2-03**, **P2-04**

- Event-loop blocking (P1-11): offload bcrypt token check, speech
  inference, `nvidia-smi`, briefing fetch/extract via `asyncio.to_thread`
  or async clients; explicit timeouts everywhere.
  - AC: targeted test asserts token verification does not block the loop
    (e.g., concurrent request completes during a slow hash).
- Shell process trees (P1-12): every non-detached command in its own
  process group; timeout/disconnect/cancellation kill the group in
  `finally` incl. `CancelledError`; always reap.
  - AC: test — cancelled stream leaves no orphan descendant.
- PTY writes (P1-18): write-all loop handling partial writes + `EAGAIN`
  wait-for-writable; bounded input queue.
- Output bounds (P2-03): byte caps while draining, bounded queues with
  backpressure, incremental tmux log tailing by offset.
- Dead ShellService (P2-04): consolidate to one implementation; routes and
  tests call it; the duplicate deleted.
- Gate: full pytest green + no-orphan and bounded-buffer tests.

### Chunk 7: Service + frontend hardening (P2/P3 sweep)
Findings: **P1-14**, **P3-01**, **P2-05**, **P2-06**, **P2-08**, **P2-09**, **P2-10**, **sec P3-1**

- Briefing SSRF (P1-14): reuse the existing pinned-transport pattern
  (`_PinnedBackend`) — resolve + reject non-public addresses, validate
  every redirect hop, connect to the pinned address. (Kept in this chunk
  because briefing egress is feed-config-driven, not attacker-reachable
  without admin config access — lower urgency than Chunk 1.)
  - AC: test — redirect to `http://127.0.0.1:7000` is refused.
- URL sanitizer (P3-01): proper percent-encoding; `)` handled separately.
- Market: owner-scoped watchlist w/ legacy migration (P2-05); capped
  TTL/LRU quote cache + lock cleanup (P2-06).
- Frontend: SW served/registered for root scope with cache writes tied to
  `event.waitUntil()` (P2-08); modal close funnels through one cleanup
  primitive (P2-09); pointer capture + shared finish/cancel handler for
  tile drags (P2-10).
- Scrub concrete `100.x` literal(s) in static JS to placeholder form
  (sec P3-1; see `egress.txt` evidence for locations).
- Gate: full pytest green.

### Chunk 8: Dependency pinning (operator-assisted)
Findings: **sec P2-1**

- Produce hash-pinned requirements (`pip-compile --generate-hashes` in the
  project venv) + `--require-hashes` install path documented in
  `docs/setup.md`; keep optional-deps pins consistent.
- Needs network access to resolve PyPI — run locally (not Codex), with
  operator go. Verify the app still imports/starts from a fresh venv
  install on the ThinkPad before shipping.
- Gate: fresh-venv install + full pytest green.

### Arc close (after all chunks)
- Full gate, QA sweep (running-qa-sweep), service restart + live smoke of:
  phone-token agent block, incognito, Stop-kills-tool, voice partials
  (post-4070 redeploy), HUD voice providers.
- Doc sync: HANDOFF.md, TODO.md, ARCHITECTURE.md/THREAT_MODEL.md deltas,
  memory.

## Decisions (operator, 2026-07-13)

1. **Execution engine:** Chunk 1 local (Claude); Chunks 2–7 Codex headless
   (sol, pinned max), one chunk per run, per-run spend approval; Chunk 8
   local with operator.
2. **Scope:** all 8 chunks, checkpoint after Chunk 6 (all P1s done there).
3. **Multi-user findings** (P1-05, P2-05, P1-15): fix as planned
   (upstream-quality posture; P1-05 bites a single user at 100+ chats).
4. **Incognito legacy scrub:** approved — purge previously-persisted
   incognito rows in Chunk 3.

## Deferred (explicitly out of scope)

- The operator-side WebSocket-upgrade black hole (environmental, not app
  code — P1-10 is the *code* root cause of the partials symptom; the
  network hop issue stays an infra item).
- Exhaustive route-authz sweep of all ~200 handlers and line-by-line MCP
  server audit (audit's UNVERIFIED #2/#3) — candidates for a future
  targeted audit, not this arc.
- Upstream-facing PRs to Odysseus — decide after the arc lands locally.
- Template doc scaffold (BLUEPRINT/TOOLCHAIN/QA-checklist files) — the
  adopted doc set covers these roles; revisit only if the project grows.
