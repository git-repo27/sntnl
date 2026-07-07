#!/usr/bin/env bash
set -euo pipefail

BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="$HOME/sntnl-jobs"
TOKEN_DIR="$HOME/.config/sntnl"
TOKEN_PATH="$TOKEN_DIR/jobs-token"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"

mkdir -p "$TARGET" "$TOKEN_DIR" "$SYSTEMD_USER_DIR"

if [[ "$BUNDLE_DIR" != "$TARGET" ]]; then
  cp "$BUNDLE_DIR"/server.py "$TARGET"/
  cp "$BUNDLE_DIR"/requirements.txt "$TARGET"/
  cp "$BUNDLE_DIR"/README.md "$TARGET"/
  cp "$BUNDLE_DIR"/sntnl-jobs.service "$TARGET"/
  cp "$BUNDLE_DIR"/sntnl-jobs-tunnel.service "$TARGET"/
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

cp "$TARGET"/sntnl-jobs.service "$SYSTEMD_USER_DIR"/
cp "$TARGET"/sntnl-jobs-tunnel.service "$SYSTEMD_USER_DIR"/
systemctl --user daemon-reload
systemctl --user enable --now sntnl-jobs.service
systemctl --user enable --now sntnl-jobs-tunnel.service

cat <<'EOF'

Token copy recipe for the ThinkPad:
  scp -P 2222 ~/.config/sntnl/jobs-token thinkpad:~/.config/sntnl/jobs-token
  ssh -p 2222 thinkpad 'chmod 600 ~/.config/sntnl/jobs-token'

Verify on the 4070:
  systemctl --user status sntnl-jobs.service
  systemctl --user status sntnl-jobs-tunnel.service
  curl -s -H "Authorization: Bearer $(cat ~/.config/sntnl/jobs-token)" http://127.0.0.1:17015/health

Verify from the ThinkPad after the reverse tunnel is up:
  curl -s -H "Authorization: Bearer $(cat ~/.config/sntnl/jobs-token)" http://127.0.0.1:17014/health
EOF
