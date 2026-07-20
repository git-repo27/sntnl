# S.N.T.N.L — Architecture

*Sentinel Neural Terminal · one-person, privacy-first "Jarvis" — an AI
operating system for the operator's workspace. Written 2026-07-06 at
`main` == `hud-shell` == 4b235aa, gate 4652 passed / 4 skipped / 0 failed.*

## What it is, in plain language

A single local app that acts as the operator's command center: a sci-fi
HUD with a living orbital core, voice control, a searchable "second brain"
over notes/documents/memories and the Obsidian vault, a code workspace
that can host an AI editing agent, market dashboards with daily briefs,
system monitoring, a real terminal, and an SSH-friendly terminal UI — all
served from one machine, loopback-only, with zero idle network egress.
Cloud AI is optional and off by default; every feature that can work
without an LLM does.

## Big picture

```
 Browser (desktop app window / Firefox) or terminal TUI (`sntnl tui`)
   │  http://127.0.0.1:7000  (session auth; admin gates on anything shell-adjacent)
   ▼
 FastAPI app  (app.py · systemd user unit sntnl.service)
   ├─ routes/            ~60 route modules; sntnl_hud_routes.py = HUD backend
   ├─ src/               engine: agent_loop, chat pipeline, auth, tools, vectors
   ├─ services/          feature services: stt, tts, brain, market, workspace,
   │                     terminal, monitoring, memory, docs, search, shell
   └─ static/sntnl/      the HUD: sntnl.html + 14 ES modules (no framework)
   │
   ├─ data/app.db        SQLite: sessions, chat_messages(+FTS), notes, memories,
   │                     documents(+versions), model_endpoints, api_tokens,
   │                     calendars/events, integrations, scheduled_tasks…
   ├─ data/settings.json operator settings (workspace roots, stt model, keybinds…)
   └─ data/chroma·rag·cache·tts_cache·uploads   feature stores
   │
   ├─ [container] chromadb   digest-pinned, cap-drop ALL, loopback :8100
   │                         volume sntnl-chroma — vector store for brain search
   └─ [container] ollama     PARKED (stopped, no models). The "plug in a model"
                             option: digest-pinned 0.31.1, cap-drop ALL,
                             loopback :11434, 8GB cap, single-model env.
```

## Lineage

Fork of odysseus pinned at `35f867c` (audited clean 2026-07-05; never track
upstream `dev`). Everything S.N.T.N.L-specific was built as sub-projects
A–G on `hud-shell`, which `main` mirrors. Full history:
`docs/superpowers/plans/2026-07-05-sntnl-hud-shell.md` (ai-workspace vault),
plus the two arc plans in `docs/superpowers/plans/` here.

## The five Jarvis features → code

| # | Feature | Where it lives | Status |
|---|---|---|---|
| 1 | Second brain | `services/brain/vault_index.py`, brain seams in `routes/sntnl_hud_routes.py`, `static/sntnl/js/brainSearch.js`, chroma + fastembed | v1 live |
| 2 | IDE / replace Cursor | CODE panel `static/sntnl/js/code.js` + `services/workspace/`; agent = `src/agent_loop.py` via `/api/chat_stream` | built; waits on a plugged model |
| 2b | Market daily briefs | `services/market/daily_brief.py` (+ providers, watchlist, terminal_chart) | live, deterministic (no LLM) |
| 3 | Voice + local speech | `services/stt/stt_service.py`, `services/stt/vad.py`, `services/tts/tts_service.py`, `routes/stt_routes.py`, `routes/tts_routes.py`, `static/sntnl/js/voice.js` + `voiceCommands.js` | live: whisper STT, Silero VAD tap-to-talk, Kokoro TTS acks |
| 4 | System/AI dashboard | `services/monitoring/`, `services/hwfit/`, vitals/deck HUD modules | shipped (sub-projects A+B) |
| 5 | Orbital core UI | `static/sntnl/js/core.js` (WebGL) + `core2d.js` (fallback) + `sntnlCorner.js` + `audioReactive.js`; reacts to voice lifecycle and audio level | shipped; mockup-matching visual pass open |
| 6 | Terminal UI + operator CLI | `tui/` (Textual), `packaging/sntnl`, `packaging/sntnl.service` | shipped: browser open/start/stop/status/logs/url/tunnel plus `sntnl tui` |

## Surfaces

- **HUD** (`/sntnl`, `static/sntnl/sntnl.html`) — the main face: center
  orbital core (WebGL, 2D fallback when GL is unavailable), left rail
  (Second Brain trail + search), right rail (UPLINKS provider status),
  deck (intents), market/vitals panels, server-fed clock (immune to
  browser timezone spoofing), voice strip.
- **Focused mode** — persisted toggle strips the HUD to a corner orb
  (`sntnlCorner.js`); `/sntnl` stays the always-HUD escape hatch.
- **CODE panel** — file tree + vendored CodeMirror 5.65.21 + save; AGENT
  EDIT rail streams an agent run and renders git diff cards with per-file
  APPLY (scoped `git add -- <file>` commit) / REJECT (per-file restore,
  never `git clean`). Agent-cockpit layer (t3 arc, 2026-07-19): per-run
  checkpoints as hidden git refs (`services/workspace/checkpoints.py`,
  THIS RUN diff + RESTORE PRE-RUN), structured work log + touched-file
  chips from tool SSE payloads, persistent run history
  (`sntnl_agent_runs` + RUNS rail), `$`-skill picker + server-enforced
  PLAN mode (chat_stream `skills`/`run_mode` fields), isolated
  worktree-per-run execution with per-file transfer-back
  (`services/workspace/worktrees.py`, `data/worktrees/` confinement),
  and click-to-comment diff review that assembles the next agent
  instruction (comments persist on the run row's meta JSON).
- **Terminal dock** — xterm.js over an authed PTY WebSocket; SSH targets
  from `sntnl_ssh_targets` (argv-exec, regex-validated, admin-gated).
- **Terminal UI** (`tui/`) — Textual client for SSH sessions: vitals,
  S.N.T.N.L state/intents, read-only Second Brain search, market quotes,
  in-memory quote mini-chart, and deterministic daily brief queueing via
  scoped API token.
- **Operator CLI** (`packaging/sntnl`) — installed as `~/.local/bin/sntnl`;
  opens the HUD locally, starts/stops/statuses/logs the user service,
  prints loopback URLs and SSH tunnel recipes, and launches `sntnl tui`.
- **Classic** (`/classic`) — the inherited full chat UI (sessions,
  documents, email, calendar…); the HUD deep-links into it.

## Voice pipeline (no LLM required)

```
hold/tap SPACE → MediaRecorder + Silero VAD probe chunks
  → POST /api/stt/transcribe
  → services/stt (faster-whisper, CPU int8; stt_model="small",
     cache-first load — local_files_only=True, one-time download fallback)
  → transcript → static/sntnl/js/voice.js routes it:
       1. dictation  ("note …" / "capture …" / "remember …")
            → note via notes service, source="voice" → Second Brain trail
       2. commands   (voiceCommands.js table: open/close code, open/close
            terminal, focused mode, theme cyan/classic, market brief)
            → direct UI action, echo strip
       3. intent buttons (LLM synthesis — dormant until a model is plugged)
  → optional short acknowledgement via /api/tts/synthesize
     (local Kokoro GPU pipeline when available, Kokoro ONNX CPU fallback)
```

Precedence dictation > commands > intents is pinned by contract tests.
Latency is instrumented server-side (ring of last 20 runs in
`get_stats()`) and shown in the HUD ("HEARD · 1.4s"). Measured on this
ThinkPad (warm CPU, 4s clip): base ≈ 5.7s, small ≈ 7.1s — small adopted
for accuracy since commands use every-word matching. Audio is processed
in memory and discarded; the model loads without network. The orb also
watches mic input and TTS playback through `audioReactive.js`, then feeds
audio level into both WebGL and 2D core renderers; reduced-motion users
get an audio-still orb.

## Second Brain pipeline (retrieval-only, local)

```
GET /api/sntnl/brain/search?q=   (session user or sntnl:read token, owner-scoped)
  ├─ notes / memories / documents   SQL text match
  ├─ chat sessions                  name match → CHAT rows
  └─ vault                          chroma vector hits → VAULT rows
                                    (fastembed all-MiniLM-L6-v2, ONNX, local)
```

Vault ingestion: `services/brain/vault_index.py` walks `*.md` under
`sntnl_brain_vault_roots` (manifest-incremental by mtime, 512KB cap,
symlink-safe, excludes `.firecrawl/`, `_assets/`, `logs/`, `90-Archive/`),
chunks, embeds into a fingerprinted chroma collection. Reindex is a
manual admin route (`POST /api/sntnl/brain/reindex`) — no background
watcher in v1. First real index: 463 vault files in 146s. Indexed text
is data, never instructions; rendering is textContent-only. LLM answer
synthesis over results is deliberately deferred until a model is plugged.

## Agent / CODE pipeline (the "replace Cursor" flow)

```
CODE panel → POST /api/session (bare, skip_validation)
           → POST /api/chat_stream  (FormData: message, session, mode=agent,
                                     workspace=<root>, allow_bash, no_memory)
           → src/agent_loop.py
               · intent classifier picks tool set (files domain rules
                 include path-tokens and write-verb+code-noun phrasing)
               · ollama/OpenAI-compat endpoints use the fenced-block tool
                 path (native function-calling only when the endpoint is
                 explicitly marked supports_tools)
               · file tools confined by the workspace resolver
           → SSE stream → diff cards → APPLY / REJECT
```

Model resolution: session endpoint → `default_endpoint_id`/`default_model`
settings → `model_endpoints` rows (managed in settings UI or
`POST /api/model-endpoints`). **Current posture: no local LLM on the
ThinkPad** — verified 2026-07-06 that ≤4B models cannot drive the agent
protocol and 7B-class OOMs 14GB. RUN AGENT lights up when a model is
plugged: revive the parked ollama container (4070-class hardware), any
OpenAI-compatible endpoint, or a cloud provider via the UPLINKS device
flow. Everything downstream of the model is verified live.

## Data & settings

- `data/app.db` (SQLite) — the tables that matter day-to-day: `sessions`,
  `chat_messages` (+FTS5), `notes`, `memories`, `documents` +
  `document_versions`, `model_endpoints`, `provider_auth_sessions`
  (UPLINKS), `api_tokens`, `scheduled_tasks`/`task_runs` (intents),
  calendars/events, `integrations`.
- `data/settings.json` — operator-editable keys; the S.N.T.N.L ones:
  `sntnl_workspace_roots`, `sntnl_ssh_targets`, `sntnl_brain_vault_roots`,
  `stt_*`, `default_model`/`default_endpoint_id`,
  `agent_stream_timeout_seconds` and agent budgets. Documented in
  `SNTNL.md`.
- Vector data in the chromadb container volume (`sntnl-chroma`);
  embeddings cache under the app's HF cache dir; whisper models in the
  user HF hub cache (base + small, both cached — model switch is
  settings-only, no network).

## Security model (audited)

- Loopback bind + session auth; admin gates on terminal WS, workspace
  file APIs, SSH target management. Never `AUTH_ENABLED=false` off-loopback.
- One path resolver for agent tools AND the CODE panel: realpath
  containment, symlink-escape rejection, sensitive-path deny (`.ssh`,
  `.gnupg`, key material), size caps. Git runs argv-only, pathspec magic
  rejected, apply/revert scoped to reviewed files.
- Zero idle egress (connection-sampled); sanctioned egress: market
  fetchers, one-time model downloads. Whisper loads cache-only.
- Front-end renders untrusted text via textContent only.
- Containers digest-pinned, `--cap-drop ALL --security-opt
  no-new-privileges`, loopback port publishes, trivy-scanned (chromadb's 2
  perl-base CRITICALs documented + accepted, not in serving path).
- Two clean independent security audits (2026-07-06) closed the task;
  reopen only if the attack surface changes.

## Operations

```bash
systemctl --user {start,stop,restart,status} sntnl.service   # the app, :7000
journalctl --user -u sntnl.service -e                        # logs
sntnl {open,start,stop,status,logs,url,tunnel,tui}            # operator CLI
podman ps -a                                                 # chromadb (up) · ollama (parked)
cd 10-Projects/sntnl && .venv/bin/python -m pytest tests/ -q # the gate
```

Gate discipline: full pytest suite before any commit ("4652/4/0"-style
numbers, not adjectives). JS behavior is pinned by content-contract tests
(`tests/test_sntnl_*_contract.py`); an isolated e2e rig
(`ODYSSEUS_DATA_DIR=~/workspace/sntnl-test-data APP_PORT=7322`) plus the
self-driven Firefox/Xvfb harness (`ai-workspace/claude/tools/`) cover
live verification without touching real data.

## Known-open (2026-07-06)

Operator: plug a model for RUN AGENT + intent synthesis · set
`sntnl_ssh_targets` · optional localhost cookie exception.
Code: state-aware voice echo (P2) · vault-row deep links + `updated`
timestamps (P2) · skills rows in brain search (needs a SkillsManager read
seam). Future arcs: wake word, richer TTS controls, vault watcher, LLM
synthesis over brain results, orbital-UI mockup pass.
