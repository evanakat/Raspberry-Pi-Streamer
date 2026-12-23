"""Phone remote: a web page on the Pi that works like a TV remote and touchpad.

Open http://<pi-address>:8080 on a phone on the same Wi-Fi. Buttons send
keys to the kiosk, the touchpad moves the mouse, and the text box types
(handy for signing in to ESPN without a keyboard).

Only answers devices on the local network, and only requests carrying the
X-Pi-Remote header, which other websites can't add without the Pi's say-so.
"""
import ipaddress
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import adblock
import audio
import links
import popups
from vinput import GO_HOME

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web-remote.html")
MAX_BODY = 4096
MAX_TEXT = 200

BUTTONS = {
    "up": ["KEY_UP"],
    "down": ["KEY_DOWN"],
    "left": ["KEY_LEFT"],
    "right": ["KEY_RIGHT"],
    "ok": ["KEY_ENTER"],
    "back": ["KEY_LEFTALT", "KEY_LEFT"],
    "home": GO_HOME,
    "playpause": ["KEY_PLAYPAUSE"],
    "space": ["KEY_SPACE"],
    "esc": ["KEY_ESC"],
    "tab": ["KEY_TAB"],
    "shifttab": ["KEY_LEFTSHIFT", "KEY_TAB"],
    "backspace": ["KEY_BACKSPACE"],
    "enter": ["KEY_ENTER"],
    "pageup": ["KEY_PAGEUP"],
    "pagedown": ["KEY_PAGEDOWN"],
    "reload": ["KEY_F5"],
    "close": ["KEY_LEFTCTRL", "KEY_W"],  # fallback only: run_command closes pop-ups through the browser
    "fullscreen": ["KEY_F"],  # most web video players, ESPN's included, toggle full screen on F
}


def clamp(value, low, high):
    return max(low, min(high, int(value)))


def parse_command(obj):
    """Check one request from the page. Returns (kind, argument) or raises ValueError.

    {"button": "ok"}          -> ("button", "ok")
    {"move": [dx, dy]}        -> ("move", (dx, dy))   mouse, clamped to +-400
    {"click": "left"}         -> ("click", "left")
    {"scroll": n}             -> ("scroll", n)        wheel clicks, +down, clamped to +-15
    {"volume": "up" | "down" | "mute"}
                              -> ("volume", "up")     change the TV sound's volume
    {"text": "hello"}         -> ("text", "hello")    up to 200 characters
    {"link": {"url": u, "save": true, "name": n}}
                              -> ("link", {...})      open a link on the TV; save it as a menu tile if asked
    {"forget": "name"}        -> ("forget", "name")   take a saved link out of the menu
    {"window": "id"}          -> ("window", "id")     close one open window (from GET /windows)
    {"adblock": {"action": "on" | "off" | "allow" | "unallow" | "popups", "site": s}}
                              -> ("adblock", {...})   turn the ad blocker on/off, or leave a site alone
    """
    if not isinstance(obj, dict) or len(obj) != 1:
        raise ValueError("send exactly one command")
    kind, arg = next(iter(obj.items()))
    if kind == "button":
        if arg not in BUTTONS:
            raise ValueError(f"unknown button {arg!r}")
        return kind, arg
    if kind == "move":
        if not (isinstance(arg, list) and len(arg) == 2 and all(isinstance(v, (int, float)) for v in arg)):
            raise ValueError("move needs [dx, dy]")
        return kind, (clamp(arg[0], -400, 400), clamp(arg[1], -400, 400))
    if kind == "click":
        if arg not in ("left", "right"):
            raise ValueError("click needs left or right")
        return kind, arg
    if kind == "scroll":
        if not isinstance(arg, (int, float)):
            raise ValueError("scroll needs a number")
        return kind, clamp(arg, -15, 15)
    if kind == "volume":
        if arg not in ("up", "down", "mute"):
            raise ValueError("volume needs up, down or mute")
        return kind, arg
    if kind == "text":
        if not isinstance(arg, str) or len(arg) > MAX_TEXT:
            raise ValueError(f"text must be at most {MAX_TEXT} characters")
        return kind, arg
    if kind == "link":
        if not isinstance(arg, dict) or not set(arg) <= {"url", "name", "save", "open"}:
            raise ValueError("link needs url, and optionally name, save and open")
        try:
            url = links.normalize_url(arg.get("url"))
        except links.LinkError as err:
            raise ValueError(str(err)) from err
        name = arg.get("name") or ""
        if not isinstance(name, str) or len(name) > links.MAX_NAME:
            raise ValueError(f"name must be at most {links.MAX_NAME} characters")
        save, opening = arg.get("save", False), arg.get("open", True)
        if not isinstance(save, bool) or not isinstance(opening, bool) or not (save or opening):
            raise ValueError("link needs save and/or open")
        return kind, {"url": url, "name": name, "save": save, "open": opening}
    if kind == "forget":
        if not isinstance(arg, str) or not arg.strip() or len(arg) > links.MAX_NAME:
            raise ValueError("forget needs a link name")
        return kind, arg
    if kind == "window":
        if not isinstance(arg, str) or not popups._ID.match(arg):
            raise ValueError("window needs a window id")
        return kind, arg
    if kind == "adblock":
        if not isinstance(arg, dict) or not set(arg) <= {"action", "site"}:
            raise ValueError("adblock needs action, and site for allow/unallow")
        action = arg.get("action")
        if action in ("on", "off"):
            return kind, {"action": action, "site": None}
        if action == "popups":
            if arg.get("site") not in ("on", "off"):
                raise ValueError("popups needs site on or off")
            return kind, {"action": action, "site": arg["site"]}
        if action in ("allow", "unallow"):
            try:
                return kind, {"action": action, "site": adblock.clean_site(arg.get("site"))}
            except adblock.AdblockError as err:
                raise ValueError(str(err)) from err
        raise ValueError("adblock action must be on, off, allow, unallow or popups")
    raise ValueError(f"unknown command {kind!r}")


def close_popup(out, guard=None):
    """Close the newest pop-up window through the browser itself, which works
    whatever has the keyboard focus. With no pop-up window open, press Esc,
    which closes many in-page ad overlays and leaves full screen."""
    guard = guard or popups.GUARD
    try:
        closed = guard.close_popup()
    except popups.BrowserUnavailable:
        out.do(BUTTONS["close"])  # browser started without DevTools: fall back to Ctrl+W
        return {"closed": "window in front"}
    if closed:
        return {"closed": closed["title"] or closed["url"], "windows": guard.popups()}
    out.do(["KEY_ESC"])
    return {"closed": None, "windows": []}


def run_command(out, kind, arg):
    if kind == "button" and arg == "close":
        return close_popup(out)
    if kind == "window":
        popups.close(arg)
        return {"windows": popups.GUARD.popups()}
    if kind == "button":
        out.do(BUTTONS[arg])
    elif kind == "move":
        out.move(*arg)
    elif kind == "click":
        out.click(arg)
    elif kind == "scroll":
        out.scroll(arg)
    elif kind == "volume":
        return audio.change_volume(arg)
    elif kind == "text":
        return {"skipped": out.type_text(arg)}
    elif kind == "link":
        return use_link(arg)
    elif kind == "forget":
        links.remove_link(arg)
        return {"links": links.list_links()}
    elif kind == "adblock":
        adblock.change(arg["action"], arg["site"])
        return {"adblock": adblock.status()}
    return {}


def use_link(arg, links_mod=links):
    result = {}
    if arg["save"]:
        entry, how = links_mod.add_link(arg["name"], arg["url"])
        result["saved"] = how
        result["name"] = entry["name"]
        result["links"] = links_mod.list_links()
    if arg["open"]:
        result["opened"] = links_mod.open_link(arg["url"])
    return result


def is_local(address):
    """True for addresses on a home network (or this Pi itself)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


class Handler(BaseHTTPRequestHandler):
    server_version = "PiStreamerRemote/1"
    out = None  # set by serve()

    def log_message(self, fmt, *args):  # keep the journal quiet; errors still print
        pass

    def _reply(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self):
        if is_local(self.client_address[0]):
            return True
        self._reply(403, {"error": "only devices on the home network can use the remote"})
        return False

    def do_GET(self):
        if not self._allowed():
            return
        if self.path in ("/", "/index.html"):
            with open(PAGE, "rb") as f:
                self._reply(200, f.read(), "text/html; charset=utf-8")
        elif self.path == "/health":
            self._reply(200, {"ok": True})
        elif self.path == "/links":
            self._reply(200, {"links": links.list_links()})
        elif self.path == "/volume":
            try:
                self._reply(200, audio.volume_status())
            except audio.AudioError as err:
                self._reply(200, {"volume": None, "note": str(err)})
        elif self.path == "/windows":
            try:
                self._reply(200, {"windows": popups.GUARD.popups()})
            except popups.BrowserUnavailable as err:
                self._reply(200, {"windows": [], "note": str(err)})
        elif self.path == "/adblock":
            try:
                self._reply(200, {"adblock": adblock.status()})
            except adblock.AdblockError as err:
                self._reply(500, {"error": str(err)})
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self):
        if not self._allowed():
            return
        if self.path != "/api":
            self._reply(404, {"error": "not found"})
            return
        if self.headers.get("X-Pi-Remote") != "1":
            self._reply(403, {"error": "missing X-Pi-Remote header"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY:
                raise ValueError("bad request size")
            kind, arg = parse_command(json.loads(self.rfile.read(length)))
        except (ValueError, json.JSONDecodeError) as err:
            self._reply(400, {"error": str(err)})
            return
        try:
            result = run_command(self.out, kind, arg)
        except (links.LinkError, adblock.AdblockError, audio.AudioError, popups.BrowserUnavailable) as err:
            self._reply(400, {"error": str(err)})
            return
        except OSError as err:
            self._reply(500, {"error": f"could not send input: {err}"})
            return
        self._reply(200, {"ok": True, **(result or {})})


def serve(out, port=8080):
    handler = type("BoundHandler", (Handler,), {"out": out})
    server = ThreadingHTTPServer(("0.0.0.0", port), handler)
    server.daemon_threads = True
    print(f"pi-streamer-remote: phone remote on port {port}", flush=True)
    server.serve_forever()
