import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import adblock  # noqa: E402
import webremote  # noqa: E402


class CleanSiteTest(unittest.TestCase):
    def test_tidies(self):
        for text, want in [("espn.com", "espn.com"), ("https://www.ESPN.com/watch/", "espn.com"),
                           ("  tubitv.com  ", "tubitv.com"), ("http://a.b.example:8080/x", "a.b.example")]:
            with self.subTest(text=text):
                self.assertEqual(adblock.clean_site(text), want)

    def test_rejects(self):
        for bad in ["", "  ", None, "hello", "a..b", "bad host.com", "x" * 300]:
            with self.subTest(bad=bad), self.assertRaises(adblock.AdblockError):
                adblock.clean_site(bad)


class ChangeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.dir.name, "adblock.json")
        self.pol = [os.path.join(self.dir.name, "a"), os.path.join(self.dir.name, "b")]
        self.restarts = 0

    def tearDown(self):
        self.dir.cleanup()

    def restart(self):
        self.restarts += 1

    def change(self, action, site=None):
        return adblock.change(action, site, path=self.cfg, policy_dirs=self.pol, restart=self.restart)

    def policy(self, i=0):
        with open(os.path.join(self.pol[i], adblock.POLICY_NAME)) as f:
            return json.load(f)

    def test_default_is_on(self):
        self.change("apply")
        self.assertEqual(self.restarts, 0)
        self.assertFalse(os.path.exists(self.cfg))
        for i in (0, 1):
            ext = self.policy(i)["ExtensionSettings"][adblock.UBOL_ID]
            self.assertEqual(ext["installation_mode"], "force_installed")
            self.assertEqual(ext["update_url"], adblock.STORE_UPDATE_URL)
        managed = self.policy()["3rdparty"]["extensions"][adblock.UBOL_ID]
        self.assertTrue(managed["disableFirstRunPage"])
        self.assertEqual(managed["defaultFiltering"], "optimal")
        self.assertEqual(managed["noFiltering"], [])

    def test_off_removes_extension(self):
        self.change("off")
        self.assertEqual(self.restarts, 1)
        self.assertEqual(self.policy(), {"ExtensionSettings": {adblock.UBOL_ID: {"installation_mode": "removed"}}})
        self.assertFalse(adblock.status(self.cfg)["enabled"])
        self.change("on")
        self.assertTrue(adblock.status(self.cfg)["enabled"])

    def test_allow_and_unallow(self):
        self.change("allow", "https://www.espn.com/watch/")
        self.change("allow", "espn.com")  # no duplicate
        self.assertEqual(self.policy()["3rdparty"]["extensions"][adblock.UBOL_ID]["noFiltering"], ["espn.com"])
        self.change("unallow", "ESPN.com")
        self.assertEqual(adblock.status(self.cfg)["allow"], [])
        with self.assertRaises(adblock.AdblockError):
            self.change("unallow", "espn.com")

    def test_allow_kept_while_off(self):
        self.change("allow", "espn.com")
        self.change("off")
        self.change("on")
        self.assertEqual(self.policy()["3rdparty"]["extensions"][adblock.UBOL_ID]["noFiltering"], ["espn.com"])

    def test_level(self):
        self.change("level", "complete")
        self.assertEqual(self.policy()["3rdparty"]["extensions"][adblock.UBOL_ID]["defaultFiltering"], "complete")
        with self.assertRaises(adblock.AdblockError):
            self.change("level", "max")

    def test_bad_config_values_fall_back(self):
        with open(self.cfg, "w") as f:
            json.dump({"enabled": "yes", "level": "huge", "allow": ["espn.com", "not a site", 5]}, f)
        self.assertEqual(adblock.status(self.cfg), {"enabled": True, "level": "optimal", "allow": ["espn.com"],
                                                     "close_popups": True})

    def test_typo_in_config(self):
        with open(self.cfg, "w") as f:
            f.write("{oops")
        with self.assertRaises(adblock.AdblockError):
            self.change("on")

    def test_shipped_config_matches_defaults(self):
        path = os.path.join(os.path.dirname(__file__), "..", "config", "adblock.json")
        self.assertEqual(adblock.read_config(path), adblock.DEFAULTS)


class PhoneRemoteTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(webremote.parse_command({"adblock": {"action": "off"}}),
                         ("adblock", {"action": "off", "site": None}))
        self.assertEqual(webremote.parse_command({"adblock": {"action": "allow", "site": "www.espn.com"}}),
                         ("adblock", {"action": "allow", "site": "espn.com"}))
        for bad in [{"adblock": "off"}, {"adblock": {"action": "nuke"}}, {"adblock": {"action": "allow"}},
                    {"adblock": {"action": "on", "extra": 1}}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                webremote.parse_command(bad)


if __name__ == "__main__":
    unittest.main()


class ClosePopupTest(unittest.TestCase):
    def test_close_button_is_ctrl_w(self):
        self.assertEqual(webremote.BUTTONS["close"], ["KEY_LEFTCTRL", "KEY_W"])
        self.assertEqual(webremote.parse_command({"button": "close"}), ("button", "close"))

    def test_cli_presses_close_through_remote(self):
        import threading
        from http.server import ThreadingHTTPServer
        import closewin

        pressed = []

        class Out:
            def do(self, action):
                pressed.append(action)

        handler = type("H", (webremote.Handler,), {"out": Out()})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        import popups

        def no_browser():
            raise popups.BrowserUnavailable("not running")
        old = popups.GUARD.list_windows
        popups.GUARD.list_windows = no_browser
        self.addCleanup(setattr, popups.GUARD, "list_windows", old)
        # Without the browser's DevTools port, Close falls back to pressing Ctrl+W.
        self.assertEqual(closewin.press("close", port=server.server_address[1]),
                         {"ok": True, "closed": "window in front"})
        self.assertEqual(pressed, [["KEY_LEFTCTRL", "KEY_W"]])

    def test_port_from_env_file(self):
        import closewin
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write("WEB_REMOTE=on\nWEB_REMOTE_PORT=9090\n")
        self.addCleanup(os.unlink, f.name)
        old = os.environ.pop("WEB_REMOTE_PORT", None)
        try:
            self.assertEqual(closewin.remote_port(f.name), 9090)
            self.assertEqual(closewin.remote_port("/nonexistent"), 8080)
        finally:
            if old is not None:
                os.environ["WEB_REMOTE_PORT"] = old
