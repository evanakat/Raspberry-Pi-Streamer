# Pi Streamer

Turns a Raspberry Pi 4 into a sports box for your TV. It boots straight into
[ESPN Watch](https://www.espn.com/watch/) full screen, and you scroll and pick
a game with your TV remote over HDMI-CEC, a phone remote page served by the
Pi, or a cheap USB air-mouse remote. With a Proton VPN subscription, it can also
[appear to be in another US state](#appearing-in-another-us-state-vpn).

## Signing in to ESPN (once)

Most live games on ESPN Watch need a sign-in: either your TV provider, or an
ESPN subscription. Use the phone remote's text box (or plug a USB
keyboard into the Pi) the first time, open a game, and sign in when ESPN asks. The Pi remembers the sign-in after that.

## Status

- [x] Step 1: base system (auto-login, 1080p, Chromium kiosk, HDMI-CEC)
- [x] Step 2: editable site list
- [x] Step 3: menu with remote control
- [x] Step 4: installer polish (checks, health check, uninstall, CI)

## What you need

- Raspberry Pi 4 (2 GB or more), power supply, microSD card (16 GB or more)
- Micro-HDMI to HDMI cable, plugged into **HDMI 0** (the port next to the USB-C power port)
- A way to control it: a TV with working HDMI-CEC (Anynet+ on Samsung, Bravia
  Sync on Sony, SimpLink on LG, EasyLink on Philips, CEC Function on Hisense),
  a phone on the same Wi-Fi, or a cheap USB air-mouse remote. See
  [Controlling it](#controlling-it-three-ways).

## Install

1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In the
   Imager settings, set a username, Wi-Fi and enable SSH.
2. Boot the Pi, SSH in, then:

   ```bash
   sudo apt-get install -y git
   git clone https://github.com/evanakat/Raspberry-Pi-Streamer.git pi-streamer
   cd pi-streamer
   sudo ./install.sh
   sudo reboot
   ```

Before rebooting, `pi-streamer-doctor` checks each part (software, site list,
services, TV connection, CEC, internet) and tells you what to fix.

After the reboot the TV should turn on, switch to the Pi, and open ESPN Watch.

To remove Pi Streamer and go back to a normal console boot:
`sudo ./uninstall.sh` (add `--purge` to also delete your site list).

## Controlling it: three ways

Pick whichever works with your TV. All three can be used at the same time.

| Option | Needs | Good for |
| --- | --- | --- |
| **TV remote** (HDMI-CEC) | A TV whose CEC passes remote buttons to the Pi | No extra gadgets, when the TV cooperates |
| **Phone remote** | A phone on the same Wi-Fi | Works on any TV; has a touchpad and a keyboard for signing in |
| **USB or 2.4 GHz air-mouse remote** | A cheap remote with a USB dongle | A real remote in your hand when CEC doesn't work |

### TV remote (HDMI-CEC)

| Button | What it does |
| --- | --- |
| Arrows | Move between tiles; on websites, move between links and buttons |
| OK / Select | Open the highlighted tile or link |
| Back / Return / Exit | Go back a page |
| Home / Menu | Return to the Pi Streamer menu from anywhere |
| Play / Pause | Play or pause the video |

CEC is hit and miss. Many TVs (including some Hisense models) don't pass remote
buttons to a computer, or only do so on some HDMI inputs. If the TV's CEC
device list doesn't show "Pi Streamer", or the buttons do nothing:

1. In the TV settings, turn CEC on (Hisense calls it **CEC Function**; Samsung
   Anynet+, Sony Bravia Sync, LG SimpLink, Philips EasyLink). Make sure the
   cable is in **HDMI 0** on the Pi (next to the USB-C power port). Try another
   HDMI input on the TV too: on some TVs only one input has CEC.
2. Run `sudo pi-streamer-doctor` and fix anything marked FAIL.
3. Run `sudo pi-streamer-remote-debug`, press OK, arrows and Back on the TV
   remote when it asks, and look for `USER_CONTROL_PRESSED` lines. If none
   appear, the TV is not sending its remote to the Pi, and the phone remote
   or an air mouse is the way to go.
4. Still nothing? Some TVs only talk to devices that say they are older
   (CEC 1.4) or that send a vendor ID. Uncomment `CEC_VERSION=1.4` and/or
   `CEC_VENDOR_ID=0x001582` in `/etc/pi-streamer/remote.env`, then
   `sudo systemctl restart pi-streamer-cec pi-streamer-remote` and turn the TV
   off and on.

Useful commands while testing (over SSH):

```bash
cec-ctl -d /dev/cec0                       # the Pi's CEC address and registration
sudo cec-ctl -d /dev/cec0 -S               # every device the TV knows on CEC
sudo cec-ctl -d /dev/cec0 --to 0 --give-device-power-status   # does the TV answer?
sudo cec-ctl -d /dev/cec0 --monitor        # what the TV sends as you press buttons
sudo journalctl -u pi-streamer-remote -f   # what the Pi does with each button
```

`cec-client` (from the `cec-utils` package) is not needed and is not
installed. If you install it to experiment, stop `pi-streamer-remote` first
and don't leave `cec-client` running, because it takes over the CEC port.

The button mapping lives in `KEYMAP` in `system/remote.py`.

### Phone remote

Open **http://&lt;pi-address&gt;:8080** on a phone on the same Wi-Fi
(`pi-streamer-doctor` prints the exact address; `hostname -I` shows the Pi's
IP). Add it to your home screen so it opens like an app.

It has the arrows, OK, Back, Home, Play/Pause and scroll buttons, a touchpad
(drag to move the pointer, tap to click, drag the strip on the right to
scroll), and a text box that types on the TV, which is the easiest way to
sign in to ESPN.

Only devices on your home network can use it. To turn it off or change the
port, edit `WEB_REMOTE` / `WEB_REMOTE_PORT` in `/etc/pi-streamer/remote.env`,
then `sudo systemctl restart pi-streamer-remote`.

### USB or 2.4 GHz air-mouse remote

Any remote that comes with its own USB dongle works without setup, because
the Pi sees it as a keyboard and mouse. Search for "2.4G air mouse remote"
(for example the G20S, G10S or MX3 types); avoid Bluetooth-only ones, which
need pairing. They have arrows, OK, Back and Home buttons and a motion
pointer, so you can also click things the arrows can't reach. Home opens the
Pi Streamer menu (set by `config/chromium-policy.json`).

## Opening your own links

You can send any web address to the TV and it opens full screen in Chromium.

**From the phone remote:** under *Links*, paste the address and tap
*Open on TV*. To keep it, give it a name and tap *Save & open*: it becomes a
tile in the menu, and also shows in the phone's list so you can reopen it with
one tap (or *Remove* it). Press *Home* to get back to the menu.

**From the command line** (over SSH):

```bash
sudo pi-streamer-link open https://example.com/live      # open it now
sudo pi-streamer-link add "My stream" https://example.com/live --open   # save as a tile and open
sudo pi-streamer-link remove "My stream"
pi-streamer-link list
```

Links you save go into `/etc/pi-streamer/sites.json` (below). Once there are two
or more, the Pi shows the menu at start-up instead of jumping straight into the
only site. You choose what you add; make sure you have the right to watch it.

## Changing the sites in the menu

The menu shows whatever is in `/etc/pi-streamer/sites.json` on the Pi, in that
order. Each entry needs a `name` and a `url`; `category` and `note` are optional.
If the list has only one entry (the default is ESPN Watch), the Pi skips the
menu and opens that site directly.

```json
{ "name": "Tubi Live", "url": "https://tubitv.com/live", "category": "Live channels", "note": "FOX Sports and more" }
```

After editing, run `sudo pi-streamer-reload`. If you make a typo, the menu
still loads and tells you which entry was skipped. Re-running `install.sh`
never overwrites your edited list.

## Appearing in another US state (VPN)

ESPN and other sites decide what you can watch (regional networks, local
blackouts) from where your internet connection appears to be. Pi Streamer can
send all of the Pi's traffic through a VPN server in another state.

It is built around **[Proton VPN](https://protonvpn.com)**. You sign in once
and the Pi sets up each US location itself: no config files to download.

Before you rely on it:

- **You need a paid Proton VPN Plus plan** for most US locations. Proton has
  US servers in [about 22 cities](https://protonvpn.com/vpn-servers), so not
  every state is on the list. The free plan only has a few US servers.
- **Streaming sites look for VPNs.** ESPN and others block many known VPN
  addresses, and may also check your TV provider's home ZIP code. A state that
  works today may stop working; picking it again gets a different server.
- Using a VPN to get around blackouts can break a streaming service's terms of
  use, so check yours.

### 1. Sign in to Proton (once)

Over SSH on the Pi:

```sh
sudo pi-streamer-vpn proton-login
```

Use your Proton account username (or email) and password, and your 2FA code
if you have 2FA turned on. The Pi does not keep your password: it keeps
Proton's sign-in session in `/etc/pi-streamer/vpn/proton-session.json`
(readable only by root), downloads Proton's list of US servers, and lists the
locations you can pick.

If it says Proton wants a CAPTCHA, sign in once at
[account.protonvpn.com](https://account.protonvpn.com) in a browser on the same
Wi-Fi, wait a few minutes, and try again.

If it says "This version of the app is no longer supported", Proton has retired
the app version the Pi reports. Update the streamer (`git pull && sudo ./install.sh`),
or set `PROTON_APP_VERSION` in `/etc/pi-streamer/vpn.env` to the version of
Proton's newest Linux app core (the `version:` line of
[versions.yml](https://github.com/ProtonVPN/python-proton-vpn-api-core/blob/stable/versions.yml)).

### 2. Pick a state

On the **phone remote**, scroll to *Location (VPN)*, pick a location and tap
*Connect*. It shows where websites now think the TV is, and reloads the page
so ESPN sees the new location. *VPN off (home)* goes back to your normal
connection.

Or over SSH:

```sh
sudo pi-streamer-vpn list          # every location you can pick
sudo pi-streamer-vpn use texas     # connect; remembered across reboots
pi-streamer-vpn status             # which VPN is on and where the Pi appears to be
sudo pi-streamer-vpn off           # back to your home connection
```

### How the Proton part works

Proton's own Linux app isn't supported on a Raspberry Pi or without a
desktop, so Pi Streamer does what that app does itself. It uses Proton's
open-source sign-in library
([python-proton-core](https://github.com/ProtonVPN/python-proton-core)), which
`install.sh` puts in `/opt/pi-streamer/proton-venv`. The Pi makes one key of
its own (`/etc/pi-streamer/vpn/proton-key.pem`) and registers it with Proton
for a week at a time. A daily timer (`pi-streamer-vpn-refresh.timer`) and
every connect renew it. Each time you pick a location, the Pi chooses one of
the least busy Proton servers there and connects to it with WireGuard. The
list of locations refreshes itself once a day (`sudo pi-streamer-vpn
proton-refresh` does it now). `sudo pi-streamer-vpn proton-logout` signs the
Pi out.

### Using another VPN provider instead

Any provider that gives out WireGuard (`.conf`) or OpenVPN (`.ovpn`) files
works too, but you download one file per location yourself. Name each after
the place (`texas.conf`, `new-york.ovpn`) and put them in
`/etc/pi-streamer/vpn/` (`sudo chmod 600` them). For OpenVPN, also create
`/etc/pi-streamer/vpn/openvpn-auth.txt` with your VPN username on line 1 and
password on line 2. They then show up in the same list; a file wins over a Proton
location with the same name.

### How it behaves

- The choice is remembered and reconnected at every boot
  (`pi-streamer-vpn.service`). If it can't connect, the Pi uses your home
  connection and `pi-streamer-doctor` says so.
- **Kill switch:** while a VPN is on, a firewall rule blocks internet traffic
  that doesn't go through it, so a dropped VPN can't quietly show your real
  location. Devices on your home network (the phone remote, SSH) always keep
  working, so you can always turn it off. To fall back to your home connection
  instead, set `KILL_SWITCH=off` in `/etc/pi-streamer/vpn.env`.
- Chromium is set to refuse location requests from websites, so pages only
  see the VPN's location.
- *Where am I?* and `pi-streamer-vpn status` ask [ipinfo.io](https://ipinfo.io)
  for the location of the Pi's public address.

## How it works

| Piece | File | What it does |
| --- | --- | --- |
| Auto-login | `install.sh` | Logs into the console on boot (`raspi-config` B2) |
| Kiosk | `system/kiosk.sh` | Runs Chromium full-screen inside the `cage` compositor; restarts it if it exits |
| 1080p | `install.sh` | Adds `video=HDMI-A-1:1920x1080M@60` to `cmdline.txt` |
| TV control | `system/cec-setup.sh` | Registers as a CEC playback device, wakes the TV and switches its input |
| Site list | `config/sites.json`, `system/build_sites.py` | Default list, and the script that checks it and feeds it to the menu |
| Links | `system/links.py` | `pi-streamer-link`: open any link on the TV, save or remove menu tiles |
| Menu | `menu/index.html` | The page the kiosk shows |
| Remote | `system/remote.py` | Turns TV remote buttons into keys the browser understands |
| CEC answers | `system/cecfollower.py` | Answers the TV's CEC questions (menu, power, active input) and reads its buttons directly |
| Phone remote | `system/webremote.py`, `system/web-remote.html` | The remote page on port 8080 |
| Remote settings | `config/remote.env` | Copied to `/etc/pi-streamer/remote.env`; phone remote port, CEC options |
| Sound | `system/audio.py` | Sends sound to the TV's HDMI port through PipeWire (`pi-streamer-audio`) |
| VPN | `system/vpn.py`, `system/protonvpn.py`, `system/pi-streamer-vpn*.service` | Builds Proton VPN configs per location (or uses files in `/etc/pi-streamer/vpn`), connects with NetworkManager, runs the kill switch with nftables (`pi-streamer-vpn`) |

SSH logins are not affected by the kiosk; it only runs on the physical console.

## Troubleshooting

- **Start here:** run `pi-streamer-doctor`.

- **TV doesn't turn on or switch input:** check CEC is enabled on the TV, the
  cable is in HDMI 0, then run `sudo systemctl status pi-streamer-cec`.
- **No sound on the TV:** run `pi-streamer-audio`, which sends sound to the
  HDMI port the TV is on and turns it up. `pactl list short sinks` lists the
  outputs, and `speaker-test -D pulse -c 2 -t wav -l 1` plays a test voice.
  Also check the TV isn't muted and the ESPN player's speaker icon is on.
- **TV remote does nothing:** see [TV remote (HDMI-CEC)](#tv-remote-hdmi-cec); `sudo pi-streamer-remote-debug`
  collects everything into `~/pi-streamer-remote-debug.txt`. Meanwhile use the phone remote.
- **No internet with the VPN on:** the VPN dropped and the kill switch is
  blocking traffic. Run `sudo pi-streamer-vpn use <name>` to reconnect, try
  another location, or `sudo pi-streamer-vpn off`. The phone remote keeps
  working, so you can also tap *VPN off (home)*.
- **ESPN still shows my home area:** check `pi-streamer-vpn status`. If it shows
  the right state, ESPN has likely flagged that VPN server or is going by your
  TV provider's ZIP code; pick the state again for a different server.
- **Proton sign-in fails or says the Pi was signed out:** run
  `sudo pi-streamer-vpn proton-login` again. For a CAPTCHA, see
  [step 1](#1-sign-in-to-proton-once).
- **Get a normal console:** press Ctrl+Alt+F2 on a USB keyboard.
