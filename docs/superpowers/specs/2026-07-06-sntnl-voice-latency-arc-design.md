# S.N.T.N.L Voice Latency Arc — 4070 GPU STT + streaming + voice AI actions

Design spec, approved by operator 2026-07-06 (session "sntnl-whisperflow").
Foundation research: WhisperFlow/Wispr-Flow local-clone brief (used as
inspiration, not as a guideline). Successor to the completed voice arc
(chunks 1–4) and voice addenda arc (V1–V3).

## Goal

Near-instant dictation and voice command execution in the S.N.T.N.L HUD.
Transcription moves from the ThinkPad CPU (~6–7 s for a 4 s clip, whisper
small) to the 4070's GPU (target: sub-second inference), with automatic
fallback to the local engine when the 4070 is away. Then live streaming
partials while speaking, then spoken AI actions ("deep research <topic>").

Operator constraints, in priority order:
a. security — no relaxation of the one-way network model;
b. cloud AI providers stay connected from the ThinkPad app (unchanged);
c. near-instant latency;
d. voice reaches every HUD surface, including AI-prompting actions.

## Non-goals / deferred

- **System-wide dictation client** (type into any app on the machine,
  WhisperFlow's core product): explicitly deferred. Later thin client
  reusing the same STT endpoints. Recorded here so the API shapes stay
  client-agnostic.
- openWakeWord / always-on mic: still UNDECIDED (operator privacy call).
- TTS on the 4070: out of scope (Kokoro CPU on ThinkPad is proven fine).
- LLM transcript cleanup, personal dictionary, snippets: not selected for
  this iteration.

## Architecture

```
4070                                      ThinkPad
┌──────────────────────────┐              ┌─────────────────────────────┐
│ stt-server (loopback     │   reverse    │ 127.0.0.1:17010  (tunnel end)│
│ 127.0.0.1:17010,          │◄─SSH tunnel──│        ▲                    │
│ faster-whisper CUDA,     │  (4070 dials │  stt_service router          │
│ bearer token)            │   out — the  │   remote (health-gated)      │
│ sntnl-stt-tunnel.service │   allowed    │   └─fallback→ local whisper  │
│ (systemd --user, ssh -R) │   direction) │  voice.js / WS streaming     │
└──────────────────────────┘              │  cloud providers: unchanged  │
                                          └─────────────────────────────┘
```

- The ThinkPad never initiates a connection to the 4070. The 4070's
  systemd unit holds `ssh -N -R 17010:127.0.0.1:17010 thinkpad` (existing
  alias, sshd :2222, existing keys) with keepalives,
  `ExitOnForwardFailure=yes`, `Restart=always`.
- Both listeners are loopback-only. No UFW, Tailscale, or bind changes on
  either machine.
- Because the ThinkPad can't reach the 4070, the 4070 pieces ship as an
  install bundle in this repo (`deploy/stt-4070/`) that the operator runs
  on the 4070 once (Mode B: proposed commands, operator keyboard).

## Components

### 1. `deploy/stt-4070/` — GPU STT server bundle (new)

- `server.py`: small ASGI app (FastAPI + uvicorn, pinned) wrapping
  faster-whisper on CUDA. faster-whisper is the same library already
  vetted and running on the ThinkPad — no new model-inference supply
  chain. Installed with pip inside a dedicated venv (workspace rule).
- Endpoints (bearer token required on all):
  - `GET /health` → `{status, model, device, loaded}`
  - `POST /transcribe` (16 kHz mono WAV/PCM body) →
    `{text, language, duration_s, inference_ms, segments}`
  - `WS /stream` (stage 2): client sends PCM chunks; server emits
    `{type:"partial", text}` during speech and
    `{type:"final", text, inference_ms}` at the end.
- Binds 127.0.0.1 only, hardcoded (refuses other binds by construction).
- Audio handled in memory / temp file deleted immediately after
  inference; no transcript or audio persistence; logs carry timing only,
  never content.
- `bench.py`: model benchmark (tiny/base/small/medium/large-v3) on a
  known clip; **adoption rule: largest model with p50 inference < 500 ms
  on a ~4 s clip.** Model is a server setting, mirrored in the app
  setting `stt_remote_model` for display.
- `install.sh` + two systemd user units (`sntnl-stt.service`,
  `sntnl-stt-tunnel.service`) + README. Install generates the shared
  token.

### 2. Auth token

- Random bearer generated at install; stored at
  `~/.config/sntnl/stt-token`, mode 0600, on both machines (operator
  copies it once during install — it crosses machines over the existing
  SSH channel, never through the repo or any log).
- Defense in depth: loopback + tunnel already bound exposure to local
  users; the token protects against other local processes.

### 3. ThinkPad — `stt_service` engine router (stage 1)

- New provider `remote` inside the existing `services/stt/stt_service.py`
  seam. Settings: `stt_remote_url` (default `http://127.0.0.1:17010`),
  `stt_remote_enabled` (default true — presence is detected, not assumed).
- Routing per request: if a health probe (200 ms timeout, result cached
  10 s) succeeds → remote with a **1.5 s hard budget**; any failure or
  timeout → mark remote down for a 30 s cooldown and transparently fall
  back to the local engine. The utterance is never lost.
- Existing latency ring/HUD gains an `engine` field ("4070" / "local") so
  the operator always sees which engine served and how fast.

### 4. Streaming path (stage 2)

- App WS endpoint `/api/stt/stream`; the app proxies frames to the remote
  `WS /stream`. If remote is absent, streaming mode is simply not
  advertised and voice.js uses the stage-1 POST path — one pipeline
  shape, two speeds.
- voice.js: while listening, mic chunks go out over the WS; partial text
  renders live in the existing HUD result strip. Speech end (existing
  silero VAD tap-to-talk) finalizes; the final transcript feeds the same
  downstream (command match → dictation → ack) as today.
- Mid-stream failure: client keeps the full local recording buffered and
  resubmits via POST — degraded latency, zero data loss.

### 5. Voice AI actions + navigation (stage 3)

- Extend the deterministic command table (voice.js) with **prefix-capture
  entries**: `"deep research <topic>"` → opens a chat session with the
  connected provider using a fixed prompt template around `<topic>`;
  `"search brain <query>"` → brain search UI pre-filled and executed.
- Deterministic matching stays first-class: nothing routes through an LLM
  unless the phrase explicitly invokes one. No model connected →
  spoken + visual "no model connected", no crash.
- Navigation vocabulary gaps (tabs/panels not yet voice-reachable) are
  enumerated at planning time from the actual DOM (code beats docs) and
  pinned by the existing JS contract-test pattern.

## Error handling summary

| Failure | Behavior |
|---|---|
| 4070 off / tunnel down | health probe fails → local engine, HUD shows "local" |
| Remote slow (> 1.5 s) | abort, local fallback, 30 s cooldown |
| WS drops mid-utterance | buffered recording resubmitted via POST |
| Token wrong/missing | treated as remote-absent; logged (no content) |
| "deep research" w/o model | spoken + visual error, no crash |

## Testing & gates

Per stage: full pytest gate green; router unit tests with a stubbed
remote (up/down/slow/bad-token); JS contract tests for streaming render,
engine label, and the prefix-capture grammar; measured latency from the
live HUD ring as acceptance evidence; QA sweep before commit. 4070-side:
bench.py output recorded in the plan; smoke = `curl` health + one real
transcription through the tunnel from the ThinkPad.

## Open items for planning

- **Base branch:** repo is currently on `feel-pass` (unmerged Anthropic
  subscription auth). Stage 3's "deep research" wants a connected
  provider, which that branch provides. Decide at planning time whether
  to merge `feel-pass` → main first or stack the arc on it.
- Exact stage-3 navigation vocabulary (enumerated from the DOM during
  planning).
