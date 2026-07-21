# S.N.T.N.L — Launch & Commands Guide

## Quick start (already installed)

```bash
sntnl              # start service + open HUD in browser
```

Or from the app menu: click **S.N.T.N.L**.

The app runs at `http://127.0.0.1:7000/` — loopback-only, auth on by default.

## The `sntnl` CLI command

Installed to `~/.local/bin/sntnl`. Subcommands:

| Command | What it does |
|---------|-------------|
| `sntnl` (or `sntnl open`) | Start service if needed, wait for health, open browser (prints SSH tunnel recipe if in an SSH session) |
| `sntnl start` | Start service without opening a browser |
| `sntnl stop` | Stop the service |
| `sntnl status` | Service state + HTTP health check |
| `sntnl logs` | Follow service journal logs |
| `sntnl url` | Print the app URL |
| `sntnl tunnel` | Print the SSH port-forward recipe for remote access |
| `sntnl tui` | Launch the Textual terminal UI |

## The `sntnl-up` script (full stack check)

Located at `scripts/sntnl-up`. Starts ChromaDB container + the app service, waits for health, prints a status table of all services, then opens the HUD.

```bash
scripts/sntnl-up           # start everything + open browser
scripts/sntnl-up --no-open # start everything, don't open browser
```

Services it checks:

| Service | Port | Purpose |
|---------|------|---------|
| APP | 7000 | Main S.N.T.N.L app |
| CHROMADB | 8100 | Vector DB (container) |
| STT TUNNEL | 17010 | faster-whisper (voice) |
| OLLAMA TUNNEL | 17012 | LLM endpoint |
| JOBS TUNNEL | 17014 | Background jobs |

## systemd management

```bash
systemctl --user start sntnl.service
systemctl --user stop sntnl.service
systemctl --user restart sntnl.service
systemctl --user status sntnl.service
systemctl --user enable sntnl.service   # autostart at login
journalctl --user -u sntnl.service -e   # recent logs
journalctl --user -u sntnl.service -f   # follow logs
```

## Terminal UI (TUI)

```bash
sntnl tui
```

Requires `requirements-optional.txt` installed (textual + plotext). Talks to
`127.0.0.1:7000`; needs an API token stored at `~/.config/sntnl/token` (create
one in the classic settings UI with the `sntnl_tui` profile).

## Fresh install on a new machine

```bash
cd ~/ai-workspace/10-Projects/sntnl
python -m venv .venv
.venv/bin/pip install -r requirements.txt
# Optional (voice + TUI):
.venv/bin/pip install -r requirements-optional.txt
bash packaging/install-desktop.sh
```

That installs the user systemd service, desktop entry, icon, and the `sntnl`
CLI to `~/.local/bin/`.

## Key URLs/paths

| What | Where |
|------|-------|
| HUD | `http://127.0.0.1:7000/sntnl` |
| Classic workspace | `http://127.0.0.1:7000/classic` |
| Settings | `data/settings.json` |
| Service unit | `~/.config/systemd/user/sntnl.service` |

## Remote access (SSH tunnel)

S.N.T.N.L is loopback-only by design. To access from another machine:

```bash
# On your LOCAL machine:
ssh -N -L 7000:127.0.0.1:7000 user@host
# Then open http://localhost:7000
```

Use `sntnl tunnel` on the host to get the exact command with correct port/hostname.
