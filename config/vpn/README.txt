Put your VPN provider's config files in this folder, one per location,
named after the place (lowercase, dashes for spaces):

  texas.conf          WireGuard config (preferred: faster)
  new-york.conf
  california.ovpn     OpenVPN config

For .ovpn files, also create openvpn-auth.txt here with your VPN
"service" or "manual setup" username on line 1 and password on line 2
(these are often different from your account login), then:

  sudo chmod 600 /etc/pi-streamer/vpn/*

Then pick one:

  sudo pi-streamer-vpn list
  sudo pi-streamer-vpn use texas
  sudo pi-streamer-vpn off

or use the VPN section of the phone remote.
