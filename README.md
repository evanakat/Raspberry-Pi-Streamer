# Pi Streamer

Turns a Raspberry Pi 4 into a sports box for your TV. It boots straight into
[ESPN Watch](https://www.espn.com/watch/) full screen, and you scroll and pick
a game with your TV remote over HDMI-CEC, a phone remote page served by the
Pi, or a cheap USB air-mouse remote.

## Signing in to ESPN (once)

Most live games on ESPN Watch need a sign-in: either your TV provider, or an
ESPN subscription. Without one you can still browse, but most live games
won't play. Use the phone remote's text box (or plug a USB keyboard into the
Pi) the first time, open a game, and sign in when ESPN asks. The Pi remembers
the sign-in after that.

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
- A way to control it: a TV with working HDMI-CEC (Anynet+ on Samsung, Bravia
  Sync on Sony, SimpLink on LG, EasyLink on Philips, CEC Function on Hisense),
  a phone on the same Wi-Fi, or a cheap USB air-mouse remote. See
  [Controlling it](#controlling-it-three-ways).

## Install

1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In the
   Imager settings, set a username, Wi-Fi and enable SSH.
2. Boot the Pi, SSH in, and run this one command:

   ```bash
   sudo apt-get install -y git && git clone https://github.com/evanakat/raspberry-pi-streamer.git pi-streamer && cd pi-streamer && sudo ./install.sh
   ```

3. Check everything with `sudo pi-streamer-doctor`. It checks each part (software,
   Widevine, site list, services, TV connection, CEC, sound, internet), tells you
   what to fix, and prints the address of the phone remote.
4. Reboot: `sudo reboot`

The installer is safe to run again, for example after a `git pull` to update.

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
| Arrows | Move between games, links and buttons on ESPN Watch (or between tiles in the menu) |
| OK / Select | Open the highlighted game, link or tile |
| Back / Return / Exit | Go back a page |
| Channel up / down | Scroll a page up or down |
| Home / Menu | Start over at ESPN Watch (or at the menu, if you list more than one site) |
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

It has the arrows, OK, Back, Home, Play/Pause, volume and scroll buttons, a touchpad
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

### Volume

*Vol −*, *Mute* and *Vol +* on the phone remote change the Pi's volume, and so
do the volume keys on a USB keyboard or air mouse. The Pi starts at 100% after
a reboot and keeps your level when you press Home or open a link. The TV's own
volume is separate and works on top: use the TV's remote for that. At 100% the
Pi can't go louder, so turn the TV up. Over SSH: `pi-streamer-audio up`,
`down`, `mute` or a number such as `pi-streamer-audio 40`.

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

## Ad blocker

Ads and pop-ups are blocked in the TV's browser by
[uBlock Origin Lite](https://github.com/uBlockOrigin/uBOL-home). Chromium
downloads it from the Chrome Web Store the first time it starts after
`install.sh` (it needs internet; `pi-streamer-doctor` shows whether it's in).
The original uBlock Origin no longer runs in Chromium, so this is the Lite one.

If a site won't play or complains about the ad blocker, leave just that site
alone. **From the phone remote:** under *Ad blocker*, type the site and tap
*Allow ads*, or tap *Don't block* to turn it off everywhere. **From the command
line:**

```bash
pi-streamer-adblock status
sudo pi-streamer-adblock allow espn.com      # don't block ads on one site
sudo pi-streamer-adblock unallow espn.com    # block them there again
sudo pi-streamer-adblock off                 # or on
sudo pi-streamer-adblock level complete      # basic, optimal (default) or complete
```

**Pop-ups.** Chromium's pop-up blocker and uBO Lite's stop most of them. If a
new window from another site still opens, the Pi closes it within a second or
two (windows on the same site, and sign-in sites such as Adobe's TV provider
sign-in, stay open). Turn that off with `sudo pi-streamer-adblock popups off`
or the button on the phone remote.

**Stuck pop-up?** Tap *Close pop-up* on the phone remote. It closes the newest
pop-up window through the browser itself, so the stream behind stays open; with
no pop-up window open it presses Esc, which closes many ads drawn inside the
page. Any other open windows are listed under it with a *Close* button. Over
SSH, `pi-streamer-close` does the same, and `pi-streamer-close --all` restarts
the browser back to the menu, like *Home*.

Each ad blocker change restarts the browser to the menu. Settings live in
`/etc/pi-streamer/adblock.json`, which re-running `install.sh` keeps.
Ads stitched into the video stream itself (common on live TV and ESPN) can't be
removed by any browser ad blocker.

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
| Pop-ups | `system/popups.py`, `system/closewin.py` | Lists and closes browser windows through Chromium's local DevTools port; closes pop-ups from other sites; `pi-streamer-close` |
| Ad blocker | `system/adblock.py`, `config/adblock.json` | `pi-streamer-adblock`: installs uBlock Origin Lite through a Chromium policy and sets it up |
| Links | `system/links.py` | `pi-streamer-link`: open any link on the TV, save or remove menu tiles |
| Menu | `menu/index.html` | The page the kiosk shows (skipped when the list has one site) |
| DRM | `install.sh` | Installs Widevine (`libwidevinecdm0`) so ESPN's protected streams play |
| Remote | `system/remote.py` | Turns TV remote buttons into keys the browser understands |
| CEC answers | `system/cecfollower.py` | Answers the TV's CEC questions (menu, power, active input) and reads its buttons directly |
| Phone remote | `system/webremote.py`, `system/web-remote.html` | The remote page on port 8080 |
| Remote settings | `config/remote.env` | Copied to `/etc/pi-streamer/remote.env`; phone remote port, CEC options |
| Sound | `system/audio.py` | Sends sound to the TV's HDMI port through PipeWire, and changes the volume (`pi-streamer-audio`) |

SSH logins are not affected by the kiosk; it only runs on the physical console.

## Troubleshooting

- **Start here:** run `sudo pi-streamer-doctor`.
- **TV doesn't turn on or switch input:** check CEC is enabled on the TV, the
  cable is in HDMI 0, then run `sudo systemctl status pi-streamer-cec`.
- **ESPN game won't play:** sign in (see above), and check `pi-streamer-doctor`
  shows Widevine as installed.
- **No sound on the TV:** run `pi-streamer-audio`, which sends sound to the
  HDMI port the TV is on and turns it up. `pactl list short sinks` lists the
  outputs, and `speaker-test -D pulse -c 2 -t wav -l 1` plays a test voice.
  Also check the TV isn't muted and the ESPN player's speaker icon is on.
- **TV remote does nothing:** see [TV remote (HDMI-CEC)](#tv-remote-hdmi-cec); `sudo pi-streamer-remote-debug`
  collects everything into `~/pi-streamer-remote-debug.txt`. Meanwhile use the phone remote.
- **Get a normal console:** press Ctrl+Alt+F2 on a USB keyboard.
