# CODE IDE-Layout Arc — 2026-07-21

## Goal

The CODE workspace becomes a real IDE dashboard in the Cursor/VS Code mold:
full control of layout, size, position and feel. Sidebars collapse by
dragging their sash closed (snap at half-min) and reveal by dragging back;
either sidebar can sit on either side — including both on one side; the
center splits vertically/horizontally into resizable editor groups; an
integrated terminal lives in a bottom panel with focus-aware toggle and
maximize. Everything persists across reloads with no layout flash, and the
whole system follows the VS Code feel rules (no animation, 4px sashes,
delayed hover highlight, correct cursors). Reference:
`docs/research/2026-07-21-cursor-vscode-layout-ux.md` (the six MVR lists).

## Grounded facts (verified 2026-07-21)

- `.code-main` (sntnl.css:2341) is a 5-col grid:
  `var(--code-tree-w, 280px) 4px minmax(0,1fr) 4px var(--code-rail-w, 380px)`.
- `PANE_LIMITS` (code.js:101): tree min 170 / max 460 / def 280, key
  `sntnl-code-tree-w`; rail min 280 / max 640 / def 380. `applyPaneWidth`
  writes the css vars; `initPaneResizer` owns pointer drags (with
  pointercancel cleanup as of 73014a9) + dblclick reset.
- Dividers: `#code-divider-left`, `#code-divider-right` (sntnl.html), class
  `.code-divider` (cursor col-resize, 4px columns).
- Left sidebar = `.code-side-pane` (FILES/PROJECTS tabs); right =
  `.code-agent-pane`; center = `.code-center` wrapping `#code-editor`
  (CodeMirror 5, `MODE_BY_EXT` at code.js:106) and `#code-review-view`.
- Terminal infra already in the app: xterm (`.term-xterm`, voice.js seams),
  `window.sntnlTerminalDock` (layout.js:33, main HUD dock), WS endpoint
  `/api/sntnl/term` + `GET /api/sntnl/term/targets` (labels+ids only,
  auth-gated; routes/sntnl_hud_routes.py ~1700). CODE panel gets its OWN
  xterm instance on the same WS contract — the HUD dock is untouched.
- Editor state: single CodeMirror at `state.editor`, `state.openPath`;
  `openFile(path, row)` loads content; SAVE via `#code-save`.
- Persistence pattern: localStorage keys `sntnl-code-*` read at init.
- Feel rules (research digest): snap at half-min; sash stays grabbable when
  collapsed; 4px hit target; ~300ms hover-highlight delay, 0.1s fade; no
  structural animation; dblclick sash = equalize/reset; cursors ew-resize
  with e-/w-resize at limits; restore layout BEFORE first paint.

## Chunks

### Chunk 1: Sash core — collapse/reveal + feel (frontend)
- Replace initPaneResizer with a sash module implementing: snap-to-zero
  when dragged past half-min (sidebar hidden, grid column → 0), sash stays
  at the edge and drags back out (reveal snaps to min then tracks), hover
  highlight after ~300ms (instant while dragging), cursor limit variants,
  dblclick = restore default width (collapsed → default too).
- Keyboard: Ctrl+B toggles left sidebar, Ctrl+Alt+B right (guarded against
  typing surfaces).
- Persist width + collapsed flags (`sntnl-code-layout` JSON v1); restore
  before first paint (inline in openPanel before any fetch).
- Acceptance: drag left sash to ~<85px → explorer snaps hidden; drag from
  edge → reveals at 170 and tracks; same on right (min 280 → snap <140);
  dblclick restores; Ctrl+B/Ctrl+Alt+B toggle; reload restores all;
  contract pins updated. Gate green.

### Chunk 2: Sidebar placement — either side, both sides
- Layout model `{left: [paneIds…], right: [paneIds…]}` for the two panes
  (`explorer`, `agent`); grid columns computed from the model (stacked
  panes on one side share that side's column, vertically split with their
  own horizontal sash + collapse per pane).
- Gesture: a ⇄ button in each pane's header (command, not drag — VS Code
  does the same) cycling left/right; when both land on one side they stack
  (order = move-time, newest below); persistence in the same layout JSON.
- Acceptance: all arrangements render and resize (L/R default, swapped,
  both-left, both-right); collapse works per pane in stacked mode; reload
  restores. Gate green.

### Chunk 3: Bottom panel + integrated terminal
- Center gains a bottom panel (grid row) hosting xterm on `/api/sntnl/term`
  (target picker from /term/targets; default first target). Top sash
  resize with snap-hide; Ctrl+` focus-aware toggle (show+focus if
  unfocused, hide if focused); maximize chevron (panel over editor);
  multiple terminal tabs (+ button; close per tab; names TERM 1..N).
- Terminal must not capture global shortcuts (reuse voice.js's .term-xterm
  guards pattern).
- Acceptance: run `echo hi` live in the browser harness; resize reflows
  (xterm fit); toggle + maximize + tabs work; hidden state persists.
  Gate green.

### Chunk 4: Center editor splits
- Editor area becomes a group grid (binary split tree, depth ≤ 2 → up to 4
  groups). Header buttons: ⫽ split right, ⫟ split down on the active
  group; each group = own CodeMirror instance + its own file (tree click
  opens into the ACTIVE group); sashes between groups (reuse sash module),
  dblclick equalize; closing a group's last file (or its × button)
  collapses it, neighbors reflow; SAVE routes to the active group.
- Persist the split tree + open files per group.
- Deferred inside this chunk: drag-tab 5-zone overlay (v2 — command
  splits first; the research digest's zone specs are ready when wanted).
- Acceptance: two files side-by-side + one below simultaneously; edits per
  group save to the right file; resize + equalize + close-reflow verified
  in harness; reload restores splits. Gate green.

### Chunk 5: Feel pass + QA sweep + docs
- Audit against the digest's six MVR lists (snap thresholds, sash size,
  hover delay, cursors, zero animation, persistence-before-paint); fix
  drift; run the full QA sweep; sync HANDOFF/TODO/ARCHITECTURE; memory.
- Acceptance: MVR checklist all green in a recorded harness pass.

## Decisions needed (defaults chosen; operator can override)

1. Terminal shell target — DEFAULT: first /term/targets entry (same as HUD
   dock). Option: per-workspace-root cwd local shell (needs backend cwd
   param — deferred unless asked).
2. Sidebar move gesture — DEFAULT: header ⇄ command button (VS Code uses
   commands too; drag-docking deferred).
3. Split creation — DEFAULT: command buttons v1; drag-tab 5-zone overlay
   deferred to a later pass.

## Deferred

- Drag-tab 5-zone split overlay (v2 of chunk 4).
- Panel relocation (terminal to left/right/top) — bottom only in v1.
- Per-view drag between sidebars (VS Code luxury; Cursor's is buggy).
- Activity-bar strip (icon rail) — revisit after the design agent's
  flow-visibility iterations land (may merge into that redesign).
