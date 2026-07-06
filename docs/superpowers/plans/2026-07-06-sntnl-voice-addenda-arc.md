# S.N.T.N.L Voice Addenda Arc — VAD + speaking Jarvis + reactive orb — 2026-07-06

## Goal

Close the two open ends of the researched voice pipeline (`mic → [wake] →
VAD → whisper → … → TTS back`) that the voice arc skipped, plus make the
orb audio-reactive. Operator adopted (from the gated 2026-07-05 candidate
list): **silero-vad** (ONNX-vendored), **Kokoro TTS** (kokoro-onnx,
Apache, zero-GPL), **native Web-Audio AnalyserNode** (no dependency).
**openWakeWord stays UNDECIDED** (always-on mic = operator privacy call).

## Grounded facts (verified 2026-07-06)

- **Kokoro CPU feasibility: PROVEN on the ThinkPad.** kokoro-onnx 0.4.7
  (0.5.x has no py3.14 dist), model kokoro-v1.0.onnx (310MB) + voices bin
  (27MB) downloaded to ~/workspace/downloads (ONNX = data-only, tensorsafe).
  Benchmark (CPU): load 1.2s; 2.6s utterance in 2.4s (1.1x realtime);
  8.9s utterance in 6.9s (1.3x). Verdict: viable with sentence-streaming;
  keep spoken responses short. Sample: ~/workspace/sntnl-tts-sample.wav
  (voice am_michael).
- **espeakng-loader wheel is broken on py3.14** — its libespeak-ng.so
  bakes a CI data path. Working combo: wheel's lib_path + SYSTEM data at
  `/usr/lib/x86_64-linux-gnu/espeak-ng-data` (espeak-ng-data 1.52.0
  already installed) via `EspeakConfig(lib_path=…, data_path=…)`.
- **silero-vad pip package force-installs torch (~800MB) — do NOT use.**
  Vendor the ~2MB MIT ONNX model instead and run it on onnxruntime,
  already in the app venv via fastembed. Pin + sha256 the model file.
- tts_service.py already dispatches provider "local Kokoro" — the seam
  exists, the engine doesn't. Settings: tts_enabled/tts_provider/
  tts_model/tts_voice/tts_speed.
- voice.js pipeline + latency HUD from the voice arc; orb state hooks
  from af60de1 (voice lifecycle reactivity — state-based, not FFT).

## Chunks

### Chunk V1: Kokoro TTS engine behind tts_service (Jarvis speaks)
- venv: pin kokoro-onnx==0.4.7 (+ deps; NO torch). Model/voices moved to
  the app's model dir; loader uses EspeakConfig with the system espeak
  data path (document the wheel bug in code comment).
- tts_service "local" provider: lazy-load, sentence-split streaming
  synth, wav/pcm stream response; settings-driven voice/speed.
- First consumer: short spoken acks for voice commands + dictation
  ("code open" / "captured") — one sentence, no paragraphs.
- Acceptance: unit tests (stubbed engine) + route test; live latency
  logged like STT (ring). Gate: full suite green.

### Chunk V2: silero-vad tap-to-talk (auto speech-end)
- Vendor silero_vad.onnx (pinned release, sha256 recorded in-repo);
  thin onnxruntime wrapper in services/stt (no new heavy deps).
- voice.js: tap SPACE toggles listen; recording auto-stops on VAD
  silence (threshold + hang time), falls back to current hold-mode if
  VAD unavailable.
- Acceptance: wrapper unit tests w/ synthetic audio; JS contract tests
  for tap-mode; latency HUD unchanged. Gate: full suite green.

### Chunk V3: AnalyserNode audio-reactive orb
- Mic stream (while listening) and TTS playback (while speaking) feed a
  native AnalyserNode; FFT bands drive existing core uniforms (2D
  fallback gets amplitude only). Respect prefers-reduced-motion.
- No new dependency. Acceptance: JS contract tests; harness screenshot
  pass. Gate: full suite green.

## Status — ARC COMPLETE 2026-07-06

- **V1 DONE (2b28462, Codex):** Kokoro ONNX CPU engine behind the local
  provider (CUDA path untouched), espeak wheel-bug workaround, sentence
  concat, TTS latency ring, spoken HUD acks. Live synth 0.92s audio in
  974ms. Gate 4660/4/0 (independent rerun).
- **V2 DONE (7f2cfd3, Codex):** vendored silero v6.2.1 ONNX (sha256 in
  SOURCES.md) on existing onnxruntime; POST /api/stt/vad-probe; tap-SPACE
  auto-listen with VAD endpointing, hold-SPACE unchanged, countdown
  fallback. Gate 4672/4/0 (independent rerun).
- **V3 DONE (045f13d, Claude UI lane):** audioReactive.js AnalyserNode
  module; uAudio uniform (WebGL per-particle swell/size/bright), 2D
  amplitude swell; mic + ack playback seams; reduced-motion inert.
  Gate 4678/4/0.
- **Bonus (5161f2a):** `sntnl` terminal command (open/start/stop/status/
  logs/url/tunnel), SSH-session detection → tunnel recipe; loopback-only
  pinned by contract test. Gate 4683/4/0.

## Decisions

- Adoptions per operator 2026-07-06: silero-vad (onnx-vendored), Kokoro
  (kokoro-onnx), AnalyserNode. Wake word NOT adopted.
- Delegation: V1/V2 Codex-sized (usage granted); V3 = Claude UI lane.

## Deferred

- openWakeWord "hey jarvis" (privacy decision pending)
- Paragraph-length TTS, voice picker UI, 4070 GPU TTS (faster + nicer)
