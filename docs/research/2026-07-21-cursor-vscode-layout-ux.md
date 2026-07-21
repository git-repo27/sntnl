# Cursor / VS Code Layout Mechanics — UX Replication Digest

Researched 2026-07-21 (web agent, sources cited inline) for the CODE cockpit
IDE-layout arc. Cursor is a VS Code fork; its layout engine (workbench
"parts" + sash-based splitviews) is inherited wholesale, so VS Code
source/docs are ground truth. Build to VS Code behavior and you get
"Cursor feel" for free.

## 1. Sidebar collapse / reveal (snap behavior)

- Primary sidebar hard minimum width ~170px. The splitview implements
  **snap**: while dragging the sash inward, once the pointer passes half the
  minimum size (~85px from the edge), the sidebar snaps instantly to width 0
  and is hidden. Dragging back out past the same half-min threshold snaps it
  open at min width, then resizes continuously.
- **The sash never disappears** — when snapped closed, the 4px grab strip
  remains at the edge and drags to re-reveal.
- Other reveal paths: Ctrl+B toggle; clicking any Activity Bar icon reopens
  (clicking the active icon toggles closed); Ctrl+Alt+B for the secondary.
- Visual affordance when hidden: the Activity Bar stays visible.
- **MVR:** min-width clamp + snap-to-zero at half-min during drag; sash
  grabbable at the collapsed edge; one keyboard toggle; persistent icon
  strip whose clicks reopen/toggle.

## 2. Panel positions & the two sidebars

- Primary sidebar moves left↔right via menu command (`Move Primary Side Bar
  Right`) — a command, NOT a drag.
- The secondary sidebar always auto-positions OPPOSITE the primary; they
  never coexist on one side. Individual VIEWS drag between containers and
  locations persist; "Reset View Locations" restores.
- Cursor caveat: cross-sidebar view drag is flaky in Cursor — don't copy
  the bug.
- **MVR:** primary + optional secondary hard-wired to opposite sides; a
  menu command to swap sides; per-view drag is a v2 luxury.

## 3. Editor splits

- Create groups by command (Split Right/Down, Ctrl+\) or by dragging a tab
  into an editor: a **5-zone overlay** (center + 4 edges); edge zones split,
  center moves the tab. Edge band ≈ outer third; overlay is a translucent
  tint previewing the half you'd occupy — the preview IS the affordance.
- Groups sit in a grid; sashes resize live, no animation. **Double-click a
  sash equalizes** the two adjacent groups. Min group ~220×70px. Closing the
  last tab removes the group; neighbors reflow.
- **MVR:** drag-tab → 5-zone overlay with tinted half preview (outer ~30% =
  split, center = move); sash resize; close-last-tab collapses group;
  double-click sash equalizes.

## 4. Integrated terminal

- Bottom panel by default. Ctrl+` focus-aware toggle (shows+focuses if not
  focused; hides if focused). Ctrl+Shift+` new terminal.
- Panel resizes by its top sash (same snap-to-hidden). Maximize = chevron in
  panel title bar (instant, only when panel alignment is Center).
- Multiple terminals = tab list docked right of the panel; split via tab
  button / Ctrl+Shift+5 → side-by-side panes with own sash.
- The whole panel can move Left/Right/Bottom/Top; bottom alignment options
  Center/Justify/Left/Right.
- **MVR:** bottom panel with top-sash resize + snap-hide; Ctrl+`
  focus-aware toggle; maximize chevron; terminal tab list w/ split-in-pane.

## 5. Layout persistence

- Per workspace, silently remembered: sidebar/panel visibility+sizes, panel
  position/alignment, view locations, editor group grid + open editors,
  pinned tabs. Restored on reload, no "save layout" step.
- **MVR:** serialize {sidebarVisible, sidebarWidth, panelVisible,
  panelHeight, panelPosition, editorGridTree} to localStorage on every
  mutation (debounced); restore BEFORE first paint (no flash).

## 6. The overall "feel"

- **No animation on structural changes** — sash drags, toggles, maximize,
  splits all reflow instantly. Only transition anywhere: sash hover
  highlight `background-color 0.1s ease-out`. The absence of easing is why
  it feels like a tool, not a dashboard.
- **Sash hit target 4px** (straddles the border ~2px each side). Hover
  highlight appears after ~300ms delay (casual passes don't flash); on
  active drag highlights immediately.
- Cursors: `ew-resize`/`ns-resize`; at a size limit switch to directional
  `e-resize`/`w-resize`/... to signal "can only go this way". Sashes above
  content (z-index ~35).
- Double-click: sash → equalize; editor tab → expand group; panel tab →
  maximize panel.
- **MVR:** 4px sashes, ~300ms delayed hover highlight w/ 0.1s fade, correct
  cursors incl. limit variants, zero animation, double-click-to-equalize.
