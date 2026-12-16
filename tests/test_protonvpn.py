import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import protonvpn  # noqa: E402
import vpn  # noqa: E402


def logical(name, state, tier=2, features=0, status=1, servers=None, city=None, load=30, country="US"):
    return {"Name": name, "ExitCountry": country, "State": state, "City": city or state, "Tier": tier,
            "Features": features, "Status": status, "Load": load,
            "Servers": servers if servers is not None else
            [{"EntryIP": "198.51.100.%d" % (len(name) + load), "X25519PublicKey": name + "=", "Status": 1}]}


LOGICALS = {"LogicalServers": [
    logical("US-TX#1", "Texas", load=50),
    logical("US-TX#2", "Texas", load=10),
    logical("US-NY#1", "New York"),
    logical("US-CA#9", "California", tier=0),
    logical("US-FL#1", "Florida", features=1),        # Secure Core: skipped
    logical("US-GA#1", "Georgia", status=0),           # offline: skipped
    logical("US-WA#1", "", city="Seattle"),            # no state: uses the city
    logical("US-IL#1", "Illinois", servers=[{"EntryIP": "1.2.3.4", "Status": 1}]),  # no key: skipped
    logical("CH#1", "Zurich", country="CH"),
]}


class FakeException(Exception):
    pass


class FakeExc:
    ProtonAPIError = type("ProtonAPIError", (FakeException,), {})
    ProtonAPIHumanVerificationNeeded = type("HV", (ProtonAPIError,), {})
    ProtonAPIAuthenticationNeeded = type("AuthNeeded", (ProtonAPIError,), {})
    ProtonAPINotReachable = type("NotReachable", (FakeException,), {})


class FakeSession:
    password = "right"
    twofa = None
    raise_on_auth = None

    def __init__(self, appversion, user_agent):
        self.appversion = appversion
        self.state = {}
        self.needs_twofa = False

    def authenticate(self, user, password):
        if self.raise_on_auth:
            raise self.raise_on_auth
        if password != self.password:
            return False
        self.state = {"UID": "uid-1", "AccountName": user}
        self.needs_twofa = self.twofa is not None
        return True

    def validate_2fa_code(self, code):
        return code == self.twofa

    def api_request(self, route, **kw):
        if route == "/vpn/v2":
            return {"VPN": {"PlanTitle": "VPN Plus", "MaxTier": 2}}
        raise AssertionError(route)

    def logout(self):
        pass

    def __getstate__(self):
        return self.state

    def __setstate__(self, state):
        self.state = state


LIB = (FakeSession, FakeExc)


class PlacesTest(unittest.TestCase):
    def test_grouped_by_state(self):
        places = protonvpn.us_places(LOGICALS, max_tier=2)
        self.assertEqual([(p["name"], p["label"]) for p in places],
                         [("california", "California"), ("new-york", "New York"),
                          ("seattle", "Seattle"), ("texas", "Texas")])
        texas = places[-1]
        self.assertEqual([s["name"] for s in texas["servers"]], ["US-TX#2", "US-TX#1"])  # least busy first
        self.assertEqual(texas["servers"][0]["pubkey"], "US-TX#2=")

    def test_free_plan_only_free_servers(self):
        self.assertEqual([p["name"] for p in protonvpn.us_places(LOGICALS, max_tier=0)], ["california"])

    def test_bad_answer(self):
        self.assertEqual(protonvpn.us_places("nope", 2), [])


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.old = protonvpn.CACHE_FILE
        protonvpn.CACHE_FILE = os.path.join(self.dir.name, "cache.json")
        self.calls = []

    def tearDown(self):
        protonvpn.CACHE_FILE = self.old
        self.dir.cleanup()

    def call(self, vpn_dir, route, **kw):
        self.calls.append(route)
        if self.offline:
            raise protonvpn.ProtonError("no internet")
        return {"VPN": {"MaxTier": 2}} if route == "/vpn/v2" else LOGICALS

    def test_downloads_then_caches(self):
        self.offline = False
        self.assertEqual(len(protonvpn.regions("d", now=lambda: 1000, call=self.call)), 4)
        protonvpn.regions("d", now=lambda: 2000, call=self.call)
        self.assertEqual(self.calls, ["/vpn/v2", protonvpn.LOGICALS])
        self.assertEqual(len(protonvpn.cached_regions()), 4)

    def test_offline_uses_old_list(self):
        self.offline = False
        protonvpn.regions("d", now=lambda: 0, call=self.call)
        self.offline = True
        self.assertEqual(len(protonvpn.regions("d", refresh=True, call=self.call)), 4)

    def test_offline_without_list(self):
        self.offline = True
        with self.assertRaises(vpn.VpnError):
            protonvpn.regions("d", call=self.call)


class KeyTest(unittest.TestCase):
    def test_matches_libsodium(self):
        # Vector made with libsodium's crypto_sign_ed25519_{sk,pk}_to_curve25519, as Proton's apps use.
        from cryptography.hazmat.primitives.asymmetric import ed25519
        key = ed25519.Ed25519PrivateKey.from_private_bytes(bytes.fromhex(
            "5915bf71066fe33e4b012516a293495dec4065365df64acde06d1b3d9075d505"))
        self.assertEqual(protonvpn.wireguard_keys(key), ("iMO80dKNmTwJpH0Q1YkC5Z1FIJzDkt6t1GlJChhZF1Q=",
                                                         "OE2Lqa6A4FcMnFvvJ1cjY3++wnsgJeEFUlKgvC+cliI="))

    def test_register_and_build(self):
        with tempfile.TemporaryDirectory() as d:
            sent = []

            def call(vpn_dir, route, **kw):
                sent.append((route, kw))
                return {"Certificate": "-----BEGIN CERTIFICATE-----"}
            region = protonvpn.us_places(LOGICALS, 2)[-1]
            text = protonvpn.build_config(region, d, call=call)
            again = protonvpn.build_config(region, d, call=call)
            self.assertEqual(os.stat(protonvpn.key_path(d)).st_mode & 0o777, 0o600)
        route, kw = sent[0]
        self.assertEqual(route, "/vpn/v1/certificate")
        self.assertIn("BEGIN PUBLIC KEY", kw["jsondata"]["ClientPublicKey"])
        self.assertEqual(kw["jsondata"]["Duration"], "10080 min")
        self.assertEqual(sent[0], sent[1])  # same key both times
        self.assertEqual(text.split("PrivateKey = ")[1].split("\n")[0], again.split("PrivateKey = ")[1].split("\n")[0])
        self.assertIn("Address = 10.2.0.2/32", text)
        self.assertIn("DNS = 10.2.0.1", text)
        self.assertRegex(text, r"PublicKey = US-TX#[12]=")
        host, port, proto = vpn.wireguard_endpoints(text)[0]
        self.assertEqual((port, proto), (51820, "udp"))

    def test_refused_key(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(protonvpn.ProtonError):
                protonvpn.register_key(d, call=lambda *a, **k: {"Code": 2001})


class LoginTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.d = self.dir.name
        FakeSession.twofa = None
        FakeSession.raise_on_auth = None

    def tearDown(self):
        self.dir.cleanup()

    def test_login_saves_session_not_password(self):
        info = protonvpn.login(self.d, "evan", "right", lambda: "", library=LIB)
        self.assertEqual(info, {"plan": "VPN Plus", "max_tier": 2})
        with open(protonvpn.session_path(self.d)) as f:
            saved = f.read()
        self.assertNotIn("right", saved)
        self.assertEqual(json.loads(saved)["UID"], "uid-1")
        self.assertEqual(os.stat(protonvpn.session_path(self.d)).st_mode & 0o777, 0o600)
        self.assertEqual(protonvpn.load_session(self.d, LIB).state["UID"], "uid-1")

    def test_wrong_password(self):
        with self.assertRaises(protonvpn.ProtonError):
            protonvpn.login(self.d, "evan", "wrong", lambda: "", library=LIB)
        self.assertFalse(protonvpn.have_login(self.d))

    def test_two_factor(self):
        FakeSession.twofa = "123456"
        protonvpn.login(self.d, "evan", "right", lambda: " 123456 ", library=LIB)
        self.assertTrue(protonvpn.have_login(self.d))
        os.remove(protonvpn.session_path(self.d))
        with self.assertRaises(protonvpn.ProtonError):
            protonvpn.login(self.d, "evan", "right", lambda: "000000", library=LIB)

    def test_captcha_is_explained(self):
        FakeSession.raise_on_auth = FakeExc.ProtonAPIHumanVerificationNeeded("9001")
        with self.assertRaises(protonvpn.ProtonError) as ctx:
            protonvpn.login(self.d, "evan", "right", lambda: "", library=LIB)
        self.assertIn("CAPTCHA", str(ctx.exception))

    def test_old_app_version_is_explained(self):
        FakeSession.raise_on_auth = FakeExc.ProtonAPIError(
            "This version of the app is no longer supported, please update to continue using the app")
        with self.assertRaises(protonvpn.ProtonError) as ctx:
            protonvpn.login(self.d, "evan", "right", lambda: "", library=LIB)
        self.assertIn("PROTON_APP_VERSION", str(ctx.exception))

    def test_app_identity_matches_proton_linux_app(self):
        appversion, agent = protonvpn.app_identity(os.path.join(self.d, "missing.env"))
        self.assertRegex(appversion, r"^linux-vpn-gui@7\.0\.0(\+[A-Za-z0-9-]+)?$")
        self.assertTrue(agent.startswith("ProtonVPN/7.0.0 "))
        env = os.path.join(self.d, "vpn.env")
        with open(env, "w") as f:
            f.write("KILL_SWITCH=on\nPROTON_APP_VERSION=\"7.1.2\"\n")
        self.assertTrue(protonvpn.app_identity(env)[0].startswith("linux-vpn-gui@7.1.2"))
        protonvpn.login(self.d, "evan", "right", lambda: "", library=LIB)
        self.assertTrue(protonvpn.load_session(self.d, LIB).appversion.startswith("linux-vpn-gui@"))

    def test_not_signed_in(self):
        with self.assertRaises(protonvpn.ProtonError):
            protonvpn.load_session(self.d, LIB)

    def test_logout(self):
        protonvpn.login(self.d, "evan", "right", lambda: "", library=LIB)
        protonvpn.logout(self.d, library=LIB)
        self.assertFalse(protonvpn.have_login(self.d))

    def test_errors_are_vpn_errors(self):
        self.assertTrue(issubclass(protonvpn.ProtonError, vpn.VpnError))


if __name__ == "__main__":
    unittest.main()
