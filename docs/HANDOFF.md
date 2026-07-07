# S.N.T.N.L — HANDOFF

Last updated: 2026-07-07 ~03:15 (cookbook-hardening session)

## Where things stand

- Branch: `hud-shell`; `main` fast-forwarded to it after every chunk.
  HEAD = 0e6699b (chunk 2 podman-first runtime). Service (`sntnl.service`,
  port 7000) restarted and healthy at HEAD.
- Cookbook hardening chunks 1+2 shipped (see plan doc + docs/TODO.md).
  Chunk 3 design decided, not started.
- Voice streaming: app-side proven healthy end-to-end; operator-side hop
  black-holes the WS upgrade (socket stuck CONNECTING). Fix 8c243d9 fails
  fast (1.5s) + logs reasons on console (`window.sntnlVoiceStream`) and in
  the stream proxy (one line per utterance in journalctl).

## Single next step

Operator runs the 4070 converse step (ollama pull qwen2.5:7b-instruct,
tunnel drop-in `-R 17012:127.0.0.1:11434`, endpoint row
`http://127.0.0.1:17012`) — then speak an unmatched phrase in the HUD and
George should answer from the 4070.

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
