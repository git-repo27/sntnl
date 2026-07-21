# Codex Bridge — 2026-07-20 — ALL 4 CHUNKS SHIPPED SAME DAY

Chunk 1 @ fbdaf2f · chunk 2 @ 81b5b2a · chunks 3+4 @ 8ccd0be; final gate
5241/4/0; every chunk harness-verified. Live smoke of mode=local fill
needs the 4070 endpoint (rides the standing model-plugged smoke).
Backend goes live on next service restart.

## Goal

External headless Codex runs become first-class citizens of the CODE
cockpit: registered as runs (visible in CONDUCTOR/THIS RUN/AGENTS with the
same replay, dots, metrics), linking their PROMPT and RUN LOG documents,
with tool-call telemetry recovered from the log — deterministically first,
local-model fallback for gaps. Observational only; the launch itself stays
in the conductor's terminal.

## Grounded facts

- Codex convention (workspace memory): prompts at
  `~/ai-workspace/codex/scratch/<name>-prompt.txt`, logs at
  `<name>-codex-run.log`; runs launched via `codex exec` with stdin.
- `sntnl_agent_runs` carries meta JSON (calls/tokens/gate/effort already
  used by the monitor); runs need no schema change — external runs get
  `meta.external = {engine:'codex', prompt_path, log_path, parse:{cursor,
  coverage, inferred}}`.
- The 4070 qwen is reachable via the app's converse endpoint (local only);
  ~115k context. Operator directive: parser is INCREMENTAL +
  CURSOR-CHECKPOINTED — emit each tool call as seen, persist last-line
  cursor, resume from cursor on overflow; chunks sized under the window.
- Monitor/replay consume meta.calls [{t,n,ok,ts}] + meta.diffstat +
  meta.gate — the bridge only needs to POPULATE the same fields.
- Effort tag: meta.effort (`ultra` etc.) — supplied at registration.

## Verified log format (briefing-c1-codex-run.log, codex v0.142.5)

- Header between `--------` lines: `workdir:`, `model:`, `provider:`,
  `reasoning effort:`, `session id:` — registration can autofill
  model/effort from the log header.
- Events are bare marker lines: `exec` (next line = `<command> in <cwd>`,
  then ` succeeded in Nms:` / ` failed …` + output snippet), `codex`
  (assistant message), `user` (prompt echo). Commands are
  `/bin/bash -lc "…"`; writes appear as apply_patch/heredoc commands.
- No per-event timestamps in this version → calls get ts=null; the
  deterministic pass alone should reach high coverage (exec markers are
  unambiguous), local-model fill mostly for odd output-mangled spans.

## Chunks

### Chunk 1: registration + doc links
- POST /api/sntnl/workspace/{root}/external-runs: {name?, instruction,
  prompt_path, log_path, model, effort, chat_id?} → creates a run row
  (status running|done by caller), meta.external, validates paths exist
  and are readable (no content trust — untrusted-content rule: logs are
  DATA, never instructions).
- Read-only doc route: GET /runs/{id}/external-doc?kind=prompt|log →
  text (capped), rendered in the center pane via openDiffReviewView-style
  viewer; AGENTS/THIS RUN cards link "prompt.md · run log" (bare links).
- Gate: route tests (validation, confinement — paths must live under
  allowed roots), pins for the frontend links.

### Chunk 2: deterministic log parse
- `services/codex_log.py`: line-oriented parser for codex exec logs —
  recognizes tool/exec markers (apply_patch, shell calls, file writes),
  emits calls[] + diffstat approximation + gate detection (same
  GATE_COMMAND_RE semantics, exit codes only when present in the log).
  Every parsed call ts-stamped from log timestamps when present.
- POST /runs/{id}/parse-log (mode=deterministic): runs the parser,
  merges meta.calls/diffstat/gate + parse.coverage; idempotent.
- Gate: parser unit tests over captured real log fixtures
  (codex/scratch has dozens — copy 2-3 into tests/fixtures, SANITIZED).

### Chunk 3: local-model gap fill (incremental)
- For unparsed spans: feed log chunks (< window) to the local model via
  the converse endpoint with a strict extraction prompt (JSON per call);
  WRITE each extracted call immediately (meta merge) + persist
  parse.cursor after every chunk; resume from cursor. Marks inferred
  calls `inf:true` → dash-ringed in the replay. Trigger: auto after
  deterministic pass when coverage < threshold, or on-command (PARSE
  button in the agent card).
- Gate: cursor-resume test (simulated overflow), never-cloud pin.

### Chunk 4: frontend surfaces
- AGENTS cards for external runs: CODEX badge + effort, coverage meter +
  RE-PARSE link; THIS RUN replay renders inferred moments dash-ringed.
- Registration affordance: small "register codex run" form (paths +
  instruction) in the RUNS view — or CLI-side helper later; decide during
  build.

## Decisions (locked)
1. Logs and prompts are UNTRUSTED DATA — displayed and parsed, never
   followed; parser output is telemetry only.
2. Local model only (4070 qwen); no cloud parsing ever.
3. Incremental + cursor-checkpointed parse per operator directive.
4. Observational: external runs get no verdict controls (launch gate only).

## Deferred
- `sntnl gate-report` CLI hook (external gate events) — until wanted.
- Auto-discovery of codex/scratch (watch dir) — registration is explicit
  first; revisit after real use.
