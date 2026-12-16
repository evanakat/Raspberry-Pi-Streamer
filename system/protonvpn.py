"""Proton VPN: build a WireGuard config for any US location Proton has, on demand.

Sign in once (`sudo pi-streamer-vpn proton-login`). The Pi keeps Proton's
login session (not your password), downloads Proton's server list, and each
time you pick a state makes a WireGuard config for a server there, so there
are no config files to download.

This does what Proton's own Linux apps do, using Proton's open-source login
library (python-proton-core, installed by install.sh) for the sign-in:
  - the server list from /vpn/v1/logicals (with each server's state),
  - one Ed25519 key for this Pi, registered with /vpn/v1/certificate, whose
    X25519 form is the WireGuard key (renewed daily and at every connect).
Proton doesn't officially support its CLI on a Raspberry Pi or without a
desktop, which is why this is done here instead.
"""
import base64
import glob
import hashlib
import json
import os
import platform
import random
import re
import sys
import time

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV_GLOB = os.environ.get("PI_STREAMER_PROTON_VENV",
                           "/opt/pi-streamer/proton-venv/lib/python3*/site-packages")
SESSION_FILE_NAME = "proton-session.json"
KEY_FILE_NAME = "proton-key.pem"
CACHE_FILE = os.environ.get("PI_STREAMER_PROTON_CACHE", "/var/lib/pi-streamer/proton-regions.json")
CACHE_MAX_AGE = 24 * 3600
CERT_MINUTES = 7 * 24 * 60
# Identify like Proton's own Linux app: python-proton-vpn-api-core sends
# "linux-vpn-gui@<its version>+<cpu arch>". Proton refuses versions it has
# retired ("This version of the app is no longer supported"), so the version
# can be changed in /etc/pi-streamer/vpn.env without a code change, e.g.
#   PROTON_APP_VERSION=7.0.0
DEFAULT_APP_VERSION = "7.0.0"
SETTINGS_FILE = os.environ.get("PI_STREAMER_VPN_SETTINGS", "/etc/pi-streamer/vpn.env")


def app_identity(settings_file=None):
    """The (appversion, user agent) pair sent to Proton."""
    version = os.environ.get("PROTON_APP_VERSION", "").strip()
    if not version:
        try:
            with open(settings_file or SETTINGS_FILE, encoding="utf-8") as f:
                for line in f:
                    key, _, value = line.strip().partition("=")
                    if key.strip() == "PROTON_APP_VERSION":
                        version = value.strip().strip('"').strip("'")
        except OSError:
            pass
    version = version or DEFAULT_APP_VERSION
    arch = re.sub(r"[^a-zA-Z0-9-]", "", platform.machine().replace("_", "-"))
    appversion = "linux-vpn-gui@" + version + ("+" + arch if arch else "")
    return appversion, "ProtonVPN/%s (Linux; debian/12)" % version


LOGICALS = "/vpn/v1/logicals?SecureCoreFilter=all&WithState=true"
SECURE_CORE, TOR = 1, 2
WG_PORT = 51820
SERVERS_PER_PLACE = 8


class VpnError(Exception):
    """Any VPN problem; vpn.py uses this same class."""


class ProtonError(VpnError):
    pass


# ---------- Proton's login library ----------

def _load_library():
    for path in sorted(glob.glob(VENV_GLOB)):
        if path not in sys.path:
            sys.path.append(path)
    try:
        from proton.session import Session
        from proton.session import exceptions
    except ImportError:
        raise ProtonError("Proton's sign-in library isn't installed: re-run sudo ./install.sh")
    return Session, exceptions


def _friendly(err, exc):
    """Turn a Proton library error into a plain sentence."""
    if isinstance(err, exc.ProtonAPIHumanVerificationNeeded):
        return ProtonError("Proton wants a CAPTCHA before this sign-in. Sign in once at "
                           "account.protonvpn.com in a browser on your home Wi-Fi, wait a few "
                           "minutes, then try again")
    if isinstance(err, exc.ProtonAPIAuthenticationNeeded):
        return ProtonError("Proton signed the Pi out: run sudo pi-streamer-vpn proton-login again")
    if isinstance(err, exc.ProtonAPINotReachable):
        return ProtonError(f"couldn't reach Proton (is the internet working?): {err}")
    if isinstance(err, exc.ProtonAPIError) and "no longer supported" in str(
            getattr(err, "error", None) or err):
        return ProtonError("Proton says this app version is too old. Run git pull and "
                           "sudo ./install.sh to update, or set a newer PROTON_APP_VERSION "
                           "in /etc/pi-streamer/vpn.env")
    if isinstance(err, exc.ProtonAPIError):
        return ProtonError(f"Proton said: {getattr(err, 'error', None) or err}")
    return ProtonError(f"Proton: {err}")


# ---------- session ----------

def _new_session(Session):
    appversion, user_agent = app_identity()
    return Session(appversion=appversion, user_agent=user_agent)


def session_path(vpn_dir):
    return os.path.join(vpn_dir, SESSION_FILE_NAME)


def have_login(vpn_dir):
    return os.path.isfile(session_path(vpn_dir))


def _write_private(path, text):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp", path)


def save_session(vpn_dir, session):
    state = session.__getstate__()
    if state:
        _write_private(session_path(vpn_dir), json.dumps(state))


def load_session(vpn_dir, library=None):
    Session, _ = library or _load_library()
    try:
        with open(session_path(vpn_dir), encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        raise ProtonError("not signed in to Proton: run sudo pi-streamer-vpn proton-login")
    session = _new_session(Session)
    session.__setstate__(state)
    return session


def login(vpn_dir, username, password, ask_2fa, library=None):
    """Sign in and keep the session. ask_2fa() is called for a 2FA code if the account has 2FA."""
    Session, exc = library or _load_library()
    session = _new_session(Session)
    try:
        if not session.authenticate(username, password):
            raise ProtonError("Proton didn't accept that username and password")
        if session.needs_twofa:
            if not session.validate_2fa_code(ask_2fa().strip()):
                raise ProtonError("Proton didn't accept that 2FA code")
        info = session.api_request("/vpn/v2")
    except ProtonError:
        raise
    except Exception as err:  # noqa: BLE001 - library errors become plain sentences
        raise _friendly(err, exc)
    save_session(vpn_dir, session)
    vpn = (info or {}).get("VPN", {}) if isinstance(info, dict) else {}
    return {"plan": vpn.get("PlanTitle") or vpn.get("PlanName"), "max_tier": vpn.get("MaxTier", 0)}


def logout(vpn_dir, library=None):
    if not have_login(vpn_dir):
        return
    try:
        session = load_session(vpn_dir, library)
        session.logout()
    except Exception:  # noqa: BLE001 - forget it locally even if Proton can't be reached
        pass
    os.remove(session_path(vpn_dir))


def api(vpn_dir, route, library=None, **kwargs):
    """One API call with the saved session (which may refresh its tokens, so save it after)."""
    lib = library or _load_library()
    session = load_session(vpn_dir, lib)
    try:
        return session.api_request(route, **kwargs)
    except Exception as err:  # noqa: BLE001
        raise _friendly(err, lib[1])
    finally:
        try:
            save_session(vpn_dir, session)
        except OSError:
            pass


# ---------- server list ----------

def slug(label):
    """'Texas' -> 'texas', 'New York' -> 'new-york'."""
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40]


def us_places(logicals, max_tier):
    """Group Proton's US servers by state (or city when a server has no state):
    [{"name", "label", "servers": [{"name", "ip", "pubkey", "load"}]}], sorted by label."""
    places = {}
    for logical in logicals.get("LogicalServers", []) if isinstance(logicals, dict) else []:
        if not isinstance(logical, dict) or logical.get("ExitCountry") != "US":
            continue
        if logical.get("Status") != 1 or int(logical.get("Features") or 0) & (SECURE_CORE | TOR):
            continue
        if int(logical.get("Tier") or 0) > max_tier:
            continue
        label = (logical.get("State") or logical.get("City") or "").strip()
        name = slug(label)
        if not name:
            continue
        for server in logical.get("Servers") or []:
            if not isinstance(server, dict) or server.get("Status") != 1:
                continue
            if not server.get("EntryIP") or not server.get("X25519PublicKey"):
                continue
            place = places.setdefault(name, {"name": name, "label": label, "servers": []})
            place["servers"].append({"name": logical.get("Name"), "ip": server["EntryIP"],
                                     "pubkey": server["X25519PublicKey"],
                                     "load": logical.get("Load") or 0})
    out = []
    for place in places.values():
        place["servers"].sort(key=lambda s: s["load"])
        place["servers"] = place["servers"][:SERVERS_PER_PLACE]
        out.append(place)
    out.sort(key=lambda p: p["label"].lower())
    return out


def _read_cache():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            cached = json.load(f)
        return cached.get("fetched", 0), cached["regions"]
    except (OSError, ValueError, KeyError, AttributeError):
        return 0, None


def regions(vpn_dir, refresh=False, now=time.time, call=api):
    """Proton's US locations for this account, cached for a day.
    Falls back to the old list if Proton can't be reached."""
    fetched, cached = _read_cache()
    if cached is not None and not refresh and now() - fetched < CACHE_MAX_AGE:
        return cached
    try:
        info = call(vpn_dir, "/vpn/v2")
        max_tier = int(((info or {}).get("VPN") or {}).get("MaxTier") or 0)
        fresh = us_places(call(vpn_dir, LOGICALS), max_tier)
    except VpnError as err:
        if cached is not None:
            return cached
        raise ProtonError(f"couldn't get Proton's server list: {err}")
    if not fresh and cached is not None:
        return cached
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"fetched": now(), "regions": fresh}, f)
        os.replace(CACHE_FILE + ".tmp", CACHE_FILE)
    except OSError:
        pass  # not root: just don't cache
    return fresh


def cached_regions():
    """US locations from the cache only, never touching the network."""
    return _read_cache()[1] or []


# ---------- this Pi's key ----------

def key_path(vpn_dir):
    return os.path.join(vpn_dir, KEY_FILE_NAME)


def load_or_make_key(vpn_dir):
    """This Pi's Ed25519 key (made once), as a cryptography private key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    path = key_path(vpn_dir)
    try:
        with open(path, "rb") as f:
            return serialization.load_pem_private_key(f.read(), password=None)
    except FileNotFoundError:
        pass
    key = ed25519.Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    _write_private(path, pem)
    return key


def wireguard_keys(ed_key):
    """(private, public) WireGuard keys, base64, from the Ed25519 key, the same way
    Proton's apps (and libsodium's crypto_sign_ed25519_sk_to_curve25519) do it."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import x25519
    seed = ed_key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
    sk = bytearray(hashlib.sha512(seed).digest()[:32])
    sk[0] &= 248
    sk[31] &= 127
    sk[31] |= 64
    pk = x25519.X25519PrivateKey.from_private_bytes(bytes(sk)).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(bytes(sk)).decode(), base64.b64encode(pk).decode()


def register_key(vpn_dir, call=api):
    """Ask Proton to accept this Pi's key for a week. Returns the WireGuard private key."""
    from cryptography.hazmat.primitives import serialization
    ed_key = load_or_make_key(vpn_dir)
    public_pem = ed_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    answer = call(vpn_dir, "/vpn/v1/certificate",
                  jsondata={"ClientPublicKey": public_pem, "Duration": f"{CERT_MINUTES} min"})
    if not isinstance(answer, dict) or not answer.get("Certificate"):
        raise ProtonError("Proton didn't accept this Pi's VPN key")
    return wireguard_keys(ed_key)[0]


def wireguard_config(private_key, server):
    return "\n".join([
        "[Interface]",
        f"PrivateKey = {private_key}",
        "Address = 10.2.0.2/32",
        "DNS = 10.2.0.1",
        "",
        "[Peer]",
        f"# {server.get('name') or 'Proton VPN'}",
        f"PublicKey = {server['pubkey']}",
        "AllowedIPs = 0.0.0.0/0",
        f"Endpoint = {server['ip']}:{WG_PORT}",
        "PersistentKeepalive = 25",
        "",
    ])


def build_config(region, vpn_dir, call=api, run=None):
    """A ready-to-import WireGuard config for one location. Needs normal internet
    (call it before the kill switch goes on). `run` is accepted for vpn.py's sake."""
    private_key = register_key(vpn_dir, call=call)
    servers = list(region["servers"])
    if not servers:
        raise ProtonError(f"no Proton servers for {region['label']} right now")
    server = random.choice(servers[:3])  # one of the least busy
    return wireguard_config(private_key, server)
