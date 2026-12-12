"""Virtual keyboard and mouse (uinput) that the remotes type and click with.

Chromium sees these like a USB keyboard and mouse plugged into the Pi.
"""
import subprocess
import threading

GO_HOME = "GO_HOME"  # special action: restart the kiosk, which reopens the menu

# Characters a US keyboard types, as (key, needs shift).
_SHIFTED = {
    "!": "KEY_1", "@": "KEY_2", "#": "KEY_3", "$": "KEY_4", "%": "KEY_5",
    "^": "KEY_6", "&": "KEY_7", "*": "KEY_8", "(": "KEY_9", ")": "KEY_0",
    "_": "KEY_MINUS", "+": "KEY_EQUAL", "{": "KEY_LEFTBRACE", "}": "KEY_RIGHTBRACE",
    "|": "KEY_BACKSLASH", ":": "KEY_SEMICOLON", '"': "KEY_APOSTROPHE",
    "<": "KEY_COMMA", ">": "KEY_DOT", "?": "KEY_SLASH", "~": "KEY_GRAVE",
}
_PLAIN = {
    " ": "KEY_SPACE", "-": "KEY_MINUS", "=": "KEY_EQUAL", "[": "KEY_LEFTBRACE",
    "]": "KEY_RIGHTBRACE", "\\": "KEY_BACKSLASH", ";": "KEY_SEMICOLON",
    "'": "KEY_APOSTROPHE", ",": "KEY_COMMA", ".": "KEY_DOT", "/": "KEY_SLASH",
    "`": "KEY_GRAVE", "\n": "KEY_ENTER", "\t": "KEY_TAB",
}


def keys_for_char(ch):
    """The key chord that types ch on a US layout, or None if it can't be typed."""
    if "a" <= ch <= "z":
        return [f"KEY_{ch.upper()}"]
    if "A" <= ch <= "Z":
        return ["KEY_LEFTSHIFT", f"KEY_{ch}"]
    if "0" <= ch <= "9":
        return [f"KEY_{ch}"]
    if ch in _PLAIN:
        return [_PLAIN[ch]]
    if ch in _SHIFTED:
        return ["KEY_LEFTSHIFT", _SHIFTED[ch]]
    return None


def go_home():
    # The kiosk loop in ~/.bash_profile restarts Chromium on the menu page.
    subprocess.run(["pkill", "-f", "pi-streamer-chromium"], check=False)


class VirtualInput:
    def __init__(self, evdev):
        e = evdev.ecodes
        self.e = e
        keys = sorted({v for k, v in e.ecodes.items()
                       if k.startswith("KEY_") and 0 < v < e.KEY_MAX and not k.startswith("KEY_MAX")})
        self.kbd = evdev.UInput({e.EV_KEY: keys}, name="pi-streamer-remote")
        self.mouse = evdev.UInput(
            {e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
             e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL]},
            name="pi-streamer-remote-mouse",
        )
        self.lock = threading.Lock()

    def do(self, action):
        """Run a key action: GO_HOME or a list of key names pressed together."""
        if action == GO_HOME:
            go_home()
        elif action:
            self.tap(action)

    def tap(self, chord):
        e = self.e
        codes = [e.ecodes[k] for k in chord]
        with self.lock:
            for c in codes:
                self.kbd.write(e.EV_KEY, c, 1)
            self.kbd.syn()
            for c in reversed(codes):
                self.kbd.write(e.EV_KEY, c, 0)
            self.kbd.syn()

    def type_text(self, text):
        """Types text; returns how many characters could not be typed."""
        skipped = 0
        for ch in text:
            chord = keys_for_char(ch)
            if chord is None:
                skipped += 1
            else:
                self.tap(chord)
        return skipped

    def move(self, dx, dy):
        e = self.e
        with self.lock:
            if dx:
                self.mouse.write(e.EV_REL, e.REL_X, int(dx))
            if dy:
                self.mouse.write(e.EV_REL, e.REL_Y, int(dy))
            self.mouse.syn()

    def click(self, button="left"):
        e = self.e
        code = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}[button]
        with self.lock:
            self.mouse.write(e.EV_KEY, code, 1)
            self.mouse.syn()
            self.mouse.write(e.EV_KEY, code, 0)
            self.mouse.syn()

    def scroll(self, clicks):
        """Mouse wheel: positive scrolls down the page, negative up."""
        e = self.e
        with self.lock:
            self.mouse.write(e.EV_REL, e.REL_WHEEL, -int(clicks))
            self.mouse.syn()
