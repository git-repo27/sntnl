# S.N.T.N.L Voice Settings — tab + HUD access — 2026-07-06

**Goal:** Voice configuration reachable everywhere the operator works: a Voice
tab in the classic Odysseus settings modal, plus buttons in the S.N.T.N.L HUD
(Audio I/O panel) and CODE workspace opening the same controls. Controls: mic
test (level meter + real transcription test), input-source selection, hotkey
setting, and a checkbox switching push-to-talk hold into press-to-toggle.
Approved by operator in-session (design + "add button in code and sntnl
front end as well").

## Settings contract (both chunks build against this, parallel-safe)

Server settings (src/settings.py defaults + `/api/auth/settings` GET/POST
merge, same as every existing key):
- `voice_hotkey`: KeyboardEvent.code string, default `"Space"`
- `voice_hotkey_toggle`: bool, default `False` (False = today's hold+tap;
  True = one press starts listening, second press stops)
- `voice_input_device`: mediaDevices deviceId string, default `""` (system default)
- `voice_input_device_label`: display label, default `""`

`stt_service.get_stats()` passes through `voice_hotkey`,
`voice_hotkey_toggle`, `voice_input_device` — the HUD already fetches
`/api/stt/stats` once at init; no new polling.

## Grounded facts (verified 2026-07-06 @ cf983d0)

- Settings modal: `static/index.html` ~1358 `settings-nav-item` buttons with
  `data-settings-tab` + matching `[data-settings-panel]` sections;
  `static/js/settings.js` wires tab switching at ~line 28.
- STT block (provider/model/language/enabled) markup lives in the modal, JS
  in settings.js (initSTT area ~1090-1130), loads via GET `/api/auth/settings`,
  saves via POST same URL, JSON body of just the changed keys (merge).
- HUD: `static/sntnl/sntnl.html` — Audio panel `#audio-panel` header with
  `#audio-title`; CODE panel header has `hud-mini-button` buttons
  (`#code-close` 241, `#code-scan` 261). voice.js fetches STATS_URL once in
  initVoice(); hotkey today is hardcoded `event.code === 'Space'` in
  onKeyDown/onKeyUp with `keyTargetIsTypable()` guard; tap mode
  (activateTapMode/VAD auto-stop/8s cap) already exists.
- Mic test transcription: POST `/api/stt/transcribe` FormData file →
  `{text, engine}`; fetch-side latency measurable like voice.js does.
- Tests: JS/HTML source-contract pins (textContent only, no innerHTML),
  settings defaults tests in pytest.

## Chunk A — classic Odysseus Voice tab (+ server keys)

Files: `static/index.html`, `static/js/settings.js`, `src/settings.py`,
`services/stt/stt_service.py` (get_stats passthrough only), tests
(`tests/test_voice_settings_defaults.py` new, stats-keys additions, HTML/JS
contract pins).

- New nav button `data-settings-tab="voice"` labeled VOICE + panel; MOVE the
  existing STT block markup into it (element ids unchanged — settings.js
  keeps working); add: input-device dropdown (enumerateDevices audioinput;
  saves deviceId+label), hotkey capture field (click → "press a key" → shows
  friendly name, stores event.code), `voice_hotkey_toggle` checkbox
  ("Hotkey toggles listening on/off instead of hold-to-talk"), mic test:
  live level meter (AnalyserNode, textContent/width only) + TEST button
  recording ~3 s through the SELECTED device → POST /api/stt/transcribe →
  shows transcript + engine + seconds. Save all via POST /api/auth/settings.
- Acceptance: defaults present in src/settings.py; get_stats returns the 3
  keys; HTML/JS contract pins (tab, controls, save body keys, no innerHTML);
  full gate green.

## Chunk B — HUD + CODE access + voice.js consumption

Files: `static/sntnl/sntnl.html`, new `static/sntnl/js/voiceSettings.js`,
`static/sntnl/js/voice.js`, `static/sntnl/css` if needed, tests (new
`tests/test_sntnl_voice_settings_contract.py`).

- Gear buttons: `hud-mini-button` "VOICE" in the Audio I/O panel header and
  in the CODE panel header row → open a small HUD popover (voiceSettings.js):
  same four controls as chunk A (device dropdown, hotkey capture, toggle
  checkbox, mic test with level meter + real transcription result). Loads
  current values from `/api/stt/stats` fields, saves via POST
  /api/auth/settings, and hands the new prefs to voice.js live (exported
  applyVoicePrefs seam — no page reload).
- voice.js: replace hardcoded `'Space'` with the configured code (guards
  unchanged: keyTargetIsTypable, Escape=cancel, Enter=confirm); toggle mode:
  when `voice_hotkey_toggle`, keydown starts tap-listening (existing
  activateTapMode w/ VAD auto-stop + 8 s cap as the runaway guard), next
  keydown stops; hold semantics disabled in that mode; device: getUserMedia
  `{audio:{deviceId:{exact}}}` with automatic fallback to default when the
  saved device is missing.
- Acceptance: JS contract pins (buttons exist in both panels, popover
  controls, stats-driven prefs, toggle-mode branch, device fallback);
  streaming/dictation paths unchanged when settings are defaults; full gate
  green.

Execution: chunks A ∥ B (disjoint files, contract above is the interface).
Codex implements; Claude reviews diffs, runs the gate, QA-sweeps, commits.

## Status 2026-07-06 — SHIPPED (chunks A ∥ B by Codex + orb pass by Claude)

- Chunk A @ 81029f7: Voice tab, mic test, device/hotkey/toggle controls.
  Codex deviation verified TRUE: index.html had NO set-stt markup — the STT
  settings JS was driving nonexistent elements; the tab resurrects it.
  **P1 found in review, fixed pre-commit:** voice_* keys missing from
  stt_service._load_settings whitelist → saved prefs never reached
  /api/stt/stats; Codex's test had stubbed _load_settings itself and masked
  it (test now patches the real src.settings.load_settings seam).
- Chunk B @ <this commit>: VOICE buttons (Audio I/O + CODE headers), HUD
  popover, applyVoicePrefs live-apply, configured hotkey, toggle mode
  (VAD auto-stop + 8 s cap retained as runaway guards), deviceId-exact mic
  with default fallback, hotkey hint line tracks the config.
- Related, same sitting @ 1f22909: dynamic voice orb (constellation web,
  luminous heart, 3-band audio; window.sntnlCore harness seam) — visually
  verified against the operator's Jarvis references via the browser harness
  (idle + speech screenshots; calibrated after a near-max overexposure pass).
- QA sweep (combined): P0 none | P1 1 found+fixed (whitelist above) | P2:
  deviceIds can rotate on permission reset (fallback path covers it);
  window.sntnlCore is page-global by design (sntnlTheme precedent).
- Gate: 4803 passed / 4 skipped / 0 failed.
