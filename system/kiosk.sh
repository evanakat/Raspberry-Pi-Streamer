#!/usr/bin/env bash
# Launches the full-screen menu: Chromium in kiosk mode inside the cage
# Wayland compositor. Started from ~/.bash_profile on tty1 after auto-login.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/pi-streamer}"
PROFILE_DIR="${HOME}/.config/pi-streamer-chromium"

BROWSER="$(command -v chromium || command -v chromium-browser || true)"
if [ -z "$BROWSER" ]; then
  echo "pi-streamer: Chromium is not installed" >&2
  exit 1
fi

# Rebuild the menu's site list from the editable config.
python3 "${APP_DIR}/system/build_sites.py" \
  "${SITES_CONFIG:-/etc/pi-streamer/sites.json}" \
  "${APP_DIR}/menu/generated/sites.js" || true

# Send sound to the TV over HDMI (whichever port it is on). Runs in the
# background so the menu is not held up while PipeWire starts.
mkdir -p "${HOME}/.cache"
python3 "${APP_DIR}/system/audio.py" --start >"${HOME}/.cache/pi-streamer-audio.log" 2>&1 &

# A link sent from the phone remote or pi-streamer-link opens instead of the
# menu, once. Home (which restarts Chromium) brings the menu back.
START_PAGE="file://${APP_DIR}/menu/index.html"
LINK="$(python3 "${APP_DIR}/system/links.py" take 2>/dev/null || true)"
if [ -n "$LINK" ]; then
  START_PAGE="$LINK"
fi

# If Chromium was killed (power cut, crash), clear the "restore pages?" prompt.
PREFS="${PROFILE_DIR}/Default/Preferences"
if [ -f "$PREFS" ]; then
  sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"[^"]*"/"exit_type":"Normal"/' "$PREFS" || true
fi

# The DevTools port (this Pi only, 127.0.0.1) lets the remote service list and
# close pop-up windows, whatever has the keyboard focus.
# cage: -d no window decorations, -s allow switching to another console (Ctrl+Alt+F2).
exec cage -d -s -- "$BROWSER" \
  --kiosk \
  --ozone-platform=wayland \
  --user-data-dir="$PROFILE_DIR" \
  --no-first-run \
  --noerrdialogs \
  --disable-infobars \
  --disable-session-crashed-bubble \
  --disable-translate \
  --disable-features=Translate \
  --check-for-update-interval=31536000 \
  --autoplay-policy=no-user-gesture-required \
  --start-fullscreen \
  --enable-spatial-navigation \
  --remote-debugging-port="${DEVTOOLS_PORT:-9222}" \
  "$START_PAGE"
