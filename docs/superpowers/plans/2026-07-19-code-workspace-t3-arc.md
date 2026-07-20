# CODE Workspace Upgrade Arc (t3code-inspired) — 2026-07-19

> **STATUS: COMPLETE 2026-07-19.** All chunks landed on hud-shell @ 1a58a3b,
> final gate 5204/4/0, arc QA sweep P0/P1 none (P2s in docs/TODO.md).
> Commits: c1 2b74300 (+d8af886 PTY fix), c2 c87c68d, c3 65ec22f,
> c4 7b522f1, c5a d4c1846 (parallel worktree build), c5b 2f51b3b,
> polish 6fe8d5b (Claude), c6 1a58a3b (Claude-built — operator directive
> 2026-07-19: frontend belongs to Claude). Chunk 5 split into 5a/5b for
> parallelism; chunk 6 added a small additive backend route
> (/runs/{id}/meta shallow-merge) beyond the original scope note.

## Goal

Bring the CODE workspace from "one-shot agent runs + working-tree diff scan"
to a full agent cockpit: every run is checkpointed (per-run diffs, revert to
any point), the run log is a structured work log with files-touched tracking,
runs persist across restarts as browsable history, skills are first-class in
the instruction composer, runs can execute in isolated worktrees, and diff
review gains line comments that feed the next instruction. Concepts adapted
from a review of pingdotgg/t3code (concepts only — no code copied; clone
lived in session scratchpad, untrusted, discarded).

## Grounded facts (verified 2026-07-19, hud-shell @ b438227)

- **Workspace service** `services/workspace/__init__.py`: `list_roots`,
  `resolve_in_root` (realpath containment), `list_dir`, `read_file`,
  `write_file`, async `_git(root, *args)` subprocess helper, `is_git_root`,
  `git_changes` (working-tree-vs-HEAD per-file diffs, untracked via
  `diff --no-index`, `MAX_DIFF_BYTES` truncation), `git_apply` (scoped
  `git add -- <paths>` + commit), `git_revert` (per-file restore; untracked
  unlinked only if git reports them changed).
- **Routes** `routes/sntnl_hud_routes.py` (~line 747+): admin-gated
  (`_workspace_guards`) endpoints `GET /api/sntnl/workspace/roots`,
  `GET .../{root_id}/tree`, `GET|PUT .../{root_id}/file`,
  `GET .../{root_id}/diff`, `POST .../{root_id}/apply`, `POST .../{root_id}/revert`.
- **Frontend** `static/sntnl/js/code.js` (491 lines, vanilla ES module):
  posts to `/api/chat_stream` with `mode=agent` + workspace root, creates a
  bare session per run, streams SSE into a DOM log capped at `MAX_LOG_LINES`,
  `scanChanges()` → diff cards → per-file APPLY/REJECT.
- **SSE contract** `src/agent_events.py`: `agent_sse_event()` +
  `AGENT_STREAM_EVENT_TYPES` (incl. `tool_start`, `tool_progress`,
  `tool_output`, `agent_step`, `plan_update`, `metrics`); unknown event
  types raise; a contract test enforces producer/proxy parity.
- **Detached runs** `src/agent_runs.py`: in-memory replay-buffer manager
  keyed by session — survives tab close, NOT server restart.
- **DB** `src/database.py`, SQLite `data/app.db`; `init_db()` explicit at
  startup (no import-time DB).
- **Skills** `services/memory/skills.py` (`SkillStore`, SKILL.md files under
  `data/skills/<category>/<name>/`); `routes/skills_routes.py` already
  serves list/index/slash-catalog/detail/markdown endpoints.
- **Tool disable seam**: `agent_loop._assemble_prompt(tool_names,
  disabled_tools=...)` + `manage_settings` disable_tool aliases — an
  existing mechanism to run the agent without write tools.
- **Gate**: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -q -p no:cacheprovider`
  (~5130 tests, ~2:15). Branch `hud-shell`; `main` fast-forwards after chunks.

## t3code concepts adopted (reference, not code)

- Checkpoint = hidden git ref capturing the workspace at a turn boundary,
  written with an isolated temporary index (never touches operator staging).
- Turn diff = `git diff <ckpt-a> <ckpt-b>` — per-run attribution + revert.
- Work log = structured activity feed derived from tool-call events
  (command, file paths, status), not raw text.
- Project → session → turn persistence so history survives restarts.
- Skill mentions: searchable picker in the composer; skills as first-class
  run inputs.
- Worktree-per-session isolation for risky runs.
- Diff line comments that round-trip into the next agent instruction.

## Chunks

### Chunk 1: Turn checkpoints (backend + wiring)

- `services/workspace/checkpoints.py`: `capture(root_path, ref_name)` using
  temp `GIT_INDEX_FILE` (`add -A` in temp index → `write-tree` →
  `commit-tree` → `update-ref refs/sntnl/ckpt/<run_id>/<seq>`);
  `diff(root, ref_a, ref_b)` per-file parsed output (reuse `MAX_DIFF_BYTES`
  truncation convention); `restore(root, ref)` (checkout-from-ref +
  clean-to-ref, scoped, never `git clean -fdx` on untracked the ref doesn't
  know); `list_refs(root)`, `delete_refs(root, refs)`. All via existing
  `_git` helper; non-git roots → clean "unsupported" result.
  - AC: capture leaves `git status` and the real index byte-identical;
    two captures + an edit between them diff correctly incl. untracked files;
    restore returns tree exactly to ref state; symlink-escape and
    path-containment tests.
- Routes: `POST .../{root_id}/checkpoint`, `GET .../{root_id}/checkpoint-diff
  ?from=&to=`, `POST .../{root_id}/checkpoint-restore`, admin-gated like
  the rest.
- `code.js`: capture a checkpoint before RUN AGENT and after the stream
  ends; SCAN CHANGES gains a "this run" view (diff pre-ref vs post-ref) next
  to the existing working-tree view; RESTORE button per run-boundary
  (confirm dialog).
  - AC: after two sequential runs, per-run diffs attribute changes to the
    correct run; restore-to-before-run-2 leaves run-1 edits intact.
- Gate: full pytest green; new tests for checkpoints module + routes.

### Chunk 2: Work log + files touched (frontend-led)

- `code.js`: replace flat log lines for `tool_start`/`tool_output`/
  `agent_step` with structured entries — icon/kind, tool name, command
  preview, per-entry collapsible output; extract file paths from tool
  payloads into per-run "files touched" chip row; clicking a chip opens the
  file in the editor; diff cards badge which run touched the file (from
  chunk-1 refs).
- Server: ensure agent file tools include the resolved relative path in
  their `tool_output` payloads (small, additive — no SSE contract type
  changes; extend payload fields only).
  - AC: a run that edits 2 files + runs 1 command shows 3 typed entries and
    2 file chips; contract test still green (no new event types).
- Gate: full pytest green; JS syntax check (node --check) as in prior HUD chunks.

### Chunk 3: Persistent run history

- `src/database.py`: new table `sntnl_agent_runs` (id, root_id, root_path,
  instruction, status running|done|error|aborted, started_at, finished_at,
  session_id, ckpt_before, ckpt_after, files_touched JSON, log_tail TEXT
  bounded, comment/meta JSON). Created in `init_db()`.
- Persist from the CODE run path (route layer, not inside `agent_runs.py`
  buffer internals): row on start, update on finish/error; server restart
  marks orphaned `running` rows `aborted`.
- Routes: `GET .../{root_id}/runs` (paged), `GET .../runs/{run_id}`
  (detail incl. log tail + checkpoint refs), `DELETE .../runs/{run_id}`
  (also deletes its ckpt refs). Retention: keep last 50 runs per root,
  prune refs with rows.
- `code.js`: RUNS rail in CODE panel — list with status/time/instruction
  preview; selecting an old run shows its work log tail, files touched,
  and per-run diff (if refs still exist); delete affordance.
  - AC: restart `sntnl.service` mid-history — runs list intact, old run's
    diff still renderable; orphaned running row shows aborted.
- Gate: full pytest green incl. new persistence tests.

### Chunk 4: Skill picker + run modes

- `code.js` instruction box: typing `$` opens a skill picker (fuzzy filter
  client-side over `GET /api/skills/index`); selected skills render as
  removable pills; run request carries `skills=[names]`.
- Server (CODE agent path in chat_stream/agent seam): for each named skill,
  prepend its SKILL.md content to the run instruction under a clear
  delimiter (bounded total size; unknown names → stream a warning event,
  not a failure).
- Run mode toggle EDIT | PLAN: PLAN runs the agent with file-writing and
  shell tools disabled via the existing `disabled_tools` seam + a plan-mode
  instruction preamble ("propose changes, do not edit"); mode stored on the
  run row (chunk 3).
  - AC: PLAN run produces zero working-tree changes (checkpoint pre==post)
    while streaming a proposal; skill pill measurably lands in the
    assembled prompt (test via prompt-assembly unit test).
- Gate: full pytest green.

### Chunk 5: Worktree-per-run isolation

- `services/workspace/worktrees.py`: create `git worktree` under
  `<data_dir>/worktrees/<root_id>/<run_id>` from root HEAD; run agent with
  workspace = worktree path (containment resolver unchanged — worktree is
  the root for that run); on APPLY, transfer reviewed per-file diffs back to
  the real root (git apply of per-file patches, scoped add+commit —
  reuse `git_apply` semantics); on DISCARD, `git worktree remove --force`
  + prune; startup sweep removes orphans.
- `code.js`: "ISOLATED" toggle on RUN AGENT; isolated runs badge their diff
  cards; APPLY/REJECT works identically from operator POV.
  - AC: isolated run never mutates the real working tree until APPLY;
    APPLY of one file lands exactly that file as a commit in the real root;
    DISCARD leaves no worktree dirs or refs behind.
- Gate: full pytest green.

### Chunk 6: Diff line comments → next instruction

- Diff cards: click-drag or per-line "+" to attach a comment (file, line
  range, text); comments listed in a review drawer; stored on the run row
  (chunk 3 meta JSON) so they survive refresh.
- "SEND TO AGENT" assembles comments into a structured follow-up
  instruction (file:line-range + quoted hunk context + comment text) and
  starts a new run pre-filled with it (operator can edit before running).
  - AC: two comments on different files produce one instruction containing
    both, with correct paths/ranges; comments persist across reload.
- Gate: full pytest green; arc-close QA sweep over the whole arc diff.

## Decisions (locked by conductor, operator may override)

1. Checkpoint namespace `refs/sntnl/ckpt/<run_id>/<seq>` inside each root's
   own repo; pruned with run-history retention (last 50 runs/root).
2. Run history in `data/app.db` via `src/database.py` (not a sidecar file) —
   matches every other feature store.
3. Worktrees under `<data_dir>/worktrees/`, never inside the target repo.
4. Run modes are EDIT and PLAN only. `approval-required` mid-run pausing is
   deferred (needs interactive tool-gate plumbing; separate arc if wanted).
5. Non-git workspace roots: checkpoints/worktrees/history degrade gracefully
   (feature hidden), editor + agent still work.

## Delegation & review protocol (this arc)

- Implementer: headless Codex `gpt-5.6-sol` at **xhigh** for ALL chunks
  (write tasks; ultra reserved for read-only per 2026-07-19 rule). Operator
  2026-07-19: luna is Sonnet-tier — sol preferred over luna; luna only as a
  last-resort fallback for trivial mechanical work. Spend: free-gated by
  operator 2026-07-19 for this arc.
- One chunk per run, very defined tasks; prompts + logs at
  `~/ai-workspace/codex/scratch/t3arc-c<N>-{prompt.txt,codex-run.log}`.
- After every chunk: conductor reviews the FULL diff (operator directive),
  runs the gate independently, then doc sync (TODO/HANDOFF) before the next
  chunk. Main fast-forwards only at arc close after QA sweep.

## Deferred (out of scope, by design)

- t3code architecture ports: Effect-TS event sourcing, deciders/projectors,
  multi-provider CLI adapters, Electron/cloud/relay — rewrite-for-no-gain.
- Approval-required mid-run mode (decision 4).
- Checkpointing for non-git roots (e.g. jj/fossil) — git only.
- Mobile/TUI surfaces for run history — HUD only this arc.
