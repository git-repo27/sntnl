# CONDUCTOR Sidebar — 2026-07-20

## Goal

The CODE panel's right rail becomes one zoomable instrument for long-running
autonomous work: trust header ("is it healthy") → NEEDS YOU strip ("am I
needed") → chapters = arcs/chats ("what's the story") → chunks = runs
("where in the plan") → files ("what exactly changed", full diff in the
center pane). Same surface in autopilot (observe-only, auto-commit telemetry)
and review mode (APPLY/REJECT grows on file rows). Operator-chosen design 6
of the 2026-07-20 iteration series; mockup + rationale:
`screenshot-refs/changes-conductor.html` (+ the 5-iteration sheets beside it).

## Grounded facts (verified, hud-shell @ 7e536ca+)

- Chats hierarchy exists: `sntnl_workspace_chats` (folder/chat/sub-chat,
  depth-capped), runs attach via `meta.chat_id`; CRUD routes admin-gated.
- Run history: `sntnl_agent_runs` rows carry meta.diffstat {add,del,files[]},
  meta.tools {reads,writes,commands,counts}, meta.{run_mode,isolated,model,
  skills,comments}; persisted at finish via POST /runs/{id}/meta (32KB cap).
- Timeline Rail (RUNS view) renders runs w/ strobe nodes, C3-style sections,
  center-pane file review (`openDiffReviewView`), folder flash. CHANGES view
  = flat working-tree list; THIS RUN = checkpoint pair diff.
- Commit hashes: git_apply returns {rev} — NOT yet stored per-run.
- Gates run OUTSIDE the app (operator/conductor pytest) — no in-app signal.
- runMessage/countsSpan/diffLineCounts/relTime/rootApi helpers in code.js.

## Phases

### P1: CONDUCTOR frame over existing data (frontend-led) — SHIPPED @ dd51c49
- Replace the RUNS view rendering with CONDUCTOR:
  - Trust header: pulse (any running run), arc label (active chat title or
    "no arc"), commits (runs with meta.commit_rev — see below — else runs
    count), aggregate ± from diffstats, per-turn ± sparkline (last 12 runs).
    PAUSE button placeholder (disabled until P3 autopilot flag).
  - NEEDS YOU strip (derived, no new store): failed runs (status error) in
    the visible page + pending working-tree changes count ("N changes
    awaiting review" → click = CHANGES view). Hidden when empty.
  - Chapters from chats: top-level = chats (+folders as prefix), sub-chats
    nested as chunk groups; runs grouped under their chat via meta.chat_id;
    unfiled runs → "unfiled work" chapter. Live chapter = chat of the most
    recent running/latest run, expanded by default, template summary
    ("N runs · M files · gates?" — no LLM).
  - Chunks = runs (Mission-Log row: glyph/strobe, title, time, hash when
    known, ±); expand → C3 file rows (existing behavior: click = center
    review; FOLDERS/TOOLS/LOG sections carried over).
- Capture commit attribution: APPLY/APPLY ALL/transfer store returned rev
  into the run's meta (merge route) as meta.commit_rev when a lastRun exists.
- Gate: full pytest + node checks + harness verification with seeded chats+runs.

### P2: review-mode duality (fold CHANGES in) — SHIPPED @ b23e27a + c32ae40
- File rows in the live chapter grow review-state dots + APPLY/REJECT
  (hover/engage, QUEUE TREE semantics: progress per chunk, queue bar in
  header when reviewing); center header gains ‹ › / n of N / APPLY / REJECT.
  DONE: queue model merges the working-tree diff on every RUNS open (settled
  files stay on the board for honest session progress); unattributed pending
  files form a PENDING REVIEW group in the live chapter; NEEDS YOU gained the
  pending-changes item; center walk advances past verdicts and attributes
  commit revs to the claiming run. Gates 5212 → 5215, harness-verified
  end-to-end (real commits + reverts on the fixture repo).
- CHANGES segment becomes a filter of CONDUCTOR (pending only) or is
  retired; THIS RUN likewise (decide during build; keep endpoints).
  DECIDED (2026-07-20, during build): both segments are RETAINED as focused
  sub-views, no filter mode added. Rationale: the flat CHANGES list is the
  densest bulk surface (inline expandable diffs, line comments across many
  files, commit-message input, APPLY ALL / REJECT ALL) and THIS RUN is a
  different lens entirely (checkpoint pair / isolated-worktree transfer);
  CONDUCTOR now subsumes per-file review + navigation, so a filter would
  duplicate the PENDING REVIEW group it already renders. Endpoints untouched.
  Re-evaluate retiring CHANGES only after real operator mileage on the queue.

### P3: autopilot plumbing — SHIPPED 2026-07-20
- Autopilot flag per chat (chats table column or meta) + PAUSE wiring;
  granting = one toggle recorded with timestamp.
  DONE: `meta` JSON column on sntnl_workspace_chats (migration in init_db),
  POST /chats/{id}/autopilot stores {on, at}; trust header binds to the live
  chapter's top-level chat (▶ AUTOPILOT grant / ⏸ PAUSE take-back, strip goes
  accent + reads AUTOPILOT). Behavior: a FINISHED non-isolated EDIT run in a
  granted chat (sub-chats inherit) auto-commits its own checkpoint-diff paths
  (`auto: <instruction>` message, commit_rev attributed to the run); the flag
  is captured at launch so a mid-run pause never half-applies. Row/center
  APPLY/REJECT stay available for manual leftovers (observe-only is the
  default posture, not an enforcement).
- Needs-you queue table (failed gates, decisions, blocked runs) + API;
  amber strip reads it; decisions postable from agent runs.
  DONE: sntnl_needs_you table + list/post/resolve routes (admin-gated);
  NEEDS YOU merges persistent items (decision '?', gate '✕', blocked '◌',
  ✓ = resolve, click = expand the owning run) with the derived failed-run +
  pending-changes items. Agents post decisions via a new non-blocking
  `request_decision` tool (schema + handler + CODE-path forced visibility +
  plan-mode allowlisted; resolves its run by session id, refuses outside a
  CODE run).
- Gate events: in-app runs post gate results if/when a gate command runs
  through the panel; external (conductor terminal) gates via a tiny CLI
  hook (`sntnl gate-report`) — deferred until wanted.
  DONE (in-app half): run telemetry records meta.gate {cmd, ok} from the
  LAST real test-runner command (pytest/npm test/cargo test/go test/make
  test) whose exit code actually arrived — never inferred (decision 4).
  Header grows a GATES cell (n✓ m✕), chunk rows a gate ✓/✕ glyph, chapter
  summaries a gates segment. CLI hook stays DEFERRED until wanted.
- Auto-summaries: template first; optional LLM polish via converse endpoint.
  DONE (template): chapter summaries now carry runs/files/gates/failed/in-
  flight. LLM polish stays DEFERRED (needs a plugged model; revisit after
  the model-plugged smoke).
- Layout root-cause fixed en route: `.code-diff-cards` had no
  grid-template-columns, so the implicit column floored at the widest item's
  min-content and long NEEDS-YOU text stretched the whole rail past the
  viewport; clamped with minmax(0, 1fr).
- Verified in the harness: migration on live DB, toggle round-trip (DB
  timestamps), decision resolve, GATES cell/glyphs/summary. Auto-apply is
  guard-pinned in tests; its LIVE exercise needs a plugged model — folded
  into the standing model-plugged smoke item.

## Decisions (locked)
1. CONDUCTOR replaces the RUNS view in P1; CHANGES/THIS RUN untouched until P2.
2. Summaries are template-composed (no model dependency).
3. Commit attribution best-effort from apply flows only; manual git commits
   outside the panel stay unattributed (honest "unfiled/manual").
4. Gate telemetry is opt-in future work (P3) — never faked from test counts.

## Deferred
- LLM-written chapter summaries; drag-reorder of queued arcs; cross-root
  (multi-project) conductor overview; mobile/TUI surfaces.
