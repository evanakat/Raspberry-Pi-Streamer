# Pi Streamer

Turns a Raspberry Pi 4 into a sports box for your TV. It boots straight into
[ESPN Watch](https://www.espn.com/watch/) full screen, and you scroll and pick
a game with your normal TV remote over HDMI-CEC.

## Signing in to ESPN (once)

Most live games on ESPN Watch need a sign-in: either your TV provider, or an
ESPN subscription. Without one you can still browse, but most live games
won't play. Plug a USB keyboard into the Pi the first time, open a game, and
sign in when ESPN asks. The Pi remembers the sign-in after that, so you can
unplug the keyboard.

ESPN's streams are DRM-protected. The installer adds Widevine
(`libwidevinecdm0`) so Chromium can play them, which is why the Pi needs the
64-bit OS.

## Status

- [x] Step 1: base system (auto-login, 1080p, Chromium kiosk, HDMI-CEC)
- [x] Step 2: editable site list
- [x] Step 3: menu with remote control
- [x] Step 4: installer polish (checks, health check, uninstall, CI)
- [ ] Tested on a real Pi 4 and TV (not done yet; expect fixes after the first run)

## What you need

- Raspberry Pi 4 (2 GB or more), power supply, microSD card (16 GB or more)
- Micro-HDMI to HDMI cable, plugged into **HDMI 0** (the port next to the USB-C power port)
- A TV with HDMI-CEC turned on. Brands name it differently: Anynet+ (Samsung),
  Bravia Sync (Sony), SimpLink (LG), EasyLink (Philips), CEC (most others).

## Install

1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In the
   Imager settings, set a username, Wi-Fi and enable SSH.
2. Boot the Pi, SSH in, and run this one command:

   ```bash
   sudo apt-get install -y git && git clone https://github.com/evanakat/raspberry-pi-streamer.git pi-streamer && cd pi-streamer && sudo ./install.sh
   ```

3. Check everything with `pi-streamer-doctor`. It checks each part (software,
   Widevine, site list, services, TV connection, CEC, sound, internet) and tells you
   what to fix.
4. Reboot: `sudo reboot`

The installer is safe to run again, for example after a `git pull` to update.

After the reboot the TV should turn on, switch to the Pi, and open ESPN Watch.

To remove Pi Streamer and go back to a normal console boot:
`sudo ./uninstall.sh` (add `--purge` to also delete your site list).

## Using the TV remote

| Button | What it does |
| --- | --- |
| Arrows | Move between games, links and buttons on ESPN Watch (or between tiles in the menu) |
| OK / Select | Open the highlighted game, link or tile |
| Back / Return / Exit | Go back a page |
| Channel up / down | Scroll a page up or down |
| Home / Menu | Start over at ESPN Watch (or at the menu, if you list more than one site) |
| Play / Pause | Play or pause the video |

Button names vary by TV. If one does nothing, run `sudo systemctl stop pi-streamer-remote`,
then `cec-ctl -d /dev/cec0 --monitor`, press it, and note what the TV sends. The
mapping lives in `KEYMAP` in `system/remote.py`.

## Changing the sites in the menu

The list of sites lives in `/etc/pi-streamer/sites.json` on the Pi. The
default has one entry, ESPN Watch, and with only one entry the Pi skips the
menu and opens that site directly. Add a second entry and the Pi shows a menu
of tiles instead, in the order of the list.

To edit it over SSH:

```bash
sudo nano /etc/pi-streamer/sites.json
```

Each entry needs a `name` and a `url`; `category` and `note` are optional.
Entries go inside the `"sites": [ ... ]` list, separated by commas:

```json
{
  "sites": [
    { "name": "ESPN Watch", "url": "https://www.espn.com/watch/", "category": "Live sports" },
    { "name": "Tubi Live", "url": "https://tubitv.com/live", "category": "Live channels", "note": "FOX Sports and more" }
  ]
}
```

After saving, run `sudo pi-streamer-reload`. If you make a typo, the menu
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
| Menu | `menu/index.html` | The page the kiosk shows (skipped when the list has one site) |
| DRM | `install.sh` | Installs Widevine (`libwidevinecdm0`) so ESPN's protected streams play |
| Remote | `system/remote.py` | Turns TV remote buttons into keys the browser understands |
| Sound | `system/audio.py` | Sends sound to the TV's HDMI port through PipeWire (`pi-streamer-audio`) |

SSH logins are not affected by the kiosk; it only runs on the physical console.

## Troubleshooting

- **Start here:** run `pi-streamer-doctor`.
- **TV doesn't turn on or switch input:** check CEC is enabled on the TV, the
  cable is in HDMI 0, then run `sudo systemctl status pi-streamer-cec`.
- **ESPN game won't play:** sign in (see above), and check `pi-streamer-doctor`
  shows Widevine as installed.
- **No sound on the TV:** run `pi-streamer-audio`, which sends sound to the
  HDMI port the TV is on and turns it up. `pactl list short sinks` lists the
  outputs, and `speaker-test -D pulse -c 2 -t wav -l 1` plays a test voice.
  Also check the TV isn't muted and the ESPN player's speaker icon is on.
- **See what the remote sends:** `cec-ctl -d /dev/cec0 --monitor` and press buttons.
- **Get a normal console:** press Ctrl+Alt+F2 on a USB keyboard.
