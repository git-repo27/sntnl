# S.N.T.N.L — HANDOFF

Last updated: 2026-07-21 (frontend deep polish). OPERATOR-DIRECTED
whole-cockpit polish pass: every CODE control driven in the browser
harness + a full static second-audit + termic.dev survey. Shipped (all
static JS/CSS/HTML — live on reload, NO restart needed, gate 5248/4/0):
stale-window guard on the isolated-diff render; launch controls lock
together mid-run; Enter/Space double-dispatch guard; honest caps
everywhere (tools.total per run, "OF N RUNS", "LATEST 6 OF N", ACTIVE
"no recent run" vs orphan); focus rings + hovers on synthetic controls;
DEEPENED SETTINGS GEAR (TYPE/VIEW/LAYOUT incl. RESET LAYOUT + KEYS ref);
expandable worktree-strip list; queue-clear green bar; ↳ last-words on
timeline rows; termic ports (ctrl-click terminal file paths → editor;
amber GATE-FIRST OFF warning under autopilot). Full ledger + termic
verdict: docs/TODO.md top. Remaining open item unchanged: stream-detach
resume (backend design).

Previous (same day): composite arc close. THE CAUSE-MAP COMPOSITE
IS BUILT — the CODE cockpit now matches the operator-blessed mockup
(screenshot-refs/causemap-composite.html): left FILES/PROJECTS/ACTIVE
tabs; center EDITOR·TERMINAL·⊚CAUSE MAP tabs (integrated xterm on the
HUD PTY protocol; the loom with guide voice, orphans, and a docking
diff/verdict view); CONDUCTOR + FUEL (real codex rate-limit telemetry;
needs a PRODUCTION RESTART for /api/sntnl/fuel). VS Code sashes with
snap-collapse. Closed by a 378k-token sol ULTRA review → ~25 findings
fixed same-session (worst: truncated buffers were silently savable =
data loss; stopped-early runs persisted done; root-switch races).
Remaining findings ledgered with cites in docs/TODO.md. Plan:
docs/superpowers/plans/2026-07-21-ide-layout-arc.md.

Previous (same day, live-smoke session): The 2026-07-20 mega-day
build is LIVE and now SMOKED END-TO-END on real qwen runs (4070 :17012):
persistence, live rescan, live action line, ⊚ review → verdict chip →
click-through, autopilot auto-commit + pause, codex bridge register →
deterministic parse → cursor-checkpointed local fill → resume. Six real
bugs found and fixed (list + root causes: docs/TODO.md top) — the big
ones: MODEL:AUTO produced model-less sessions (every fresh-chat run
400'd), setActiveChat dropped chat meta (persistence + autopilot grant
lost per reload), and the operator-reported count bleed (new threads
absorbed all old unreviewed work — unclaimed changes now live in their
own collapsed "unattributed changes" chapter). Fixes are static JS —
live on reload, NO service restart needed. Gate 5242/4/0. Harness:
snap.py gained --then / --wait-for / --probe (drive+observe a full
agent run in one invocation). Later same session: W1b mono skin SHIPPED
(lanes = borderless mono ledger + rail, scoped by `code-ln-card`) and
the model-pick-on-reuse P2 FIXED (explicit pick PATCHes the chat
session; AUTO leaves it alone) — both harness-verified, gate 5242/4/0.
THEN (operator-directed): RIGHT-SIDEBAR DEEP POLISH — button-by-button
browser audit of every sidebar control + a READ-ONLY sol-ultra second
auditor (~40 findings; prompt/log codex/scratch/sidebar-audit-*).
Fix wave 1 shipped (~14 fixes, worst: SSE error events invisible → failed
runs persisted done and autopilot could commit them; CHANGES stuck in
THIS RUN; APPLY-ALL stale-window committing the previous view's paths).
Full fixed/deferred ledger: docs/TODO.md top. Gate 5242/4/0; static
JS/CSS — live on reload.

## CODE cockpit — CONDUCTOR sidebar (CURRENT WORK)

- State: hud-shell == main @ c32ae40 (P2 review-mode duality complete),
  gate 5215/4/0 (pipefail), service live at the 2026-07-20 morning build
  (static changes since serve from disk — reload only; a service RESTART
  logs the operator out, avoid unless needed).
- Shipped 2026-07-20 (P2, two commits): b23e27a review queue folded into
  the live chapter — QUEUE TREE dots (pending → viewed → applied/rejected),
  per-chunk reviewed tallies, PENDING REVIEW group, header queue bar +
  reviewed count, NEEDS YOU pending-changes item, row APPLY/REJECT with
  run attribution; c32ae40 center pane walks the queue — ‹ › / "n of N" /
  APPLY / REJECT in the review-pane head, sidebar order, verdicts advance
  to the next unsettled file. Contract pins:
  tests/test_sntnl_code_review_queue.py. DECISION recorded in the plan:
  CHANGES + THIS RUN stay as focused sub-views (no CONDUCTOR filter mode).
- Shipped 2026-07-20 earlier (t3 arc close): Timeline Rail → CONDUCTOR P1
  (design 6: trust header/sparkline/NEEDS YOU/chapters=chats→chunks=runs→
  files→center diff review), chats+sub-chats hierarchy, model+host
  selectors, gear settings (font/size/buttons), flat diff list, mass
  root-causes (service-worker stale shell → network-first; in-memory
  session logout → 401 redirect; PTY read-loop output theft; PTY pgid
  test race — all with repro evidence in commit messages).
- Shipped 2026-07-20 (P3, autopilot plumbing): chats grew a meta column
  (init_db migration) + timestamped POST /chats/{id}/autopilot; trust
  header binds ▶ AUTOPILOT/⏸ PAUSE to the live chapter's chat; a finished
  non-isolated EDIT run in a granted chat (sub-chats inherit) auto-commits
  its checkpoint-diff paths (`auto: …` message, rev attributed to the run;
  flag captured at launch). sntnl_needs_you table + list/post/resolve API;
  NEEDS YOU merges persistent decisions/gates/blocked (✓ = resolve) with
  derived items; agents post decisions via the new non-blocking
  `request_decision` tool (forced into CODE-path schemas, plan-mode
  allowlisted, resolves its run by session id). Honest gate telemetry:
  meta.gate {cmd, ok} only from a real test-runner command whose exit code
  arrived → GATES header cell, chunk gate ✓/✕, chapter-summary gates
  segment. Layout root-cause: .code-diff-cards implicit grid column floored
  at item min-content — clamped minmax(0,1fr). Tests:
  tests/test_sntnl_conductor_p3.py. DEFERRED (in plan): gate-report CLI
  hook, LLM summary polish, live auto-apply smoke (needs plugged model).
- **Entry point for the next sidebar session:**
  `docs/superpowers/plans/2026-07-20-conductor-sidebar.md` — all phases
  shipped; deferrals listed at the P3 section's tail. Seams a cold session
  should know: review-queue module in static/sntnl/js/code.js
  (mergeReviewQueue / queueApply / queueReject / openQueueReview /
  queueNav* / autopilotApply / toggleAutopilot / chatAutopilotFor), queue
  state at state.reviewQueue {byPath, order, runByPath} rebuilt on every
  RUNS open, updaters in queueUiUpdaters re-render dots/tallies/bar in
  place; needs-you routes in routes/sntnl_hud_routes.py; the
  request_decision tool in src/agent_tools/interaction_tools.py.
  claude/tools/snap.py gained --js-after (run JS on the final page and
  print its return value — the layout debugger that found the grid bug).
- Mockup lineage (operator-approved design 6 "CONDUCTOR"; QUEUE TREE
  semantics approved for review mode): screenshot-refs/changes-*.html,
  sidebar-*.html.
- Harness recipe (verification is MANDATORY per-feature): Xvfb :99 +
  ODYSSEUS_DATA_DIR=~/workspace/sntnl-test-data APP_PORT=7322 app.py; login
  tester/sntnl-test-pass-1 via claude/tools/snap.py (--fill/--js/--console;
  --js runs BEFORE --click; returns discarded — log via window.__consoleLog).
  Seeded fixtures: stripe-repo in scratchpad (recreate if absent), chats+runs
  seeded directly in ~/workspace/sntnl-test-data/app.db. KILL rig+ALL Xvfb
  before gating (load flakes; pgrep patterns must bracket-escape — that
  includes the app itself: `pkill -f "python app.py"` kills the wrapping
  shell whose cmdline contains the text; use `pkill -f "[p]ython app.py"`,
  and the app sometimes needs kill -9 by pid). CRITICAL: the PRODUCTION
  sntnl.service shares the exact cmdline "python app.py" — a pattern kill
  takes the live service down too (systemd restarts it = operator logout;
  happened 2026-07-20). Kill the TEST app by PID only: find it with
  `fuser 7322/tcp` or record the launch PID, never by cmdline pattern.

## CODE-workspace t3 arc (CURRENT — COMPLETE 2026-07-19)

- The CODE panel is now a full agent cockpit. hud-shell @ 1a58a3b, final
  gate 5204/4/0, arc QA sweep P0/P1: none (P2s logged in TODO.md). Plan
  with per-chunk detail: `docs/superpowers/plans/2026-07-19-code-workspace-t3-arc.md`
  (concepts adapted from a review of pingdotgg/t3code — concepts only).
- Eight commits: c1 checkpoints 2b74300 (+ PTY tail-drain fix d8af886),
  c2 work log c87c68d, c3 run history 65ec22f, c4 skills+modes 7b522f1,
  c5a worktree backend d4c1846 (built in PARALLEL in an isolated git
  worktree, folded back), c5b isolated-runs frontend 2f51b3b, Claude
  polish pass 6fe8d5b, c6 diff comments 1a58a3b (Claude-built).
- New seams a cold session should know: `services/workspace/checkpoints.py`
  (hidden refs/sntnl/ckpt/<run>/<seq>, temp-index capture),
  `services/workspace/worktrees.py` (data/worktrees confinement, per-file
  patch transfer), `sntnl_agent_runs` table (WorkspaceAgentRun in
  core/database.py; meta JSON carries skills/run_mode/isolated/comments),
  chat_stream form fields `skills` + `run_mode` (CODE path only; PLAN
  strips write_file/bash/python server-side), additive `path` field on
  tool_output SSE payloads, run-meta shallow-merge route
  POST /api/sntnl/workspace/runs/{id}/meta.
- Operator directives recorded this arc: frontend tasks belong to Claude
  (Codex UI structure gets a mandatory refine-and-elevate pass); luna is
  Sonnet-tier — sol always preferred; Codex spend free-gated.
- **Arc-close status 2026-07-19 (later same day):** service RESTARTED onto
  the new build; API smoke green (auth gates on all new routes, sw.js 200,
  clean journal, sntnl_agent_runs created). Deep-review chunk 8 DONE @
  e767ec2 (requirements-hashed.txt, fresh-venv --require-hashes verified;
  regeneration recipe in docs/setup.md — always constrain to pip freeze).
  Operator scp'd the new deploy/stt-4070 server.py onto the 4070.
- **Remaining (operator, interactive):** plug a model (ollama or UPLINKS)
  then smoke the CODE cockpit flows (run agent, THIS RUN, RUNS, PLAN,
  isolated+transfer, diff comment → SEND TO AGENT) + voice items; confirm
  the 4070 STT service was restarted after the scp (fix live only then).

## Deep-review remediation arc (chunk 8 + close remain)

- Two 2026-07-13 reviews, conductor-verified: Codex deep review
  (`docs/reviews/2026-07-13-deep-code-review.md`, 18 P1/14 P2/1 P3) +
  Opus security audit (workspace `40-Maintenance/`, 1 P1). Plan with
  locked decisions: `docs/superpowers/plans/2026-07-13-deep-review-remediation.md`.
- **Chunks 1-7 ALL COMPLETE on hud-shell @ 399f603** — every chunk
  conductor-diff-reviewed + independently gate-run (never trusting the
  implementer's numbers). Gates: 4977 → 4987 → 5011 → 5034 → 5054 →
  5086 → 5103, all /4 skipped/0 failed. **ALL 19 P1s fixed.** Arc QA
  sweep over the whole diff (131 files, +10908/-1958): P0/P1 none.
  Per-chunk detail in docs/TODO.md; commits 534a3ce → 2c172c6 → 3a770ee
  → f5072c4 → 13bb9f3 → 4993443 → 399f603.
- Chunks 2-7 implemented by headless Codex (gpt-5.6-sol @ ultra —
  operator lifted all spend gates 2026-07-13: "no gates on codex free
  use on all sol efforts"). Prompts + run logs:
  `~/ai-workspace/codex/scratch/remediation-c*-{prompt.txt,codex-run.log}`.
- New seams a cold session should know: `src/agent_events.py` (single
  SSE event contract, producer+proxy import it), `src/media_security.py`
  (fail-closed image ownership), token scopes `shell` + `speech`
  (`restricted_token` threads chat_stream → agent loop → tool gates),
  sessions have a `transient` column (incognito = memory-only messages),
  calendar_events uses surrogate PK + (calendar_id, uid) unique,
  `init_db()` is explicit at startup (no import-time DB), shell commands
  run in process groups with TERM→KILL cleanup, briefing fetches are
  DNS-pinned with per-hop redirect validation, SW registered at /sw.js
  scope "/" (served by app.py with Service-Worker-Allowed).
- **Single next step:** Chunk 8 with the operator (hash-pinned
  requirements: pip-compile --generate-hashes in the venv, document
  --require-hashes in docs/setup.md, fresh-venv verify). Then arc close:
  restart sntnl.service onto 399f603 + live smoke (phone-token agent
  block, incognito, Stop-kills-tool, HUD voice providers) + operator
  redeploys deploy/stt-4070/server.py on the 4070 (streaming-partials
  root-cause fix is code-complete but not live until then).
- Env note: full gate = `PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -q
  -p no:cacheprovider`, ~2:15 at 5103 tests. Service NOT restarted this
  arc (still runs pre-arc build; deliberate, restart at close).

## Where things stand (previous arcs)

- Branch: `hud-shell`; `main` fast-forwarded to it after every chunk.
  HEAD = 9d7fdf7 + docs (chunk 3: 4070 jobs runner + pin-before-pull).
  Service (`sntnl.service`, port 7000) restarted and healthy at HEAD.
- Cookbook hardening chunks 1-3 ALL shipped (plan doc has per-chunk
  status + gate numbers). Standing rule (operator, memory
  feedback-model-digest-pinning): model downloads are ALWAYS digest-pinned,
  resolve-before-pull, never TOFU. `ollama pull name@sha256:` is BROKEN on
  real ollama (0.31.1) — pin = pull tag + verify stored-manifest sha256.
- 4070 converse stack INSTALLED by operator this session: ollama 0.31.1
  (digest-verified tarball, user unit, loopback), qwen2.5:7b-instruct
  pulled + digest-verified 3 independent ways (845dbda0…b697e, recorded in
  data/models.lock.json target_host=4070), tunnel -R 17012:127.0.0.1:11434
  live via sntnl-stt-tunnel drop-in.
- Voice streaming: app-side proven healthy end-to-end; operator-side hop
  black-holes the WS upgrade (socket stuck CONNECTING). Fix 8c243d9 fails
  fast (1.5s) + logs reasons on console (`window.sntnlVoiceStream`) and in
  the stream proxy (one line per utterance in journalctl).

## Market + Briefing arc (same session, COMPLETE)

RSS briefing engine lives in services/briefing (relevance gate + map-reduce
on the 4070 qwen, local-only), Market tab in /classic (rail button),
MARKET BRIEF card + brief dock + terminal MARKET chart pane in the HUD.
Live-verified end to end. Voice 'market brief' runs it. Everything
operator-tunable via the Market tab config editor.

## Classic integration arc (same day, COMPLETE)

Voice everywhere (shared static/shared/voiceCore.js; HUD adapter + classic
pill), Market/Features/terminal-charts in classic + Tools sidebar, UPLINKS
containers/ports, SYSTEM monitor overhaul (temps/top-5/kill/host dropdown),
drag-resizable terminal dock w/ minimize-not-kill semantics, sntnl-up
launcher (+ .desktop). main == hud-shell == 5b7b521, service live.

## Single next step

OWNER items only: (1) install deploy/jobs-4070 on the 4070 (Mode B —
lights up cookbook→4070 downloads + remote metrics/kill at once);
(2) one live /classic voice session = classic-pill acceptance; (3) read
the next MARKET BRIEF for real July dates + threshold feel; (4) F12
`[voice]` console line on your Firefox names your streaming hop.
Code side is CLEAN — three arcs shipped and QA-swept today.

## Environment notes / lessons (this session)

- E2E rig: `ODYSSEUS_DATA_DIR=~/workspace/sntnl-test-data APP_PORT=7322
  .venv/bin/python app.py` (login tester / sntnl-test-pass-1). The rig
  prints NO uvicorn access logs (systemd service does) — instrument
  app-level loggers when you need request evidence. app.py forks: kill the
  CHILD pid that `ss -tlnp` shows on the port, not just the launcher.
- Browser repro recipe for voice: fake-mic prefs
  (media.navigator.streams.fake + permission.disabled), dispatch
  KeyboardEvent with `code:'Space'` on document (Selenium --key lacks
  event.code). A ~30-line TCP proxy that forwards HTTP but swallows the WS
  upgrade reply reproduces the operator's streaming failure exactly.
- Endpoint URLs: a pathless `http://127.0.0.1:<port>` base is auto-detected
  as native Ollama (llm_core._is_ollama_native_url) — no `/v1` suffix
  needed for tunnel-published ollama.
- Gate on a quiet machine, pipefail, commit in a separate command. Full
  suite ≈ 2.5 min; skip-count wobbles ±1 under Codex-concurrent runs.
