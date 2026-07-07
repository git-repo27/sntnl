# S.N.T.N.L 4070 Jobs Server

This bundle runs a loopback-only FastAPI job server on the 4070 and publishes it
to the ThinkPad loopback through a 4070-initiated reverse SSH tunnel.

The server accepts only two fixed job kinds:

- `hf-download`: runs `hf download` with a pinned revision and include list, then
  recomputes SHA-256 for the supplied HuggingFace manifest.
- `ollama-pull`: runs `ollama pull model` or `ollama pull model@sha256:digest`.

Every route, including `/health`, requires `Authorization: Bearer <token>`.
`/metrics` also reports CPU, RAM, GPU utilization/temperature, top CPU
processes, and top GPU compute processes. `/kill` accepts `{"pid": int}` and
only sends SIGTERM when that PID appears in the server's own fresh metrics
snapshot; PID 1 and the jobs server process are refused.

## Install On The 4070

From this bundle directory:

```bash
./install.sh
```

The installer copies the bundle to `~/sntnl-jobs`, creates `~/sntnl-jobs/venv`,
installs requirements, creates `~/.config/sntnl/jobs-token` only if it is absent,
installs both user systemd units, and enables them.

The server binds `127.0.0.1:17015` on the 4070; the reverse tunnel publishes it
as `127.0.0.1:17014` on the ThinkPad. The ports are deliberately different so
IDE remote-SSH auto-port-forwarding cannot steal the same bind on both sides.

## Token Copy

Copy the generated bearer token to the ThinkPad:

```bash
scp -P 2222 ~/.config/sntnl/jobs-token thinkpad:~/.config/sntnl/jobs-token
ssh -p 2222 thinkpad 'chmod 600 ~/.config/sntnl/jobs-token'
```

## Verify

On the 4070:

```bash
systemctl --user status sntnl-jobs.service
systemctl --user status sntnl-jobs-tunnel.service
curl -s -H "Authorization: Bearer $(cat ~/.config/sntnl/jobs-token)" http://127.0.0.1:17015/health
```

On the ThinkPad, after the tunnel is up and the token has been copied:

```bash
curl -s -H "Authorization: Bearer $(cat ~/.config/sntnl/jobs-token)" http://127.0.0.1:17014/health
```

Expected health shape:

```json
{"ok":true,"gpu":"NVIDIA GeForce RTX 4070","vram_mb":12282}
```

If `nvidia-smi` is unavailable, health still returns `ok: true` with an empty
GPU name and `vram_mb: 0`.

Metrics degrade the same way: unavailable GPU values are returned as null and
an empty top-GPU process list.

## Port Convention

S.N.T.N.L tunnel infrastructure allocates from the reserved ThinkPad loopback
range **17010-17019**. This jobs service uses 4070 bind port `17015` and
ThinkPad published port `17014`.
