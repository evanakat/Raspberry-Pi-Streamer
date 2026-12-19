#!/usr/bin/env python3
"""Block ads and pop-ups in the TV's browser with uBlock Origin Lite.

    pi-streamer-adblock status                 is it on, and which sites are left alone
    sudo pi-streamer-adblock on                block ads (the default)
    sudo pi-streamer-adblock off               stop blocking ads everywhere
    sudo pi-streamer-adblock allow <site>      don't block ads on one site (if it breaks)
    sudo pi-streamer-adblock unallow <site>    block ads on that site again
    sudo pi-streamer-adblock level basic|optimal|complete   how hard to filter
    sudo pi-streamer-adblock popups on|off     close pop-up windows from other sites by itself
    sudo pi-streamer-adblock apply             send the saved settings to Chromium again

The phone remote (port 8080) has the same controls under "Ad blocker".

How it works: Chromium installs uBlock Origin Lite from the Chrome Web Store
because a policy file tells it to, and the same file passes uBO Lite its
settings (filtering level, sites to leave alone, no first-run page). This
script keeps the settings in /etc/pi-streamer/adblock.json, writes the policy
file from them, and restarts Chromium so the change takes effect at once.
"""
import json
import os
import subprocess
import sys
import tempfile
from urllib.parse import urlparse

# uBlock Origin Lite in the Chrome Web Store:
# https://chromewebstore.google.com/detail/ublock-origin-lite/ddkjiahejlhfcafbddmgiahcphecmpfh
UBOL_ID = "ddkjiahejlhfcafbddmgiahcphecmpfh"
STORE_UPDATE_URL = "https://clients2.google.com/service/update2/crx"
LEVELS = ("basic", "optimal", "complete")

CONFIG = os.environ.get("ADBLOCK_CONFIG", "/etc/pi-streamer/adblock.json")
POLICY_DIRS = [d for d in os.environ.get(
    "CHROMIUM_POLICY_DIRS",
    "/etc/chromium/policies/managed:/etc/chromium-browser/policies/managed").split(":") if d]
POLICY_NAME = "pi-streamer-adblock.json"
MAX_SITES = 100

DEFAULTS = {
    "_help": ("Ad blocking in the TV's browser (uBlock Origin Lite). enabled: true or false. "
              "level: basic, optimal or complete. allow: sites where ads are not blocked. "
              "close_popups: close new windows from other sites by themselves. "
              "popup_allow: sites whose windows are never closed (TV provider sign-in). "
              "Change it with: sudo pi-streamer-adblock on|off|allow <site>|unallow <site>"),
    "enabled": True,
    "level": "optimal",
    "allow": [],
    "close_popups": True,
    "popup_allow": ["adobe.com", "espn.com", "go.com", "disney.com", "disneyplus.com"],
}


class AdblockError(Exception):
    pass


def clean_site(text):
    """Turn what someone typed ("https://www.espn.com/watch/", "ESPN.com") into a bare host name."""
    if not isinstance(text, str) or not text.strip():
        raise AdblockError("enter a site, like espn.com")
    site = text.strip().lower()
    if len(site) > 253:
        raise AdblockError("that site name is too long")
    if "://" not in site:
        site = "https://" + site
    host = urlparse(site).hostname or ""
    if host.startswith("www."):
        host = host[4:]
    if "." not in host or not all(c.isalnum() or c in ".-" for c in host) or ".." in host:
        raise AdblockError("that doesn't look like a site name (try something like espn.com)")
    return host.strip(".")


def read_config(path=CONFIG):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    except json.JSONDecodeError as e:
        raise AdblockError(f"{path} has a typo (line {e.lineno}); fix it or delete it") from e
    if not isinstance(data, dict):
        raise AdblockError(f"{path} should hold a JSON object")
    out = dict(DEFAULTS)
    out.update({k: v for k, v in data.items() if k in DEFAULTS})
    out["enabled"] = out["enabled"] is not False
    out["close_popups"] = out["close_popups"] is not False
    if out["level"] not in LEVELS:
        out["level"] = DEFAULTS["level"]
    allow = []
    for item in out["allow"] if isinstance(out["allow"], list) else []:
        try:
            site = clean_site(item)
        except AdblockError:
            continue
        if site not in allow:
            allow.append(site)
    out["allow"] = allow[:MAX_SITES]
    popup_allow = []
    for item in out["popup_allow"] if isinstance(out["popup_allow"], list) else []:
        try:
            site = clean_site(item)
        except AdblockError:
            continue
        if site not in popup_allow:
            popup_allow.append(site)
    out["popup_allow"] = popup_allow[:MAX_SITES]
    return out


def write_json(path, data, mode=0o644):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp.", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def build_policy(cfg):
    """The Chromium policy that installs (or removes) uBO Lite and sets it up."""
    if not cfg["enabled"]:
        # "removed" uninstalls it, so nothing is filtered at all.
        return {"ExtensionSettings": {UBOL_ID: {"installation_mode": "removed"}}}
    return {
        "ExtensionSettings": {
            UBOL_ID: {
                "installation_mode": "force_installed",
                "update_url": STORE_UPDATE_URL,
                "toolbar_pin": "force_unpinned",
            }
        },
        # Settings uBO Lite reads from its managed storage.
        "3rdparty": {
            "extensions": {
                UBOL_ID: {
                    "disableFirstRunPage": True,
                    "defaultFiltering": cfg["level"],
                    "noFiltering": list(cfg["allow"]),
                    "showBlockedCount": False,
                    "popupBlockMode": True,
                }
            }
        },
    }


def apply(cfg, policy_dirs=None):
    """Write the policy file into every Chromium policy folder."""
    policy = build_policy(cfg)
    for d in policy_dirs if policy_dirs is not None else POLICY_DIRS:
        write_json(os.path.join(d, POLICY_NAME), policy)
    return policy


def restart_browser():
    subprocess.run(["pkill", "-f", "pi-streamer-chromium"], check=False)


def change(action, site=None, path=CONFIG, policy_dirs=None, restart=restart_browser):
    """Make one change, save it, update Chromium, and return the new settings."""
    cfg = read_config(path)
    if action == "on":
        cfg["enabled"] = True
    elif action == "off":
        cfg["enabled"] = False
    elif action == "allow":
        host = clean_site(site)
        if host not in cfg["allow"]:
            if len(cfg["allow"]) >= MAX_SITES:
                raise AdblockError(f"at most {MAX_SITES} sites can be left alone")
            cfg["allow"].append(host)
    elif action == "unallow":
        host = clean_site(site)
        if host not in cfg["allow"]:
            raise AdblockError(f"{host} is not on the list of sites left alone")
        cfg["allow"].remove(host)
    elif action == "popups":
        if site not in ("on", "off"):
            raise AdblockError("popups must be on or off")
        cfg["close_popups"] = site == "on"
        write_json(path, cfg)
        return cfg  # the pop-up guard reads this each second; no restart needed
    elif action == "level":
        if site not in LEVELS:
            raise AdblockError("level must be basic, optimal or complete")
        cfg["level"] = site
    elif action != "apply":
        raise AdblockError(f"unknown action {action!r}")
    if action != "apply":
        write_json(path, cfg)
    apply(cfg, policy_dirs)
    if restart and action != "apply":
        restart()
    return cfg


def status(path=CONFIG):
    cfg = read_config(path)
    return {"enabled": cfg["enabled"], "level": cfg["level"], "allow": cfg["allow"],
            "close_popups": cfg["close_popups"]}


def popup_settings(path=CONFIG):
    """For the pop-up guard: (close pop-ups?, sites whose windows stay open)."""
    try:
        cfg = read_config(path)
    except AdblockError:
        cfg = dict(DEFAULTS)
    return cfg["close_popups"], cfg["popup_allow"] + cfg["allow"]


USAGE = __doc__.split("\n\n")[1]


def main(argv):
    args = argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0 if args else 2
    cmd, rest = args[0], args[1:]
    try:
        if cmd == "status" and not rest:
            s = status()
            print(f"Ad blocker: {'on' if s['enabled'] else 'off'} (uBlock Origin Lite, {s['level']} filtering)")
            print(f"Closing pop-up windows by themselves: {'on' if s['close_popups'] else 'off'}")
            if s["allow"]:
                print("Ads are not blocked on: " + ", ".join(s["allow"]))
            return 0
        if cmd == "apply" and not rest:  # used by install.sh
            change("apply")
            return 0
        if cmd in ("on", "off") and not rest:
            change(cmd)
            print(f"Ad blocker {cmd}. The TV's browser restarts to the menu.")
            return 0
        if cmd in ("allow", "unallow", "level", "popups") and len(rest) == 1:
            cfg = change(cmd, rest[0])
            if cmd == "popups":
                print(f"Pop-up windows from other sites are {'closed by themselves' if cfg['close_popups'] else 'left open'}.")
            elif cmd == "level":
                print(f"Filtering level is now {cfg['level']}.")
            elif cmd == "allow":
                print(f"Ads will not be blocked on {clean_site(rest[0])}.")
            else:
                print(f"Ads will be blocked on {clean_site(rest[0])} again.")
            return 0
    except AdblockError as err:
        print(f"pi-streamer-adblock: {err}", file=sys.stderr)
        return 1
    except PermissionError as err:
        print(f"pi-streamer-adblock: {err.filename}: permission denied (try sudo)", file=sys.stderr)
        return 1
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
