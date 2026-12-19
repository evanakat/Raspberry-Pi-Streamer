import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import adblock  # noqa: E402
import popups  # noqa: E402
import webremote  # noqa: E402


class FakeBrowser:
    """Stands in for Chromium's /json/list and /json/close."""

    def __init__(self, pages):
        self.pages = list(pages)  # newest first, like Chromium
        self.closed = []

    def list(self):
        return [dict(p) for p in self.pages]

    def close(self, pid):
        self.closed.append(pid)
        self.pages = [p for p in self.pages if p["id"] != pid]

    def open(self, pid, url):
        self.pages.insert(0, {"id": pid, "title": pid, "url": url})


def page(pid, url):
    return {"id": pid, "title": pid, "url": url}


class SiteTest(unittest.TestCase):
    def test_site(self):
        self.assertEqual(popups.site("https://www.espn.com/watch/"), "espn.com")
        self.assertEqual(popups.site("https://sp.auth.adobe.com/x"), "adobe.com")
        self.assertEqual(popups.site("https://www.bbc.co.uk/sport"), "bbc.co.uk")
        self.assertEqual(popups.site("file:///opt/pi-streamer/menu/index.html"), "")

    def test_allowed(self):
        self.assertTrue(popups.allowed("https://sp.auth.adobe.com/", ["adobe.com"]))
        self.assertFalse(popups.allowed("https://notadobe.com/", ["adobe.com"]))


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.b = FakeBrowser([page("main", "https://stream.example/live")])
        self.g = popups.Guard(self.b.list, self.b.close, log=lambda m: None)
        self.g.tick()

    def test_closes_other_site(self):
        self.b.open("ad", "https://ads.badsite.test/win")
        closed = self.g.tick(True, [])
        self.assertEqual([p["id"] for p in closed], ["ad"])
        self.assertEqual(self.b.closed, ["ad"])

    def test_keeps_same_site_and_allowed(self):
        self.b.open("same", "https://player.stream.example/x")
        self.b.open("signin", "https://sp.auth.adobe.com/login")
        self.g.tick(True, ["adobe.com"])
        self.assertEqual(self.b.closed, [])
        # A kept sign-in window that moves on to the provider's site stays open.
        self.b.pages[0]["url"] = "https://login.provider.test/"
        self.g.tick(True, ["adobe.com"])
        self.assertEqual(self.b.closed, [])

    def test_blank_window_waits_then_closes(self):
        self.b.open("blank", "about:blank")
        for _ in range(popups.BLANK_CHECKS - 1):
            self.g.tick(True, [])
        self.assertEqual(self.b.closed, [])
        self.g.tick(True, [])
        self.assertEqual(self.b.closed, ["blank"])

    def test_blank_window_judged_on_real_address(self):
        self.b.open("w", "about:blank")
        self.g.tick(True, [])
        self.b.pages[0]["url"] = "https://stream.example/other"
        self.g.tick(True, [])
        self.assertEqual(self.b.closed, [])

    def test_off_leaves_windows(self):
        self.b.open("ad", "https://ads.badsite.test/")
        self.g.tick(False, [])
        self.g.tick(True, [])  # judged once; turning it back on doesn't close it
        self.assertEqual(self.b.closed, [])

    def test_main_closed_then_new_main(self):
        self.b.pages = [page("menu", "file:///opt/pi-streamer/menu/index.html")]
        self.g.tick(True, [])
        self.assertEqual(self.g.main, "menu")

    def test_close_popup_and_list(self):
        self.assertIsNone(self.g.close_popup())
        self.b.open("p1", "https://stream.example/a")
        self.b.open("p2", "https://stream.example/b")
        self.assertEqual([p["id"] for p in self.g.popups()], ["p2", "p1"])
        self.assertEqual(self.g.close_popup()["id"], "p2")
        self.assertEqual([p["id"] for p in self.g.popups()], ["p1"])


class DevToolsHttpTest(unittest.TestCase):
    def test_list_and_close(self):
        seen = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                seen.append(self.path)
                body = b"Target is closing"
                if self.path == "/json/list":
                    body = json.dumps([
                        {"id": "A1", "type": "page", "title": "Ad", "url": "https://ad.test/"},
                        {"id": "B2", "type": "service_worker", "url": "https://x.test/sw.js"},
                        {"id": "C3", "type": "page", "title": "uBO", "url": "chrome-extension://abc/p.html"},
                    ]).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]
        self.assertEqual(popups.windows(port), [{"id": "A1", "title": "Ad", "url": "https://ad.test/"}])
        popups.close("A1", port)
        self.assertIn("/json/close/A1", seen)
        with self.assertRaises(ValueError):
            popups.close("../json/new", port)

    def test_unavailable(self):
        with self.assertRaises(popups.BrowserUnavailable):
            popups.windows(1)


class PhoneRemoteTest(unittest.TestCase):
    class Out:
        def __init__(self):
            self.done = []

        def do(self, action):
            self.done.append(action)

    def test_close_closes_popup(self):
        b = FakeBrowser([page("p", "https://stream.example/a"), page("main", "https://stream.example/")])
        g = popups.Guard(b.list, b.close, log=lambda m: None)
        g.tick()
        out = self.Out()
        result = webremote.close_popup(out, g)
        self.assertEqual(result["closed"], "p")
        self.assertEqual(b.closed, ["p"])
        self.assertEqual(out.done, [])

    def test_close_with_no_popup_presses_esc(self):
        b = FakeBrowser([page("main", "https://stream.example/")])
        g = popups.Guard(b.list, b.close, log=lambda m: None)
        out = self.Out()
        self.assertIsNone(webremote.close_popup(out, g)["closed"])
        self.assertEqual(out.done, [["KEY_ESC"]])

    def test_close_without_devtools_falls_back_to_ctrl_w(self):
        def down():
            raise popups.BrowserUnavailable("down")
        g = popups.Guard(down, lambda i: None, log=lambda m: None)
        out = self.Out()
        webremote.close_popup(out, g)
        self.assertEqual(out.done, [["KEY_LEFTCTRL", "KEY_W"]])

    def test_parse(self):
        self.assertEqual(webremote.parse_command({"window": "ABC123"}), ("window", "ABC123"))
        self.assertEqual(webremote.parse_command({"adblock": {"action": "popups", "site": "off"}}),
                         ("adblock", {"action": "popups", "site": "off"}))
        for bad in [{"window": "../x"}, {"window": 5}, {"adblock": {"action": "popups", "site": "maybe"}}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                webremote.parse_command(bad)


class SettingsTest(unittest.TestCase):
    def test_popup_settings(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "adblock.json")
            on, allow = adblock.popup_settings(cfg)
            self.assertTrue(on)
            self.assertIn("adobe.com", allow)
            adblock.change("allow", "tubitv.com", path=cfg, policy_dirs=[d], restart=None)
            adblock.change("popups", "off", path=cfg, policy_dirs=[d], restart=None)
            on, allow = adblock.popup_settings(cfg)
            self.assertFalse(on)
            self.assertIn("tubitv.com", allow)


if __name__ == "__main__":
    unittest.main()
