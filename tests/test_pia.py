import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import pia  # noqa: E402
import vpn  # noqa: E402

SERVERLIST = json.dumps({"groups": {}, "regions": [
    {"id": "us_texas", "name": "US Texas", "country": "US", "geo": True, "offline": False,
     "servers": {"wg": [{"ip": "198.51.100.10", "cn": "texas401"}, {"ip": "198.51.100.11", "cn": "texas402"}]}},
    {"id": "us_washington_dc", "name": "US Washington DC", "country": "US", "geo": False,
     "servers": {"wg": [{"ip": "198.51.100.20", "cn": "washington420"}]}},
    {"id": "us_ohio", "name": "US Ohio", "country": "US", "offline": True,
     "servers": {"wg": [{"ip": "198.51.100.30", "cn": "ohio401"}]}},
    {"id": "us_nowg", "name": "US Kansas", "country": "US", "servers": {"ovpnudp": [{"ip": "1.2.3.4", "cn": "x"}]}},
    {"id": "uk", "name": "UK London", "country": "GB", "servers": {"wg": [{"ip": "203.0.113.1", "cn": "london"}]}},
]}) + "\nSIGNATURE-LINES\n"

ANSWER = {"status": "OK", "server_key": "SRVKEY=", "server_port": 1337, "peer_ip": "10.13.1.2",
          "dns_servers": ["10.0.0.243"]}


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(payloads):
    calls = []

    def opener(req, timeout=None):
        calls.append(req)
        item = payloads[req.full_url]
        if isinstance(item, Exception):
            raise item
        return FakeResp(item.encode())
    opener.calls = calls
    return opener


class ListTest(unittest.TestCase):
    def test_slug(self):
        self.assertEqual(pia.slug("US Texas"), "texas")
        self.assertEqual(pia.slug("US Washington DC"), "washington-dc")
        self.assertEqual(pia.slug("US New York"), "new-york")

    def test_us_regions(self):
        regions = pia.us_regions(pia.parse_serverlist(SERVERLIST))
        self.assertEqual([(r["name"], r["label"]) for r in regions],
                         [("texas", "Texas"), ("washington-dc", "Washington DC")])
        self.assertEqual(len(regions[0]["servers"]), 2)

    def test_bad_list(self):
        with self.assertRaises(pia.PiaError):
            pia.parse_serverlist("<html>login to wifi</html>")


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.old = pia.CACHE_FILE
        pia.CACHE_FILE = os.path.join(self.dir.name, "cache.json")

    def tearDown(self):
        pia.CACHE_FILE = self.old
        self.dir.cleanup()

    def test_downloads_then_uses_cache(self):
        op = opener_for({pia.SERVERLIST_URL: SERVERLIST})
        self.assertEqual(len(pia.regions(opener=op, now=lambda: 1000)), 2)
        self.assertEqual(len(pia.regions(opener=op, now=lambda: 2000)), 2)
        self.assertEqual(len(op.calls), 1)
        self.assertEqual(len(pia.cached_regions()), 2)

    def test_old_cache_used_when_offline(self):
        pia.regions(opener=opener_for({pia.SERVERLIST_URL: SERVERLIST}), now=lambda: 0)
        offline = opener_for({pia.SERVERLIST_URL: OSError("no internet")})
        self.assertEqual(len(pia.regions(refresh=True, opener=offline, now=lambda: 10 ** 9)), 2)

    def test_no_cache_and_offline(self):
        with self.assertRaises(pia.PiaError):
            pia.regions(opener=opener_for({pia.SERVERLIST_URL: OSError("no internet")}))


class LoginTest(unittest.TestCase):
    def test_token(self):
        op = opener_for({pia.TOKEN_URL: json.dumps({"token": "TOK"})})
        self.assertEqual(pia.get_token("p123", "pw", opener=op), "TOK")
        body = op.calls[0].data.decode()
        self.assertIn('name="username"\r\n\r\np123\r\n', body)
        self.assertIn('name="password"\r\n\r\npw\r\n', body)

    def test_bad_login(self):
        err = urllib.error.HTTPError(pia.TOKEN_URL, 401, "no", {}, None)
        with self.assertRaises(pia.PiaError) as ctx:
            pia.get_token("p123", "bad", opener=opener_for({pia.TOKEN_URL: err}))
        self.assertIn("username and password", str(ctx.exception))

    def test_save_and_read(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(pia.have_login(d))
            pia.save_login(d, "p123", "pw")
            self.assertEqual(pia.read_login(d), ("p123", "pw"))
            self.assertEqual(os.stat(pia.login_path(d)).st_mode & 0o777, 0o600)

    def test_pia_errors_are_vpn_errors(self):
        self.assertTrue(issubclass(pia.PiaError, vpn.VpnError))


class FakeConn:
    def __init__(self, answer):
        self.answer = answer
        self.path = None

    def request(self, method, path):
        self.path = path

    def getresponse(self):
        return io.BytesIO(json.dumps(self.answer).encode())

    def close(self):
        pass


class ConfigTest(unittest.TestCase):
    def test_ca_loads(self):
        pia.pia_ssl_context()   # PIA's certificate ships with the repo and parses

    def test_add_key(self):
        conn = FakeConn(ANSWER)
        got = pia.add_key({"ip": "198.51.100.10", "cn": "texas401"}, "TOK", "PUB+/=", connection=conn)
        self.assertEqual(got["peer_ip"], "10.13.1.2")
        self.assertIn("pt=TOK", conn.path)
        self.assertIn("pubkey=PUB%2B%2F%3D", conn.path)

    def test_add_key_refused(self):
        with self.assertRaises(pia.PiaError):
            pia.add_key({"ip": "1.1.1.1", "cn": "x"}, "TOK", "PUB", connection=FakeConn({"status": "ERROR"}))

    def test_build_config(self):
        with tempfile.TemporaryDirectory() as d:
            pia.save_login(d, "p123", "pw")
            region = pia.us_regions(pia.parse_serverlist(SERVERLIST))[0]

            def run(cmd, **kw):
                out = "PRIVKEY=\n" if cmd[1] == "genkey" else "PUBKEY=\n"
                return SimpleNamespace(returncode=0, stdout=out, stderr="")
            tries = []

            def add(server, token, pub):
                tries.append(server["cn"])
                if len(tries) == 1:
                    raise pia.PiaError("busy")
                return ANSWER
            text = pia.build_config(region, d, run=run,
                                    opener=opener_for({pia.TOKEN_URL: json.dumps({"token": "TOK"})}), add=add)
        self.assertEqual(len(tries), 2)   # first server failed, second worked
        self.assertIn("PrivateKey = PRIVKEY=", text)
        self.assertIn("DNS = 10.0.0.243", text)
        self.assertIn("PublicKey = SRVKEY=", text)
        self.assertRegex(text, r"Endpoint = 198\.51\.100\.1[01]:1337")
        self.assertEqual(vpn.wireguard_endpoints(text)[0][1], 1337)


if __name__ == "__main__":
    unittest.main()
