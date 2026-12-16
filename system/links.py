#!/usr/bin/env python3
"""Open any link full screen on the TV, and keep the ones you want in the menu.

    sudo pi-streamer-link open <url>              open it on the TV now
    sudo pi-streamer-link add "<name>" <url>      save it as a menu tile
    sudo pi-streamer-link add "<name>" <url> --open   save it and open it
    sudo pi-streamer-link remove "<name>"         take a tile out of the menu
    pi-streamer-link list                         show the saved links

The phone remote (port 8080) has the same controls under "Links".

How opening works: the link is written to /var/lib/pi-streamer/kiosk/open-url and
Chromium is restarted. kiosk.sh takes the link (and deletes the file) as it
starts, so Chromium opens it instead of the menu. Home goes back to the menu.
"""
import json
import os
import subprocess
import sys
import tempfile
from urllib.parse import urlparse

import build_sites

SITES = os.environ.get("SITES_CONFIG", "/etc/pi-streamer/sites.json")
STATE_DIR = os.environ.get("PI_STREAMER_KIOSK_STATE", "/var/lib/pi-streamer/kiosk")
OPEN_FILE = os.path.join(STATE_DIR, "open-url")
APP_DIR = os.environ.get("APP_DIR", "/opt/pi-streamer")
SITES_JS = os.path.join(APP_DIR, "menu", "generated", "sites.js")
MAX_URL = 2000
MAX_NAME = 60
MAX_NOTE = 120

DEFAULT_HELP = (
    "Each entry becomes a tile in the menu. If there is only one entry, the Pi skips the menu "
    "and opens that site directly. name and url are required; category and note are optional. "
    "On the Pi this file lives at /etc/pi-streamer/sites.json. After editing, run: sudo pi-streamer-reload"
)


class LinkError(Exception):
    pass


def normalize_url(text):
    """Tidy up a link typed on a phone. Adds https:// when there's no scheme.

    Raises LinkError for anything that isn't a plain http(s) web address.
    """
    if not isinstance(text, str):
        raise LinkError("the link must be text")
    url = text.strip()
    if not url:
        raise LinkError("enter a link")
    if len(url) > MAX_URL:
        raise LinkError(f"the link is longer than {MAX_URL} characters")
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise LinkError("the link can't contain spaces")
    if "://" not in url:
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise LinkError("only http:// and https:// links can be opened")
    host = parsed.hostname or ""
    if not host or ("." not in host and host != "localhost" and ":" not in host):
        raise LinkError("that doesn't look like a web address")
    return url


def clean_name(name, url):
    name = " ".join(str(name or "").split())
    if not name:
        name = urlparse(url).hostname or url
        if name.startswith("www."):
            name = name[4:]
    if len(name) > MAX_NAME:
        raise LinkError(f"the name is longer than {MAX_NAME} characters")
    return name


# ----- the saved list (sites.json) -----

def read_config(path=SITES):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    except json.JSONDecodeError as e:
        raise LinkError(f"{path} has a typo (line {e.lineno}); fix it before adding links") from e
    if isinstance(data, list):
        data = {"sites": data}
    if not isinstance(data, dict) or not isinstance(data.get("sites", []), list):
        raise LinkError(f'{path} needs a "sites" list')
    data.setdefault("_help", DEFAULT_HELP)
    data.setdefault("sites", [])
    return data


def write_config(data, path=SITES):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".sites.", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def list_links(path=SITES):
    sites, _ = build_sites.load_sites(path)
    return sites


def add_link(name, url, note="", path=SITES):
    """Save a link as a menu tile. A tile with the same name is updated in place.

    Returns (entry, "added" | "updated").
    """
    url = normalize_url(url)
    name = clean_name(name, url)
    note = " ".join(str(note or "").split())[:MAX_NOTE]
    data = read_config(path)
    entry = {"name": name, "url": url}
    if note:
        entry["note"] = note
    for i, old in enumerate(data["sites"]):
        if isinstance(old, dict) and str(old.get("name", "")).strip().casefold() == name.casefold():
            kept = {k: v for k, v in old.items() if k not in ("name", "url", "note")}
            if not note and old.get("note"):
                entry["note"] = old["note"]
            data["sites"][i] = {**entry, **kept}
            write_config(data, path)
            rebuild_menu(path)
            return data["sites"][i], "updated"
    data["sites"].append(entry)
    write_config(data, path)
    rebuild_menu(path)
    return entry, "added"


def remove_link(name, path=SITES):
    data = read_config(path)
    want = " ".join(str(name or "").split()).casefold()
    keep = [s for s in data["sites"]
            if not (isinstance(s, dict) and str(s.get("name", "")).strip().casefold() == want)]
    if len(keep) == len(data["sites"]):
        raise LinkError(f"no saved link called {name!r}")
    if not any(isinstance(s, dict) for s in keep):
        raise LinkError("that's the last link in the menu; add another one before removing it")
    data["sites"] = keep
    write_config(data, path)
    rebuild_menu(path)


def rebuild_menu(path=SITES, out=SITES_JS):
    """Refresh the menu's tile list without interrupting what's playing.
    The menu shows the change the next time it opens (Home)."""
    if not os.path.isdir(os.path.dirname(out)):
        return
    sites, warnings = build_sites.load_sites(path)
    try:
        with open(out, "w", encoding="utf-8") as f:
            f.write(build_sites.render(sites, warnings))
    except OSError:
        pass  # kiosk.sh rebuilds it on the next start anyway


# ----- opening a link on the TV -----

def request_open(url, state_file=OPEN_FILE):
    """Leave the link for kiosk.sh to pick up on its next start."""
    url = normalize_url(url)
    os.makedirs(os.path.dirname(state_file), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".open-url.", dir=os.path.dirname(state_file))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(url + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, state_file)
    return url


def restart_browser():
    subprocess.run(["pkill", "-f", "pi-streamer-chromium"], check=False)


def open_link(url, state_file=OPEN_FILE, restart=restart_browser):
    url = request_open(url, state_file)
    restart()
    return url


def take_pending(state_file=OPEN_FILE):
    """Used by kiosk.sh: return the link waiting to be opened (or None) and clear it."""
    try:
        with open(state_file, encoding="utf-8") as f:
            text = f.read(MAX_URL + 10)
    except FileNotFoundError:
        return None
    try:
        os.unlink(state_file)
    except OSError:
        pass
    try:
        return normalize_url(text)
    except LinkError:
        return None


# ----- command line -----

USAGE = __doc__.split("\n\n")[1]


def main(argv):
    args = argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0 if args else 2
    cmd, rest = args[0], args[1:]
    try:
        if cmd == "list" and not rest:
            sites = list_links()
            if not sites:
                print("No saved links. Add one: sudo pi-streamer-link add \"Name\" https://...")
            for s in sites:
                print(f"{s['name']}\t{s['url']}")
            return 0
        if cmd == "take" and not rest:  # for kiosk.sh
            url = take_pending()
            if url:
                print(url)
            return 0
        if cmd == "open" and len(rest) == 1:
            url = open_link(rest[0])
            print(f"Opening {url} on the TV. Press Home to get back to the menu.")
            return 0
        if cmd == "add" and len(rest) in (2, 3) and (len(rest) == 2 or rest[2] == "--open"):
            entry, how = add_link(rest[0], rest[1])
            print(f"{how.capitalize()} \"{entry['name']}\" in the menu: {entry['url']}")
            if len(rest) == 3:
                open_link(entry["url"])
                print("Opening it on the TV now.")
            return 0
        if cmd == "remove" and len(rest) == 1:
            remove_link(rest[0])
            print(f"Removed \"{rest[0]}\" from the menu.")
            return 0
    except LinkError as err:
        print(f"pi-streamer-link: {err}", file=sys.stderr)
        return 1
    except PermissionError as err:
        print(f"pi-streamer-link: {err.filename}: permission denied (try sudo)", file=sys.stderr)
        return 1
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
