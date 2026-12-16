#!/usr/bin/env bash
# Removes Pi Streamer and puts the Pi back to a normal console boot.
#   sudo ./uninstall.sh          keeps your /etc/pi-streamer/sites.json
#   sudo ./uninstall.sh --purge  removes it too
# Installed packages (Chromium, cage, PipeWire, ...) are left in place.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run with sudo: sudo ./uninstall.sh" >&2
  exit 1
fi

TARGET_USER="${SUDO_USER:-${TARGET_USER:-pi}}"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"

echo "==> Removing the old VPN feature, if an earlier version installed it"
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
rm -rf /var/lib/pi-streamer/kiosk

echo "==> Stopping services"
systemctl disable --now pi-streamer-remote.service pi-streamer-cec.service 2>/dev/null || true
rm -f /etc/systemd/system/pi-streamer-remote.service /etc/systemd/system/pi-streamer-cec.service
systemctl daemon-reload

echo "==> Removing the kiosk from $TARGET_HOME/.bash_profile"
PROFILE="$TARGET_HOME/.bash_profile"
if [ -f "$PROFILE" ]; then
  # Delete from the marker line through the closing "fi" of the kiosk block.
  sed -i '/^# pi-streamer kiosk$/,/^fi$/d' "$PROFILE"
fi

echo "==> Removing files"
rm -rf /opt/pi-streamer
rm -f /usr/local/bin/pi-streamer-reload /usr/local/bin/pi-streamer-doctor /usr/local/bin/pi-streamer-audio \
  /usr/local/bin/pi-streamer-remote-debug /usr/local/bin/pi-streamer-link /usr/local/bin/pi-streamer-adblock \
  /usr/local/bin/pi-streamer-close
rm -f /etc/chromium/policies/managed/pi-streamer.json /etc/chromium-browser/policies/managed/pi-streamer.json \
  /etc/chromium/policies/managed/pi-streamer-adblock.json /etc/chromium-browser/policies/managed/pi-streamer-adblock.json
rm -rf "$TARGET_HOME/.config/pi-streamer-chromium"
if [ "${1:-}" = "--purge" ]; then
  rm -rf /etc/pi-streamer
else
  echo "Kept /etc/pi-streamer/sites.json, remote.env and adblock.json (use --purge to remove them)"
fi

echo "==> Restoring normal boot"
for f in /boot/firmware/cmdline.txt /boot/cmdline.txt; do
  [ -f "$f" ] && sed -i 's/ video=HDMI-A-1:1920x1080M@60//' "$f"
done
if command -v raspi-config >/dev/null; then
  raspi-config nonint do_boot_behaviour B1   # console, login required
fi

echo "Done. Reboot to finish: sudo reboot"
