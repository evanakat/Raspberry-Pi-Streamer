#!/usr/bin/env python3
"""Send all sound to the TV, and tools to find out why there is none.

Raspberry Pi OS Lite ships no sound server, and its default ALSA card on a
Pi 4 is the 3.5 mm headphone jack. install.sh adds PipeWire; this script
then picks the right output, makes it the default, unmutes it and turns it
up to 100% (the TV's own volume then controls loudness).

  pi-streamer-audio                 pick the output (run by kiosk.sh at start)
  pi-streamer-audio --status        show what the TV reports and what would be picked
  pi-streamer-audio --test          play a test voice on every output, one by one
  sudo pi-streamer-audio --use X    always use X: auto, hdmi0, hdmi1, headphones or usb
  sudo pi-streamer-audio --force-edid    make the Pi send HDMI sound even if the
                                         TV says it can't take it (then reboot)
  sudo pi-streamer-audio --unforce-edid  undo --force-edid (then reboot)

Picking and testing run as the kiosk user, since PipeWire runs per user.
"""
import glob
import os
import re
import subprocess
import sys
import time

CONF = os.environ.get("PI_STREAMER_AUDIO_CONF", "/etc/pi-streamer/audio.conf")
CHOICES = ("auto", "hdmi0", "hdmi1", "headphones", "usb")
# Pi 4 HDMI controllers, as they show up in PipeWire sink names.
PORT_HINTS = {0: ("vc4-hdmi-0", "vc4hdmi0", "fef00700"), 1: ("vc4-hdmi-1", "vc4hdmi1", "fef05700")}
WAIT_SECONDS = 20
EDID_FILE = "pi-streamer-hdmi{port}.bin"
EDID_DIR = "/lib/firmware/edid"


# ---------------------------------------------------------------- sinks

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


def kind_of(sink):
    """hdmi0, hdmi1, hdmi, headphones, usb or other."""
    port = port_of(sink)
    if port is not None:
        return f"hdmi{port}"
    if is_hdmi(sink):
        return "hdmi"
    if "usb" in sink["text"]:
        return "usb"
    if "headphones" in sink["text"] or "bcm2835" in sink["text"]:
        return "headphones"
    return "other"


def pick_sink(sinks, ports, choice="auto"):
    """The sink for `choice`; on auto, the HDMI sink for a connected port,
    else HDMI 0's, else any HDMI sink. Never the headphone jack on auto."""
    if choice != "auto":
        for s in sinks:
            if kind_of(s) == choice:
                return s
        return None
    hdmi = [s for s in sinks if is_hdmi(s)]
    for port in list(ports) + [0, 1]:
        for s in hdmi:
            if port_of(s) == port:
                return s
    return hdmi[0] if hdmi else None


def read_choice(path=CONF):
    try:
        with open(path) as f:
            for line in f:
                m = re.match(r"\s*output\s*=\s*(\S+)", line)
                if m and m.group(1) in CHOICES:
                    return m.group(1)
    except OSError:
        pass
    return "auto"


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


# ---------------------------------------------------------------- EDID
# The TV describes itself to the Pi in its EDID. The Pi only sends HDMI
# sound if the EDID says the TV is an HDMI (not DVI) device that takes
# audio. Some TV inputs (often PC/DVI-labelled ones, or a game mode)
# leave that out, and then the Pi sends picture only.

def _blocks(edid):
    return [edid[i:i + 128] for i in range(0, len(edid) - len(edid) % 128, 128)]


def _data_blocks(cea):
    """(tag, payload) for each data block in a CEA-861 extension."""
    end = cea[2] if cea[2] >= 4 else 4
    i, out = 4, []
    while i < end and i < 127:
        tag, length = cea[i] >> 5, cea[i] & 0x1F
        out.append((tag, bytes(cea[i + 1:i + 1 + length])))
        i += 1 + length
    return out


def edid_audio(edid):
    """What the TV's EDID says about sound:
    'yes' (HDMI with audio), 'no-audio' (HDMI, no audio), 'dvi' (no HDMI
    info at all, so no sound), or None if there is no EDID."""
    if len(edid) < 128 or edid[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return None
    is_hdmi = has_audio = False
    for b in _blocks(edid)[1:]:
        if b[0] != 0x02:
            continue
        if b[1] >= 2 and b[3] & 0x40:
            has_audio = True
        for tag, payload in _data_blocks(b):
            if tag == 1 and payload:
                has_audio = True
            if tag == 3 and payload[:3] == b"\x03\x0c\x00":
                is_hdmi = True
    if not is_hdmi:
        return "dvi"
    return "yes" if has_audio else "no-audio"


def _checksum(block):
    block[127] = (-sum(block[:127])) & 0xFF
    return block


# Short Audio Descriptor: 2-channel LPCM, 32/44.1/48 kHz, 16/20/24-bit.
AUDIO_BLOCK = bytes([(1 << 5) | 3, 0x09, 0x07, 0x07])
# HDMI vendor block: IEEE OUI 00-0C-03, physical address 1.0.0.0.
HDMI_BLOCK = bytes([(3 << 5) | 5, 0x03, 0x0C, 0x00, 0x10, 0x00])


def patch_edid(edid):
    """A copy of the TV's EDID that says 'HDMI device, takes stereo sound'.
    Picture modes are kept as they are."""
    blocks = [bytearray(b) for b in _blocks(edid)]
    base = blocks[0]
    cea_i = next((i for i, b in enumerate(blocks[1:], 1) if b[0] == 0x02), None)
    if cea_i is None:
        blocks = blocks[:1 + base[126]] if base[126] else blocks[:1]
        blocks.append(bytearray([0x02, 0x03, 0x04, 0x00] + [0] * 124))
        cea_i = len(blocks) - 1
        base[126] = len(blocks) - 1
        _checksum(base)
    cea = blocks[cea_i]
    have = _data_blocks(cea)
    dbc = bytearray()
    for tag, payload in have:
        dbc += bytes([(tag << 5) | len(payload)]) + payload
    if not any(t == 1 and p for t, p in have):
        dbc = bytearray(AUDIO_BLOCK) + dbc
    if not any(t == 3 and p[:3] == b"\x03\x0c\x00" for t, p in have):
        dbc += HDMI_BLOCK
    # Detailed timing descriptors after the data blocks, 18 bytes each.
    dtds = []
    start = cea[2] if cea[2] >= 4 else 127
    for i in range(start, 127 - 17, 18):
        d = bytes(cea[i:i + 18])
        if d[:2] == b"\x00\x00":
            break
        dtds.append(d)
    while 4 + len(dbc) + 18 * len(dtds) > 127 and dtds:
        dtds.pop()   # keep the data blocks; the main picture mode is in block 0
    flags = (cea[3] & 0x0F) | 0x40 if cea[1] >= 2 else 0x40
    new = bytearray([0x02, max(cea[1], 3), 4 + len(dbc), flags]) + dbc
    for d in dtds:
        new += d
    new += bytes(128 - len(new))
    blocks[cea_i] = _checksum(new)
    return b"".join(bytes(b) for b in blocks)


def read_edid(port, drm_root="/sys/class/drm"):
    for path in glob.glob(f"{drm_root}/card*-HDMI-A-{port + 1}/edid"):
        try:
            with open(path, "rb") as f:
                data = f.read()
            if data:
                return data
        except OSError:
            pass
    return b""


def eld_report(root="/proc/asound"):
    """{card: (monitor_present, eld_valid)} from the HDMI sound cards."""
    out = {}
    for path in sorted(glob.glob(f"{root}/card*/eld#*")):
        try:
            with open(path) as f:
                text = f.read()
        except OSError:
            continue
        present = re.search(r"monitor_present\s+(\d)", text)
        valid = re.search(r"eld_valid\s+(\d)", text)
        card = path.split("/")[-2]
        out[card] = (bool(present and present.group(1) == "1"), bool(valid and valid.group(1) == "1"))
    return out


# ---------------------------------------------------------------- actions

def read_text(path):
    with open(path) as f:
        return f.read()


def write_text(path, text):
    with open(path, "w") as f:
        f.write(text)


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


def describe_tv(ports):
    msgs = {"yes": "says it takes HDMI sound",
            "no-audio": "says it does NOT take sound on this input",
            "dvi": "presents itself as a DVI monitor, so the Pi sends picture only"}
    for port in (0, 1):
        verdict = edid_audio(read_edid(port))
        if verdict:
            print(f"TV on HDMI {port} {msgs[verdict]}.")
            if verdict != "yes":
                print("  Fix: sudo pi-streamer-audio --force-edid && sudo reboot"
                      " (or try another HDMI input on the TV)")
    for card, (present, valid) in eld_report().items():
        print(f"Sound card {card}: TV present={'yes' if present else 'no'}, sound info valid={'yes' if valid else 'no'}")


def wait_for_sinks(ports, choice, wait):
    sinks, deadline, tried = None, time.time() + wait, False
    while True:
        sinks = get_sinks()
        if sinks is not None and pick_sink(sinks, ports, choice):
            return sinks
        if sinks is not None and not tried and wait:
            enable_hdmi_profiles()
            tried = True
            continue
        if time.time() >= deadline:
            return sinks
        time.sleep(1)


def run_test():
    """Play a voice on every PipeWire output, then on every raw ALSA card."""
    if os.geteuid() == 0:
        print("Run this as your normal user, without sudo, so it can reach your sound server.")
        return
    print("Listen to the TV (and anything plugged into the Pi). Each test says 'Front left, front right'.\n")
    sinks = get_sinks() or []
    for n, s in enumerate(sinks, 1):
        print(f"[{n}] {kind_of(s):10} {s['name']}")
        env = dict(os.environ, PULSE_SINK=s["name"])
        pactl("set-sink-mute", s["name"], "0")
        pactl("set-sink-volume", s["name"], "100%")
        try:
            subprocess.run(["speaker-test", "-D", "pulse", "-c", "2", "-t", "wav", "-l", "1"],
                           env=env, capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"    could not play: {e}")
    if not sinks:
        print("No PipeWire outputs (is PipeWire running? try a reboot). Trying the sound cards directly.")
    print("\nNow the sound cards directly, without PipeWire:")
    subprocess.run(["systemctl", "--user", "stop", "pipewire.socket", "pipewire-pulse.socket",
                    "pipewire", "pipewire-pulse", "wireplumber"], capture_output=True)
    try:
        cards = re.findall(r"^\s*\d+\s+\[(\S+)\s*\]", read_text("/proc/asound/cards"), re.M)
    except OSError:
        cards = []
    for card in cards:
        dev = f"hdmi:CARD={card},DEV=0" if "hdmi" in card.lower() else f"plughw:CARD={card},DEV=0"
        print(f"    {card:12} {dev}")
        try:
            r = subprocess.run(["speaker-test", "-D", dev, "-c", "2", "-t", "wav", "-l", "1"],
                               capture_output=True, text=True, timeout=15)
            if r.returncode:
                print("      failed: " + (r.stderr.strip().splitlines() or ["unknown error"])[-1])
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"      could not play: {e}")
    subprocess.run(["systemctl", "--user", "start", "pipewire.socket", "pipewire-pulse.socket",
                    "wireplumber"], capture_output=True)
    print("\nIf you heard one of the PipeWire tests, choose it with: sudo pi-streamer-audio --use <kind>")
    print("If you heard nothing on HDMI, run: pi-streamer-audio --status")
    print("Reboot afterwards (sudo reboot) so the menu gets its sound back.")


def need_root():
    if os.geteuid() != 0:
        print("This needs sudo.")
        sys.exit(1)


def cmdline_path():
    return "/boot/firmware/cmdline.txt" if os.path.exists("/boot/firmware/cmdline.txt") else "/boot/cmdline.txt"


def force_edid():
    need_root()
    ports = connected_ports() or [0]
    port = ports[0]
    edid = read_edid(port)
    if edid_audio(edid) is None:
        print(f"Could not read the TV's EDID on HDMI {port}. Is the TV on and connected?")
        return 1
    os.makedirs(EDID_DIR, exist_ok=True)
    name = EDID_FILE.format(port=port)
    with open(os.path.join(EDID_DIR, name), "wb") as f:
        f.write(patch_edid(edid))
    path = cmdline_path()
    line = read_text(path).strip()
    line = re.sub(r"\s*drm\.edid_firmware=\S+", "", line)
    line += f" drm.edid_firmware=HDMI-A-{port + 1}:edid/{name}"
    write_text(path, line + "\n")
    print(f"HDMI {port} will now always offer sound. Reboot to apply: sudo reboot")
    print("Undo with: sudo pi-streamer-audio --unforce-edid")
    return 0


def unforce_edid():
    need_root()
    path = cmdline_path()
    line = re.sub(r"\s*drm\.edid_firmware=\S+", "", read_text(path).strip())
    write_text(path, line + "\n")
    for f in glob.glob(os.path.join(EDID_DIR, "pi-streamer-hdmi*.bin")):
        os.remove(f)
    print("Removed the forced EDID. Reboot to apply: sudo reboot")
    return 0


def use(choice):
    need_root()
    if choice not in CHOICES:
        print(f"Pick one of: {', '.join(CHOICES)}")
        return 1
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    with open(CONF, "w") as f:
        f.write("# Where Pi Streamer sends sound: auto, hdmi0, hdmi1, headphones or usb\n")
        f.write(f"output={choice}\n")
    print(f"Sound output set to {choice}. It applies the next time the menu starts,"
          " or now if you run pi-streamer-audio as your normal user.")
    return 0


def main(argv):
    if "--force-edid" in argv:
        return force_edid()
    if "--unforce-edid" in argv:
        return unforce_edid()
    if "--use" in argv:
        i = argv.index("--use")
        return use(argv[i + 1] if i + 1 < len(argv) else "")
    if "--test" in argv:
        run_test()
        return 0

    status_only = "--status" in argv
    choice = read_choice()
    ports = connected_ports()
    print(f"TV detected on: {', '.join(f'HDMI {p}' for p in ports) or 'no HDMI port'}; output setting: {choice}")
    if status_only:
        describe_tv(ports)

    sinks = wait_for_sinks(ports, choice, 0 if status_only else WAIT_SECONDS)
    if sinks is None:
        print("No sound server answering (pactl failed). Is PipeWire installed? Re-run sudo ./install.sh, then reboot.")
        return 1
    sink = pick_sink(sinks, ports, choice)
    if not sink:
        names = ", ".join(f"{kind_of(s)} ({s['name']})" for s in sinks) or "none"
        print(f"No {'HDMI' if choice == 'auto' else choice} sound output found. Outputs: {names}.")
        if choice == "auto":
            print("The TV may not be offering sound to the Pi: run pi-streamer-audio --status")
        return 1

    where = kind_of(sink)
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
