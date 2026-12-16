Pi Streamer VPN folder.

Proton VPN (no files to download):

  sudo pi-streamer-vpn proton-login   signs in; keeps proton-session.json and
                                      this Pi's key (proton-key.pem) here
  sudo pi-streamer-vpn list
  sudo pi-streamer-vpn use texas
  sudo pi-streamer-vpn off

or use the Location (VPN) section of the phone remote.

Any other provider: put its WireGuard (.conf) or OpenVPN (.ovpn) files
here, one per location, named after the place (texas.conf, new-york.ovpn).
For .ovpn files, also create openvpn-auth.txt with your VPN username on
line 1 and password on line 2. Then: sudo chmod 600 /etc/pi-streamer/vpn/*
