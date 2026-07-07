#!/usr/bin/env bash
set -euo pipefail

BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="$HOME/sntnl-stt"
TOKEN_DIR="$HOME/.config/sntnl"
TOKEN_PATH="$TOKEN_DIR/stt-token"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"

mkdir -p "$TARGET" "$TOKEN_DIR" "$SYSTEMD_USER_DIR"

if [[ "$BUNDLE_DIR" != "$TARGET" ]]; then
  cp "$BUNDLE_DIR"/server.py "$TARGET"/
  cp "$BUNDLE_DIR"/bench.py "$TARGET"/
  cp "$BUNDLE_DIR"/requirements.txt "$TARGET"/
  cp "$BUNDLE_DIR"/README.md "$TARGET"/
  cp "$BUNDLE_DIR"/sntnl-stt.service "$TARGET"/
  cp "$BUNDLE_DIR"/sntnl-stt-tunnel.service "$TARGET"/
fi

python3 -m venv "$TARGET/venv"
"$TARGET/venv/bin/python" -m pip install -r "$TARGET/requirements.txt"

if [[ ! -f "$TOKEN_PATH" ]]; then
  "$TARGET/venv/bin/python" -c "import secrets;print(secrets.token_urlsafe(32))" > "$TOKEN_PATH"
  chmod 600 "$TOKEN_PATH"
  echo "Created token at $TOKEN_PATH"
else
  echo "Token already exists at $TOKEN_PATH; leaving it unchanged"
fi

cp "$TARGET"/sntnl-stt.service "$SYSTEMD_USER_DIR"/
cp "$TARGET"/sntnl-stt-tunnel.service "$SYSTEMD_USER_DIR"/
systemctl --user daemon-reload
systemctl --user enable --now sntnl-stt.service
systemctl --user enable --now sntnl-stt-tunnel.service

cat <<'EOF'

Token copy recipe for the ThinkPad:
  scp -P 2222 ~/.config/sntnl/stt-token thinkpad:~/.config/sntnl/stt-token
  ssh -p 2222 thinkpad 'chmod 600 ~/.config/sntnl/stt-token'

Verify on the 4070:
  systemctl --user status sntnl-stt.service
  systemctl --user status sntnl-stt-tunnel.service
  curl -s -H "Authorization: Bearer $(cat ~/.config/sntnl/stt-token)" http://127.0.0.1:17010/health

Verify from the ThinkPad after the reverse tunnel is up:
  curl -s -H "Authorization: Bearer $(cat ~/.config/sntnl/stt-token)" http://127.0.0.1:17010/health

Benchmark model choice on the 4070:
  ~/sntnl-stt/venv/bin/python ~/sntnl-stt/bench.py --clip /path/to/jfk.wav

Adoption rule: use the largest model with p50 inference < 500 ms on a ~4 s clip.
EOF
