#!/usr/bin/env python3
"""Turn TV remote buttons (arriving over HDMI-CEC) into keys Chromium understands.

The kernel already turns CEC remote presses into key events, but with TV-style
names: "OK" arrives as KEY_OK and "Back" as KEY_EXIT, which a browser ignores.
This service re-sends each press as the keyboard key (or shortcut) a browser
expects, through a virtual keyboard (vinput.py).

  OK / Select          -> Enter
  Arrows               -> Arrows (moves between tiles, and links on websites)
  Back / Return / Exit -> Alt+Left (browser back)
  Home / Menu          -> back to the Pi Streamer menu
  Play / Pause         -> media Play/Pause
  0-9                  -> 0-9

Buttons reach this service two ways, and it uses whichever works:
  1. the kernel's CEC remote input device (needs the rc-cec keymap), or
  2. reading CEC messages directly (cecfollower.py), which also answers the
     TV's questions so TVs that are picky (Hisense, LG, ...) list the Pi.

Volume up, down and mute on a USB keyboard or air mouse change the volume of
the Pi's sound (audio.py); nothing else on the Pi listens to those keys.

The same service also runs the phone remote (webremote.py): a web page on
port 8080 that any phone on the home Wi-Fi can open.

Runs as root from pi-streamer-remote.service. Settings, all optional, in
/etc/pi-streamer/remote.env:
  WEB_REMOTE=off        turn the phone remote off
  WEB_REMOTE_PORT=8080  port for the phone remote
  CEC_KEYS=auto|kernel|direct   which way to read TV remote buttons
"""
import os
import re
import select
import sys
import threading
import time

from vinput import GO_HOME, VirtualInput

KEYMAP = {
    "KEY_OK": ["KEY_ENTER"],
    "KEY_SELECT": ["KEY_ENTER"],
    "KEY_ENTER": ["KEY_ENTER"],
    "KEY_UP": ["KEY_UP"],
    "KEY_DOWN": ["KEY_DOWN"],
    "KEY_LEFT": ["KEY_LEFT"],
    "KEY_RIGHT": ["KEY_RIGHT"],
    "KEY_BACK": ["KEY_LEFTALT", "KEY_LEFT"],
    "KEY_EXIT": ["KEY_LEFTALT", "KEY_LEFT"],
    "KEY_ESC": ["KEY_LEFTALT", "KEY_LEFT"],
    "KEY_HOME": GO_HOME,
    "KEY_ROOT_MENU": GO_HOME,
    "KEY_MENU": GO_HOME,
    "KEY_SETUP": GO_HOME,
    "KEY_PLAY": ["KEY_PLAYPAUSE"],
    "KEY_PAUSE": ["KEY_PLAYPAUSE"],
    "KEY_PLAYPAUSE": ["KEY_PLAYPAUSE"],
    "KEY_STOP": ["KEY_STOPCD"],
    "KEY_CHANNELUP": ["KEY_PAGEUP"],
    "KEY_CHANNELDOWN": ["KEY_PAGEDOWN"],
    "KEY_PAGEUP": ["KEY_PAGEUP"],
    "KEY_PAGEDOWN": ["KEY_PAGEDOWN"],
    "KEY_CONTEXT_MENU": GO_HOME,
    "KEY_MEDIA_TOP_MENU": GO_HOME,
    **{f"KEY_{n}": [f"KEY_{n}"] for n in range(10)},
    **{f"KEY_NUMERIC_{n}": [f"KEY_{n}"] for n in range(10)},
}

# Keys that should keep repeating while the button is held.
REPEATABLE = {"KEY_UP", "KEY_DOWN", "KEY_LEFT", "KEY_RIGHT", "KEY_CHANNELUP", "KEY_CHANNELDOWN",
              "KEY_PAGEUP", "KEY_PAGEDOWN"}

VOLUME_KEYS = {"KEY_VOLUMEUP": "up", "KEY_VOLUMEDOWN": "down", "KEY_MUTE": "mute"}

DEVICE_NAME = re.compile(r"cec|hdmi", re.IGNORECASE)


def action_for(key_name, value):
    """What to do for one input event.

    key_name: evdev key name, e.g. "KEY_OK". value: 1 press, 2 repeat, 0 release.
    Returns None (ignore), GO_HOME, or a list of key names to tap as a chord.
    """
    if value == 0:
        return None
    if value == 2 and key_name not in REPEATABLE:
        return None
    return KEYMAP.get(key_name)


def find_device(evdev):
    """The kernel's CEC remote input device, if it exists and has a keymap."""
    for path in evdev.list_devices():
        dev = evdev.InputDevice(path)
        # Require a remote-style key too, so HDMI audio "jack" devices (and a
        # CEC device whose rc-cec keymap failed to load) don't match.
        keys = dev.capabilities().get(evdev.ecodes.EV_KEY, [])
        if DEVICE_NAME.search(dev.name or "") and evdev.ecodes.KEY_OK in keys:
            return dev
        dev.close()
    return None


class CecKeys:
    """Turns TV remote presses into keys, from whichever source is live.

    A press can arrive twice: once from the kernel's remote device and once
    from the direct CEC listener. In "auto" mode the kernel device wins; a
    direct press is only used when the kernel device has delivered nothing
    for a couple of seconds (missing keymap, device absent, and so on).
    """

    WAIT = 0.25  # seconds to give the kernel device to deliver the same press

    def __init__(self, out, mode="auto", clock=time.monotonic):
        self.out = out
        self.mode = mode
        self.clock = clock
        self.last_kernel_press = -1e9

    def kernel_recently_active(self):
        return self.clock() - self.last_kernel_press < 2.0

    def press(self, name, value, source):
        if source == "kernel":
            if self.mode == "direct":
                return
            if value:
                self.last_kernel_press = self.clock()
        elif self.mode == "kernel":
            return
        elif self.mode == "auto":
            threading.Timer(self.WAIT, self._direct_fallback, (name, value)).start()
            return
        self._act(name, value, source)

    def _direct_fallback(self, name, value):
        if not self.kernel_recently_active():
            self._act(name, value, "direct")

    def _act(self, name, value, source):
        if value == 1:
            print(f"pi-streamer-remote: TV remote {name} (via {source})", flush=True)
        self.out.do(action_for(name, value))

    def run_kernel_device(self, evdev):
        e = evdev.ecodes
        while True:
            dev = find_device(evdev)
            if dev is None:
                time.sleep(5)
                continue
            print(f"pi-streamer-remote: TV remote keys from {dev.path} ({dev.name})", flush=True)
            try:
                dev.grab()  # stop the raw TV keys from also reaching Chromium
                for event in dev.read_loop():
                    if event.type != e.EV_KEY:
                        continue
                    name = e.KEY.get(event.code)
                    if isinstance(name, list):  # some codes have several names
                        name = next((n for n in name if n in KEYMAP), name[0])
                    self.press(name, event.value, "kernel")
            except OSError as err:  # device went away (TV unplugged, HDMI hotplug)
                print(f"pi-streamer-remote: lost device: {err}", flush=True)
            time.sleep(2)


def volume_action(key_name, value):
    """"up", "down", "mute" or None for one input event. Up and down repeat while held."""
    what = VOLUME_KEYS.get(key_name)
    if value == 1 or (value == 2 and what != "mute"):
        return what
    return None


class VolumeKeys:
    """Makes the volume keys on USB keyboards and air mice work.

    Only listens (no grab), so every other key still reaches Chromium. Skips
    our own virtual keyboard, and CEC: a TV handles its own volume buttons.
    """

    RESCAN = 5  # seconds between looks for newly plugged-in devices

    def __init__(self, evdev, change, log=print):
        self.evdev = evdev
        self.change = change
        self.log = log
        self.devices = {}

    def rescan(self):
        e = self.evdev.ecodes
        for path in self.evdev.list_devices():
            if path in self.devices:
                continue
            try:
                dev = self.evdev.InputDevice(path)
                keys = dev.capabilities().get(e.EV_KEY, [])
            except OSError:  # unplugged just now
                continue
            name = dev.name or ""
            if (e.KEY_VOLUMEUP in keys
                    and not name.startswith("pi-streamer") and not DEVICE_NAME.search(name)):
                self.log(f"pi-streamer-remote: volume keys from {path} ({name})")
                self.devices[path] = dev
            else:
                dev.close()

    def handle(self, dev):
        e = self.evdev.ecodes
        for event in dev.read():
            if event.type != e.EV_KEY:
                continue
            name = e.KEY.get(event.code)
            names = name if isinstance(name, (list, tuple)) else [name]  # KEY_MUTE is also KEY_MIN_INTERESTING
            what = next((w for w in (volume_action(n, event.value) for n in names) if w), None)
            if what:
                try:
                    self.change(what)
                except Exception as err:  # no sound server yet, TV off: keep listening
                    self.log(f"pi-streamer-remote: volume {what}: {err}")

    def run_forever(self):
        while True:
            self.rescan()
            if not self.devices:
                time.sleep(self.RESCAN)
                continue
            ready, _, _ = select.select(list(self.devices.values()), [], [], self.RESCAN)
            for dev in ready:
                try:
                    self.handle(dev)
                except OSError:  # unplugged
                    self.devices.pop(dev.path, None)
                    dev.close()


def start(target, name):
    t = threading.Thread(target=target, name=name, daemon=True)
    t.start()
    return t


def main():
    try:
        import evdev
    except ImportError:
        print("pi-streamer-remote: python3-evdev is not installed", file=sys.stderr)
        return 1
    try:
        out = VirtualInput(evdev)
    except OSError as err:
        print(f"pi-streamer-remote: can't create the virtual keyboard (is the uinput module loaded?): {err}",
              file=sys.stderr)
        return 1

    threads = []
    mode = os.environ.get("CEC_KEYS", "auto").strip().lower() or "auto"
    cec = CecKeys(out, mode)
    threads.append(start(lambda: cec.run_kernel_device(evdev), "cec-kernel"))

    from cecfollower import Follower
    follower = Follower(os.environ.get("CEC_DEVICE", "/dev/cec0"),
                        lambda name, value: cec.press(name, value, "direct"),
                        log=lambda m: print(m, flush=True))
    threads.append(start(follower.run_forever, "cec-direct"))

    import audio
    volume = VolumeKeys(evdev, audio.change_volume, log=lambda m: print(m, flush=True))
    threads.append(start(volume.run_forever, "volume-keys"))

    # Close pop-up windows from other sites by themselves (pi-streamer-adblock popups on|off).
    import adblock
    import popups
    start(lambda: popups.GUARD.run_forever(adblock.popup_settings), "popup-guard")

    if os.environ.get("WEB_REMOTE", "on").strip().lower() not in ("off", "0", "no", "false"):
        import webremote
        port = int(os.environ.get("WEB_REMOTE_PORT", "8080"))

        def web():
            while True:  # a failed phone remote must not take the TV remote down with it
                try:
                    webremote.serve(out, port)
                except OSError as err:
                    print(f"pi-streamer-remote: phone remote can't use port {port}: {err}", flush=True)
                time.sleep(30)

        start(web, "web-remote")

    while all(t.is_alive() for t in threads):
        time.sleep(5)
    print("pi-streamer-remote: a part stopped; restarting", file=sys.stderr, flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
