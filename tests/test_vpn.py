import os
import socket
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import vpn  # noqa: E402

WG = """[Interface]
PrivateKey = abc=
Address = 10.64.1.2/32
DNS = 10.64.0.1

[Peer]
PublicKey = def=
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = us-dal-wg-001.example.net:51820
"""

OVPN = """client
dev tun
proto udp
port 1198
remote us-texas.example.com
remote 203.0.113.9 443 tcp-client  # backup
;remote commented.example.com 1194
auth-user-pass
"""


class FakeRun:
    """Stands in for subprocess.run and records each command."""

    def __init__(self, fail=None, active=False):
        self.calls = []
        self.fail = fail or ()
        self.active = active

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        text = " ".join(cmd)
        if any(f in text for f in self.fail):
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")
        out = ""
        if cmd[:1] == ["nmcli"] and "show" in cmd:
            out = "Wired connection 1\n" + ("pi-streamer-vpn\n" if self.active else "")
        return SimpleNamespace(returncode=0, stdout=out, stderr="")


def fake_lookup(host, port, proto=0):
    return [(socket.AF_INET, socket.SOCK_DGRAM, proto, "", ("198.51.100.7", port))]


class ParseTest(unittest.TestCase):
    def test_label(self):
        self.assertEqual(vpn.label("new-york"), "New York")
        self.assertEqual(vpn.label("texas_2"), "Texas 2")

    def test_wireguard_endpoint(self):
        self.assertEqual(vpn.wireguard_endpoints(WG), [("us-dal-wg-001.example.net", 51820, "udp")])
        self.assertEqual(vpn.wireguard_endpoints("Endpoint = [2001:db8::1]:51820"),
                         [("2001:db8::1", 51820, "udp")])
        with self.assertRaises(vpn.VpnError):
            vpn.wireguard_endpoints("[Interface]\n")

    def test_openvpn_endpoints(self):
        self.assertEqual(vpn.openvpn_endpoints(OVPN), [
            ("us-texas.example.com", 1198, "udp"),
            ("203.0.113.9", 443, "tcp"),
        ])
        with self.assertRaises(vpn.VpnError):
            vpn.openvpn_endpoints("client\n")

    def test_resolve(self):
        got = vpn.resolve([("host.example", 51820, "udp"), ("203.0.113.9", 443, "tcp")], getaddrinfo=fake_lookup)
        self.assertEqual(got, [("198.51.100.7", 51820, "udp"), ("203.0.113.9", 443, "tcp")])

    def test_resolve_failure_is_friendly(self):
        def broken(*a, **k):
            raise socket.gaierror("no DNS")
        with self.assertRaises(vpn.VpnError):
            vpn.resolve([("host.example", 1, "udp")], getaddrinfo=broken)


class ChoicesTest(unittest.TestCase):
    def test_list_choices(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ["texas.conf", "New-York.ovpn", "README.txt", "openvpn-auth.txt",
                         "bad name.conf", "texas.ovpn"]:
                open(os.path.join(d, name), "w").close()
            got = [(c["name"], c["label"], c["kind"]) for c in vpn.list_choices(d)]
            self.assertEqual(got, [("new-york", "New York", "openvpn"), ("texas", "Texas", "wireguard")])
            self.assertEqual(vpn.find_choice("TEXAS", d)["kind"], "wireguard")
            with self.assertRaises(vpn.VpnError):
                vpn.find_choice("ohio", d)

    def test_missing_dir(self):
        self.assertEqual(vpn.list_choices("/nonexistent/pi-streamer"), [])


class KillSwitchTest(unittest.TestCase):
    def test_rules(self):
        rules = vpn.killswitch_rules([("198.51.100.7", 51820, "udp"), ("2001:db8::1", 443, "tcp")], ["psvpn"])
        self.assertIn("policy drop;", rules)
        self.assertIn('oifname "psvpn" accept', rules)
        self.assertIn("192.168.0.0/16", rules)
        self.assertIn("ip daddr 198.51.100.7 udp dport 51820 accept", rules)
        self.assertIn("ip6 daddr 2001:db8::1 tcp dport 443 accept", rules)
        # Replacing the table is atomic: create, delete, recreate in one script.
        self.assertTrue(rules.startswith("table inet pi_streamer_vpn\ndelete table inet pi_streamer_vpn\n"))


class UseTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        with open(os.path.join(d, "texas.conf"), "w") as f:
            f.write(WG)
        with open(os.path.join(d, "ohio.ovpn"), "w") as f:
            f.write(OVPN)
        self.old = (vpn.VPN_DIR, vpn.STATE_FILE, vpn.SETTINGS_FILE, vpn.resolve)
        vpn.VPN_DIR = d
        vpn.STATE_FILE = os.path.join(d, "state", "current")
        vpn.SETTINGS_FILE = os.path.join(d, "vpn.env")
        orig = self.old[3]
        vpn.resolve = lambda eps: orig(eps, getaddrinfo=fake_lookup)
        self.tmp = os.path.join(d, "run")
        self._orig_import = vpn.import_connection
        vpn.import_connection = lambda choice, run: self._orig_import(choice, run=run, tmp_dir=self.tmp)

    def tearDown(self):
        vpn.VPN_DIR, vpn.STATE_FILE, vpn.SETTINGS_FILE, vpn.resolve = self.old
        vpn.import_connection = self._orig_import
        self.dir.cleanup()

    def test_use_wireguard(self):
        run = FakeRun()
        choice = vpn.use("texas", run=run)
        self.assertEqual(choice["label"], "Texas")
        cmds = [" ".join(c) for c in run.calls]
        nft = next(i for i, c in enumerate(cmds) if c.startswith("nft -f"))
        imp = next(i for i, c in enumerate(cmds) if "connection import type wireguard" in c)
        up = next(i for i, c in enumerate(cmds) if "connection up pi-streamer-vpn" in c)
        self.assertLess(nft, imp)   # kill switch goes on before the tunnel
        self.assertLess(imp, up)
        self.assertTrue(any("connection.id pi-streamer-vpn" in c for c in cmds))
        self.assertEqual(vpn.saved_choice(), "texas")
        self.assertEqual(os.listdir(self.tmp), [])   # temp copy of the key is gone

    def test_kill_switch_can_be_turned_off(self):
        with open(vpn.SETTINGS_FILE, "w") as f:
            f.write("KILL_SWITCH=off\n")
        run = FakeRun()
        vpn.use("texas", run=run)
        self.assertFalse(any(c[:2] == ["nft", "-f"] for c in run.calls))

    def test_openvpn_needs_auth(self):
        with self.assertRaises(vpn.VpnError) as ctx:
            vpn.use("ohio", run=FakeRun())
        self.assertIn("openvpn-auth.txt", str(ctx.exception))
        self.assertIsNone(vpn.saved_choice())

    def test_openvpn_with_auth(self):
        with open(os.path.join(vpn.VPN_DIR, "openvpn-auth.txt"), "w") as f:
            f.write("user123\npass456\n")
        run = FakeRun()
        vpn.use("ohio", run=run)
        cmds = [" ".join(c) for c in run.calls]
        self.assertTrue(any("+vpn.data username=user123" in c for c in cmds))
        self.assertTrue(any("vpn.secrets password=pass456" in c for c in cmds))

    def test_failed_connect_goes_home(self):
        run = FakeRun(fail=["connection up"])
        with self.assertRaises(vpn.VpnError):
            vpn.use("texas", run=run)
        cmds = [" ".join(c) for c in run.calls]
        self.assertIn("nft delete table inet pi_streamer_vpn", cmds)
        self.assertIsNone(vpn.saved_choice())

    def test_restore_keeps_choice_on_failure(self):
        vpn.save_choice("texas")
        with self.assertRaises(vpn.VpnError):
            vpn.restore(run=FakeRun(fail=["connection up"]))
        self.assertEqual(vpn.saved_choice(), "texas")

    def test_off(self):
        vpn.save_choice("texas")
        run = FakeRun(active=True)
        vpn.off(run=run)
        cmds = [" ".join(c) for c in run.calls]
        self.assertIn("nmcli connection delete pi-streamer-vpn", cmds)
        self.assertIn("nft delete table inet pi_streamer_vpn", cmds)
        self.assertIsNone(vpn.saved_choice())


class ProtonChoiceTest(UseTest):
    REGIONS = [{"name": "texas", "label": "Texas",
                "servers": [{"name": "US-TX#1", "ip": "198.51.100.10", "pubkey": "K1=", "load": 10}]},
               {"name": "montana", "label": "Montana",
                "servers": [{"name": "US-MT#1", "ip": "198.51.100.40", "pubkey": "K2=", "load": 20}]}]

    def setUp(self):
        super().setUp()
        import json
        self.old_cache, self.old_build = vpn.protonvpn.CACHE_FILE, vpn.protonvpn.build_config
        vpn.protonvpn.CACHE_FILE = os.path.join(self.dir.name, "proton.json")
        with open(vpn.protonvpn.CACHE_FILE, "w") as f:
            json.dump({"fetched": 9e18, "regions": self.REGIONS}, f)
        vpn.protonvpn._write_private(vpn.protonvpn.session_path(vpn.VPN_DIR), "{}")
        self.built = []

        def build(region, vpn_dir, run):
            self.built.append(region["name"])
            return WG.replace("us-dal-wg-001.example.net:51820", region["servers"][0]["ip"] + ":1337")
        vpn.protonvpn.build_config = build

    def tearDown(self):
        vpn.protonvpn.CACHE_FILE, vpn.protonvpn.build_config = self.old_cache, self.old_build
        super().tearDown()

    def test_proton_places_listed_files_win(self):
        got = [(c["name"], c["kind"]) for c in vpn.list_choices()]
        self.assertEqual(got, [("montana", "proton"), ("ohio", "openvpn"), ("texas", "wireguard")])

    def test_use_proton_place(self):
        run = FakeRun()
        choice = vpn.use("montana", run=run)
        self.assertEqual((choice["kind"], self.built), ("proton", ["montana"]))
        cmds = [" ".join(c) for c in run.calls]
        self.assertTrue(any("connection import type wireguard" in c for c in cmds))
        nft = next(c for c in run.calls if c[:2] == ["nft", "-f"])
        self.assertIsNotNone(nft)
        self.assertEqual(vpn.saved_choice(), "montana")

    def test_proton_failure_forgets(self):
        def broken(region, vpn_dir, run):
            raise vpn.protonvpn.ProtonError("not signed in to Proton")
        vpn.protonvpn.build_config = broken
        with self.assertRaises(vpn.VpnError):
            vpn.use("montana", run=FakeRun())
        self.assertIsNone(vpn.saved_choice())


if __name__ == "__main__":
    unittest.main()
