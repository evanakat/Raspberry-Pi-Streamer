# Pi Streamer

Turns a Raspberry Pi 4 into a sports box for your TV. It boots straight into
[ESPN Watch](https://www.espn.com/watch/) full screen, and you scroll and pick
a game with your normal TV remote over HDMI-CEC.

## Signing in to ESPN (once)

Most live games on ESPN Watch need a sign-in: either your TV provider, or an
ESPN subscription. Plug a USB keyboard into the Pi the first time, open a
game, and sign in when ESPN asks. The Pi remembers the sign-in after that.

## Status

- [x] Step 1: base system (auto-login, 1080p, Chromium kiosk, HDMI-CEC)
- [x] Step 2: editable site list
- [x] Step 3: menu with remote control
- [x] Step 4: installer polish (checks, health check, uninstall, CI)

## What you need

- Raspberry Pi 4 (2 GB or more), power supply, microSD card (16 GB or more)
- Micro-HDMI to HDMI cable, plugged into **HDMI 0** (the port next to the USB-C power port)
- A TV with HDMI-CEC turned on. Brands name it differently: Anynet+ (Samsung),
  Bravia Sync (Sony), SimpLink (LG), EasyLink (Philips), CEC (most others).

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

## Using the TV remote

| Button | What it does |
| --- | --- |
| Arrows | Move between tiles; on websites, move between links and buttons |
| OK / Select | Open the highlighted tile or link |
| Back / Return / Exit | Go back a page |
| Home / Menu | Return to the Pi Streamer menu from anywhere |
| Play / Pause | Play or pause the video |

Button names vary by TV. If one does nothing, run `sudo systemctl stop pi-streamer-remote`,
then `cec-ctl -d /dev/cec0 --monitor`, press it, and note what the TV sends. The
mapping lives in `KEYMAP` in `system/remote.py`.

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

## How it works

| Piece | File | What it does |
| --- | --- | --- |
| Auto-login | `install.sh` | Logs into the console on boot (`raspi-config` B2) |
| Kiosk | `system/kiosk.sh` | Runs Chromium full-screen inside the `cage` compositor; restarts it if it exits |
| 1080p | `install.sh` | Adds `video=HDMI-A-1:1920x1080M@60` to `cmdline.txt` |
| TV control | `system/cec-setup.sh` | Registers as a CEC playback device, wakes the TV and switches its input |
| Site list | `config/sites.json`, `system/build_sites.py` | Default list, and the script that checks it and feeds it to the menu |
| Menu | `menu/index.html` | The page the kiosk shows |
| Remote | `system/remote.py` | Turns TV remote buttons into keys the browser understands |
| Sound | `system/audio.py` | Sends sound to the TV's HDMI port through PipeWire; test, pick or force outputs (`pi-streamer-audio`) |

SSH logins are not affected by the kiosk; it only runs on the physical console.

## Troubleshooting

- **Start here:** run `pi-streamer-doctor`.

- **TV doesn't turn on or switch input:** check CEC is enabled on the TV, the
  cable is in HDMI 0, then run `sudo systemctl status pi-streamer-cec`.
- **No sound on the TV:** work through these over SSH, as your normal user:
  1. `pi-streamer-audio --status` says what the TV tells the Pi about sound.
     If it says the TV doesn't take sound or looks like a DVI monitor, run
     `sudo pi-streamer-audio --force-edid` and `sudo reboot`. This makes the
     Pi send HDMI sound anyway (undo with `--unforce-edid`). Trying another
     HDMI input on the TV can also help; some are PC/DVI inputs.
  2. `pi-streamer-audio --test` plays a test voice on every output in turn.
     Pick the one you heard with `sudo pi-streamer-audio --use hdmi0`
     (or `hdmi1`, `headphones`, `usb`), then `sudo reboot`.
  3. No HDMI sound at all? Plug speakers into the headphone jack or a USB
     sound card and use `--use headphones` or `--use usb`.
  Also check the TV isn't muted, its sound output is set to TV speakers,
  and the ESPN player's speaker icon is on.
- **See what the remote sends:** `cec-ctl -d /dev/cec0 --monitor` and press buttons.
- **Get a normal console:** press Ctrl+Alt+F2 on a USB keyboard.
