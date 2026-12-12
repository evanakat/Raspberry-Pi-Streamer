Pi Streamer VPN folder.

Private Internet Access (every US state, nothing to download):

  sudo pi-streamer-vpn pia-login      saves your login here as pia-login.txt
  sudo pi-streamer-vpn list
  sudo pi-streamer-vpn use texas
  sudo pi-streamer-vpn off

or use the Location (VPN) section of the phone remote.

Any other provider: put its WireGuard (.conf) or OpenVPN (.ovpn) files
here, one per location, named after the place (texas.conf, new-york.ovpn).
For .ovpn files, also create openvpn-auth.txt with your VPN username on
line 1 and password on line 2. Then: sudo chmod 600 /etc/pi-streamer/vpn/*
