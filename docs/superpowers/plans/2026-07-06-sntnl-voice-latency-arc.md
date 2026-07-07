# S.N.T.N.L Voice Latency Arc — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking. In this workspace the
> conductor delegates chunks to Codex per delegating-to-codex; each chunk below
> is one Codex-sized task.

**Goal:** Near-instant dictation and voice commands: STT moves to the 4070's GPU
over a reverse SSH tunnel with automatic local fallback, then live streaming
partials, then spoken AI actions ("deep research <topic>").

**Architecture:** A loopback-only FastAPI STT server on the 4070 is published on
the ThinkPad's loopback by a 4070-initiated `ssh -R` systemd unit (the allowed
network direction). The app's existing `stt_service` provider seam gains a
health-gated remote engine with a hard time budget and transparent local
fallback. Streaming re-transcribes the growing utterance buffer on the GPU and
pushes partials over a proxied WebSocket. Voice AI actions extend the
deterministic command table with prefix-capture entries that call existing
routes (`/api/research/start`, brain search).

**Tech Stack:** FastAPI + uvicorn (already in stack), faster-whisper (already
vetted, CUDA on 4070), `websockets` 16.0 (already pinned), systemd user units +
OpenSSH on the 4070. No new model-inference dependencies.

**Spec:** `docs/superpowers/specs/2026-07-06-sntnl-voice-latency-arc-design.md`
(base: main @ 025b508 — feel-pass merged, so connected cloud providers exist).

**Spec deviation (deliberate, better than spec):** clients keep sending the
browser's native `audio/webm` (MediaRecorder output) instead of 16 kHz WAV.
faster-whisper decodes webm today on the local path; client-side resampling
would add code and latency for nothing. The 4070 server accepts the same bytes
the local engine gets.

## Grounded facts (verified 2026-07-06 @ 025b508, gate 4749/4/0)

- `services/stt/stt_service.py` — provider dispatch per call from
  `src.settings.load_settings()`; `_transcribe_local` (temp file, deleted in
  `finally`); latency ring `deque(maxlen=20)` via `_record_latency(ms, audio_s,
  provider, model)`; `get_stats()` feeds `GET /api/stt/stats`.
- `routes/stt_routes.py` — `setup_stt_routes(stt_service, vad_probe=None)`,
  FastAPI `APIRouter(prefix="/api/stt")`; `/transcribe` returns `{"text": text}`.
- `static/sntnl/js/voice.js` (641 lines) — hold/tap SPACE → MediaRecorder →
  POST `/api/stt/transcribe`; flow in `onRecorderStop`: `parseDictatedNote` →
  `matchVoiceCommand` → `matchIntent`; fetch-side latency shown via
  `setVoiceStatusWithLatency(status, latencyMs)`; tap mode already emits
  ~400 ms chunks (`VAD_CHUNK_MS`, `requestTapChunk`) for VAD probes.
- `static/sntnl/js/voiceCommands.js` (98 lines) — `COMMANDS` array
  `{phrase,label,run}`, `matchVoiceCommand` (every-word containment, longest
  wins), `executeVoiceCommand(command)`.
- `static/sntnl/js/brainSearch.js` — `#brain-search` input, debounced
  `runSearch(query)` → `GET /api/sntnl/brain/search?q=`; renders into
  `#documents-list`.
- Deep research is fully built: `POST /api/research/start` (body
  `ResearchStartRequest`: `query` required, rest optional) launches an
  owner-scoped background job; `GET /api/research/status/{session_id}`;
  privilege `can_use_research`; no usable endpoint → HTTP error (client treats
  any non-OK as "no model").
- WS precedent: `_authenticate_term_websocket` in `routes/sntnl_hud_routes.py`
  (cookie → `auth_manager.get_username_for_token`, `_reject_cross_site`).
  `websockets` 16.0 installed (requirements.txt).
- Test conventions: `tests/test_sntnl_voice_commands_contract.py` (reads JS
  source, pins tables/behavior), `tests/test_stt_latency.py`,
  `tests/test_stt_vad_route.py` (route tests with stub services). Gate =
  `.venv/bin/pytest -q` (currently 4749 passed / 4 skipped).
- 4070 access: operator's `ssh thinkpad` alias exists on the 4070 (ThinkPad
  sshd :2222). ThinkPad cannot reach the 4070 — all 4070 steps are
  operator-run (Mode B).

## File map

| File | Responsibility |
|---|---|
| `deploy/stt-4070/server.py` (new) | GPU STT FastAPI app: /health, /transcribe, /stream WS; bearer auth; in-memory audio |
| `deploy/stt-4070/bench.py` (new) | model latency benchmark, prints adoption table |
| `deploy/stt-4070/requirements.txt` (new) | pinned: fastapi, uvicorn[standard], faster-whisper |
| `deploy/stt-4070/install.sh` (new) | venv + token gen + systemd user units, prints token-copy recipe |
| `deploy/stt-4070/sntnl-stt.service`, `sntnl-stt-tunnel.service` (new) | server unit; `ssh -N -R 17010:127.0.0.1:17010 thinkpad` unit |
| `deploy/stt-4070/README.md` (new) | operator install/verify steps |
| `services/stt/stt_service.py` (modify) | remote engine: health gate, 1.5 s budget, fallback, engine in ring/stats |
| `routes/stt_routes.py` (modify) | `engine` in /transcribe response; `/api/stt/stream` WS proxy |
| `static/sntnl/js/voice.js` (modify) | engine label; streaming mode (partials, WS, buffered fallback) |
| `static/sntnl/js/voiceCommands.js` (modify) | `PREFIX_COMMANDS` (deep research, search brain), capture support |
| `static/sntnl/js/brainSearch.js` (modify) | export `runVoiceSearch(query)` |
| `tests/test_stt4070_server.py`, `test_stt_remote_routing.py`, `test_stt_stream_proxy.py`, `test_sntnl_voice_prefix_contract.py` (new) | per-chunk acceptance |

Execution order: **Chunk 0 ∥ Chunk 1** (disjoint files) → **Chunk 2** →
**Chunk 3** → **Chunk 4 (operator, Mode B)**. Full pytest gate green before
every commit; one commit per chunk minimum.

---

### Chunk 0: 4070 GPU STT server bundle (`deploy/stt-4070/`)

Standalone deployable; zero app changes. Runs under its own venv on the 4070
but is unit-tested in the repo venv (fastapi + faster-whisper both present).

**server.py** — app factory so tests inject a stub transcriber:

```python
TOKEN_PATH = Path(os.environ.get("SNTNL_STT_TOKEN_PATH", "~/.config/sntnl/stt-token")).expanduser()
MODEL_SIZE = os.environ.get("SNTNL_STT_MODEL", "small")

def create_app(transcriber=None) -> FastAPI:
    app = FastAPI()
    app.state.transcriber = transcriber  # None → lazy real WhisperTranscriber

    def _check_token(authorization: str | None):
        expected = TOKEN_PATH.read_text().strip() if TOKEN_PATH.exists() else ""
        supplied = (authorization or "").removeprefix("Bearer ").strip()
        if not expected or not supplied or not secrets.compare_digest(expected, supplied):
            raise HTTPException(401, "bad token")

    @app.get("/health")
    def health(authorization: str | None = Header(default=None)):
        _check_token(authorization)
        t = _get_transcriber(app)
        return {"status": "ok", "model": t.model_size, "device": t.device, "loaded": t.loaded}

    @app.post("/transcribe")
    async def transcribe(request: Request, authorization: str | None = Header(default=None)):
        _check_token(authorization)
        audio = await request.body()
        if not audio:
            raise HTTPException(400, "empty audio")
        result = _get_transcriber(app).transcribe(audio)   # in-memory → temp file → unlink in finally
        return result  # {"text","language","duration_s","inference_ms"}
    return app
```

`WhisperTranscriber`: same load pattern as `stt_service._get_whisper` (CUDA
detect, `compute_type="float16"` on cuda, `local_files_only=True` first,
temp file deleted in `finally`). Logs timing only, never transcript content.
`__main__` runs `uvicorn.run(app, host="127.0.0.1", port=17010)` — host is a
constant, not configurable (loopback by construction).

**bench.py**: for each of `tiny base small medium large-v3`: load, transcribe
the clip 3× (arg `--clip`, default the repo-known jfk.wav path), print
`model | load_s | p50_infer_ms | text_head`. Footer prints the adoption rule:
largest model with p50 < 500 ms on a ~4 s clip.

**Units**: `sntnl-stt.service` (`ExecStart=%h/sntnl-stt/venv/bin/python
server.py`, `Restart=on-failure`); `sntnl-stt-tunnel.service`
(`ExecStart=/usr/bin/ssh -N -o ExitOnForwardFailure=yes -o
ServerAliveInterval=15 -o ServerAliveCountMax=3 -R 17010:127.0.0.1:17010
thinkpad`, `Restart=always`, `RestartSec=5`).

**install.sh**: copies bundle to `~/sntnl-stt/`, python venv + pinned pip
install, `python -c "import secrets;print(secrets.token_urlsafe(32))"` →
`~/.config/sntnl/stt-token` chmod 600 (skip if exists), installs+enables the
two user units, prints: token copy recipe (`scp -P 2222 ~/.config/sntnl/stt-token
thinkpad:~/.config/sntnl/stt-token` then `chmod 600` there) and verify steps.

- [ ] Write `tests/test_stt4070_server.py` first (importlib-load server.py by
  path; stub transcriber): 401 without/with-wrong token; /health 200 shape with
  token (point `SNTNL_STT_TOKEN_PATH` at a tmp file via monkeypatch);
  /transcribe 400 on empty body, 200 `{"text",...}` with stub; source-pin:
  `host="127.0.0.1"` literal present, no transcript logging (`grep` the source
  for forbidden `logger.*text` patterns as the leak tests do).
- [ ] Run `pytest tests/test_stt4070_server.py -v` → FAIL (no file); implement;
  → PASS.
- [ ] bench.py + units + install.sh + README (no unit tests for install.sh;
  README documents the manual verify).
- [ ] Full gate `.venv/bin/pytest -q` green → commit
  `feat(stt): 4070 GPU STT server bundle (deploy/stt-4070)`.

### Chunk 1: remote engine routing in `stt_service` (+ engine label)

Settings (read in `_load_settings`, same defaults pattern):
`stt_remote_url` default `"http://127.0.0.1:17010"`, `stt_remote_enabled`
default `True`, `stt_remote_token_path` default `"~/.config/sntnl/stt-token"`.

```python
HEALTH_TIMEOUT_S, REMOTE_BUDGET_S = 0.2, 1.5
HEALTHY_TTL_S, DOWN_COOLDOWN_S = 10.0, 30.0

def _remote_ready(self) -> bool:
    # cached: healthy answers are reused for 10 s, failures back off 30 s
    now = time.monotonic()
    st = self._remote_state  # {"ok","checked_at"} or None
    if st and ((st["ok"] and now - st["checked_at"] < HEALTHY_TTL_S)
               or (not st["ok"] and now - st["checked_at"] < DOWN_COOLDOWN_S)):
        return st["ok"]
    ok = False
    try:
        r = httpx.get(url + "/health", headers=self._remote_headers(), timeout=HEALTH_TIMEOUT_S)
        ok = r.status_code == 200
        self._remote_model = r.json().get("model") if ok else None
    except Exception:
        ok = False
    self._remote_state = {"ok": ok, "checked_at": now}
    return ok
```

`transcribe()` change, provider `"local"` branch only: if remote enabled +
token file readable + `_remote_ready()` → `_transcribe_remote(audio_bytes)`
(POST raw body, `timeout=REMOTE_BUDGET_S`); on ANY exception/non-200: mark
`_remote_state = {"ok": False, ...}` and fall through to `_transcribe_local`
with the same bytes — the utterance is never lost. Record latency with
`provider="remote"`; add `self.last_engine` (`"4070"` / `"local"`).
`get_stats()` gains `"engine": self.last_engine`, `"remote_available"`,
`"remote_model"`. Route `/transcribe` response becomes
`{"text": text, "engine": stt_service.last_engine}` (additive). voice.js:
`setVoiceStatusWithLatency(status, latencyMs, engine)` renders
`HEARD · 0.4s · 4070` when engine present (from the JSON payload).

- [ ] Write `tests/test_stt_remote_routing.py` first (monkeypatch `httpx.get`/
  `httpx.post`, temp token file): remote healthy → remote text + engine
  "4070" + ring provider "remote"; remote 500/timeout/bad-token → local
  fallback + engine "local" + down-cooldown honored (second call within 30 s
  makes no health request — count calls); no token file → straight local, no
  HTTP at all; stats keys present. Route test: response has `engine`.
- [ ] Run new tests → FAIL; implement service + route + voice.js label;
  extend `tests/test_sntnl_voice_commands_contract.py`-style pin for the
  3-arg `setVoiceStatusWithLatency` render (new file or existing latency
  contract test).
- [ ] Full gate green → commit
  `feat(stt): health-gated 4070 remote engine with local fallback + engine label`.

### Chunk 2: live streaming partials (WS end-to-end)

Server (`deploy/stt-4070/server.py`) `WS /stream`, token via first message
`{"type":"auth","token":...}` (browser WS can't set headers; the app proxy
sends it): then binary frames are appended to a buffer (concatenated
MediaRecorder webm chunks = valid stream from chunk 0 — same property the
blob relies on today); every append where `len(buffer)` grew ≥ ~15 kB since
last pass, re-transcribe the whole buffer and send
`{"type":"partial","text"}`; on `{"type":"end"}` → final transcribe →
`{"type":"final","text","inference_ms"}` → close. Re-transcribing the full
buffer each pass is deliberate: GPU makes it cheap for <30 s utterances and
avoids chunk-boundary word breakage.

App proxy `WS /api/stt/stream` in `routes/stt_routes.py`: authenticate like
`_authenticate_term_websocket` (cookie session + cross-site reject — import
or mirror that helper); refuse (code 1013) unless remote is ready
(`stt_service._remote_ready()`); connect to
`ws://127.0.0.1:17010/stream` via `websockets.connect`, send auth message with
the token, then pump frames both directions until either side closes.
`/api/stt/stats` gains `"streaming": <remote ready>`.

voice.js: when `stats.streaming` and recording starts, open
`new WebSocket('/api/stt/stream')`; the existing tap-mode chunk timer cadence
(`VAD_CHUNK_MS`) also feeds `dataavailable` chunks to `ws.send(blob)` while
still pushing to `state.chunks` (the buffered copy is the fallback); render
`{"type":"partial"}` text live into `refs.resultText`; on stop send
`{"type":"end"}`, use the `final` text in place of the POST result and skip
the POST. Any WS error/close before `final` → fall back to today's POST with
the buffered blob. Hold-mode (no chunk timer) starts a 400 ms
`requestData` interval too when streaming is on.

- [ ] Write `tests/test_stt_stream_proxy.py` first: server-side WS tests with
  stub transcriber via `TestClient.websocket_connect` on the deploy app (auth
  message required → else close; chunks → ≥1 partial; end → final shape).
  Proxy tests: fake remote WS (spin a `websockets.serve` on an ephemeral
  loopback port, monkeypatch `stt_remote_url`); unauthenticated client
  rejected; remote-down → close code 1013; happy path pumps
  partial/final through.
- [ ] Run → FAIL; implement server WS + proxy + voice.js streaming mode.
- [ ] JS contract test pins: WS URL literal, partial render call, buffered-POST
  fallback branch, `type":"end"` send.
- [ ] Full gate green → commit
  `feat(stt): live streaming partials — GPU WS through app proxy with buffered fallback`.

### Chunk 3: voice AI actions (prefix capture) + brain search hook

`voiceCommands.js`:

```javascript
export const PREFIX_COMMANDS = [
  { prefix: 'deep research', label: 'DEEP RESEARCH', run: runDeepResearch },
  { prefix: 'search brain', label: 'SEARCH BRAIN', run: runBrainVoiceSearch }
];

// after exact-command match misses, longest matching prefix with a
// non-empty remainder wins:
export function matchVoiceCommand(transcript) {
  /* existing exact logic … returns {command, capture:null} shape now */
  const spoken = normalize(transcript);
  for (const command of [...PREFIX_COMMANDS].sort((a, b) => b.prefix.length - a.prefix.length)) {
    if (spoken.startsWith(command.prefix + ' ')) {
      const capture = spoken.slice(command.prefix.length + 1).trim();
      if (capture) return { command, capture };
    }
  }
  return null;
}
export function executeVoiceCommand(match) {
  if (match?.command?.run) match.command.run(match.capture);
}
```

(Exact commands keep precedence; return shape unifies to
`{command, capture}` — voice.js call sites updated in the same chunk;
dictation triggers still run first in `onRecorderStop`, unchanged.)

`runDeepResearch(topic)`: `fetch('/api/research/start', {method:'POST',
credentials:'same-origin', headers:{'Content-Type':'application/json'},
body: JSON.stringify({query: topic})})` → OK: echo `⌁ DEEP RESEARCH` +
`speakAck('research started')`; non-OK/network: status `NO MODEL CONNECTED`
+ `speakAck('no model connected')` (client treats any failure as no-model —
matches error-handling table in the spec). Async result lands in the
research library like panel-started runs.

`brainSearch.js`: export `runVoiceSearch(query)` = set `refs.input.value`,
call the internal debounced search immediately;
`runBrainVoiceSearch(capture)` in voiceCommands imports it, echo
`⌁ SEARCH BRAIN` + ack `searching`.

- [ ] Write `tests/test_sntnl_voice_prefix_contract.py` first: pins
  PREFIX_COMMANDS table (both entries), longest-prefix + non-empty-capture
  rules, exact-over-prefix precedence, `/api/research/start` URL literal,
  no-model ack string, `runVoiceSearch` export + import wiring, and that
  voice.js call sites use the `{command, capture}` shape.
- [ ] Run → FAIL; implement; update `COMMAND_ACKS`/call sites in voice.js.
- [ ] Full gate green → commit
  `feat(voice): prefix-capture AI actions — deep research + brain search by voice`.

### Chunk 4: 4070 install + measured adoption (operator, Mode B)

- [ ] Operator runs `deploy/stt-4070/install.sh` on the 4070 (proposed
  commands, one at a time), copies the token per the printed recipe.
- [ ] Operator runs `bench.py`; record the table IN THIS PLAN; set
  `SNTNL_STT_MODEL` per the adoption rule (largest p50 < 500 ms).
- [ ] ThinkPad smoke: `curl -s -H "Authorization: Bearer $(cat
  ~/.config/sntnl/stt-token)" http://127.0.0.1:17010/health` → 200; one real
  spoken utterance in the HUD showing `· 4070` and sub-second latency; pull
  the tunnel down (`systemctl --user stop sntnl-stt-tunnel` on the 4070) →
  next utterance shows `· local` (fallback proven live).
- [ ] Record measured numbers here; docs pass: SNTNL.md settings table +
  ARCHITECTURE.md voice section (already flagged stale pre-addenda).

## Status 2026-07-06 — chunks 0-3 SHIPPED (Codex ×4, reviewed+gated by Claude)

- Chunk 1 remote routing: 255b105 (gate 4758/4/0)
- Chunk 0 server bundle: 395e756 (worktree gate 4757/4/0; + Claude fix:
  startup model preload — lazy first-load always blew the 1.5 s budget)
- Chunk 2 streaming: 18227c0 (gate 4781/4/0; + Claude fix: 4 s watchdog on
  the final await — black-holed tunnel must fall back, not hang)
- Chunk 3 voice AI actions: ffb9ec3 (gate 4788/4/0)
- Codex "3 skipped" reports were concurrency artifacts; every Claude-run
  gate showed the canonical 4 skips.

**QA sweep (combined diff 14c9ecf..ffb9ec3): P0: none | P1: none | P2:**
1. server.py /stream: unbounded per-connection audio buffer (authenticated
   loopback only; client bounds utterances) — add a max-buffer cutoff.
2. Sync httpx in async routes (0.2 s health probe, 1.5 s remote POST)
   blocks the event loop — same class as the pre-existing local-whisper
   blocking, not a regression; consider an asyncio.to_thread pass.
3. voice.js handleCommandRunResult catch labels every prefix-run rejection
   NO MODEL CONNECTED — wrong label for "search brain" (practically
   unreachable: runSearch swallows network errors).
4. voice.js reads stats.streaming once at init — a 4070 that comes up
   later isn't used for streaming until HUD reload (fast POST path still
   engages via per-request health probe).

Chunk 4 (operator, Mode B) remains: install on 4070, token copy, bench →
model adoption, live tunnel smoke + fallback proof. Record numbers here.

**Chunk 4 findings 2026-07-06:** bench on the real 4070 (device=cuda,
float16): tiny 89.1 / base 120.2 / small 147.5 / medium 289.1 / large-v3
478.1 ms p50 on the 4 s jfk clip — **large-v3 ADOPTED** (rule: largest
< 500 ms). Install snags: (1) health curl during the first-boot model
download window looks dead — expected, preload precedes bind; (2) **port
7010 on the 4070 was held by Cursor → bind Errno 98 crash loop**; moving to
17010 collided AGAIN with the same Cursor PID within minutes. TRUE ROOT
CAUSE: **Cursor runs a Remote-SSH session into the ThinkPad and its
auto-port-forwarding mirrors any new ThinkPad listener back onto the 4070**
— so whatever port our reverse tunnel publishes on the ThinkPad instantly
gets bound on the 4070 by Cursor, beating the server to it (and creating a
packet loop that made tunnel curls time out). STRUCTURAL FIX: asymmetric
ports — the 4070 server binds **17011** (never appears on the ThinkPad, so
never mirrored), the tunnel publishes it as **17010** on the ThinkPad
(`-R 17010:127.0.0.1:17011`); app default stt_remote_url stays 17010.
Cursor may mirror ThinkPad:17010 freely — nothing on the 4070 uses it.
EPILOGUE: asymmetric ports alone did NOT suffice — Cursor's hybrid
auto-forward source scans terminal output for `127.0.0.1:<port>` strings, so
it forwarded 17011 minutes after it first appeared in session output. Final
resolution: operator added `remote.portsAttributes` onAutoForward:ignore
rules for 7010 + **17010-17019 (now the reserved sntnl tunnel range, see
deploy/stt-4070/README.md)** and quit/reopened Cursor to release the live
forwards. Auto-forwarding itself stays ON for the operator's other work.

**LIVE END-TO-END VERIFIED 2026-07-06 (from the ThinkPad, through the
tunnel): health `{"model":"large-v3","device":"cuda","loaded":true}`; real
transcription of the 11 s jfk clip = 771 ms wall / 696.5 ms GPU inference.**
(Baseline being replaced: ~7 s for a 4 s clip on ThinkPad CPU.) Remaining
operator taste checks: HUD utterance showing `· 4070` + streaming partials,
then tunnel-stop → `· local` fallback proof.

## Self-review notes

- Spec coverage: bridge (chunk 0 units), router+budgets+HUD engine (1),
  streaming+buffered fallback (2), AI actions + no-model path (3), bench
  adoption rule + live verify (4). Deferred items untouched. ✔
- Deviation from spec recorded up top (webm over WAV). Token-over-header
  limitation for browser WS handled via proxy-injected auth message. ✔
- Type consistency: `{command, capture}` shape change is contained to chunk 3
  and updates all call sites in the same commit. ✔
