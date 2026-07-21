# S.N.T.N.L — TODO

Last updated: 2026-07-21 (presentation round @ 3076ad0) — two polish
batches today (gate 5248/4/0 both); all static JS/CSS/HTML, live on
reload.

## UX additions 2026-07-21 (@ 7bbead0) — 3 unrequested features

Operator invited 3 features; mockups first
(screenshot-refs/ux-additions-mockups.html), then built + verified:
1) QUEUE NEXT — turn-scheduled follow-ups: chips under the launch bar,
   clean finish launches the next, anything else PAUSES the queue
   (RESUME/CLEAR); race-guarded (finalize-vs-queue race found live);
   session-only, local RUN AGENT path only.
2) ACTIONS PALETTE — '>' in Ctrl+P or F1: fuzzy-run splits, dock, tabs,
   folds, views, rescan, guide/lens, settings, reset layout.
3) INSTRUCTION HISTORY — ↑ in an empty box recalls last 50 per root,
   Esc restores draft, arrows free inside a draft.
KEYS grid updated; debug seam grew runQueue/renderRunQueue.

## Worktree round 2026-07-21 (@ 535ff03) — the Termic-worktrees answer

Isolation was already sound at the service layer (12 worktree tests
green; live TRANSFER verified: plant → view → TRANSFER ALL → commit in
the real repo). Fixed the presentation/lifecycle gaps: TRANSFER ALL /
TRANSFER verbs in worktree mode (+tooltips), orientation line ("isolated
worktree · run N — TRANSFER copies a file into your tree"), spent/clean
worktrees end with an in-view DISCARD (were stranded until a reload
relisted them as stale), stale strip excludes the run under review
(DISCARD ALL could nuke it). NEW: ⑂ fork isolated on lanes + FORK on run
rows — refill instruction + arm ISOLATED, operator launches (Termic
duplicate-worktree, no auto-spend). Races stay QUEUED (needs concurrent
runs — architectural). Plus: full date-time hover on every compact time.
Note: an isolated qwen "write failure" was the 7B model emitting
write_file inside python fences — tool path is sound, recorded honestly.

## Presentation round 2026-07-21 (@ 3076ad0, cyan-audited)

Screenshot pass over every zone in the CYAN theme (operator's actual
theme). Fixed: terminal hardcoded amber fg/cursor (now reads
--text/--accent live); lane/agent titles crushed by full-length model
ids (title wins, engine tag ellipsizes); commit-message input squeezed
to ~8ch (owns its line, verdict buttons together right-aligned below);
ragged settings selects (fixed 92px label column); "1 commits"; empty
CHANGES/FOLDERS/TOOLS (0) headers → one "no file changes" line + dead
FULL DIFF hidden; run meta line one-line ellipsized (model ids broke
mid-token); "AGENT EDIT / DIFF.REVIEW" → "AGENT / RUN · REVIEW"; empty
editor points at CTRL+P; KEYS grid → seven no-wrap rows.

## Frontend deep polish 2026-07-21 (operator-directed, whole CODE cockpit)

Method: zone-by-zone browser drive of every control (top bar → explorer
tabs → center editor/terminal/cause-map → conductor views → keyboard) +
a full static read-through second auditor + termic.dev survey. All fixes
harness-verified live; gate 5248/4/0.

- [x] Correctness: renderWorktreeChanges stale-window guard (the ONE
      async rail render without one — a late isolated diff could clobber
      a switched root); delegated Enter/Space double-dispatch guard
      (event.defaultPrevented); launch-captured controls now lock
      TOGETHER during a run (model/host/EDIT joined root/ISOLATED —
      half-locked bar read as "these still steer the run"); persisted
      'terminal' center tab no longer restores into a docked layout;
      loadRoots/worktreeCount null-guards; split-sash keyboard resize
      (arrows/Home — pane sashes already had it).
- [x] Honesty: uncapped tool-call counter persisted per run
      (tools.total/calls_total) — TOOLS sections, agent cards and the
      replay lane disclose "showing first 60 of N" and "+N beyond the
      recorded trail"; read/write/command lists say when capped (50/30);
      conductor stats cell reads "OF N RUNS"; FILES cells mark "+" when
      any run's stored file list was capped at 100; AGENTS monitor says
      "LATEST 6 OF N"; ACTIVE tab no longer brands files "orphan" (red)
      when attribution's 50-run horizon is the real reason ("no recent
      run" + tooltip). Verified: /diff has NO hidden file-count cap
      (per-file truncation already disclosed) — counts there are true.
- [x] Consistency/a11y: focus ring on ALL synthetic role=button
      rows/chips/links; side/center tabs got hover states; lane file
      rows no longer inherit the static-tail cursor (they open diffs);
      bulk APPLY flashes APPLIED (was COMMITTED — same verb as per-file);
      ACTIVE headings use a real heading class, not code-project-empty.
- [x] Elevation: SETTINGS GEAR DEEPENED — TYPE (font/size/buttons) +
      VIEW (guide default, cause-map lens, terminal tab/dock, sidebar
      arrangement incl. both-one-side) + LAYOUT (RESET LAYOUT restores
      widths/split/dock/sides/center tab) + KEYS reference; popover got
      solid ground + scroll. Worktree strip count expands to the actual
      run list w/ per-row DISCARD. Queue bar turns green + labels "queue
      clear" at 100%. RUNS timeline rows lead with the run's last words
      (↳ …) like lanes. Tooltips on STOP/ISOLATED/⊚ CAUSE MAP/GUIDE.
- [x] termic.dev ports (survey: Termic = OSS Tauri conductor-alternative,
      very close cousin): Ctrl-click FILE PATHS IN TERMINAL OUTPUT open
      in the editor (xterm link provider; extension-required heuristic,
      :line jumps cursor; mapper harness-tested via debug seam — click
      activation code-reviewed); GATE-FIRST OFF chip now renders as a
      warning while autopilot is on ("a dangerous combination is never
      invisible"). NOT ported (already have better/equivalent): inline
      diff comments→send (exists), needs-you attention (exists), git-
      backed nav (ours is bounded+disclosed). WORTH A FUTURE LOOK:
      turn-scheduled message queue (queue follow-ups that fire when the
      agent finishes), prompt library on the $-picker, agent races
      (same prompt → N isolated worktrees → adopt winner).
- Ledger corrections (verified in source): manual-lane verdict chips
  already key on manual:<first-path> (stale entry dropped); projectChats
  already busts on window focus (residual: two visible windows ≤30s).

## QA SWEEP 2026-07-21 (cabc686..a44e250) — CLEAN @ gate 5248/4/0

- Findings: P0 none. P1 (both FIXED in-sweep): latent NameError in the
  utcnow migration (email_routes pending_30d/stale_30d untested branches
  — caught by an AST all-scopes import audit, now clean) + new API
  routes had no contract tests (6 added: auth on files/search/fuel/
  explain, heavy-dir pruning + truncation flags, search line-match/
  binary-skip/query bounds, explain 404, require_gate validate+persist+
  preserve, fuel shape). P2: search total-I/O now bounded at 64MB
  (fixed); badge poll on an expired session follows the app's standard
  login redirect (accepted); remaining 54 warnings are test-side
  (starlette per-request cookies, one monkeypatch coroutine) or
  third-party — none in production code.
- Skips (4) reviewed: all legitimate environment guards (ripgrep
  fast-path, Windows-only Ollama guard, python-docx, libmagic).
- utcnow deprecation retired: 78 prod sites + 6 test files → 191→54
  warnings.

## Post-completion enhancements 2026-07-21 (operator-picked 1-6) — ALL SHIPPED

- [x] Arc A "control & confidence" @ 1411e71: ■ STOP beside RUN AGENT
      (cancels the detached server run, persists aborted, autopilot
      withheld); attention badge on the CODE toggle (needs-you count +
      live pulse, 90s poll while the panel is closed); GATE-FIRST
      autopilot chip (require_gate on the grant — auto-commit only runs
      whose own gate ran green, shared detectRunGate).
- [x] Arc B "IDE staples" @ fe8bb31: Ctrl+P fuzzy quick-open (new
      GET /{root}/files, bounded+disclosed); Ctrl+Shift+F literal project
      search (new GET /{root}/search, binary-safe, capped+disclosed,
      opens at line); per-group FILE TABS (click/close/dirty-confirm,
      draggable into the split zones).
- [x] Arc C "guide v2": POST /runs/{id}/explain — the LOCAL qwen writes
      one plain-words sentence per changed file into run meta
      (write-per-note, resumable, never cloud, untrusted-diff guarded);
      auto-fires after guided runs, generated on demand in the cause-map
      dock; notes ride dock ↳ lines, lane-row hovers, and knot guide
      sentences. Verified live: real note cached + rendered.
- NOTE: Arc A/B/C include BACKEND routes (stop was existing; new: files,
      search, explain, autopilot require_gate) — production restart
      needed to serve them.

## CAUSE-MAP COMPOSITE arc (previous) — plan: docs/superpowers/plans/2026-07-21-ide-layout-arc.md

Operator blessed screenshot-refs/causemap-composite.html → "send it to
completion". Chunks 1-6 SHIPPED (each gate 5242/4/0, harness-verified):
- [x] C1 @ 5da59f8: VS Code sashes (snap-collapse/reveal, Ctrl+B/Ctrl+Alt+B,
      persistence-before-paint, 300ms hover delay, limit cursors).
- [x] C2-4 @ 8b1d94d: center tabs EDITOR·TERMINAL·⊚CAUSE MAP (persisted;
      file/review opens auto-switch to EDITOR; hidden editor truly
      collapses); integrated terminal on the HUD PTY protocol (xterm+fit,
      4-tab cap, target select, refit observer, tmux-safe Ctrl+B; verified:
      live bash, echo round-trip, 2 tabs); ACTIVE side tab (session-touched
      files, shared dots, run attribution, orphans, ✎ now, BY RECENCY,
      click→queue review).
- [x] C5-6 @ cabc686: CAUSE MAP loom (intent knots→threads→effect leaves,
      churn=width, repair=red, breathing live knot = the arc's one
      animation, frayed orphans, GUIDE toggle w/ template plain-words
      sentences, leaf→bottom dock w/ real diff + cause chain + live
      APPLY/REJECT + OPEN IN EDITOR, knot→run in CONDUCTOR); FUEL block
      (GET /api/sntnl/fuel ← codex CLI's own rate-limit telemetry from its
      session rollout logs, 60s cache; green→amber→red remaining bars +
      reset clocks; anthropic honestly 'no local telemetry'). BACKEND —
      needs production restart to serve /api/sntnl/fuel.
- [x] C7 DONE: sol ULTRA full-frontend review (378k tokens, ~22 P1/~28 P2;
      report tail of codex/scratch/code-frontend-review-codex-run.log; git
      verified clean; NO XSS sinks found — all rendering is textContent).
      FIX WAVE 1 SHIPPED (~25 findings): stopped-early runs persist as
      aborted; ask_user reads chunk.data + withholds autopilot;
      workspace_rejected aborts the stream; model captured at launch;
      truncated editor buffers are read-only (SAVE refused — was silent
      data loss); openFile/save request generations + dirty-buffer
      confirms (file & root switches); root switch resets dock/ACTIVE +
      re-renders root-scoped tabs; ACTIVE/CAUSE MAP no longer clobber the
      review-queue walk; loadRuns + scanChanges generation guards; queue
      verdicts pin their root + busy-guard + finally; terminal LOCAL
      option + await targets + close-index fix + 1013 tab removal +
      Enter-to-reconnect + per-session target; FUEL always renders
      (unavailable ≠ invisible); needs-you dismiss only after persist;
      cause-map keyboard + focus-visible + empty state + neutral gate
      copy + knot-group text fix; wheel reopens collapsed panes; lane
      review diff-truncation disclosure; blank-saved-tab restore; honest
      ACTIVE heading.
- [x] SOL LEDGER — FULLY CLOSED 2026-07-21 (all P1/P2/P3 fixed, commit
      5172404; see that commit message for the complete list). Backend
      additions: single-run GET sweeps liveness + `active` field, DELETE
      refuses in-flight runs (409), tree payload carries total/truncated.
- [x] DEFERRED FEATURES — ALL BUILT (same session, harness-verified):
      · CENTER SPLITS: ⫽ split right / ⫟ split down — two editor groups,
        each its own buffer/dirty/truncated state; focused group takes
        tree clicks + SAVE; draggable sash (dblclick equalizes),
        persisted direction+ratio; review view coexists.
      · DRAG-FILE 5-ZONE OVERLAY: drag a tree file over the editor —
        tinted half previews; right/bottom split-and-open, center/left/
        top open in place.
      · SIDEBAR PLACEMENT: ⇄ in each pane header — explorer/agent pane
        each pick a side, all four arrangements incl. BOTH ON ONE SIDE
        (grid re-orders, sash grow-direction follows, persisted).
      · TERMINAL DOCK: ⇓ DOCK pins the terminal as a resizable bottom
        strip under any center tab (⇱ TAB returns it); center tab hides
        while docked.
      · CONSTELLATION LENS: ✦ toggle in CAUSE MAP — the session as a
        radial map (center star, instruction orbits w/ guide voice, file
        stars dock their diff, gate pulsars, orphans outside the ring).
- [ ] (historical) sol ledger detail: P1: truncated-DIFF
      verdict blocking (needs backend flag through queue entries); review
      invalidation when the underlying diff changes mid-view; runAgent
      finalizer lock retention + captured-run finalization; detached-SSE
      [DONE] recognition (standing stream-resume item); chat↔root
      validation at attach; tree render generation; isolated-view
      diffPaths clear-before-fetch; failed-rescan stale actions. P2:
      per-surface render sequences (partial), pathsForRun claim helper,
      diffstat.total in count displays, dir-500 truncation row (backend),
      queueUiUpdaters pruning, comment-persist serialization, historical
      openers guard, terminal tablist a11y, overlay dialog focus/inert,
      sash keyboard resize, guarded-localStorage helper, review-prompt
      untrusted-data delimiters, commit ownership via runByPath, shared
      401 handling, panel-close terminal policy. P3: font whitelist
      validation, run-finalize diff reuse, skills/models fetch caching.
- DEFERRED (plan): editor group splits + drag-tab overlay; sidebar
      view-moving ⇄; panel relocation; M2 constellation lens.
- OPERATOR: FUEL backend needs a production service restart to go live
      (/api/sntnl/fuel) — everything else is reload-only.
- [ ] OPERATOR PICK AWAITED: flow-visibility design iterations (Fable
      design agent, 2026-07-21) — 5 full-page redesign mockups in
      screenshot-refs/flow-visibility-i{1..5}.html (+previews): i1 FLIGHT
      RECORDER (session timeline as center object) · i2 CAUSE & EFFECT
      (every change pinned to the instruction/decision that caused it;
      orphans visible — agent's #1 pick, structurally answers "why") ·
      i3 ALTITUDE (four zoom bands, one NEEDS YOU beacon) · i4 APPRENTICE
      (plain-words margin notes per hunk, glossary, GUIDE toggle — most
      shippable slice) · i5 TRACEDECK (spans waterfall, critical path).
      Theme: visibility into fast AI coding for seniors AND learners.

## Right-sidebar deep audit 2026-07-21 — COMPLETE (fix wave 1 shipped)

- Method: hands-on browser pass over EVERY sidebar control (census → toggles
  → picker/pills → staging → walk/keys → row verdicts → comments strip →
  conductor → monitor → register → restore) + parallel READ-ONLY sol ultra
  audit (prompt/log: codex/scratch/sidebar-audit-{prompt.txt,codex-run.log},
  ~40 findings, git verified clean after).
- [x] FIXED (wave 1, all browser-verified):
      · SSE `event: error` lines were invisible to the client — failed runs
        persisted as done and AUTOPILOT COULD COMMIT THEM; budget_exceeded /
        rounds_exhausted now log + mark "stopped early" (autopilot withheld);
        fallback/model_actual logged; workspace_rejected now fails the run.
      · CHANGES now always exits THIS RUN (the old checkpoint-diff fallback
        silently kept rendering the last run's diff; vestigial branch gone).
      · APPLY/REJECT-ALL stale-window guard (click mid-scan used to commit
        the PREVIOUS view's paths — reproduced live before fixing).
      · Staged-set hygiene: pruned against the live tree, row verdicts drop
        their path, selection survives a failed commit, in-flight double-
        click guard, bulk APPLY/REJECT settle queue entries like row ones.
      · Sumline says "N files · x/y reviewed" (same denominators as header).
      · "viewed" resets to pending when a file's diff changes.
      · Conductor claiming covers ALL runs — a file explained by any run no
        longer duplicates into "unattributed changes".
      · REGISTER CODEX RUN now also renders in CONDUCTOR (was unreachable
        on a fresh page — THIS RUN needs an in-session checkpoint pair).
      · ⊚ REVIEW inlines the actual diffs (PLAN mode strips bash so the old
        "run git diff" instruction was impossible), forces non-isolated,
        preserves the operator's draft + run mode, notes omitted files.
      · DELETE disabled on running runs; post-run CHANGED FILES rows fall
        back to the queue walk (old flat-card target was dead); Enter/Space
        on nested stage/APPLY/REJECT no longer hijacked by the row.
      · Run summary persisted+awaited BEFORE re-render (runs no longer show
        as manual until reload); isolated runs finishing under CONDUCTOR
        get a real worktree diffstat (was zero).
      · Lane attribution fetches 50 runs (was 10); conductor header says
        "20 of N runs"; agent log user-resizable; phases detect bash/python
        writes (all-EXPLORE bug); instruction/comment textareas resizable.
- [x] CLEANUP WAVE 2026-07-21 (same day, operator go): the deferred ledger
      is now FIXED except the four notes below. Landed (browser/DB
      verified): per-run token DELTAS (baseline snapshotted at run create —
      verified live: session at 1.77M cumulative, run recorded its own 30k;
      BACKEND — restart required), TOUCHED tracks edit_file + bash paths
      (backend `path` on write/edit results), ask_user rendered, root
      switch closes the center review, scanChanges root-generation guard,
      historical FULL DIFF is read-only, autopilot chat captured at launch,
      AUTO follows onto reused sessions (PATCH), NEEDS YOU renders all 50,
      q.order rebuilt before claiming, queue verdicts re-resolve entries
      after await, REJECT honors the reverted subset, cascade chat delete
      detaches the pill, delegated Enter/Space for synthetic buttons,
      divider pointercancel cleanup, queue-bar floor rounding, sparkline
      zero-height, monitor shows all 6 fetched.
- [ ] STILL OPEN (small, non-blocking):
      · stream-detach resume (P1-design): a dropped browser connection still
        reads as run end; needs /stream_status reconcile + resume UI.
      · (2026-07-21 polish batch closed the rest of this list: cap-display
        honesty shipped; manual-lane chip + divider keyboard were verified
        already-fixed/now-fixed; projectChats focus-bust confirmed in code —
        residual is only two simultaneously-visible windows within 30s.)

## Live smoke 2026-07-21 — COMPLETE (all flows on real qwen runs)

- [x] Model plug: 4070 LOCAL :17012 qwen2.5:7b-instruct (test-DB ollama-local
      disabled — it was dead; re-enable if ollama returns).
- [x] Verified end-to-end in the browser harness: conversation persistence
      across page loads (memory probe recalled run-1's file), live rescan,
      lane live action line, monitor tokens/engine/durations, ⊚ REVIEW
      one-click PLAN dispatch → verdict chip lands → click-through opens the
      run, autopilot grant → `auto:` commit w/ rev attribution → PAUSE,
      codex bridge: REGISTER form w/ real cookbook-h1 sol pair → 71%
      deterministic parse → local fill (+1 filled, cursor 31) → resume
      verified (cursor 31→45, no re-read).
- [x] BUGS FIXED (all static/sntnl/js/code.js; pins updated in
      test_sntnl_code_review_queue.py + test_sntnl_conductor_p3.py):
      1. MODEL:AUTO created model-less sessions → chat_stream 400 every run
         (autoModel() client-side resolution + on-400 session repair+retry).
      2. setActiveChat stripped chat meta → persisted session_id + autopilot
         grant lost on every page load (meta now kept).
      3. OPERATOR-REPORTED: new threads absorbed ALL old unreviewed counts —
         queueExtras now render as their own collapsed "unattributed changes"
         chapter, never inside the live chapter.
      4. review_of race (pendingReviewOf nulled before async runAgent read
         it) → verdict chips never landed on real dispatches.
      5. log_tail persisted w/o newlines (textContent concat) → chip/parse
         line-mining broken; now joined per log row.
      6. Live rescan only fired on write_file/edit_file — qwen writes via
         bash `echo >` were invisible; trigger widened to bash/python and
         the in-session running run always gets a lane (live action line
         was unreachable dead code before).
- [x] Harness: snap.py gained --then (ordered post-click actions),
      --wait-for/--wait-for-timeout (Python-side poll), --probe (transient
      UI capture per poll), 590s script timeout.
- [x] W1b mono skin SHIPPED (same session, later): lanes = borderless mono
      ledger + quiet timeline rail (b1+b2 from
      screenshot-refs/changes-w1b-iterations.html); scoped via new
      `code-ln-card` class — AGENTS monitor keeps its framed cards; ⊚
      REVIEW is a bare accent link inside lanes. Harness-verified.
- [x] P2 FIXED (same session): explicit model pick now PATCHes the reused
      chat session (model + endpoint) before the run; verified live —
      PATCH 200, session row updated, run attributed. AUTO still leaves
      the session's model alone. NOTE: the model picker is host-filtered;
      with only the 4070 endpoint enabled you must flip the host selector
      to 4070 to see (and pick) the qwen.

## View iterations (2026-07-20, after P3) — AWAITING OPERATOR PICK

- [x] ± counts coloured green/red everywhere (universal chip) @ 93d88a0.
- [x] THIS RUN iteration 1/3 — TIMELINE RAIL shipped live @ 93d88a0:
      run header (glyph/title/time/◆hash/gate/±) + C3 CHANGES/FOLDERS +
      TOOLS + LOG; rows share review-queue dots; ‹ › walk scoped to the
      run's files. window.sntnlCode.debug harness seam added.
- [x] THIS RUN — WINNER i1-b BUILT @ a471fb3 (gate 5226/4/0): flat
      replay from the new persisted meta.calls trail (timestamps swap to
      template phases on hover), boxed outcome strip w/ bare links,
      AGENTS monitor (i1-b live-tail cards; settled collapse to
      completion+run time, click expands tokens/files/tools/gate/commit;
      effort tag next to model; finish route stamps session token totals
      into run meta). Observational — no verdict controls on cards.
- [x] Test-flight feedback batch @ 74fa6e3 (gate 5228/4/0): chat runs
      reuse the chat's session (conversation persistence; chat meta
      merge route), debounced live rescan on writes, honest "N · showing
      100" counts, trailing-slash dir row fix, instruction text at body
      scale, TOUCHED as collapsible stacked column. NOTE: the 207-change
      scare was real-tree noise — the workspace root is the whole vault;
      consider a narrower root for day-to-day runs.
- [x] Codex bridge COMPLETE 2026-07-20 (fbdaf2f, 81b5b2a, 8ccd0be; gate
      5241/4/0): external-run registration + prompt/log doc links,
      deterministic exec-marker parser (header autofill, inferred-marking,
      gate detection; 85% confirmed on a real sol log), incremental
      cursor-checkpointed LOCAL fill (write-per-call, resume-from-cursor,
      never cloud), monitor surfaces (coverage tag, re-parse/fill links,
      dash-ringed inferred moments, REGISTER CODEX RUN form). Plan:
      docs/superpowers/plans/2026-07-20-codex-bridge.md. Needs service
      restart; live local-fill smoke rides the model-plugged smoke.
- [x] CHANGES TAB BUILT @ d722a6f (gate 5242/4/0): 5b2a4a v1 —
      provenance lane cards (conductor aesthetic; engine tag, gate chip,
      final-output line from log tail, live action while running) +
      manual lane; shared dots; real mtime ages (stale dims); ✓ staging
      into a STAGED zone, commit bar = APPLY STAGED (n); ⊚ REVIEW =
      one-click PLAN-mode review agent per lane; desk keys a/r/j/k in
      the center walk. Worktree view keeps flat cards. Frontend live on
      reload; mtime change needs restart. Verdict chips + vitals strip SHIPPED @ cf38bc3
      (review_of linkage, chip = review run's last words, breathing
      vitals line). Frontend COMPLETE — cold start = backend wiring only:
      service restart (mtime ages), model-plugged smokes (⊚ dispatch,
      autopilot auto-apply, local log-fill). W1b mono skin = optional.
- [ ] (superseded) CHANGES-tab FINALIST round (operator kept 2 stager / 4 freshness /
      5 provenance) — 3 variants each, AWAITING PICK:
      · changes-2-stager-iterations.html — 2a as pitched · 2b MULTI-SLICE
        (parallel named slices, each w/ own draft + APPLY) · 2c
        STAGE-BY-LANE (one-click chips stage an agent run's files, draft
        seeded from its instruction, rev attributed).
      · changes-4-freshness-iterations.html — 4a lanes · 4b DECAY
        GRADIENT (freshness bars drain w/ age, dashed DEBT line) · 4c
        TRIAGE BANDS (ACTIVE hands-off / READY walk / DEBT bulk verbs
        incl snooze).
      · changes-5-provenance-iterations.html — 5a flat lanes · 5b LANE
        CARDS (monitor-language cards w/ gate, APPLY LANE, doc links) ·
        5c TIMELINE BRAID (chronological segments by producer).
      All +preview PNGs. CROSS-BREEDS (operator-requested) on
      changes-crossbreed-iterations.html (+preview): A = LANE-CARD STAGER
      (5b×2c×4c — lane cards stage as units, red-gate lanes withhold the
      shortcut, DEBT band w/ bulk verbs), B = FRESH SLICES (2b×4b×5 —
      multi-slice staging over a freshness-ordered pending list w/ decay
      bars + provenance tags + DEBT LINE), C = BRAID STAGER (5c×2a×4a —
      chronological segments stage as units, draft composes from staged
      segment names). OPERATOR-DIRECTED combo 5b×2a×4a w/ DIFF-REVIEW
      AGENT on changes-5b2a4a-iterations.html (+preview): v1 REVIEW PER
      LANE (⊚ button on each card, verdict chips: clean / n findings),
      v2 STAGE GATEKEEPER (⊚ REVIEW STAGED beside APPLY, verdict prints
      into the draft, invalidates on restage), v3 REVIEW DESK (one
      dispatch desk w/ targets staged/lane/stale; findings land as
      resolvable needs-you items linking to exact diff lines).
      IMPLEMENTATION NOTE: review agent = PLAN-mode (read-only) run over
      the chosen diff, findings → comments/needs-you; observational —
      never blocks APPLY. EVOLUTION round on
      changes-v1v2-iterations.html (+preview) — cards + ⊚ review kept,
      2 elevating changes each: v1-i TRUST RINGS (gate+review+churn dial,
      STAGE ALL on high trust) + findings PINNED to file rows; v1-ii
      AUTO-REVIEW pipeline (queued→reviewing→verdict on land) + GHOST
      DIFF strips (churn shape band per card); v2-i COMMIT CONFIDENCE
      meter beside APPLY + ASK-THE-REVIEWER thread riding the draft/commit
      body; v2-ii STAGED DIFF read in place (flagged lines tinted) +
      SHADOW GATE (isolated-worktree test run on the staged set,
      advisory). FINAL v1-lineage round (operator dropped scores/dials)
      on changes-v1-final-iterations.html (+preview): v1A FLAG WALK
      (flagged-only ‹ › mode + plain-words verdict line per card), v1B
      FINDINGS→COMMENTS→REPAIR (findings land as real line comments;
      SEND FINDINGS TO AGENT files a repair run under the lane; fixed
      flags strike through when the line changes), v1C REVIEW LEDGER +
      DELTA RE-REVIEW (verdict history line; re-review sends only the
      diff since the last verdict). CORRECTED per operator: separate
      lineage sheets — changes-v1-iterations.html (v1.1 AS PITCHED /
      v1.2 REVIEW LENSES: quick-scan·deep·security per dispatch, chip
      names the lens / v1.3 REVIEWER ROSTER: pick qwen-free·haiku·sol per
      lane, disagreements visible) + changes-v1i-iterations.html
      (v1-i.1 PINNED FLAGS pure / v1-i.2 FLAG EXCERPTS in place w/
      per-flag fix-it actions / v1-i.3 FLAGS RIDE NEEDS YOU w/ severity
      words nit·concern, two-way resolve sync). Both +previews.
      WORKFLOW ROUND (operator: focus = workflow; catalogue by project →
      subcategories; one-click review agents) on
      changes-workflow-iterations.html (+preview):
      · W1 PROJECT LEDGER (operator spec) — projects → arcs → provenance
        sections (OPUS/CODEX/MANUAL); click task = expanded detail:
        project context (branch·gate·pending) + FINAL OUTPUT (agent's
        last message verbatim); ⊚ at every level.
      · W2 FLOW BOARD — four-stage board BUILDING→VERIFYING→YOUR
        REVIEW→COMMITTED per project tab; ⊚ ALL on the review column.
      · W3 WORK OUTLINE — one collapsible tree project→arc→task→file,
        ⊚ at any depth; node detail w/ last output.
      · W4 MISSION CONTROL — slim project strip (activity meters +
        attention dots) | selected project's running/review/outputs.
      · W5 PIPELINE PRESSURE (pure workflow) — per-project pipeline
        PROMPT→BUILD→GATE→REVIEW→COMMIT, node size/colour = queue
        pressure, click drains a stage.
      · W6 THE DAY SCORE (pure workflow) — projects as score tracks,
        marks (runs/gates/commits/reviews) flow to an amber now-line;
        stacked-at-now = needs you; hover mark = its story.
      12-UP ROUND (5×W1 + 5×W4 + 2 unique):
      · changes-w1-iterations.html — W1a spec build · W1b MONO MINIMAL
        (borderless mono outline) · W1c ONE-LINE LEDGER (project·arc·
        producer per line, needs-you-first) · W1d ledger + OUTPUT FEED ·
        W1e PROVENANCE EDGES (coloured left edges replace sections).
      · changes-w4-iterations.html — W4a split · W4b TAB DECK · W4c
        TRIAGE FIRST (needs-you on top, observation = one sentence) ·
        W4d PAIR WATCH (two projects side-by-side) · W4e CONSOLE MINIMAL
        (three status lines w/ last words).
      · changes-workflow-unique.html — U1 ORBIT (satellites fall inward
        prompted→committed, amber review ring = bottleneck) · U2 SHOP
        TAPE (append-only audit trail as the UI, ⊚ inline).
      All +previews. W1b DEEP-DIVE (5) on changes-w1b-iterations.html:
      W1b-1 as shown · W1b-2 TIMELINE RAIL (node lane carries state —
      green done / strobing running / amber needs-you — text stays mono)
      · W1b-3 DENSE STRIP (attention block first, zero blank lines) ·
      W1b-4 LOGBOOK (each task's last output line rides beneath it) ·
      W1b-5 FOLD-OPEN (selection unfolds in place, editor-fold style).
      THE DESK (designer's answer, full freedom) on changes-the-desk.html
      (+preview): one rail, three attention-weighted bands — NOW (one
      judgment at a time, inbox mechanics, a/r/s + ⊚ keys, agent story +
      final output leads, queue auto-advances), MOVING (live agents w/
      SSE stream tails ticking in place; finished work rises into NOW),
      LEDGER (W1b mono whisper of everything else; empty queue collapses
      the tab to one calm sentence). Rationale: prior rounds sorted
      state; the operator loop is notice→judge→act — the tab needed a
      focal point, real liveness, and narration. DESK ROUND (7) on
      changes-desk-iterations.html: D1 as pitched · D2 CONVERSATION
      (shop speaks in bubbles, verdicts are replies) · D3 CENTER-PANE
      DESK (diff IS the focus slot, verdict bar above it, rail thins) ·
      D4 SPINDLE (queue physical, cards peek behind) · D5 QUIET DESK
      (whole desk in W1b mono voice) · D6 SHIFT REPORT (dealer: living
      prose paragraph, bold nouns open things, keys as punctuation) ·
      D7 HEARTBEAT (dealer: breathing vitals strip + one interleaved
      agent stream + project chips). FUSION ROUND (desk × conductor)
      on changes-desk-conductor.html: C1 CONDUCTOR DESK (trust header
      breathes, NEEDS YOU feeds NOW, live chapter ticks, chapters =
      mono ledger; autopilot drains NOW) · C2 CHAPTER ZERO (the desk is
      the always-open first chapter; conductor unchanged below) · C3
      TWO INSTRUMENTS (rail = conductor story untouched; center pane =
      the desk/judgment; needs-you + file clicks feed one center
      queue).
- Superseded first-round sheet AWAITING PICK note:
      (`screenshot-refs/changes-tab-iterations.html` + preview):
      1 = QUEUE TREE (pre-approved: folder groups + tallies, queue bar,
      dots, ‹ › tree-order walk, commit bar), 2 = COMMIT STAGER (✓ stages
      files into a zone w/ live template commit draft; APPLY commits the
      staged set — deliberate slices of a big tree), 3 = STATUS LANES +
      PEEK (sticky DELETED/NEW/MODIFIED lanes, risk-first order, first
      hunk peeks inline on engage). Sheet 2
      (`changes-tab-iterations-2.html` + preview): 4 = FRESHNESS LEDGER
      (age lanes JUST NOW/TODAY/STALE, mtime tags, stale-cleanup nudge),
      5 = PROVENANCE LANES (grouped by producing agent run w/ engine tag
      + apply-lane action; manual + unattributed sink), 6 = FLOW READER
      (whole tree as one continuous diff doc, sticky headers,
      scroll-marks-viewed, a/r/j/k keys). Service RESTARTED onto the
      bridge build 2026-07-20 20:09 (routes live, zero tracebacks).
- Superseded refinement round (sheets kept):
      · `thisrun-i1-iterations.html` — i1-a AS PITCHED (4-line cards),
        i1-b LIVE TAIL (running agents grow a 3-moment replay tail,
        settled stay compact), i1-c HEADLINE BAR (full-width bar as the
        card spine, phase riding its end; 3 lines).
      · `thisrun-i2-iterations.html` — i2-a AS PITCHED (2-line ticker +
        sparkline), i2-b TICKER + PROGRESS BAR (operator-requested:
        line 2 leads with an i-1-style bar + n/N phase, ticker shares
        the line), i2-c ACTIVE/SETTLED SPLIT (full tickers for running,
        settled collapse to single dim rows).
      Direction standing: hyperlinks only for prompt .md / run log /
      session log; minimal judgment-call info (progress, phase, area,
      churn, gate); observational — no gates past launch permission.
      IMPLEMENTATION NOTES (binding for the build, whichever variant wins):
      · hover phase REPLACES the row's timestamp in place (not a tooltip);
        phases = explore/build/verify/repair/debug, template-derived.
      · in-app Claude/Opus runs = native telemetry (captured live, free).
      · external Codex runs = register run + link PROMPT + RUN LOG files;
        deterministic codex-log parse for tool calls first; LOCAL model
        (4070 qwen, ~115k ctx) fills gaps auto or on command — never
        cloud. Parse is INCREMENTAL + CURSOR-CHECKPOINTED: emit each tool
        call the moment it's seen, persist the last-line-read cursor, so
        a context-limit hit resumes from the cursor instead of
        restarting; chunks sized under the window. Inferred moments
        visibly marked (~, dashed node).
      · agent monitor is OBSERVATIONAL: the only gate is the initial
        launch permission; everything after is watch + step-in.

- Superseded: 2a variant sheet `thisrun-2a-iterations.html`
      (+preview) — all three variants carry the operator's asks:
      PHASE ON HOVER (explore/build/verify/repair/debug, template-derived
      from tool patterns, no LLM) + AGENT VIEW (engine badge; links to the
      PROMPT and RUN LOG documents; tool-call tracking).
      · 2a-i AGENT FOOTER — replay untouched, hover phase tag at row edge,
        agent card at bottom w/ coverage meter + RE-PARSE.
      · 2a-ii PHASE RIBBON + AGENT HEADER — lane colour-segmented by
        phase; provenance card leads at top.
      · 2a-iii SOURCE DOCK — slim dock opens PROMPT/LOG in the center
        pane; inferred moments dash-ringed w/ ~ on the lane.
      (Implementation notes moved up into the active monitor entry.)

- Superseded finalist round (kept for reference):
      · thisrun-1-rail-iterations.html — 1a AS LIVE, 1b GROUPED RAIL
        (folder groups + tallies, tools digest line), 1c VERDICT RAIL
        (outcome strip: gate/pending/decisions with jump links).
      · thisrun-2-storyboard-iterations.html — 2a FLAT REPLAY, 2b PHASED
        REPLAY (EXPLORE/BUILD/VERIFY/REPAIR from tool patterns, read
        bursts batched), 2c REPLAY + CODE PEEK (write moments expand
        their first hunk inline).
      · thisrun-4-blast-iterations.html — 4a GHOST TREE, 4b TWO ZONES
        (WROTE tree + evidence chips), 4c PROPORTION MAP (churn treemap,
        falls back to tree on big runs).
      Earlier 5-up overview sheet: thisrun-iterations.html.
      DROPPED by operator: DELTA LEDGER, DEBRIEF, MICRO-DIFF STACK,
      COMMIT DRAFT (as standalone; 2c carries the inline-hunk idea).
- [ ] CHANGES tab iteration — next round (QUEUE TREE semantics already
      operator-approved for review mode; awaiting its own candidates or a
      direct go to implement QUEUE TREE for the tab).

## CONDUCTOR sidebar (2026-07-20) — P1 + P2 + P3 COMPLETE

- [x] P1 — CONDUCTOR frame @ dd51c49 (gate 5206/4/0): trust header w/
      pulse + sparkline, NEEDS YOU strip, chapters = chats → chunks = runs
      → C3 files, commit attribution via apply flows (meta.commit_rev).
- [x] P2a — review queue folded into the live chapter @ b23e27a (gate
      5212/4/0): working-tree diff merges into a queue on every RUNS open;
      QUEUE TREE review-state dots (pending → viewed → applied/rejected),
      per-chunk reviewed tallies, PENDING REVIEW group for unattributed
      files, queue bar + reviewed count in trust header, NEEDS YOU
      pending-changes item; row APPLY/REJECT (single-path commit/revert,
      run attribution); queue reviews open commentable working-tree diffs
      in the center pane. Settled files stay on the board for the session.
- [x] P2b — center review pane walks the queue @ c32ae40 (gate 5215/4/0):
      ‹ › / "n of N" / APPLY / REJECT in the review-pane head, sidebar
      order, verdicts advance to the next unsettled file (wrap-back),
      worktree REJECT ban carried over. Contract pins in
      tests/test_sntnl_code_review_queue.py.
- [x] DECISION recorded in plan: CHANGES + THIS RUN segments retained as
      focused sub-views (bulk surface / checkpoint lens); no filter mode.
- [x] P3 — autopilot plumbing (gate TBD at close): chats meta column +
      timestamped autopilot toggle route; trust header ▶ AUTOPILOT/⏸ PAUSE
      bound to the live chapter's chat; finished non-isolated edit runs in
      a granted chat auto-commit their checkpoint-diff paths with run
      attribution; sntnl_needs_you table + list/post/resolve API; NEEDS
      YOU merges persistent decisions/gates/blocked (✓ resolve) with
      derived items; new non-blocking `request_decision` agent tool
      (CODE-path forced, plan-mode allowlisted); honest gate telemetry
      meta.gate from real test-runner exits → GATES header cell + chunk
      glyphs + chapter summary. Tests: tests/test_sntnl_conductor_p3.py.
      Layout fix: .code-diff-cards column clamped minmax(0,1fr).
- [ ] DEFERRED (recorded in plan): `sntnl gate-report` CLI hook for
      external gates; LLM summary polish; live auto-apply smoke rides the
      standing model-plugged smoke item.
- P2 polish notes: untracked directories surface as a single bare row
  (`deeply/` +0/-0 — server reports the dir, not its files); queue apply
  uses the default commit message (no per-row message input; the CHANGES
  view keeps the commit-message box for bulk applies).

## CODE-workspace t3 arc (2026-07-19) — COMPLETE

- [x] Chunk 1 — turn checkpoints @ 2b74300 (gate 5161/4/0):
      `services/workspace/checkpoints.py` (refs/sntnl/ckpt/<run>/<seq> via
      temp index), 4 admin-gated routes, HUD before/after capture + THIS
      RUN toggle + RESTORE PRE-RUN. Polish note: restore leaves
      pre-existing edits staged (read-tree to ref).
- [x] Chunk 2 — work log + files touched @ c87c68d (gate 5162/4/0):
      typed tool entries w/ exit markers + expandable output + in-place
      progress; touched-chip row (tool paths ∪ checkpoint diff); LAST RUN
      badges; restore now reloads open file. Server: additive `path` on
      tool_output. Also standalone: PTY tail-drain fix @ d8af886 (fast
      commands lost final output ~40%; root-caused from a "flaky" test).
- [x] Chunk 3 — persistent run history @ 65ec22f (gate 5169/4/0):
      WorkspaceAgentRun/sntnl_agent_runs (50-per-root retention pruning
      ckpt refs), 5 routes w/ lazy orphan sweep, RUNS rail (detail, SHOW
      DIFF from refs, delete).
- [x] Chunk 4 — skill picker + EDIT/PLAN modes @ 7b522f1 (gate 5182/4/0):
      $-picker over /api/skills/index (keyboard, 5-pill cap), server-side
      whole-block injection into context copy only (no replay
      double-inject), PLAN strips write_file/bash/python from tool set,
      meta{skills,run_mode} in history.
- [x] Chunk 5a — worktree backend @ d4c1846 (combined gate 5198/4/0):
      services/workspace/worktrees.py (data/worktrees confinement,
      per-file patch transfer w/ honest partial-apply), 5 routes. Built in
      PARALLEL with c4 in an isolated git worktree, folded back cleanly.
- [x] Chunk 5b — isolated-runs frontend @ 2f51b3b (gate 5203/4/0): ISOLATED
      toggle (create-fail = abort, never silent fallback), worktree diff
      view w/ per-file/all transfer + DISCARD, stale-worktree strip. Codex
      structure + operator directive: frontend is Claude's from now on.
- [x] Claude polish pass @ 6fe8d5b (gate 5203/4/0): RUN AGENT = the one
      filled button; PLAN active = warn; CHANGES/THIS RUN/RUNS segmented
      view group w/ lit active segment; THIS RUN = way back to isolated
      worktree diff (was unreachable); live pulse (reduced-motion
      guarded); worktree notice bar; TOUCHED eyebrow; pill radius fix.
- [x] Chunk 6 — diff line comments @ 1a58a3b (gate 5204/4/0, Claude-built):
      click-to-comment on diff lines w/ hunk-aware real line numbers,
      review strip SEND TO AGENT (prefills composer) + CLEAR, additive
      /runs/{id}/meta shallow-merge route (32KB cap), comments render in
      RUNS rail after reload.
- [x] Arc-close QA sweep DONE 2026-07-19 — **P0: none | P1: none** |
      P2: (1) checkpoint restore leaves pre-existing edits staged
      (cosmetic; checkpoints.py read-tree); (2) capture on very large
      repos can hit the 20s git timeout → run proceeds checkpoint-less
      (by design, logged in HUD); (3) direct-API concurrent runs on one
      root could interleave checkpoints/worktrees (UI serializes; admin-
      only surface); (4) repo lacks docs/QA SWEEP CHECKLIST.md — sweep
      dimensions applied manually, consider adding the file.
      XSS: no innerHTML/eval in new JS (textContent everywhere). No new
      egress. No git clean anywhere. SSE contract unchanged.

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
- [x] Chunk 2 — DB migrations + CalDAV schema — 2c172c6, gate 4987/4/0
      verified. FK-safe transactional rebuilds (also repairs DBs damaged by
      the old migration), url→base_url row copy, surrogate calendar-event
      IDs + (calendar_id, uid) uniqueness, explicit startup init_db().
- [x] Chunk 3 — session persistence honesty — 3a770ee, gate 5011/4/0
      verified. Transient incognito (memory-only messages, owner-scoped
      lease purge, legacy rows scrubbed per operator approval), DB-backed
      sidebar, locked+unique-temp 0600 auth/session writes, persistence
      failures surfaced on-stream, single compact endpoint.
- [x] Chunk 4 — agent events + cancellation — f5072c4, gate 5034/4/0
      verified. Tool tasks cancelled+awaited with the run, ui_control
      delivered exactly once (live event only), shared event allowlist in
      src/agent_events.py (agent_prep/tool_progress/budget_exceeded now
      forwarded), AI UI commands use real controls or fail honestly,
      replay capped 2000 events/4MiB + bounded subscriber queues.
- [x] Chunk 5 — voice correctness — 13bb9f3, gate 5054/4/0 verified.
      Streaming-partials ROOT CAUSE FIXED (4070 worker: off-loop serialized
      inference, priority finals, coalesced partials), honest browser/server
      provider flags + 503s, bounded TTS caches (server 256/7d LRU-TTL,
      client 32-entry SHA-256 profile keys + blob revocation), truthful
      voice acks. OWNER: 4070 STT redeploy at arc close
      (deploy/stt-4070/server.py).
- [x] Chunk 6 — async hygiene + shell robustness — 4993443, gate 5086/4/0
      verified. bcrypt/speech/monitoring/briefing off the event loop with
      timeouts, process-group TERM→KILL lifecycle on timeout/disconnect/
      cancel, PTY partial-write/EAGAIN handling, bounded shell output +
      incremental log tailing, dead ShellService removed.
- [x] CHECKPOINT after Chunk 6 — **ALL 19 P1s (18 review + 1 audit) FIXED**;
      chunk 7 dispatched under the operator's all-8 + no-spend-gates go
- [x] Chunk 7 — hardening sweep — 399f603, gate 5103/4/0 verified.
      Briefing SSRF: pinned-IP fetch + per-hop redirect revalidation
      (webhook_manager pattern); owner-scoped watchlists w/ legacy
      migration; bounded market cache/locks; service worker root-scoped
      (/sw.js + Service-Worker-Allowed, waitUntil-tied writes); modal
      close funnels through unregister; tile drag pointer-capture +
      shared cancel; concrete CGNAT IP literal scrubbed; URL sanitizer
      encodes %20 correctly.
- [x] ARC QA SWEEP (chunks 1-7 diff, 131 files / +10908 -1958) — P0/P1
      none. Verified cross-chunk: scope gates survived route rewrites,
      restricted_token threading, persistence-error events, migration
      ordering, no secrets/debug/out-of-scope files.
- [x] Chunk 8 — hash-pinned requirements DONE 2026-07-19 @ e767ec2:
      requirements-hashed.txt (101 pkgs, pinned to the gate-verified venv
      via pip-freeze constraints, 2070 sha256 hashes), fresh-venv
      --require-hashes install verified clean, regeneration recipe in
      docs/setup.md. Lesson: NEVER pip-compile the unpinned
      requirements.txt unconstrained (resolves untested versions,
      runs unbounded — looked like a hang).
- [x] Arc close 2026-07-19: sntnl.service restarted onto the new build
      (deep-review 1-7 + t3 arc together); API smoke green; operator
      scp'd deploy/stt-4070 server.py onto the 4070.
- [x] Post-arc fix @ b5ba563 (2026-07-19): diff-card grid squashed ~50+
      cards into 6px "scanline noise" slivers (grid-auto-rows auto +
      overflow-hidden 0-minimum; latent since sub-project G, exposed by
      the vault root's mass deletions) → grid-auto-rows: max-content;
      harness-verified. Skill picker trigger changed $ → / (operator).
- [x] 4070 STT redeployed + service restarted 2026-07-19; server verified
      up through the tunnel (auth-gated health reply).
- [x] Cockpit UX batch @ 4aa4714 (2026-07-19, Claude-built per frontend
      rule): resizable sidebars (drag, persist, dbl-click reset),
      FILES|PROJECTS tabs (projects → runs w/ status+time, click-through),
      post-run CHANGED FILES +A/-D folder tree in run console,
      collapsed-by-default diff cards w/ chevron + stacked APPLY/REJECT,
      Cursor-style git tint in explorer (M/U + dirty dirs). All
      harness-verified except the post-run tree block (fires only on a
      live agent run — verify when a model is plugged).
- [x] Chats batch @ 53d6b8b (2026-07-19, Claude-built): PROJECTS folders →
      chats → sub-chats (sntnl_workspace_chats, depth-capped CRUD, runs
      attach via meta.chat_id + composer pill; plan → executions model);
      wrap-safe diff headers at any width; APPLY/REJECT +2pt, danger-hover
      fixed; creation double-submit guard.
- [x] CONDUCTOR P1 @ dd51c49 (2026-07-20, operator-chosen design 6 of the
      sidebar iteration series — mockups in screenshot-refs/changes-*.html):
      trust header + sparkline + NEEDS YOU + chapters(chats)→chunks(runs)→
      files, commit-hash attribution via apply/transfer → run meta. Plan
      `docs/superpowers/plans/2026-07-20-conductor-sidebar.md`; REMAINING:
      P2 (fold CHANGES review-duality into chapters, QUEUE TREE semantics,
      center ‹ › nav), P3 (autopilot flag+PAUSE, needs-you queue table,
      gate events, auto-summaries).
- [ ] OWNER: interactive smoke after a model is plugged (voice partials
      check + CODE cockpit flows incl. the post-run CHANGED FILES tree +
      CONDUCTOR chapters with real chats).
- [ ] P2: auth sessions are in-memory — every service restart logs the
      operator out mid-flight (root cause of the 2026-07-20 "roots
      vanished / size dead" report; client now redirects on 401 @
      7292da3). Candidate fix: persist sessions across restarts (the
      remember-me seam) — small dedicated chunk, touch auth carefully.
- [x] PTY timeout test intermittent CLOSED @ f8aad7c (2026-07-20):
      reproduced 10/36 under 3-way contention stress; 0.05s timeout can
      kill the shell mid-first-statement → pgid file absent OR empty
      (redirect creates before ps writes) → legitimate no-survivors pass
      now recognized; 0/36 after. Stress lesson: concurrent pytest runs
      need separate --basetemp (shared /tmp/pytest-of prunes live dirs).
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
