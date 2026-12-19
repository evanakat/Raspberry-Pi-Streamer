#!/usr/bin/env python3
"""Find and close pop-up windows in the TV's browser.

The kiosk starts Chromium with its DevTools port open on this Pi only
(127.0.0.1:9222). Through it the remote service can list the open windows
(tabs) and close one, which works whatever has the keyboard focus, unlike
pressing Ctrl+W.

The guard closes pop-ups by itself: when a new window opens on a different
site from the one you were watching, it is closed within a second or two.
Sites in the allow list (sign-in pages such as ESPN's TV provider sign-in,
plus any site you allowed in the ad blocker) are left open.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

PORT = int(os.environ.get("PI_STREAMER_DEVTOOLS_PORT", "9222"))
TIMEOUT = 2
# A new window that is still blank this many checks later is treated as a pop-up.
BLANK_CHECKS = 5
# Places where a second window is normal: ESPN's "sign in with TV provider"
# opens Adobe's sign-in page, which then goes on to the provider's own site.
DEFAULT_ALLOW = ["adobe.com", "espn.com", "go.com", "disney.com", "disneyplus.com"]
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Second-level names under which sites register (bbc.co.uk, abc.net.au).
_SLD = {"co", "com", "net", "org", "gov", "ac", "edu"}


class BrowserUnavailable(Exception):
    pass


def _get(path, port=PORT):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=TIMEOUT) as r:
            return r.read()
    except (urllib.error.URLError, OSError) as err:
        raise BrowserUnavailable(f"the TV's browser isn't answering ({err})") from err


def windows(port=PORT):
    """Open pages, as [{"id", "title", "url"}], in the order Chromium lists them."""
    try:
        targets = json.loads(_get("/json/list", port))
    except ValueError as err:
        raise BrowserUnavailable("the TV's browser sent something unexpected") from err
    out = []
    for t in targets if isinstance(targets, list) else []:
        url = str(t.get("url", ""))
        if t.get("type") != "page" or url.startswith(("devtools://", "chrome-extension://")):
            continue
        out.append({"id": str(t.get("id", "")), "title": str(t.get("title", ""))[:120], "url": url[:500]})
    return out


def close(window_id, port=PORT):
    if not isinstance(window_id, str) or not _ID.match(window_id):
        raise ValueError("bad window id")
    _get(f"/json/close/{window_id}", port)


def site(url):
    """The site a page belongs to: https://www.espn.com/watch -> espn.com."""
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in _SLD and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def is_blank(url):
    return url in ("", "about:blank") or url.startswith("about:blank#")


def allowed(url, allow):
    s = site(url)
    return any(s == a or s.endswith("." + a) for a in allow)


class Guard:
    """Remembers which window you were watching and closes new ones from other sites.

    Call tick() about once a second. Each new window is judged once, on the
    first real address it shows, so a sign-in window that moves on to other
    sites afterwards stays open.
    """

    def __init__(self, list_windows=windows, close_window=close, log=print):
        self.list_windows = list_windows
        self.close_window = close_window
        self.log = log
        self.main = None        # id of the window you're watching
        self.main_url = ""
        self.kept = set()       # windows judged and left open
        self.waiting = {}       # new blank window id -> checks so far

    def reset(self):
        self.main, self.main_url = None, ""
        self.kept.clear()
        self.waiting.clear()

    def tick(self, enabled=True, allow=()):
        pages = self.list_windows()
        ids = [p["id"] for p in pages]
        if not pages:
            self.reset()
            return []
        if self.main not in ids:
            # First look, or the main window was closed: whatever is open now is yours.
            if self.main is None or not (self.kept & set(ids)):
                self.reset()
                self.kept.update(ids)
                self.main = ids[-1]
            else:
                self.main = next(i for i in reversed(ids) if i in self.kept)
        by_id = {p["id"]: p for p in pages}
        self.main_url = by_id[self.main]["url"]
        self.kept &= set(ids)
        self.waiting = {i: n for i, n in self.waiting.items() if i in by_id}
        closed = []
        for p in pages:
            pid = p["id"]
            if pid == self.main or pid in self.kept:
                continue
            if not enabled:
                self.kept.add(pid)
                continue
            if is_blank(p["url"]):
                self.waiting[pid] = self.waiting.get(pid, 0) + 1
                if self.waiting[pid] < BLANK_CHECKS:
                    continue
            elif site(p["url"]) == site(self.main_url) or allowed(p["url"], allow):
                self.kept.add(pid)
                self.waiting.pop(pid, None)
                continue
            try:
                self.close_window(pid)
                closed.append(p)
                self.log(f"pi-streamer-remote: closed pop-up {p['url'][:100]}")
            except (BrowserUnavailable, ValueError):
                pass
            self.waiting.pop(pid, None)
        return closed

    def close_popup(self):
        """Close the newest window that isn't the one you're watching.

        Returns the closed window, or None when nothing but the main window is open.
        """
        pages = self.list_windows()
        if len(pages) < 2:
            return None
        main = self.main if self.main in {p["id"] for p in pages} else pages[-1]["id"]
        others = [p for p in pages if p["id"] != main]
        newest = others[0]  # Chromium lists the most recently opened first
        self.close_window(newest["id"])
        return newest

    def popups(self):
        """The open windows other than the main one, for the phone remote."""
        pages = self.list_windows()
        main = self.main if self.main in {p["id"] for p in pages} else (pages[-1]["id"] if pages else None)
        return [p for p in pages if p["id"] != main]

    def run_forever(self, settings, interval=1.0):
        """settings() -> (enabled, allow list); read each time so changes apply at once."""
        while True:
            try:
                enabled, allow = settings()
                self.tick(enabled, allow)
            except BrowserUnavailable:
                self.reset()  # browser restarting (Home) or not up yet
            except Exception as err:  # never let the guard take the remote service down
                self.log(f"pi-streamer-remote: pop-up guard: {err}")
            time.sleep(interval)


GUARD = Guard()
