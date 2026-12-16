#!/usr/bin/env python3
"""pi-streamer-vpn: make the Pi appear to be in another US state through any VPN.

Put one config file per location in /etc/pi-streamer/vpn/, named after the
place, from whatever VPN provider you pay for:

    /etc/pi-streamer/vpn/texas.conf        WireGuard (preferred)
    /etc/pi-streamer/vpn/new-york.ovpn     OpenVPN (needs openvpn-auth.txt)

Then:
    sudo pi-streamer-vpn list              locations you can pick
    sudo pi-streamer-vpn use texas         connect through texas.conf
    sudo pi-streamer-vpn off               back to your home connection
    pi-streamer-vpn status                 which VPN is on and where the Pi appears to be

The connection is made by NetworkManager (Pi OS's network manager), and the
choice is remembered across reboots. While a VPN is on, a firewall "kill
switch" blocks internet traffic that doesn't go through the VPN, so a dropped
tunnel can't quietly show your real location. Devices on your home network
(like the phone remote) keep working either way.
"""
import argparse
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

import pia

VPN_DIR = os.environ.get("PI_STREAMER_VPN_DIR", "/etc/pi-streamer/vpn")
STATE_FILE = os.environ.get("PI_STREAMER_VPN_STATE", "/var/lib/pi-streamer/vpn-current")
SETTINGS_FILE = os.environ.get("PI_STREAMER_VPN_SETTINGS", "/etc/pi-streamer/vpn.env")
AUTH_FILE_NAME = "openvpn-auth.txt"
CONNECTION = "pi-streamer-vpn"
WG_IFACE = "psvpn"          # interface name; NetworkManager takes it from the file name
NFT_TABLE = "pi_streamer_vpn"
LOOKUP_URL = "https://ipinfo.io/json"   # free IP location lookup, no account needed

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
EXTENSIONS = {".conf": "wireguard", ".ovpn": "openvpn"}

LAN_V4 = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "255.255.255.255/32"]
LAN_V6 = ["fe80::/10", "fc00::/7", "ff00::/8"]


VpnError = pia.VpnError   # one error class, so PIA problems are VPN problems too


# ---------- config files ----------

def label(name):
    """'new-york' -> 'New York', 'texas_2' -> 'Texas 2'."""
    return " ".join(w.capitalize() for w in re.split(r"[-_]+", name) if w)


def list_choices(vpn_dir=None, pia_regions=None):
    """Locations you can pick, sorted: config files [{"name", "label", "kind", "path"}]
    plus, with a PIA login, PIA regions [{"name", "label", "kind": "pia", "region"}]."""
    vpn_dir = vpn_dir or VPN_DIR
    try:
        entries = sorted(os.listdir(vpn_dir))
    except OSError:
        return []
    out, seen = [], set()
    for entry in entries:
        stem, ext = os.path.splitext(entry)
        kind = EXTENSIONS.get(ext.lower())
        name = stem.lower()
        if not kind or not NAME_RE.match(name) or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "label": label(name), "kind": kind,
                    "path": os.path.join(vpn_dir, entry)})
    # With a PIA login saved, every PIA US region is a choice too (files win on a name clash).
    if pia.have_login(vpn_dir):
        for region in (pia_regions if pia_regions is not None else pia.cached_regions()):
            if region["name"] not in seen and NAME_RE.match(region["name"]):
                seen.add(region["name"])
                out.append({"name": region["name"], "label": region["label"], "kind": "pia",
                            "region": region})
        out.sort(key=lambda c: c["label"].lower())
    return out


def find_choice(name, vpn_dir=None):
    vpn_dir = vpn_dir or VPN_DIR
    name = (name or "").strip().lower()
    for choice in list_choices(vpn_dir):
        if choice["name"] == name:
            return choice
    if pia.have_login(vpn_dir):  # maybe the cached PIA list is old or missing
        for choice in list_choices(vpn_dir, pia_regions=pia.regions(refresh=True)):
            if choice["name"] == name:
                return choice
    names = ", ".join(c["name"] for c in list_choices(vpn_dir)) or "none yet"
    raise VpnError(f"no VPN location called {name!r} (have: {names})")


def wireguard_endpoints(text):
    """[(host, port, proto)] from the Endpoint lines of a WireGuard config."""
    out = []
    for line in text.splitlines():
        m = re.match(r"^\s*Endpoint\s*=\s*(\S+)\s*$", line, re.I)
        if not m:
            continue
        value = m.group(1)
        if value.startswith("["):  # [ipv6]:port
            host, _, port = value[1:].partition("]:")
        else:
            host, _, port = value.rpartition(":")
        if host and port.isdigit():
            out.append((host, int(port), "udp"))
    if not out:
        raise VpnError("WireGuard config has no 'Endpoint = host:port' line")
    return out


def openvpn_endpoints(text):
    """[(host, port, proto)] from the remote/port/proto lines of an OpenVPN config."""
    port, proto, remotes = 1194, None, []
    for raw in text.splitlines():
        parts = raw.split("#", 1)[0].split(";", 1)[0].split()
        if not parts:
            continue
        key = parts[0].lower()
        if key == "port" and len(parts) > 1 and parts[1].isdigit():
            port = int(parts[1])
        elif key == "proto" and len(parts) > 1:
            proto = parts[1].lower()
        elif key == "remote" and len(parts) > 1:
            remotes.append(parts[1:])
    if not remotes:
        raise VpnError("OpenVPN config has no 'remote' line")
    out = []
    for r in remotes:
        r_port = int(r[1]) if len(r) > 1 and r[1].isdigit() else port
        r_proto = (r[2] if len(r) > 2 else proto) or "udp"
        out.append((r[0], r_port, "tcp" if r_proto.startswith("tcp") else "udp"))
    return out


def endpoints_for(choice):
    if "text" in choice:
        text = choice["text"]
    else:
        with open(choice["path"], encoding="utf-8", errors="replace") as f:
            text = f.read()
    if choice["kind"] == "wireguard":
        return wireguard_endpoints(text)
    return openvpn_endpoints(text)


def resolve(endpoints, getaddrinfo=socket.getaddrinfo):
    """Turn host names into addresses: [(ip, port, proto)]. Must run before the kill switch."""
    out = []
    for host, port, proto in endpoints:
        try:
            ip = ipaddress.ip_address(host)
            out.append((str(ip), port, proto))
            continue
        except ValueError:
            pass
        try:
            infos = getaddrinfo(host, port, proto=socket.IPPROTO_UDP if proto == "udp" else socket.IPPROTO_TCP)
        except OSError as err:
            raise VpnError(f"can't look up the VPN server {host}: {err} (is the internet working?)")
        for info in infos:
            addr = (str(info[4][0]), port, proto)
            if addr not in out:
                out.append(addr)
    if not out:
        raise VpnError("couldn't find any address for the VPN server")
    return out


# ---------- kill switch ----------

def killswitch_rules(endpoints, tunnel_ifaces):
    """nftables script that only lets traffic out through the tunnel, the home network,
    or to the VPN server itself."""
    lines = [
        f"table inet {NFT_TABLE}",
        f"delete table inet {NFT_TABLE}",
        f"table inet {NFT_TABLE} {{",
        "  chain output {",
        "    type filter hook output priority 0; policy drop;",
        '    oifname "lo" accept',
    ]
    for iface in tunnel_ifaces:
        lines.append(f'    oifname "{iface}" accept')
    lines.append("    ip daddr { " + ", ".join(LAN_V4) + " } accept")
    lines.append("    ip6 daddr { " + ", ".join(LAN_V6) + " } accept")
    lines.append("    udp sport 68 udp dport 67 accept")   # DHCP, to keep the Wi-Fi lease
    for ip, port, proto in endpoints:
        family = "ip6" if ":" in ip else "ip"
        lines.append(f"    {family} daddr {ip} {proto} dport {port} accept")
    lines += ["  }", "}", ""]
    return "\n".join(lines)


def killswitch_on(endpoints, kind, run=subprocess.run):
    ifaces = [WG_IFACE] if kind == "wireguard" else ["tun*", "tap*"]
    script = killswitch_rules(endpoints, ifaces)
    res = run(["nft", "-f", "-"], input=script, text=True, capture_output=True)
    if res.returncode != 0:
        raise VpnError(f"couldn't turn on the kill switch: {res.stderr.strip()}")


def killswitch_off(run=subprocess.run):
    run(["nft", "delete", "table", "inet", NFT_TABLE], capture_output=True, text=True)


def killswitch_active(run=subprocess.run):
    res = run(["nft", "list", "table", "inet", NFT_TABLE], capture_output=True, text=True)
    return res.returncode == 0


# ---------- settings and state ----------

def settings(path=None):
    path = path or SETTINGS_FILE
    values = {"KILL_SWITCH": "on"}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def kill_switch_wanted():
    return settings().get("KILL_SWITCH", "on").lower() not in ("off", "0", "no", "false")


def saved_choice():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            name = f.read().strip()
        return name or None
    except OSError:
        return None


def save_choice(name):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    if name:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            f.write(name + "\n")
    else:
        try:
            os.remove(STATE_FILE)
        except FileNotFoundError:
            pass


# ---------- NetworkManager ----------

def nmcli(*args, run=subprocess.run, check=True):
    res = run(["nmcli", *args], capture_output=True, text=True)
    if check and res.returncode != 0:
        msg = (res.stderr or res.stdout).strip()
        raise VpnError(f"nmcli {args[0]} {args[1] if len(args) > 1 else ''}: {msg}")
    return res


def read_auth(vpn_dir=None):
    vpn_dir = vpn_dir or VPN_DIR
    path = os.path.join(vpn_dir, AUTH_FILE_NAME)
    try:
        with open(path, encoding="utf-8") as f:
            lines = [ln.strip() for ln in f.read().splitlines()]
    except OSError:
        raise VpnError(f"OpenVPN needs your VPN username and password: put them on two lines in {path}")
    if len(lines) < 2 or not lines[0] or not lines[1]:
        raise VpnError(f"{path} must have your VPN username on line 1 and password on line 2")
    return lines[0], lines[1]


def connection_exists(run=subprocess.run):
    res = nmcli("-t", "-f", "NAME", "connection", "show", run=run, check=False)
    return CONNECTION in res.stdout.splitlines()


def connection_active(run=subprocess.run):
    res = nmcli("-t", "-f", "NAME", "connection", "show", "--active", run=run, check=False)
    return CONNECTION in res.stdout.splitlines()


def remove_connection(run=subprocess.run):
    if connection_exists(run):
        nmcli("connection", "delete", CONNECTION, run=run, check=False)


def import_connection(choice, run=subprocess.run, tmp_dir="/run/pi-streamer"):
    """Import the config into NetworkManager as the one 'pi-streamer-vpn' connection."""
    remove_connection(run)
    os.makedirs(tmp_dir, mode=0o700, exist_ok=True)
    ext = ".conf" if choice["kind"] == "wireguard" else ".ovpn"
    tmp = os.path.join(tmp_dir, WG_IFACE + ext)
    if "text" in choice:
        data = choice["text"].encode()
    else:
        with open(choice["path"], "rb") as src:
            data = src.read()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as dst:
        dst.write(data)
    try:
        nmcli("connection", "import", "type", choice["kind"], "file", tmp, run=run)
    finally:
        os.remove(tmp)
    nmcli("connection", "modify", WG_IFACE, "connection.id", CONNECTION,
          "connection.autoconnect", "no", run=run)
    if choice["kind"] == "openvpn":
        user, password = read_auth(os.path.dirname(choice["path"]))
        nmcli("connection", "modify", CONNECTION, "+vpn.data", f"username={user}", run=run)
        nmcli("connection", "modify", CONNECTION, "+vpn.data", "password-flags=0", run=run)
        nmcli("connection", "modify", CONNECTION, "vpn.secrets", f"password={password}", run=run)


# ---------- actions ----------

def use(name, run=subprocess.run, forget_on_fail=True):
    """Connect through the named config. On failure, goes back to the home connection
    (and, unless forget_on_fail is False, forgets the choice)."""
    choice = picked = find_choice(name)
    # Drop any current VPN and kill switch first, so the lookups below can reach the internet.
    off(run=run, forget=False)
    try:
        if choice["kind"] == "pia":
            text = pia.build_config(choice["region"], VPN_DIR, run=run)
            choice = {**choice, "kind": "wireguard", "text": text}
        endpoints = resolve(endpoints_for(choice))
    except VpnError:
        if forget_on_fail:
            save_choice(None)
        raise
    try:
        if kill_switch_wanted():
            killswitch_on(endpoints, choice["kind"], run=run)
        else:
            killswitch_off(run=run)
        import_connection(choice, run=run)
        nmcli("--wait", "45", "connection", "up", CONNECTION, run=run)
    except VpnError:
        off(run=run, forget=forget_on_fail)
        raise
    save_choice(picked["name"])
    return picked


def off(run=subprocess.run, forget=True):
    nmcli("connection", "down", CONNECTION, run=run, check=False)
    remove_connection(run)
    killswitch_off(run=run)
    if forget:
        save_choice(None)


def restore(run=subprocess.run):
    """At boot: reconnect to the remembered choice, if any."""
    name = saved_choice()
    if not name:
        killswitch_off(run=run)
        return None
    return use(name, run=run, forget_on_fail=False)  # try again next boot


def lookup_location(timeout=6, opener=urllib.request.urlopen):
    """Where websites think the Pi is, from its public IP address."""
    req = urllib.request.Request(LOOKUP_URL, headers={"Accept": "application/json",
                                                      "User-Agent": "pi-streamer"})
    with opener(req, timeout=timeout) as resp:
        data = json.loads(resp.read(4096).decode("utf-8", "replace"))
    return {k: data.get(k) for k in ("ip", "city", "region", "country", "org")}


def status(with_location=True, run=subprocess.run):
    current = saved_choice()
    if with_location and pia.have_login(VPN_DIR):
        try:
            pia.regions()  # refresh PIA's list once a day
        except VpnError:
            pass
    info = {
        "current": current,
        "label": label(current) if current else None,
        "connected": bool(current) and connection_active(run),
        "kill_switch": killswitch_active(run),
        "choices": [{"name": c["name"], "label": c["label"], "kind": c["kind"]} for c in list_choices()],
        "pia_login": pia.have_login(VPN_DIR),
        "location": None,
    }
    if with_location:
        try:
            info["location"] = lookup_location()
        except Exception as err:  # noqa: BLE001 - any network failure just means "unknown"
            info["location_error"] = str(err)
    return info


def describe_location(loc):
    if not loc:
        return "unknown"
    place = ", ".join(p for p in (loc.get("city"), loc.get("region"), loc.get("country")) if p)
    return f"{place} (IP {loc.get('ip')}, {loc.get('org') or 'unknown network'})"


def pia_login():
    import getpass
    print("Your Private Internet Access login (the p1234567 username from PIA's welcome email).")
    user = input("PIA username: ").strip()
    password = getpass.getpass("PIA password: ")
    if not user or not password:
        print("Nothing saved.")
        return 1
    pia.get_token(user, password)        # checks the login before saving it
    pia.save_login(VPN_DIR, user, password)
    count = len(pia.regions(refresh=True))
    print(f"Saved. {count} US locations are ready: sudo pi-streamer-vpn list, or the phone remote.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="pi-streamer-vpn", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("list", help="show the VPN locations you can pick")
    u = sub.add_parser("use", help="connect through one of them (remembered across reboots)")
    u.add_argument("name")
    sub.add_parser("off", help="turn the VPN off and go back to your home connection")
    s = sub.add_parser("status", help="show which VPN is on and where the Pi appears to be")
    s.add_argument("--json", action="store_true")
    sub.add_parser("restore", help="(used at boot) reconnect to the remembered choice")
    sub.add_parser("pia-login", help="save your Private Internet Access login: every US state becomes a choice")
    sub.add_parser("pia-logout", help="forget the saved PIA login")
    sub.add_parser("pia-refresh", help="download PIA's latest server list now")
    args = p.parse_args(argv)
    cmd = args.cmd or "status"

    if cmd in ("use", "off", "restore", "pia-login", "pia-logout", "pia-refresh") and os.geteuid() != 0:
        print("Please run with sudo: sudo pi-streamer-vpn " + " ".join(argv or sys.argv[1:]), file=sys.stderr)
        return 1
    try:
        if cmd == "pia-login":
            return pia_login()
        if cmd == "pia-logout":
            try:
                os.remove(pia.login_path(VPN_DIR))
            except FileNotFoundError:
                pass
            print("Forgot the PIA login.")
            return 0
        if cmd == "pia-refresh":
            print(f"PIA has {len(pia.regions(refresh=True))} US locations.")
            return 0
        if cmd == "list":
            if pia.have_login(VPN_DIR):
                pia.regions()  # refresh the list if it's a day old
            choices = list_choices()
            if not choices:
                print("No VPN locations yet. Run sudo pi-streamer-vpn pia-login (Private Internet Access),")
                print(f"or put .conf / .ovpn files from another provider in {VPN_DIR}. See the README.")
                return 1
            current = saved_choice()
            for c in choices:
                mark = "*" if c["name"] == current else " "
                print(f" {mark} {c['name']:<20} {c['label']:<20} {c['kind']}")
        elif cmd == "use":
            choice = use(args.name)
            print(f"VPN on: {choice['label']}")
            try:
                print("Websites now see the Pi in: " + describe_location(lookup_location()))
            except Exception as err:  # noqa: BLE001
                print(f"Connected, but couldn't check the location: {err}")
        elif cmd == "off":
            off()
            print("VPN off: back on your home connection.")
        elif cmd == "restore":
            # At boot the Wi-Fi may still be joining, so give it a few tries.
            for attempt in range(6):
                try:
                    choice = restore()
                    break
                except VpnError as err:
                    if attempt == 5:
                        raise
                    print(f"pi-streamer-vpn: {err}; trying again in 10 seconds", flush=True)
                    time.sleep(10)
            print(f"VPN restored: {choice['label']}" if choice else "No VPN chosen; using the home connection.")
        else:
            info = status()
            if getattr(args, "json", False):
                print(json.dumps(info, indent=2))
                return 0
            if not info["current"]:
                print("VPN: off")
            elif info["connected"]:
                print(f"VPN: on ({info['label']})")
            else:
                print(f"VPN: {info['label']} chosen but NOT connected"
                      + (" (kill switch is blocking the internet)" if info["kill_switch"] else ""))
            print("Kill switch: " + ("on" if info["kill_switch"] else "off"))
            if info.get("location"):
                print("Websites see the Pi in: " + describe_location(info["location"]))
            else:
                print(f"Location: couldn't check ({info.get('location_error', 'no internet?')})")
    except VpnError as err:
        print(f"pi-streamer-vpn: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
