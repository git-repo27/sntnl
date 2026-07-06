#!/bin/bash
# S.N.T.N.L one-click launcher: ensure the user service is up, wait for
# health, open the HUD in a browser window. No terminal needed.
set -u

PORT="${SNTNL_PORT:-7000}"
URL="http://127.0.0.1:${PORT}/"

# Start (or no-op if already running) the user service.
systemctl --user start sntnl.service 2>/dev/null

# Wait for the app to answer (first boot takes a few seconds).
for _ in $(seq 1 40); do
  code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 2 "$URL" 2>/dev/null)
  if [ "$code" != "000" ] && [ -n "$code" ]; then
    break
  fi
  sleep 0.5
done

exec firefox --new-window "$URL"
