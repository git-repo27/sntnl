# S.N.T.N.L 4070 STT Server

This bundle runs a loopback-only FastAPI STT server on the 4070 and publishes it
to the ThinkPad loopback through a 4070-initiated reverse SSH tunnel.

## Install On The 4070

From this bundle directory:

```bash
./install.sh
```

The installer copies the bundle to `~/sntnl-stt`, creates `~/sntnl-stt/venv`,
installs pinned requirements, creates `~/.config/sntnl/stt-token` only if it is
absent, installs both user systemd units, and enables them.

The server binds `127.0.0.1:17011` on the 4070; the reverse tunnel publishes it as `127.0.0.1:17010` on the ThinkPad. The ports are deliberately different: IDE remote-SSH auto-port-forwarding (Cursor/VS Code) mirrors any ThinkPad listener back onto the 4070, so the 4070-side bind must be a port that never appears on the ThinkPad. Do not expose it on a public
interface.

## Token Copy

Copy the generated bearer token to the ThinkPad:

```bash
scp -P 2222 ~/.config/sntnl/stt-token thinkpad:~/.config/sntnl/stt-token
ssh -p 2222 thinkpad 'chmod 600 ~/.config/sntnl/stt-token'
```

## Verify

On the 4070:

```bash
systemctl --user status sntnl-stt.service
systemctl --user status sntnl-stt-tunnel.service
curl -s -H "Authorization: Bearer $(cat ~/.config/sntnl/stt-token)" http://127.0.0.1:17011/health
```

On the ThinkPad, after the tunnel is up and the token has been copied:

```bash
curl -s -H "Authorization: Bearer $(cat ~/.config/sntnl/stt-token)" http://127.0.0.1:17010/health
```

Expected health shape:

```json
{"status":"ok","model":"small","device":"cuda","loaded":false}
```

`loaded` becomes `true` after the first transcription loads the model.

## Benchmark Model Choice

Run the benchmark on the 4070 with a roughly four-second clip:

```bash
~/sntnl-stt/venv/bin/python ~/sntnl-stt/bench.py --clip /path/to/jfk.wav
```

Use the largest model with p50 inference below 500 ms on a roughly four-second
clip. Set it for the service with `SNTNL_STT_MODEL`; the default is `small`.

## If /health Reports device "cpu" On The 4070

GPU inference needs CUDA 12 cuBLAS + cuDNN 9 libraries visible to ctranslate2.
If they are not already on the system, install them into the venv and point the
service at them:

```bash
~/sntnl-stt/venv/bin/pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
systemctl --user edit sntnl-stt.service
```

Add in the drop-in:

```ini
[Service]
Environment=LD_LIBRARY_PATH=%h/sntnl-stt/venv/lib/python3.12/site-packages/nvidia/cublas/lib:%h/sntnl-stt/venv/lib/python3.12/site-packages/nvidia/cudnn/lib
```

(adjust the python3.X segment to the venv's version), then:

```bash
systemctl --user restart sntnl-stt.service
```

## Port Convention

S.N.T.N.L tunnel infrastructure allocates from the reserved range
**17010-17019**. The operator's Cursor on the 4070 has
`remote.portsAttributes` ignore rules for exactly this range (plus legacy
7010), so IDE auto-port-forwarding can never steal these binds. Any future
tunnel-published service must pick its ports from this range.
