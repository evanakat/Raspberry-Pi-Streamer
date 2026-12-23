#!/usr/bin/env python3
"""Send all sound to the TV over HDMI, and turn it up or down.

Raspberry Pi OS Lite ships no sound server, and its default ALSA card on a
Pi 4 is the 3.5 mm headphone jack, so a browser plays sound to the jack and
the TV stays silent. install.sh adds PipeWire; this script then picks the
HDMI output for whichever port the TV is plugged into (HDMI 0 or HDMI 1),
makes it the default, unmutes it and turns it up to 100%.

  pi-streamer-audio            pick the TV's HDMI output, unmuted, at 100%
  pi-streamer-audio --start    the same, but only resets the volume once per
                               boot (run by kiosk.sh each time Chromium starts)
  pi-streamer-audio --status   show what it would pick, change nothing
  pi-streamer-audio up|down|mute|<0-100>   change the volume

The phone remote and the volume keys on keyboards and air mice (remote.py)
use change_volume() below.

PipeWire runs per user, so when this runs as root (the remote service) it
talks to the kiosk user's PipeWire.
"""
import glob
import os
import pwd
import re
import subprocess
import sys
import threading
import time

# Pi 4 HDMI controllers, as they show up in PipeWire sink names.
PORT_HINTS = {0: ("vc4-hdmi-0", "vc4hdmi0", "fef00700"), 1: ("vc4-hdmi-1", "vc4hdmi1", "fef05700")}
WAIT_SECONDS = 20
STEP = 5  # percent per volume press
# install.sh makes this folder and gives it to the kiosk user.
STATE_DIR = os.environ.get("PI_STREAMER_KIOSK_STATE", "/var/lib/pi-streamer/kiosk")
_LOCK = threading.Lock()  # quick presses arrive on several threads


class AudioError(Exception):
    pass


def parse_sinks(text):
    """Turn `pactl list sinks` output into a list of {name, mute, volume, text}."""
    sinks = []
    for block in re.split(r"^Sink #", text, flags=re.M)[1:]:
        name = re.search(r"^\s*Name:\s*(\S+)", block, re.M)
        if not name:
            continue
        mute = re.search(r"^\s*Mute:\s*(\S+)", block, re.M)
        volume = re.search(r"^\s*Volume:.*?(\d+)%", block, re.M)
        sinks.append({
            "name": name.group(1),
            "mute": bool(mute and mute.group(1) == "yes"),
            "volume": int(volume.group(1)) if volume else None,
            "text": block.lower(),
        })
    return sinks


def is_hdmi(sink):
    return "hdmi" in sink["text"]


def port_of(sink):
    for port, hints in PORT_HINTS.items():
        if any(h in sink["text"] for h in hints):
            return port
    return None


def connected_ports(drm_root="/sys/class/drm"):
    """HDMI ports with a TV attached: 0 for HDMI-A-1, 1 for HDMI-A-2."""
    ports = []
    for port in (0, 1):
        for path in glob.glob(f"{drm_root}/card*-HDMI-A-{port + 1}/status"):
            try:
                with open(path) as f:
                    if f.read().strip() == "connected":
                        ports.append(port)
                        break
            except OSError:
                pass
    return ports


def pick_sink(sinks, ports):
    """The HDMI sink for a connected port, else HDMI 0's, else any HDMI sink."""
    hdmi = [s for s in sinks if is_hdmi(s)]
    for port in list(ports) + [0, 1]:
        for s in hdmi:
            if port_of(s) == port:
                return s
    return hdmi[0] if hdmi else None


def user_options():
    """How to run pactl: as root, become the kiosk user, whose PipeWire it is."""
    env = {**os.environ, "LC_ALL": "C"}  # the output is parsed, so keep it in English
    if os.geteuid() != 0:
        return {"env": env}
    try:
        user = pwd.getpwuid(os.stat(STATE_DIR).st_uid)
    except (OSError, KeyError):
        return {"env": env}
    if user.pw_uid == 0:
        return {"env": env}
    env.update(HOME=user.pw_dir, USER=user.pw_name, LOGNAME=user.pw_name,
               XDG_RUNTIME_DIR=f"/run/user/{user.pw_uid}")
    return {"env": env, "user": user.pw_uid, "group": user.pw_gid, "extra_groups": [], "cwd": "/"}


def pactl(*args):
    return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=10, **user_options())


def get_sinks():
    try:
        out = pactl("list", "sinks")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_sinks(out.stdout) if out.returncode == 0 else None


def enable_hdmi_profiles():
    """If PipeWire left an HDMI card switched off, turn its stereo output on."""
    try:
        out = pactl("list", "short", "cards").stdout
    except (OSError, subprocess.TimeoutExpired):
        return
    for line in out.splitlines():
        fields = line.split()
        if len(fields) > 1 and "hdmi" in fields[1].lower():
            pactl("set-card-profile", fields[1], "output:hdmi-stereo")


def tv_sink():
    """The TV's sound output, or AudioError with what to do about it."""
    sinks = get_sinks()
    if sinks is None:
        raise AudioError("the Pi's sound server isn't answering; run pi-streamer-doctor")
    sink = pick_sink(sinks, connected_ports())
    if not sink:
        raise AudioError("no HDMI sound output found; check the TV is on, then run pi-streamer-doctor")
    return sink


def volume_status():
    sink = tv_sink()
    return {"volume": sink["volume"], "muted": sink["mute"]}


def change_volume(what):
    """what: "up", "down", "mute" (on/off) or a percentage. Returns the new status.

    Turning the volume up or setting it also unmutes, like a TV does.
    """
    with _LOCK:
        sink = tv_sink()
        now, muted = sink["volume"], sink["mute"]
        if now is None:
            now = 100
        if what == "mute":
            level, muted = now, not muted
        elif what == "up":
            level, muted = now + STEP, False
        elif what == "down":
            level = now - STEP
        else:
            level, muted = int(what), False
        level = max(0, min(100, level))
        commands = [("set-sink-mute", sink["name"], "1" if muted else "0")]
        if level != sink["volume"]:
            commands.insert(0, ("set-sink-volume", sink["name"], f"{level}%"))
        for command in commands:
            try:
                out = pactl(*command)
            except (OSError, subprocess.TimeoutExpired) as err:
                raise AudioError(f"could not change the volume: {err}") from err
            if out.returncode != 0:
                raise AudioError(f"could not change the volume: {out.stderr.strip()}")
        return {"volume": level, "muted": muted}


def first_start(sink_name, marker=None):
    """True the first time this boot that the kiosk starts with this output.

    Home and opening a link restart Chromium and with it kiosk.sh; the volume
    you picked should survive that. The marker lives in /run, so a reboot
    always gets back to full volume, unmuted.
    """
    marker = marker or os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
                                    "pi-streamer-audio-started")
    try:
        with open(marker) as f:
            if f.read() == sink_name:
                return False
    except OSError:
        pass
    try:
        with open(marker, "w") as f:
            f.write(sink_name)
    except OSError:
        pass
    return True


def volume_command(what):
    try:
        now = change_volume(what)
    except AudioError as err:
        print(f"pi-streamer-audio: {err}", file=sys.stderr)
        return 1
    print(f"Volume {now['volume']}%{' (muted)' if now['muted'] else ''}")
    return 0


def main(argv):
    if len(argv) == 1 and (argv[0] in ("up", "down", "mute") or re.fullmatch(r"\d{1,3}", argv[0])):
        return volume_command(argv[0])
    if not set(argv) <= {"--status", "--start"}:
        print("usage: pi-streamer-audio [--start | --status | up | down | mute | 0-100]", file=sys.stderr)
        return 2
    status_only = "--status" in argv
    ports = connected_ports()
    print(f"TV detected on: {', '.join(f'HDMI {p}' for p in ports) or 'no HDMI port'}")

    sinks, deadline, tried_profiles = None, time.time() + (0 if status_only else WAIT_SECONDS), False
    while True:
        sinks = get_sinks()
        if sinks is not None and pick_sink(sinks, ports):
            break
        if sinks is not None and not tried_profiles and not status_only:
            enable_hdmi_profiles()
            tried_profiles = True
            continue
        if time.time() >= deadline:
            break
        time.sleep(1)

    if sinks is None:
        print("No sound server answering (pactl failed). Is PipeWire installed? Re-run sudo ./install.sh, then reboot.")
        return 1
    sink = pick_sink(sinks, ports)
    if not sink:
        names = ", ".join(s["name"] for s in sinks) or "none"
        print(f"No HDMI sound output found (outputs: {names}). Check the TV supports HDMI audio and is on.")
        return 1

    port = port_of(sink)
    where = f"HDMI {port}" if port is not None else "HDMI"
    if status_only:
        print(f"Would send sound to {where}: {sink['name']}")
        return 0
    pactl("set-default-sink", sink["name"])
    if "--start" not in argv or first_start(sink["name"]):
        pactl("set-sink-mute", sink["name"], "0")
        pactl("set-sink-volume", sink["name"], "100%")
    print(f"Sound goes to {where}: {sink['name']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
