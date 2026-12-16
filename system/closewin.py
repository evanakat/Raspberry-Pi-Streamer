#!/usr/bin/env python3
"""Close the pop-up window (or tab) in front on the TV, leaving the stream behind it.

    pi-streamer-close          close the window in front (like Ctrl+W)
    pi-streamer-close --all    restart the browser and go back to the menu

It asks the remote service (the phone remote on this Pi) to press Ctrl+W, so
it works over SSH without a keyboard plugged in.
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request


def remote_port(env_file="/etc/pi-streamer/remote.env"):
    port = os.environ.get("WEB_REMOTE_PORT")
    if not port:
        try:
            with open(env_file, encoding="utf-8") as f:
                for line in f:
                    key, _, value = line.strip().partition("=")
                    if key == "WEB_REMOTE_PORT":
                        port = value.strip().strip('"\'')
        except OSError:
            pass
    try:
        return int(port or 8080)
    except ValueError:
        return 8080


def press(button, port=None, timeout=5):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port or remote_port()}/api",
        data=json.dumps({"button": button}).encode(),
        headers={"Content-Type": "application/json", "X-Pi-Remote": "1"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def main(argv):
    args = argv[1:]
    if args in (["-h"], ["--help"]):
        print(__doc__.split("\n\n")[1])
        return 0
    if args == ["--all"]:
        subprocess.run(["pkill", "-f", "pi-streamer-chromium"], check=False)
        print("Restarting the browser; the menu comes back in a few seconds.")
        return 0
    if args:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    try:
        press("close")
    except (urllib.error.URLError, OSError, ValueError) as err:
        print(f"pi-streamer-close: the remote service isn't answering ({err}).", file=sys.stderr)
        print("Use pi-streamer-close --all to restart the browser instead.", file=sys.stderr)
        return 1
    print("Closed the window in front. If it was the last one, the menu comes back.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
