#!/usr/bin/env bash
# Pi Streamer installer. Run on a fresh Raspberry Pi OS Lite (64-bit) install:
#   sudo ./install.sh
# Safe to run again; each step checks whether it is already done.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run with sudo: sudo ./install.sh" >&2
  exit 1
fi

TARGET_USER="${SUDO_USER:-${TARGET_USER:-pi}}"
APP_DIR=/opt/pi-streamer
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"

step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'Warning: %s\n' "$*" >&2; }

step "Checking this machine"
if [ "$TARGET_USER" = "root" ]; then
  echo "Run this from your normal user with sudo (not as root), so the kiosk runs as that user." >&2
  echo "Or set TARGET_USER: sudo TARGET_USER=pi ./install.sh" >&2
  exit 1
fi
if ! getent passwd "$TARGET_USER" >/dev/null; then
  echo "User '$TARGET_USER' does not exist." >&2
  exit 1
fi
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
MODEL="$(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo unknown)"
echo "Device: $MODEL"
case "$MODEL" in
  *"Raspberry Pi 4"*) ;;   # also matches the Pi 400
  *) warn "built and tested for a Raspberry Pi 4; continuing anyway." ;;
esac
[ "$(uname -m)" = "aarch64" ] || warn "this is not 64-bit Raspberry Pi OS; ESPN's protected streams need 64-bit."
echo "Installing for user: $TARGET_USER"

step "Installing packages"
apt-get update
apt-get install -y --no-install-recommends cage v4l-utils python3 python3-evdev fonts-dejavu-core
apt-get install -y chromium || apt-get install -y chromium-browser
# Widevine lets Chromium play DRM-protected streams such as ESPN's.
apt-get install -y libwidevinecdm0 || echo "Warning: libwidevinecdm0 not available; protected streams may not play." >&2
# Sound: Pi OS Lite has no sound server, and its default ALSA output is the
# headphone jack, so the TV gets no sound. PipeWire (with its PulseAudio
# bridge, which Chromium uses) lets pi-streamer-audio send sound over HDMI.
apt-get install -y --no-install-recommends pipewire pipewire-pulse wireplumber pulseaudio-utils alsa-utils
systemctl --global enable pipewire.socket pipewire-pulse.socket wireplumber.service || warn "could not enable PipeWire for users"

step "Removing the old VPN feature, if an earlier version installed it"
# Older versions had a VPN (pi-streamer-vpn, with PIA or Proton VPN). Turn it
# off first, so its kill switch can't leave the Pi without internet, then
# remove its services, files and saved VPN logins.
remove_old_vpn() {
  if [ -x /opt/pi-streamer/system/vpn.py ]; then
    timeout 60 /opt/pi-streamer/system/vpn.py off >/dev/null 2>&1 || true
  fi
  nft delete table inet pi_streamer_vpn 2>/dev/null || true
  if command -v nmcli >/dev/null 2>&1 && nmcli -t -f NAME connection show 2>/dev/null | grep -qx pi-streamer-vpn; then
    nmcli connection delete pi-streamer-vpn >/dev/null 2>&1 || true
  fi
  systemctl disable --now pi-streamer-vpn-refresh.timer pi-streamer-vpn-refresh.service \
    pi-streamer-vpn.service 2>/dev/null || true
  rm -f /etc/systemd/system/pi-streamer-vpn.service /etc/systemd/system/pi-streamer-vpn-refresh.service \
    /etc/systemd/system/pi-streamer-vpn-refresh.timer /usr/local/bin/pi-streamer-vpn
  rm -rf /etc/pi-streamer/vpn /opt/pi-streamer/proton-venv /run/pi-streamer
  rm -f /etc/pi-streamer/vpn.env /var/lib/pi-streamer/vpn-current \
    /var/lib/pi-streamer/pia-regions.json /var/lib/pi-streamer/proton-regions.json
  systemctl daemon-reload
}
if [ -e /usr/local/bin/pi-streamer-vpn ] || [ -e /etc/pi-streamer/vpn ] || [ -e /etc/systemd/system/pi-streamer-vpn.service ]; then
  remove_old_vpn
fi

step "Copying files to $APP_DIR"
mkdir -p "$APP_DIR"
rm -rf "$APP_DIR/system" "$APP_DIR/menu"   # drop files from older versions
cp -r "$SRC_DIR/system" "$SRC_DIR/menu" "$APP_DIR/"
rm -rf "$APP_DIR/system/__pycache__"
chmod +x "$APP_DIR"/system/*.sh "$APP_DIR"/system/*.py "$APP_DIR"/system/pi-streamer-reload \
  "$APP_DIR"/system/pi-streamer-doctor "$APP_DIR"/system/pi-streamer-remote-debug "$APP_DIR"/system/links.py \
  "$APP_DIR"/system/adblock.py "$APP_DIR"/system/closewin.py
mkdir -p "$APP_DIR/menu/generated"
chown "$TARGET_USER:$TARGET_USER" "$APP_DIR/menu/generated"
ln -sf "$APP_DIR/system/pi-streamer-reload" /usr/local/bin/pi-streamer-reload
ln -sf "$APP_DIR/system/pi-streamer-doctor" /usr/local/bin/pi-streamer-doctor
ln -sf "$APP_DIR/system/audio.py" /usr/local/bin/pi-streamer-audio
ln -sf "$APP_DIR/system/pi-streamer-remote-debug" /usr/local/bin/pi-streamer-remote-debug
ln -sf "$APP_DIR/system/links.py" /usr/local/bin/pi-streamer-link
ln -sf "$APP_DIR/system/adblock.py" /usr/local/bin/pi-streamer-adblock
ln -sf "$APP_DIR/system/closewin.py" /usr/local/bin/pi-streamer-close
# Where a link waits for the kiosk to open it (the kiosk runs as $TARGET_USER).
install -d -m 755 /var/lib/pi-streamer
install -d -m 755 -o "$TARGET_USER" -g "$TARGET_USER" /var/lib/pi-streamer/kiosk

step "Installing the editable site list"
mkdir -p /etc/pi-streamer
if [ -f /etc/pi-streamer/sites.json ]; then
  echo "Keeping your existing /etc/pi-streamer/sites.json (the default list is in config/sites.json)"
else
  install -m 644 "$SRC_DIR/config/sites.json" /etc/pi-streamer/sites.json
fi
if [ ! -f /etc/pi-streamer/remote.env ]; then
  install -m 644 "$SRC_DIR/config/remote.env" /etc/pi-streamer/remote.env
fi

step "Making Home buttons on USB and air-mouse remotes open the Pi Streamer menu"
# Chromium reads policies from one of these, depending on the package name.
for dir in /etc/chromium/policies/managed /etc/chromium-browser/policies/managed; do
  install -D -m 644 "$SRC_DIR/config/chromium-policy.json" "$dir/pi-streamer.json"
done

step "Blocking ads and pop-ups in the browser (uBlock Origin Lite)"
# Chromium installs uBO Lite from the Chrome Web Store on its next start.
# Your on/off choice and allowed sites live in /etc/pi-streamer/adblock.json.
if [ ! -f /etc/pi-streamer/adblock.json ]; then
  install -m 644 "$SRC_DIR/config/adblock.json" /etc/pi-streamer/adblock.json
fi
python3 "$APP_DIR/system/adblock.py" apply || warn "could not set up the ad blocker"

step "Giving $TARGET_USER access to the display, sound and input devices"
usermod -aG video,render,input,audio "$TARGET_USER"

step "Enabling console auto-login"
if command -v raspi-config >/dev/null; then
  raspi-config nonint do_boot_behaviour B2
else
  echo "raspi-config not found; set up auto-login on tty1 yourself." >&2
fi

step "Forcing 1080p60 on HDMI"
CMDLINE=/boot/firmware/cmdline.txt
[ -f "$CMDLINE" ] || CMDLINE=/boot/cmdline.txt
if ! grep -q 'video=HDMI-A-1' "$CMDLINE"; then
  sed -i '1 s/$/ video=HDMI-A-1:1920x1080M@60/' "$CMDLINE"
fi

step "Making sure HDMI sound is not switched off"
CONFIG=/boot/firmware/config.txt
[ -f "$CONFIG" ] || CONFIG=/boot/config.txt
if [ -f "$CONFIG" ] && grep -Eq '^[[:space:]]*dtoverlay=vc4-(f)?kms-v3d.*,noaudio' "$CONFIG"; then
  cp "$CONFIG" "$CONFIG.pi-streamer.bak"
  sed -i -E '/^[[:space:]]*dtoverlay=vc4-(f)?kms-v3d/ s/,noaudio//' "$CONFIG"
  echo "Removed 'noaudio' from the display overlay in $CONFIG (backup: $CONFIG.pi-streamer.bak)"
fi

step "Enabling the HDMI-CEC service (TV power and remote)"
install -m 644 "$SRC_DIR/system/pi-streamer-cec.service" /etc/systemd/system/
install -m 644 "$SRC_DIR/system/pi-streamer-remote.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now pi-streamer-cec.service pi-streamer-remote.service || warn "services will start on reboot"

step "Starting the menu automatically on login"
PROFILE="$TARGET_HOME/.bash_profile"
MARK="# pi-streamer kiosk"
if ! grep -q "$MARK" "$PROFILE" 2>/dev/null; then
  cat >> "$PROFILE" <<'EOF'

# pi-streamer kiosk
# Only on the physical console (tty1), so SSH logins are unaffected.
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ]; then
  while true; do
    /opt/pi-streamer/system/kiosk.sh
    sleep 2   # restart the menu if the browser ever exits or crashes
  done
fi
EOF
  chown "$TARGET_USER:$TARGET_USER" "$PROFILE"
fi

step "Done"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "Phone remote: open http://${IP:-<pi-address>}:8080 on a phone on the same Wi-Fi"
echo "Open or save any link: use Links on the phone remote, or sudo pi-streamer-link add \"Name\" https://..."
echo "Ads are blocked; if a site won't play: sudo pi-streamer-adblock allow <site> (or use the phone remote)"
echo "Check everything with: pi-streamer-doctor"
echo "Then reboot to start Pi Streamer: sudo reboot"
