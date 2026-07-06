#!/bin/bash
# Install S.N.T.N.L as a clickable desktop app (user-level, no sudo):
#   - systemd user service (loopback, auth on)
#   - app-menu entry + icon
set -eu

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

install -Dm644 "$PKG_DIR/sntnl.service" "$HOME/.config/systemd/user/sntnl.service"
systemctl --user daemon-reload

install -Dm644 "$PKG_DIR/sntnl.desktop" "$HOME/.local/share/applications/sntnl.desktop"
install -Dm644 "$PKG_DIR/sntnl-icon.png" "$HOME/.local/share/icons/hicolor/512x512/apps/sntnl.png"
install -Dm644 "$PKG_DIR/sntnl-icon-256.png" "$HOME/.local/share/icons/hicolor/256x256/apps/sntnl.png"
chmod +x "$PKG_DIR/sntnl-launch.sh"

# Terminal command: `sntnl` (open/start/stop/status/logs/url/tunnel).
install -Dm755 "$PKG_DIR/sntnl" "$HOME/.local/bin/sntnl"

command -v update-desktop-database >/dev/null && update-desktop-database "$HOME/.local/share/applications" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" || true

echo "Installed. Find 'S.N.T.N.L' in your app menu."
echo "Optional autostart at login:  systemctl --user enable sntnl.service"
