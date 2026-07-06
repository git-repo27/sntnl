# S.N.T.N.L — Sentinel Neural Terminal

A local, private AI operating system built on the odysseus foundation
(pinned fork, never tracks upstream `dev`). Everything runs on your
machine; the only sanctioned egress is market data. No telemetry.

**Open it:** click **S.N.T.N.L** in your app menu (or
`systemctl --user start sntnl.service` + `http://127.0.0.1:7000/`).
Auth is on by default; `/classic` is the full odysseus workspace,
`/sntnl` always shows the HUD.

## Surfaces

| Surface | What it does | How |
|---|---|---|
| **HUD** (`/`) | Live particle core (WebGL, 2D fallback), system + market vitals, agent runs, jobs | it's the home page |
| **Command Deck** | Six one-tap intents run real agent tasks; results as floating cards | click a tile, or voice |
| **Voice** | Push-to-talk → local whisper → intent match → confirm | hold SPACE, speak an intent name, Enter/click to run; ESC cancels |
| **Terminal dock** | Real shell in the HUD (xterm over authed WebSocket); SSH targets | TRANSCRIPT → TERMINAL tab; target selector appears when configured |
| **Terminal UI** | SSH-friendly Textual client for vitals, state, brain search, market quotes, briefs | `sntnl tui` |
| **CODE workspace** | File tree + editor + agent-edit diff review (the Cursor flow) | CODE button top-right; ctrl+s saves |
| **Second Brain** | Documents + notes + memories trail, deep-links to classic surfaces | left rail |
| **UPLINKS** | OAuth sub-login status for cloud model providers (read-only) | right rail |
| **Focused mode** | Classic workspace skinned S.N.T.N.L + live corner orb | FOCUS button; orb click returns |

## The CODE workspace (agent-edit flow)

1. Configure roots (below), open CODE, pick a root.
2. Browse/edit files directly (CodeMirror, ctrl+s), or
3. Type an instruction → **RUN AGENT** — the agent edits inside the root
   (its file tools are confined there), the log streams live.
4. **SCAN CHANGES** shows every working-tree change as a diff card:
   **APPLY** commits it (scoped `git add -- <file>`; never `git clean`),
   **REJECT** restores exactly that file.

Agent runs need an LLM backend (local model or a linked provider).
Diff review works regardless — it reads plain git state.

## Settings keys (data/settings.json)

```jsonc
{
  "stt_enabled": true,            // voice
  "stt_provider": "local",        // faster-whisper, on-device
  "stt_model": "base",
  "sntnl_ssh_targets": [          // terminal dock SSH targets
    {"id": "wk", "label": "4070", "host": "wk.tail.net", "port": 22, "user": "me"}
  ],
  "sntnl_workspace_roots": [      // CODE workspace roots
    {"id": "app", "label": "My App", "path": "~/workspace/my-app"}
  ]
}
```

## Security posture

- Loopback bind + session auth by default; admin-only for anything
  shell-adjacent (terminal WS, workspace files, SSH targets).
- Every file path (agent tools AND the CODE panel) goes through one
  resolver: realpath containment, symlink-escape rejection,
  sensitive-path deny (.ssh, .gnupg, key material), size caps.
- SSH/git run as argv (no shell), hosts/ports/users regex-validated,
  git pathspec-magic rejected; revert is per-file, never `clean -fd`.
- Voice audio: processed in memory → local whisper → deleted; the model
  loads cache-only (no Hugging Face phone-home after first download).
- Zero idle egress (verified by connection sampling); market fetchers
  are the single sanctioned egress point.
- Never run with `AUTH_ENABLED=false` on a non-loopback or shared host:
  with auth off, the terminal and code-workspace file write become
  reachable by any caller that can reach the port. The default (auth on,
  127.0.0.1 bind) already prevents this.

## Ops

```bash
systemctl --user {start,stop,restart,status} sntnl.service
systemctl --user enable sntnl.service        # autostart at login
journalctl --user -u sntnl.service -e        # logs
```

Install on a new machine: clone, `python -m venv .venv`,
`pip install -r requirements.txt` (+ `faster-whisper` from
requirements-optional for voice and the TUI), then `bash packaging/install-desktop.sh`.
On the 4070 (where the models live), point the app at ollama/local
endpoints in the classic settings UI and agent-edit runs come alive.

## Terminal UI

Run it on the S.N.T.N.L host:

```bash
sntnl tui
# or, from the repo
.venv/bin/python -m tui
```

Over SSH, log into the host first and run the same command there:

```bash
ssh thinkpad
sntnl tui
```

The TUI talks to `http://127.0.0.1:7000` from the host. Create one API
token in the classic settings UI with the `sntnl_tui` profile, then store
it on the host:

```bash
mkdir -p ~/.config/sntnl
printf '%s\n' 'ody_...' > ~/.config/sntnl/token
chmod 600 ~/.config/sntnl/token
```

`SNTNL_TOKEN` overrides the token file and `SNTNL_URL` overrides the
default local URL.

## Plugging in a model (2026-07-06 posture)

No local LLM runs on the ThinkPad — models ≤4B that fit its 14GB cannot
drive the agent protocol reliably, and 7B-class OOMs (verified live).
RUN AGENT and the LLM-synthesis voice intents light up when a model is
plugged in; everything else works without one.

- Sandboxed local option: `podman start ollama` (digest-pinned 0.31.1,
  cap-drop ALL, loopback-only, models in ~/.ollama) — meant for the 4070;
  add `http://127.0.0.1:11434/v1` as a model endpoint in settings.
- Any OpenAI-compatible endpoint via settings → model endpoints, or a
  cloud provider via the UPLINKS device flow.

## Voice models (both cached, no network on load)

faster-whisper `base` (default — 3.7x realtime on ThinkPad CPU, right for
push-to-talk commands) and `small` (1.3x realtime, better on noisy/hard
audio — pick for dictation) — switch via `stt_model` in settings.

## Lineage

Fork pinned at `35f867c` (audited clean, 2026-07-05). Sub-projects:
A HUD shell · B system monitoring · C market · D voice · E SSH ·
F standalone TUI · G CODE workspace — all shipped 2026-07-06.
Plan + gate history: `docs/superpowers/plans/2026-07-05-sntnl-hud-shell.md`
(ai-workspace).
