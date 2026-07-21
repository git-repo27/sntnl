# Flux Salvage Arc — 2026-07-13

## Goal

Salvage the three still-valuable ideas from the retired Flux plan
(March 2026, pre-workspace; archived at
`~/ai-workspace/90-Archive/2026-03-flux-plan/`) into S.N.T.N.L:

1. **Output sanitizer** — regex redaction of identifiers (IPs, MACs,
   hostnames, usernames, emails, key-shaped strings) on terminal
   copy/export paths. Serves the operator's identifier-minimization rule.
2. **Learn More** — select any text → pick a depth (simplified /
   intermediate / advanced) → a fresh chat session opens with a
   template-generated system prompt. No context bleed into the working
   session. Plain-language-first, on demand.
3. **Tangents** — quick-capture into a named topic that accumulates
   entries over time in the Second Brain, reviewable as a timeline,
   promotable to a task when ripe. Completes the capture side of the
   brain (search side shipped in the 2026-07-06 second-brain arc).

Everything else in the Flux plan is superseded (see the salvage review
note in the archive) and is NOT in scope.

## Sequencing constraint

The deep-review remediation arc (2026-07-13 plan, chunks 2–8) is in
flight with Codex. **This arc queues behind it.** Chunk 0a (workspace
housekeeping) touches only the vault, not this repo, and may run
immediately. Chunks 0b–3 touch this repo and wait until the remediation
arc (or at least the current Codex run) lands.

## Grounded facts (verified 2026-07-13, hud-shell)

- **Terminal**: `services/terminal/__init__.py` — `TerminalSession`
  (asyncio PTY wrapper: start/write/resize/close, `_read_loop`);
  frontend `static/sntnl/js/term.js` (xterm over authed WebSocket).
- **Brain**: `routes/sntnl_hud_routes.py` — `_brain_snapshot()` (:210),
  `_brain_search()` (:274), `GET /api/sntnl/brain/search` (:609),
  admin `POST /api/sntnl/brain/reindex` (:702). Vault indexer at
  `services/brain/vault_index.py`.
- **Memories**: `services/memory/service.py` — `remember()`, `recall()`,
  `get_all()`, `delete()`; vector store `src/memory_vector.py` over
  chroma (`src/chroma_client.py`), fastembed lane.
- **Notes**: `routes/note_routes.py` (`Note` model, reminders,
  `setup_note_routes(task_scheduler=...)`); agent tool
  `do_manage_notes` in `src/tool_implementations.py`.
- **Chat**: `routes/chat_routes.py` — sessions with `preset_id`
  (system prompt / temperature / character via preset context builder
  ~:357–447). HUD deep-links `/classic#session-<id>` already exist
  (brain CHAT rows from second-brain chunk B4).
- **Existing redaction**: log/secret redaction exists
  (`src/prompt_security.py` and others) but nothing scrubs identifiers
  from terminal display/copy or transcript exports.
- **Doc set**: BLUEPRINT.md / TOOLCHAIN.md / QA-SWEEP-CHECKLIST.md do
  not exist yet (owed since the cookbook arc; TODO.md notes it).
  TODO.md + HANDOFF.md exist.
- **Tasks seam (to re-verify in Chunk 3)**: `src/task_scheduler.py` is
  scheduled agent tasks; note reminders live in `note_routes.py`. Which
  one "promote to task" targets is Decision 4.

## Chunks

### Chunk 0a: Workspace housekeeping (vault only — can run now)
- Move `10-Projects/flux/` → `90-Archive/2026-03-flux-plan/`, keeping
  both spec versions (v1.0 and v1.1 — v1.1 aka "(1)" is the canonical
  frozen spec per the decisions log Entry 10) with a short README
  stating what Flux was, why retired, and what was salvaged.
  - Acceptance: `10-Projects/flux` gone; archive README present;
    vault commit.
- Auto-memory: `project_flux_salvage.md` (three salvage items, plan
  path, status) + MEMORY.md index line.
  - Acceptance: memory file + index line exist.
- Gate: none (no code) — vault commit is the artifact.

### Chunk 0b: Standard doc set backfill (local Claude, first repo touch)
- Create docs/BLUEPRINT.md, docs/TOOLCHAIN.md,
  docs/QA-SWEEP-CHECKLIST.md from scaffolding templates, backfilled
  from the repo's real state (grep + git log, not memory). This clears
  the doc-set debt noted in TODO.md before new feature work.
  - Acceptance: three docs exist and describe reality (spot-check:
    routes named in BLUEPRINT exist; TOOLCHAIN commands run).
- Gate: full pytest suite green (docs-only change; gate proves no
  accidental repo damage).

### Chunk 1: Output sanitizer (Codex-sized)
- New `src/output_redactor.py`: pure functions, pattern table (IPv4/
  IPv6, MAC, hostnames incl. `*.tail*.net`, usernames — seeded from
  `GET /api/system-info`-style runtime facts: current user, hostname,
  configured SSH target hosts/users — emails, key-shaped strings
  `sk-*`/PEM/hex-64+). Deterministic, no LLM (Flux decisions log
  Entry 2: regex covers ~95%; Entry 8: deterministic first).
  - Acceptance: unit tests over a corpus of real-shaped terminal output;
    known-tricky negatives (version strings, timestamps) not mangled.
- Wire scrub-on-copy in the terminal dock (`term.js`): copy events pass
  through the redactor (server round-trip or a mirrored JS pattern
  table — implementer's choice, but ONE source of truth for patterns;
  if mirrored, a contract test pins JS and Python tables together).
  Toggle chip on the dock: REDACT ON/OFF, default ON, state persisted.
  - Acceptance: JS contract tests; copy with toggle on yields scrubbed
    text, toggle off yields raw.
- Apply redactor to transcript/agent-log export paths (grounding task:
  enumerate export seams first; wire the same function everywhere).
  - Acceptance: export tests with seeded identifiers.
- Gate: full pytest suite green; QA sweep.

### Chunk 2: Learn More (Codex-sized; UI polish Claude lane)
- Backend `POST /api/sntnl/learn` (require_user): body
  `{topic, level}` (level ∈ simplified|intermediate|advanced). Creates
  a new owned chat session seeded with a **template-generated** system
  prompt (deterministic string interpolation, self-contained, no
  project context — Flux master outline §8.2 prompt adapted). Returns
  `{session_id, link}` → `/classic#session-<id>`.
  - Acceptance: route tests (auth, level validation, session created
    with expected system prompt, link shape).
- Frontend: text-selection affordance on HUD + `/classic` surfaces
  (selection → small EXPLAIN chip → level picker → opens returned link
  in the classic pane/new tab). textContent-only rendering; no
  injection surface (topic length-capped server-side).
  - Acceptance: JS contract tests (selection wiring, picker, link open);
    harness screenshot.
- Gate: full pytest suite green; QA sweep.

### Chunk 3: Tangents v1 — capture + promote (Codex-sized)
- Grounding task first (inside the chunk): confirm storage choice —
  recommend tangent = a note with `tangent:<slug>` tag semantics or a
  small new table; entries append with timestamp + source
  (user/agent); re-verify what "task" means for promote (Decision 4).
- Capture: `POST /api/sntnl/brain/tangent` `{topic, text}` — appends an
  entry to the named tangent (creates topic on first use). "SAVE TO
  BRAIN" affordance on HUD (and voice intent if trivial — else defer).
  - Acceptance: route tests (auth, owner scoping, create vs append,
    topic listing).
- Brain rail: tangent topics appear as grouped rows (topic + entry
  count + last-updated); expanding shows the entry timeline; entries
  surface in brain search as TANGENT kind rows.
  - Acceptance: search/route tests extended; JS contract tests.
- Promote: action on a topic → creates the Decision-4 target carrying
  the tangent's content/link; tangent marked promoted (kept, not
  deleted).
  - Acceptance: promote test (target exists, tangent state flips).
- Gate: full pytest suite green; QA sweep.

## Decisions needed

1. **Sanitizer scope** — (a) scrub-on-copy + exports only
   (RECOMMENDED: live display must stay truthful for debugging; a
   redacted live shell hides what you're operating on), or (b) also a
   live display-mask toggle. Chunk 1 is written as (a) + toggle chip.
2. **Learn More v1 surfaces** — (a) HUD + /classic selection
   (RECOMMENDED), or (b) also CODE editor + documents. (b) is a cheap
   follow-up once the endpoint exists.
3. **Learn More prompt generation** — (a) deterministic template
   (RECOMMENDED — Flux Entry 8; instant, testable), or (b) LLM-generated
   prompt. Plan assumes (a).
4. **Promote-to-task target** — (a) note with reminder, (b) scheduled
   agent task, (c) plain note tagged `task`. Needs the Chunk 3
   grounding pass; operator picks after we see the real seams.
5. **Arc ordering** — RECOMMENDED: 0a now; 0b–3 after the deep-review
   remediation arc completes (its checkpoint after Chunk 6 is a natural
   slot to re-confirm). Chunks 1/2/3 are independent of each other and
   can be reordered or interleaved with remediation chunks 7/8 if the
   operator wants the sanitizer sooner.

## Deferred (explicitly out of scope)

- Everything else Flux: Ollama task suggestion/validation (conductor +
  gates cover it), context aggregation (brain search shipped), decision
  journal app feature (30-Decisions/ + vault indexing cover it),
  time-tracking/estimation learning (no current need), cross-machine
  dashboard/CLI (HUD agent runs + jarvis-mobile cover it),
  self-improving prompts (skills system covers it).
- Ollama-powered "smart" sanitizer mode (Flux deferred it too; regex
  first, revisit only on real misses).
- Background watcher for tangent auto-suggestion ("this looks related
  to tangent X") — needs embeddings-over-tangents; revisit after v1
  proves the capture habit.
- Voice intent for tangent capture if it turns out non-trivial in
  Chunk 3.
