#!/usr/bin/env python3
"""Send all sound to the TV over HDMI.

Raspberry Pi OS Lite ships no sound server, and its default ALSA card on a
Pi 4 is the 3.5 mm headphone jack, so a browser plays sound to the jack and
the TV stays silent. install.sh adds PipeWire; this script then picks the
HDMI output for whichever port the TV is plugged into (HDMI 0 or HDMI 1),
makes it the default, unmutes it and turns it up to 100% (the TV's own
volume then controls loudness).

  pi-streamer-audio            pick the TV's HDMI output (run by kiosk.sh)
  pi-streamer-audio --status   show what it would pick, change nothing

Runs as the kiosk user, since PipeWire runs per user.
"""
import glob
import re
import subprocess
import sys
import time

# Pi 4 HDMI controllers, as they show up in PipeWire sink names.
PORT_HINTS = {0: ("vc4-hdmi-0", "vc4hdmi0", "fef00700"), 1: ("vc4-hdmi-1", "vc4hdmi1", "fef05700")}
WAIT_SECONDS = 20


def parse_sinks(text):
    """Turn `pactl list sinks` output into a list of {name, mute, text}."""
    sinks = []
    for block in re.split(r"^Sink #", text, flags=re.M)[1:]:
        name = re.search(r"^\s*Name:\s*(\S+)", block, re.M)
        if not name:
            continue
        mute = re.search(r"^\s*Mute:\s*(\S+)", block, re.M)
        sinks.append({
            "name": name.group(1),
            "mute": bool(mute and mute.group(1) == "yes"),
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


def pactl(*args):
    return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=10)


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


def main(argv):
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
    pactl("set-sink-mute", sink["name"], "0")
    pactl("set-sink-volume", sink["name"], "100%")
    print(f"Sound goes to {where}: {sink['name']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
