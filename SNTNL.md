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
requirements-optional for voice), then `bash packaging/install-desktop.sh`.
On the 4070 (where the models live), point the app at ollama/local
endpoints in the classic settings UI and agent-edit runs come alive.

## Lineage

Fork pinned at `35f867c` (audited clean, 2026-07-05). Sub-projects:
A HUD shell · B system monitoring · C market · D voice · E SSH ·
G CODE workspace — all shipped 2026-07-06. F standalone TUI deferred.
Plan + gate history: `docs/superpowers/plans/2026-07-05-sntnl-hud-shell.md`
(ai-workspace).
