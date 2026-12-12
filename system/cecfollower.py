"""A small HDMI-CEC "follower" for the Pi's HDMI port (/dev/cec0).

The kernel answers the basic CEC questions a TV asks (who are you, what is
your name and address), but leaves the rest to a program. Without one, it
replies "not supported" to things many TVs ask before they will list a device
or send it remote buttons:

  Menu Request         -> "my menu is active, send me the remote's keys"
  Give Power Status    -> "I'm on"
  Request Active Source / Set Stream Path -> "I'm the input you're watching"

This module answers those, and also hands every remote button the TV sends
to a callback. remote.py uses that as a second way to get the buttons when
the kernel's own remote device (which needs the rc-cec keymap) is missing.

Talks to the kernel's CEC API with ioctl()s; no libcec or cec-client needed.
"""
import fcntl
import os
import struct
import time

# ioctl numbers from <linux/cec.h> (same on 32- and 64-bit ARM and x86).
CEC_ADAP_G_PHYS_ADDR = 0x80026101
CEC_ADAP_G_LOG_ADDRS = 0x805C6103
CEC_TRANSMIT = 0xC0386105
CEC_RECEIVE = 0xC0386106
CEC_S_MODE = 0x40046109
CEC_MODE_INITIATOR = 0x01
CEC_MODE_FOLLOWER = 0x10

# struct cec_msg: tx_ts, rx_ts, len, timeout, sequence, flags, msg[16],
# reply, rx_status, tx_status, 4 counters; 55 bytes padded to 56.
MSG_FMT = "=QQIIII16s7B"
MSG_SIZE = 56

BROADCAST = 0xF
INVALID_PHYS = 0xFFFF

# Opcodes
FEATURE_ABORT = 0x00
DECK_STATUS = 0x1B
GIVE_DECK_STATUS = 0x1A
USER_CONTROL_PRESSED = 0x44
USER_CONTROL_RELEASED = 0x45
ROUTING_CHANGE = 0x80
ACTIVE_SOURCE = 0x82
REQUEST_ACTIVE_SOURCE = 0x85
SET_STREAM_PATH = 0x86
MENU_REQUEST = 0x8D
MENU_STATUS = 0x8E
GIVE_DEVICE_POWER_STATUS = 0x8F
REPORT_POWER_STATUS = 0x90

# CEC "UI command" codes the TV sends for remote buttons, named like the
# kernel's rc-cec keymap so remote.py can use one key table for both paths.
UI_KEYS = {
    0x00: "KEY_OK",          # Select
    0x01: "KEY_UP",
    0x02: "KEY_DOWN",
    0x03: "KEY_LEFT",
    0x04: "KEY_RIGHT",
    0x09: "KEY_ROOT_MENU",
    0x0A: "KEY_SETUP",
    0x0B: "KEY_MENU",        # Contents menu
    0x0C: "KEY_FAVORITES",
    0x0D: "KEY_BACK",        # "Exit" in CEC 1.4, "Back" in CEC 2.0
    0x10: "KEY_MEDIA_TOP_MENU",
    0x11: "KEY_CONTEXT_MENU",
    **{0x20 + n: f"KEY_NUMERIC_{n}" for n in range(10)},
    0x2B: "KEY_ENTER",
    0x2C: "KEY_CLEAR",
    0x30: "KEY_CHANNELUP",
    0x31: "KEY_CHANNELDOWN",
    0x35: "KEY_INFO",
    0x37: "KEY_PAGEUP",
    0x38: "KEY_PAGEDOWN",
    0x44: "KEY_PLAY",
    0x45: "KEY_STOP",
    0x46: "KEY_PAUSE",
    0x48: "KEY_REWIND",
    0x49: "KEY_FASTFORWARD",
    0x4B: "KEY_NEXT",
    0x4C: "KEY_PREVIOUS",
    0x60: "KEY_PLAY",
    0x61: "KEY_PLAYPAUSE",
    0x71: "KEY_BLUE",
    0x72: "KEY_RED",
    0x73: "KEY_GREEN",
    0x74: "KEY_YELLOW",
}


def key_name(code):
    return UI_KEYS.get(code, f"CEC_UI_0x{code:02x}")


def header(src, dst):
    return (src << 4) | dst


def handle_message(msg, me, phys, state):
    """Decide what to do with one received CEC message.

    msg: the message bytes. me: our logical address. phys: our physical
    address as a 16-bit number. state: dict kept between calls, with
    "active" (are we the input the TV shows) and "last_key".
    Returns (replies, keys): messages to send, and (key_name, value) pairs
    where value is 1 for a new press and 2 for a held-down repeat.
    """
    replies, keys = [], []
    if len(msg) < 2:
        return replies, keys  # a poll
    src, dst, op = msg[0] >> 4, msg[0] & 0xF, msg[1]
    to_me = dst == me
    phys_hi, phys_lo = phys >> 8, phys & 0xFF

    def announce():
        state["active"] = True
        replies.append(bytes([header(me, BROADCAST), ACTIVE_SOURCE, phys_hi, phys_lo]))

    if op == USER_CONTROL_PRESSED and len(msg) >= 3:
        code = msg[2]
        value = 2 if state.get("last_key") == code else 1
        state["last_key"] = code
        keys.append((key_name(code), value))
    elif op == USER_CONTROL_RELEASED:
        state["last_key"] = None
    elif op == MENU_REQUEST and to_me:
        replies.append(bytes([header(me, src), MENU_STATUS, 0x00]))  # activated
    elif op == GIVE_DEVICE_POWER_STATUS and to_me:
        replies.append(bytes([header(me, src), REPORT_POWER_STATUS, 0x00]))  # on
    elif op == GIVE_DECK_STATUS and to_me:
        replies.append(bytes([header(me, src), DECK_STATUS, 0x11]))  # playing
    elif op == REQUEST_ACTIVE_SOURCE and dst == BROADCAST:
        if state.get("active") and phys != INVALID_PHYS:
            announce()
    elif op == SET_STREAM_PATH and len(msg) >= 4:
        if (msg[2] << 8 | msg[3]) == phys and phys != INVALID_PHYS:
            announce()
        else:
            state["active"] = False
    elif op == ROUTING_CHANGE and len(msg) >= 6:
        if (msg[4] << 8 | msg[5]) == phys and phys != INVALID_PHYS:
            announce()
        else:
            state["active"] = False
    elif op == ACTIVE_SOURCE and len(msg) >= 4:
        if (msg[2] << 8 | msg[3]) != phys:
            state["active"] = False
    return replies, keys


def pack_msg(data, timeout=0):
    data = bytes(data)
    raw = struct.pack(MSG_FMT, 0, 0, len(data), timeout, 0, 0, data.ljust(16, b"\0"), 0, 0, 0, 0, 0, 0, 0)
    return bytearray(raw.ljust(MSG_SIZE, b"\0"))


def unpack_msg(buf):
    fields = struct.unpack(MSG_FMT, bytes(buf[: struct.calcsize(MSG_FMT)]))
    length = min(fields[2], 16)
    return fields[6][:length]


class Follower:
    """Listens on a CEC device and answers the TV. Blocking; run in a thread."""

    def __init__(self, path, on_key, log=print):
        self.path = path
        self.on_key = on_key
        self.log = log
        self.state = {"active": True, "last_key": None}  # cec-setup.sh made us active at boot

    def _phys(self, fd):
        buf = bytearray(2)
        fcntl.ioctl(fd, CEC_ADAP_G_PHYS_ADDR, buf)
        return struct.unpack("=H", bytes(buf))[0]

    def _me(self, fd):
        buf = bytearray(92)  # struct cec_log_addrs
        fcntl.ioctl(fd, CEC_ADAP_G_LOG_ADDRS, buf)
        num = buf[7]
        return buf[0] if num else None

    def _send(self, fd, data):
        try:
            fcntl.ioctl(fd, CEC_TRANSMIT, pack_msg(data))
        except OSError as err:
            self.log(f"pi-streamer-remote: CEC send failed ({data.hex()}): {err}")

    def serve_once(self):
        fd = os.open(self.path, os.O_RDWR)
        try:
            fcntl.ioctl(fd, CEC_S_MODE, struct.pack("=I", CEC_MODE_INITIATOR | CEC_MODE_FOLLOWER))
            self.log(f"pi-streamer-remote: answering the TV on {self.path}")
            while True:
                buf = pack_msg(b"", timeout=0)  # 0 = wait as long as it takes
                fcntl.ioctl(fd, CEC_RECEIVE, buf)
                msg = unpack_msg(buf)
                me = self._me(fd)
                if me is None:
                    continue  # not registered on CEC (TV off or unplugged)
                replies, keys = handle_message(msg, me, self._phys(fd), self.state)
                for name, value in keys:
                    self.on_key(name, value)
                for reply in replies:
                    self._send(fd, reply)
        finally:
            os.close(fd)

    def run_forever(self):
        warned = False
        while True:
            if not os.path.exists(self.path):
                if not warned:
                    self.log(f"pi-streamer-remote: {self.path} not found; is the TV on HDMI 0?")
                    warned = True
                time.sleep(5)
                continue
            try:
                self.serve_once()
            except OSError as err:
                self.log(f"pi-streamer-remote: CEC listener stopped: {err}; retrying")
                time.sleep(5)
