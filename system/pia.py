"""Private Internet Access (PIA): build a WireGuard config for any US state on demand.

PIA has a server in every US state. With your PIA username and password
saved once (`sudo pi-streamer-vpn pia-login`), the Pi downloads PIA's public
server list and, each time you pick a state, asks that server for a fresh
WireGuard key, so there are no config files to download.

This follows PIA's own open-source Linux scripts
(https://github.com/pia-foss/manual-connections): the same server list, the
same token login, and the same "addKey" call, checked against PIA's
certificate (pia-ca.rsa.4096.crt, from that repository).
"""
import http.client
import json
import os
import random
import re
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

SERVERLIST_URL = "https://serverlist.piaservers.net/vpninfo/servers/v6"
TOKEN_URL = "https://www.privateinternetaccess.com/api/client/v2/token"
CA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pia-ca.rsa.4096.crt")
LOGIN_FILE_NAME = "pia-login.txt"
CACHE_FILE = os.environ.get("PI_STREAMER_PIA_CACHE", "/var/lib/pi-streamer/pia-regions.json")
CACHE_MAX_AGE = 24 * 3600
ADDKEY_PORT = 1337


class VpnError(Exception):
    """Any VPN problem; vpn.py uses this same class."""


class PiaError(VpnError):
    pass


# ---------- login ----------

def login_path(vpn_dir):
    return os.path.join(vpn_dir, LOGIN_FILE_NAME)


def have_login(vpn_dir):
    return os.path.isfile(login_path(vpn_dir))


def read_login(vpn_dir):
    try:
        with open(login_path(vpn_dir), encoding="utf-8") as f:
            lines = [ln.strip() for ln in f.read().splitlines()]
    except OSError:
        raise PiaError("no PIA login saved: run sudo pi-streamer-vpn pia-login")
    if len(lines) < 2 or not lines[0] or not lines[1]:
        raise PiaError(f"{login_path(vpn_dir)} must have your PIA username on line 1 and password on line 2")
    return lines[0], lines[1]


def save_login(vpn_dir, user, password):
    os.makedirs(vpn_dir, mode=0o700, exist_ok=True)
    fd = os.open(login_path(vpn_dir), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"{user}\n{password}\n")


def get_token(user, password, opener=urllib.request.urlopen, timeout=20):
    """Swap the username and password for a login token (valid for 24 hours)."""
    boundary = "----pistreamer" + "".join(random.choice("0123456789abcdef") for _ in range(16))
    parts = []
    for key, value in (("username", user), ("password", password)):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n')
    body = ("".join(parts) + f"--{boundary}--\r\n").encode()
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                          "User-Agent": "pi-streamer"})
    try:
        with opener(req, timeout=timeout) as resp:
            data = json.loads(resp.read(65536).decode("utf-8", "replace"))
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            raise PiaError("PIA didn't accept that username and password "
                           "(use the p1234567 username from PIA's welcome email)")
        raise PiaError(f"PIA login failed: HTTP {err.code}")
    except (OSError, ValueError) as err:
        raise PiaError(f"couldn't reach PIA to log in: {err}")
    token = data.get("token") if isinstance(data, dict) else None
    if not token:
        raise PiaError("PIA didn't accept that username and password")
    return token


# ---------- server list ----------

def slug(region_name):
    """'US Texas' -> 'texas', 'US Washington DC' -> 'washington-dc'."""
    name = re.sub(r"^US\s+", "", region_name.strip(), flags=re.I)
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]


def parse_serverlist(text):
    """The list is JSON on the first line, followed by a signature."""
    first = text.strip().split("\n", 1)[0]
    try:
        data = json.loads(first)
    except ValueError:
        raise PiaError("PIA's server list didn't make sense (maybe a captive portal or blocked site)")
    if not isinstance(data, dict) or not isinstance(data.get("regions"), list):
        raise PiaError("PIA's server list has no regions")
    return data


def us_regions(data):
    """PIA's US regions that have WireGuard servers, sorted by label:
    [{"name", "label", "id", "geo", "servers": [{"ip", "cn"}]}]."""
    out, seen = [], set()
    for region in data.get("regions", []):
        if not isinstance(region, dict) or region.get("country") != "US" or region.get("offline"):
            continue
        servers = [s for s in (region.get("servers") or {}).get("wg") or []
                   if isinstance(s, dict) and s.get("ip") and s.get("cn")]
        name = slug(str(region.get("name", "")))
        if not servers or not name or name in seen:
            continue
        seen.add(name)
        label = re.sub(r"^US\s+", "", str(region["name"]).strip(), flags=re.I)
        out.append({"name": name, "label": label, "id": region.get("id"),
                    "geo": bool(region.get("geo")),
                    "servers": [{"ip": s["ip"], "cn": s["cn"]} for s in servers]})
    out.sort(key=lambda r: r["label"].lower())
    return out


def _read_cache():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            cached = json.load(f)
        return cached.get("fetched", 0), cached["regions"]
    except (OSError, ValueError, KeyError, AttributeError):
        return 0, None


def regions(refresh=False, opener=urllib.request.urlopen, now=time.time):
    """US regions from the cache, downloading a new list when it's a day old.
    Falls back to the old list if PIA can't be reached."""
    fetched, cached = _read_cache()
    if cached is not None and not refresh and now() - fetched < CACHE_MAX_AGE:
        return cached
    try:
        req = urllib.request.Request(SERVERLIST_URL, headers={"User-Agent": "pi-streamer"})
        with opener(req, timeout=20) as resp:
            fresh = us_regions(parse_serverlist(resp.read(4 * 1024 * 1024).decode("utf-8", "replace")))
    except (OSError, PiaError) as err:
        if cached is not None:
            return cached
        raise PiaError(f"couldn't download PIA's server list: {err}")
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"fetched": now(), "regions": fresh}, f)
        os.replace(CACHE_FILE + ".tmp", CACHE_FILE)
    except OSError:
        pass  # not root (e.g. pi-streamer-vpn status as a normal user): just don't cache
    return fresh


def cached_regions():
    """US regions from the cache only, never touching the network."""
    return _read_cache()[1] or []


# ---------- WireGuard key ----------

def genkeys(run=subprocess.run):
    priv = run(["wg", "genkey"], capture_output=True, text=True)
    if priv.returncode != 0:
        raise PiaError("couldn't make a WireGuard key (is wireguard-tools installed?)")
    pub = run(["wg", "pubkey"], input=priv.stdout, capture_output=True, text=True)
    if pub.returncode != 0:
        raise PiaError("couldn't make a WireGuard key (is wireguard-tools installed?)")
    return priv.stdout.strip(), pub.stdout.strip()


class _ServerConnection(http.client.HTTPSConnection):
    """HTTPS to a server's IP, checking its certificate against its PIA host name."""

    def __init__(self, ip, port, cn, context, timeout):
        super().__init__(ip, port, context=context, timeout=timeout)
        self._cn = cn

    def connect(self):
        sock = socket.create_connection((self.host, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self._cn)


def pia_ssl_context(ca_file=CA_FILE):
    ctx = ssl.create_default_context(cafile=ca_file)
    # PIA's CA predates the stricter checks newer Pythons turn on by default.
    if hasattr(ssl, "VERIFY_X509_STRICT"):
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx


def add_key(server, token, pubkey, timeout=20, connection=None):
    """Register our public key with one PIA WireGuard server. Returns its answer:
    {"status": "OK", "server_key", "server_port", "peer_ip", "dns_servers": [...]}"""
    query = urllib.parse.urlencode({"pt": token, "pubkey": pubkey})
    try:
        conn = connection or _ServerConnection(server["ip"], ADDKEY_PORT, server["cn"],
                                               pia_ssl_context(), timeout)
        conn.request("GET", "/addKey?" + query)
        resp = conn.getresponse()
        data = json.loads(resp.read(65536).decode("utf-8", "replace"))
        conn.close()
    except (OSError, ValueError, http.client.HTTPException) as err:
        raise PiaError(f"PIA server {server['cn']} didn't answer: {err}")
    if not isinstance(data, dict) or data.get("status") != "OK":
        raise PiaError(f"PIA server {server['cn']} refused the key: {data}")
    for key in ("server_key", "server_port", "peer_ip"):
        if not data.get(key):
            raise PiaError(f"PIA server {server['cn']} left out {key}")
    return data


def wireguard_config(private_key, server, answer):
    dns = (answer.get("dns_servers") or [None])[0]
    lines = ["[Interface]",
             f"Address = {answer['peer_ip']}",
             f"PrivateKey = {private_key}"]
    if dns:
        lines.append(f"DNS = {dns}")
    lines += ["",
              "[Peer]",
              "PersistentKeepalive = 25",
              f"PublicKey = {answer['server_key']}",
              "AllowedIPs = 0.0.0.0/0",
              f"Endpoint = {server['ip']}:{answer['server_port']}",
              ""]
    return "\n".join(lines)


def build_config(region, vpn_dir, run=subprocess.run, opener=urllib.request.urlopen, add=add_key):
    """A ready-to-import WireGuard config for one region. Needs normal internet
    (call it before the kill switch goes on)."""
    user, password = read_login(vpn_dir)
    token = get_token(user, password, opener=opener)
    private_key, public_key = genkeys(run)
    servers = list(region["servers"])
    random.shuffle(servers)
    last_err = None
    for server in servers[:3]:  # try a few servers in the region
        try:
            return wireguard_config(private_key, server, add(server, token, public_key))
        except PiaError as err:
            last_err = err
    raise last_err or PiaError(f"no PIA servers for {region['label']}")
