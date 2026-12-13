import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import vinput  # noqa: E402
import webremote  # noqa: E402


class FakeOut:
    def __init__(self):
        self.calls = []

    def do(self, action):
        self.calls.append(("do", action))

    def move(self, dx, dy):
        self.calls.append(("move", dx, dy))

    def click(self, button):
        self.calls.append(("click", button))

    def scroll(self, n):
        self.calls.append(("scroll", n))

    def type_text(self, text):
        self.calls.append(("text", text))
        return sum(vinput.keys_for_char(c) is None for c in text)


class ParseCommandTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(webremote.parse_command({"button": "ok"}), ("button", "ok"))
        self.assertEqual(webremote.parse_command({"move": [5, -3.6]}), ("move", (5, -3)))
        self.assertEqual(webremote.parse_command({"move": [9999, 0]}), ("move", (400, 0)))
        self.assertEqual(webremote.parse_command({"scroll": -50}), ("scroll", -15))
        self.assertEqual(webremote.parse_command({"click": "right"}), ("click", "right"))
        self.assertEqual(webremote.parse_command({"text": "hi"}), ("text", "hi"))

    def test_invalid(self):
        for bad in ({}, {"button": "selfdestruct"}, {"move": [1]}, {"click": "middle"},
                    {"text": "x" * 201}, {"scroll": "a"}, {"button": "ok", "click": "left"}, []):
            with self.assertRaises(ValueError, msg=bad):
                webremote.parse_command(bad)

    def test_home_button_goes_home(self):
        self.assertEqual(webremote.BUTTONS["home"], vinput.GO_HOME)


class TypingTest(unittest.TestCase):
    def test_us_layout(self):
        self.assertEqual(vinput.keys_for_char("a"), ["KEY_A"])
        self.assertEqual(vinput.keys_for_char("Q"), ["KEY_LEFTSHIFT", "KEY_Q"])
        self.assertEqual(vinput.keys_for_char("@"), ["KEY_LEFTSHIFT", "KEY_2"])
        self.assertEqual(vinput.keys_for_char("."), ["KEY_DOT"])
        self.assertIsNone(vinput.keys_for_char("é"))


class LocalAddressTest(unittest.TestCase):
    def test_home_network_only(self):
        for ok in ("192.168.1.20", "10.0.0.5", "172.16.3.4", "127.0.0.1", "169.254.1.1", "::ffff:192.168.1.9"):
            self.assertTrue(webremote.is_local(ok), ok)
        for bad in ("8.8.8.8", "1.2.3.4", "nonsense"):
            self.assertFalse(webremote.is_local(bad), bad)


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.out = FakeOut()
        handler = type("H", (webremote.Handler,), {"out": self.out})
        self.server = webremote.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, body, header=True):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json",
                                              **({"X-Pi-Remote": "1"} if header else {})})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def test_page_served(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/") as r:
            self.assertIn(b"Pi Streamer remote", r.read())

    def test_button(self):
        self.assertEqual(self.post({"button": "back"}), (200, {"ok": True}))
        self.assertEqual(self.out.calls, [("do", ["KEY_LEFTALT", "KEY_LEFT"])])

    def test_text_reports_skipped(self):
        self.assertEqual(self.post({"text": "café"}), (200, {"ok": True, "skipped": 1}))

    def test_header_required(self):
        code, _ = self.post({"button": "ok"}, header=False)
        self.assertEqual(code, 403)
        self.assertEqual(self.out.calls, [])

    def test_bad_command(self):
        code, body = self.post({"button": "nope"})
        self.assertEqual(code, 400)
        self.assertIn("unknown button", body["error"])


class FakeVpn:
    VpnError = webremote.vpn.VpnError

    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def use(self, name):
        self.calls.append(("use", name))
        if self.fail:
            raise self.VpnError("could not connect")

    def off(self):
        self.calls.append(("off",))

    def status(self, with_location=True):
        return {"current": None, "choices": []}


class VpnCommandTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(webremote.parse_command({"vpn": "texas"}), ("vpn", "texas"))
        self.assertEqual(webremote.parse_command({"vpn": "off"}), ("vpn", "off"))
        for bad in ["../etc/passwd", "Texas Two", "", 5, "-rf"]:
            with self.assertRaises(ValueError):
                webremote.parse_command({"vpn": bad})

    def test_switch_reloads_page(self):
        out, fake = FakeOut(), FakeVpn()
        result = webremote.switch_vpn(out, "new-york", vpn_mod=fake)
        self.assertEqual(fake.calls, [("use", "new-york")])
        self.assertEqual(out.calls, [("do", webremote.BUTTONS["reload"])])
        self.assertIn("vpn", result)
        webremote.switch_vpn(out, "off", vpn_mod=fake)
        self.assertEqual(fake.calls[-1], ("off",))

    def test_failure_does_not_reload(self):
        out, fake = FakeOut(), FakeVpn(fail=True)
        with self.assertRaises(webremote.vpn.VpnError):
            webremote.switch_vpn(out, "texas", vpn_mod=fake)
        self.assertEqual(out.calls, [])
        self.assertFalse(webremote.VPN_LOCK.locked())


if __name__ == "__main__":
    unittest.main()
