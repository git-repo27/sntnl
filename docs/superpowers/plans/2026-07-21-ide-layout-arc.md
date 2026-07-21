# CODE IDE-Layout Arc → CAUSE-MAP COMPOSITE — 2026-07-21

## Goal (operator-blessed 2026-07-21, "love it send it to completion")

Build `screenshot-refs/causemap-composite.html` (+preview) into the product:
- LEFT pane, 3 tabs: FILES (full tree, as today) · PROJECTS (catalogue, as
  today) · **ACTIVE** (only files touched this session: review dot, ±, run
  count, orphan/review state, BY RECENCY strip, live file marked).
- CENTER, 3 tabs: **EDITOR** (today's editor + review pane) · **TERMINAL**
  (new: xterm on /api/sntnl/term) · **CAUSE MAP** (new: loom renderer —
  intent knots left [instructions, decisions, red gates], effect leaves
  right [files w/ ± + review state], bezier threads thickness=churn,
  red=repair, dashed=inferred; ORPHAN leaves frayed at bottom; clicking a
  leaf DOCKS a diff/editor view at the bottom of the center with
  cause-chain line + APPLY/REJECT/walk + "open in EDITOR"; GUIDE toggle in
  the top bar adds ↳ plain-words sentences, OFF collapses to ⓘ).
- RIGHT: CONDUCTOR stays (existing) + **FUEL — USAGE REMAINING** block
  above NEEDS YOU: codex sol 5h + weekly remaining w/ reset clocks;
  anthropic 5h + weekly; bars green→amber→red as they drain.
- Operator directives standing: frontend = Claude only; sashes from chunk 1
  stay; all panes tabbable; "green on codex/agent runs"; END OF ARC = big
  sol ULTRA (read-only) code review of the FULL CODE frontend, findings
  fixed by Claude, then QA sweep.

## Grounded facts
- Chunk 1 SHIPPED @ 5da59f8: sash snap-collapse/reveal, Ctrl+B/Ctrl+Alt+B,
  persistence (keys sntnl-code-{tree,rail}-w{,-collapsed}).
- .code-main grid: `--code-tree-w 4px 1fr 4px --code-rail-w` (sntnl.css:2341).
- Left pane already tabbed: #code-tab-files/#code-tab-projects,
  setSideTab() in code.js; add third tab + generic center tabs.
- Center: .code-editor-pane (#code-file-label, #code-editor CodeMirror,
  #code-review-view). Terminal infra: xterm lib already shipped for the HUD
  dock (static/lib/xterm*), WS /api/sntnl/term (auth via
  _authenticate_term_websocket), GET /api/sntnl/term/targets.
- ACTIVE data: runs API meta.diffstat.files + files_touched (per run),
  state.lastRun.touched live, mtime from /diff payload; orphan = in /diff
  but no run claims (same claim logic as lanes).
- CAUSE MAP data (M3 model): nodes = runs' instructions (+ run status),
  needs_you decisions (persistent items), meta.gate (cmd, ok) as gate
  knots; edges = run.meta.diffstat.files (claim: newest run wins);
  review_of links review runs; orphans = unclaimed /diff files. Diff text
  for docking = state.reviewQueue byPath diff (working tree) via
  openQueueReview-style walk.
- FUEL: NO existing seam. New backend route /api/sntnl/fuel:
  codex → parse `codex usage` CLI output if available (else "unknown");
  anthropic → best-effort: no public usage API for OAuth; show "n/a"
  gracefully if unavailable. Frontend renders whatever the route returns;
  design accommodates missing providers.
- Gate: set -o pipefail; PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -q
  -p no:cacheprovider (5242/4/0 baseline). Kill TEST app by PID only
  (fuser 7322/tcp). Harness: claude/tools/snap.py (--then/--wait-for/
  --probe/--js-after; login tester/sntnl-test-pass-1; Xvfb :99 -ac).

## Chunks (each: build → harness-verify → gate → commit → ff main)
1. ✅ Sashes (@ 5da59f8).
2. Center tab strip (EDITOR · TERMINAL · CAUSE MAP) — generic container in
   .code-editor-pane head; EDITOR = existing content unchanged; TERMINAL/
   CAUSE MAP = empty scaffolds; tab state persists. Acceptance: switching
   tabs preserves editor state; reload restores active tab.
3. TERMINAL tab — xterm instance on /api/sntnl/term (target select from
   /term/targets, default first), fit-on-resize, multiple terminals via
   small tab row (TERM 1..N, + and ×), input guards (no global shortcut
   theft — reuse .term-xterm seam pattern from voice.js). Acceptance:
   `echo hi` round-trips in harness; resize reflows; N terminals.
4. ACTIVE left tab — third side tab; renders session-touched files
   (union: recent runs' diffstat/claims ∩ current /diff + live touched),
   dots shared w/ queue, ± + run counts, BY RECENCY (from runs' started_at
   + live), orphan row; click = openQueueReview(path). Acceptance:
   matches lanes' attribution on the fixture repo; live file appears
   during a run (bash-write detection incl.).
5. CAUSE MAP tab — loom renderer (SVG, no animation except one breathing
   live shuttle): knots from last N runs of the live chapter (instruction
   text truncated, decisions from needs-you persistent items, gate knots
   from meta.gate w/ ok=false), leaves from claimed files, threads
   colored/weighted, orphans frayed; click leaf → bottom dock (diff +
   cause chain + APPLY/REJECT wired to queueApply/queueReject + walk);
   GUIDE toggle (localStorage) w/ ↳ sentences (template-generated from
   real data, never fabricated); guide-off = ⓘ. Acceptance: harness click
   on a leaf docks the real diff; APPLY commits; orphan shows sntnl.css-
   style unclaimed file; guide toggle collapses notes.
6. FUEL — backend /api/sntnl/fuel (codex CLI usage parse best-effort +
   anthropic placeholder w/ honest "n/a"), frontend block in CONDUCTOR
   above NEEDS YOU w/ green→amber→red bars + reset clocks; hidden if
   route returns nothing. NOTE: backend change → needs service restart at
   arc end (ask operator).
7. CLOSE: sol ULTRA read-only review of the FULL CODE frontend
   (static/sntnl/js/code.js + sntnl.html CODE section + sntnl.css .code-*)
   for best practices/quality (prompt: codex/scratch/code-frontend-review-
   prompt.txt, READ-ONLY declaration, git-clean check after) → Claude
   fixes findings → full gate → QA sweep → docs (TODO/HANDOFF/
   ARCHITECTURE) → memory. Operator restart-confirm for FUEL backend.

## Decisions taken (defaults)
- Center SPLITS (editor groups) deferred — the composite uses tabs;
  splits return as a later arc if wanted.
- Sidebar view-moving (⇄) deferred — composite fixes the arrangement.
- FUEL data best-effort: show only what's real; never fabricate numbers.

## Deferred
- Editor group splits + drag-tab 5-zone overlay; panel relocation;
  M1/M2 loom lenses (constellation/live-shuttle full versions — the
  shuttle ships in minimal form in chunk 5's live state);
  stream-detach resume; cap-honesty tags (pre-existing TODO items).
