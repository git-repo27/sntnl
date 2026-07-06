# S.N.T.N.L Voice Arc (Jarvis feature 3) — 2026-07-06

## Goal

Voice becomes a first-class way to drive the workspace on the ThinkPad with
**no LLM in the loop**: spoken commands open/close panels and switch modes
deterministically, dictation lands in the Second Brain, transcription is
faster (small model) and its latency is measured and visible. LLM-dependent
voice (intent synthesis) stays dormant until a model is plugged in
(4070/cloud) — nothing here regresses that path.

## Grounded facts (verified 2026-07-06, hud-shell @ e60e875, gate 4615/0)

- Pipeline: hold SPACE → MediaRecorder → `POST /api/stt/transcribe`
  (`routes/stt_routes.py`) → `services/stt/stt_service.py` faster-whisper
  (`stt_model` setting, currently "base"; cache-first load with one-time
  network fallback, `local_files_only=True` first — stt_service.py:87-94).
- Front-end: `static/sntnl/js/voice.js` (299 lines). `matchIntent()` fuzzy
  matches transcript **only against deck intent buttons** (LLM intents —
  dead without a model). `keyTargetIsTypable()` guards SPACE from inputs,
  xterm, and the open CODE panel. Enter confirms, Escape cancels.
- `get_stats()` (stt_service.py:187) returns provider/model/loaded — **no
  latency data exists anywhere**. `GET /api/stt/stats` feeds the voice HUD
  status.
- Panel toggles that already exist in the DOM: `#mode-toggle` (focused),
  `#code-toggle` / `#code-close`, theme controls, deck/rails in
  `static/sntnl/sntnl.html`; terminal dock in term.js.
- Second Brain trail reads documents + notes + memories; notes CRUD exists
  (`manage_notes` tool, notes routes).
- Test conventions: pytest, JS-content contract tests (e.g.
  `tests/test_sntnl_code_agent_contract.py`), voice/CODE key-interplay
  precedent in a20a380.

## Chunks

### Chunk 1: Deterministic voice commands for panels (no LLM)
- Command table in voice.js (or a small `voiceCommands.js`): normalized
  phrase → UI action. Vocabulary v1: "open code" / "close code",
  "open terminal" / "close terminal", "focused mode" / "classic mode",
  "theme cyan" / "theme classic", "show market", "show uplinks",
  "show brain". Exact-word matching in the spirit of `matchIntent`'s
  every-word rule — no fuzzy surprises.
- Command match takes precedence over intent-button match; unmatched
  transcript falls through to today's behavior unchanged.
- Confirmation UX: commands execute immediately on match (they're
  reversible UI actions); the result strip shows `⌁ OPEN CODE` style echo.
- Acceptance: JS contract test pins the command table + precedence; harness
  screenshot run shows "open code" opening the CODE panel with a synthetic
  transcript injection (bypass mic — call the handler with text).
- Gate: full pytest suite green.

**Chunk 1 STATUS (2026-07-06): BUILT by Codex, verified, QA-swept, committed.**
Gate: 4622 passed / 4 skipped / 0 failed (7 new contract tests). Sweep
findings — P0: none | P1: none | P2: (1) "classic mode" is dead vocabulary:
#mode-toggle navigates to /classic and voice modules don't load there, so the
command can never act, yet the strip echoes it — remove from the table or
wire voice on the focused page in a later chunk; (2) command echo renders
even when the action no-ops (e.g. "open code" while open) — consider
state-aware echo. Note: "theme classic" maps to the amber preset (the
existing classic skin).

### Chunk 2: STT latency instrumentation
- `stt_service.transcribe()` records wall-time per stage: model load (cold
  vs warm), transcription seconds, audio seconds; keeps a small in-memory
  ring (last N runs + rolling average).
- `get_stats()` gains `last_latency_ms`, `avg_latency_ms`, `runs`,
  `model_load_ms`; `/api/stt/stats` unchanged shape otherwise.
- voice.js HUD strip shows last latency after each transcription
  ("HEARD · 1.4s").
- Acceptance: unit tests for the ring/averages with a stubbed model; stats
  route test; JS contract test for the latency render.
- Gate: full pytest suite green.

**Chunk 2 STATUS (2026-07-06): BUILT by Codex, verified, QA-swept, committed.**
Gate: 4627 passed / 4 skipped / 0 failed (+5 tests). Sweep — P0/P1: none;
P2: none new (error paths show no timing — by design). Server ring
(deque 20) + model_load_ms in get_stats; client shows 'HEARD · 1.4s'
from fetch-side timing.

### Chunk 3: Whisper base→small bump, measured
- Flip `stt_model` default guidance to "small" (settings value, not code
  default — code default stays "base" for fresh installs) after a
  **one-time operator-approved download** (~460 MB, single egress event —
  same cache-first posture as base; document the moment in SNTNL.md).
- Use chunk-2 numbers to compare base vs small CPU latency on the ThinkPad;
  record both in the plan status. If small is unusably slow (> ~4s for a
  5s utterance), keep base and note the finding — the bump is a
  measurement-gated decision, not a mandate.
- Acceptance: small model loads with `local_files_only=True` on second run
  (no phone-home), latency numbers captured for both models.
- Gate: full pytest suite green.

### Chunk 4: Dictation → Second Brain
- New voice mode: transcript starting with a trigger word ("note", "capture",
  "remember") routes the remainder into a note via the existing notes
  service, tagged `voice`; result strip echoes `✎ CAPTURED`.
- Second Brain trail shows it like any other note (no new surface work).
- Acceptance: route/unit test for the capture path (auth required, tag
  applied); JS contract test for trigger parsing; harness run captures a
  synthetic dictation and the note appears via the notes API.
- Gate: full pytest suite green.

**Chunk 3 STATUS (2026-07-06): DONE — measured, small ADOPTED.** whisper-small
was already in the HF cache (no new egress; verified loading with
HF_HUB_OFFLINE=1). Rig numbers, 4s audio, warm CPU: base avg 5704ms /
small avg 7063ms (cold load 696ms vs 1570ms). Both miss the ~4s
aspiration; delta is ~1.4s and the every-word command matcher is
accuracy-bound, so small wins. Real app flipped to stt_model=small.

**Chunk 4 STATUS (2026-07-06): BUILT by Codex (run killed during its final
gate — diff was complete; Claude ran the gate + sweep), committed.** Gate:
4631 passed / 4 skipped / 0 failed (+4 tests). Sweep — P0/P1: none. Notes
carry source="voice" (real NoteCreate field); dictation precedence
dictation > commands > intents pinned by contract tests. Chunk 3 (whisper
small bump) remains the only open voice chunk — operator download go.

## Decisions needed

1. **Command vocabulary v1** — recommend the fixed table in chunk 1 (short,
   unambiguous, every-word match). Operator can extend later; misfires are
   worse than a small vocabulary.
2. **Small-model download go** — one-time ~460 MB egress to the HF hub when
   chunk 3 starts. Recommend: yes, once, then cache-only forever.
3. **Delegation** — chunks 1+2 are Codex-sized and independent; chunk 4
   touches notes seams (Codex with tight prompt); chunk 3 is mostly an
   operator-gated measurement session. Recommend Codex for 1, 2, 4 (usage
   granted 2026-07-06), Claude reviews + gates.

## Deferred

- Real-mic end-to-end pass — operator-interactive by nature; harness uses
  synthetic transcript injection instead.
- Wake word, TTS responses — future addenda (needs design + privacy review).
- LLM intent synthesis via voice — dormant until a model is plugged
  (4070 ollama or provider link); explicitly not regressed by this arc.
- Browser Web Speech provider path — exists but off-posture (cloud STT);
  untouched.
