# S.N.T.N.L — HANDOFF

Last updated: 2026-07-07 ~11:30 (marathon session: cookbook + market/briefing + classic-integration arcs)

## Where things stand

- Branch: `hud-shell`; `main` fast-forwarded to it after every chunk.
  HEAD = 9d7fdf7 + docs (chunk 3: 4070 jobs runner + pin-before-pull).
  Service (`sntnl.service`, port 7000) restarted and healthy at HEAD.
- Cookbook hardening chunks 1-3 ALL shipped (plan doc has per-chunk
  status + gate numbers). Standing rule (operator, memory
  feedback-model-digest-pinning): model downloads are ALWAYS digest-pinned,
  resolve-before-pull, never TOFU. `ollama pull name@sha256:` is BROKEN on
  real ollama (0.31.1) — pin = pull tag + verify stored-manifest sha256.
- 4070 converse stack INSTALLED by operator this session: ollama 0.31.1
  (digest-verified tarball, user unit, loopback), qwen2.5:7b-instruct
  pulled + digest-verified 3 independent ways (845dbda0…b697e, recorded in
  data/models.lock.json target_host=4070), tunnel -R 17012:127.0.0.1:11434
  live via sntnl-stt-tunnel drop-in.
- Voice streaming: app-side proven healthy end-to-end; operator-side hop
  black-holes the WS upgrade (socket stuck CONNECTING). Fix 8c243d9 fails
  fast (1.5s) + logs reasons on console (`window.sntnlVoiceStream`) and in
  the stream proxy (one line per utterance in journalctl).

## Market + Briefing arc (same session, COMPLETE)

RSS briefing engine lives in services/briefing (relevance gate + map-reduce
on the 4070 qwen, local-only), Market tab in /classic (rail button),
MARKET BRIEF card + brief dock + terminal MARKET chart pane in the HUD.
Live-verified end to end. Voice 'market brief' runs it. Everything
operator-tunable via the Market tab config editor.

## Classic integration arc (same day, COMPLETE)

Voice everywhere (shared static/shared/voiceCore.js; HUD adapter + classic
pill), Market/Features/terminal-charts in classic + Tools sidebar, UPLINKS
containers/ports, SYSTEM monitor overhaul (temps/top-5/kill/host dropdown),
drag-resizable terminal dock w/ minimize-not-kill semantics, sntnl-up
launcher (+ .desktop). main == hud-shell == 5b7b521, service live.

## Single next step

Operator adds the Model Endpoint row (name "4070 LOCAL", base URL
http://127.0.0.1:17012, model qwen2.5:7b-instruct, enabled — no /v1, no
key) and speaks an unmatched phrase → George answers from the 4070.
Then: operator installs deploy/jobs-4070 on the 4070 (Mode B) to light up
the cookbook's 4070 download target; arc-close QA sweep after.

## Environment notes / lessons (this session)

- E2E rig: `ODYSSEUS_DATA_DIR=~/workspace/sntnl-test-data APP_PORT=7322
  .venv/bin/python app.py` (login tester / sntnl-test-pass-1). The rig
  prints NO uvicorn access logs (systemd service does) — instrument
  app-level loggers when you need request evidence. app.py forks: kill the
  CHILD pid that `ss -tlnp` shows on the port, not just the launcher.
- Browser repro recipe for voice: fake-mic prefs
  (media.navigator.streams.fake + permission.disabled), dispatch
  KeyboardEvent with `code:'Space'` on document (Selenium --key lacks
  event.code). A ~30-line TCP proxy that forwards HTTP but swallows the WS
  upgrade reply reproduces the operator's streaming failure exactly.
- Endpoint URLs: a pathless `http://127.0.0.1:<port>` base is auto-detected
  as native Ollama (llm_core._is_ollama_native_url) — no `/v1` suffix
  needed for tunnel-published ollama.
- Gate on a quiet machine, pipefail, commit in a separate command. Full
  suite ≈ 2.5 min; skip-count wobbles ±1 under Codex-concurrent runs.
