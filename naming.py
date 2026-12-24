# naming.py - this Pico's own name, so that several can live on one network.
# (Same file in every light project.)
#
# "Kitchen Clock" is one name with three uses:
#   http://kitchen-clock.local     the address of the web page
#   Kitchen Clock                  the device in Home Assistant
#   kitchen-clock                  what the router lists
#
# It is stored in name.json on the Pico. Without that file the project's own
# DEVICE_NAME and HOSTNAME from config.py apply.

import config
import settings

NAME_FILE = "name.json"
MAX_NAME = 30


def to_host(name):
    """'Kitchen Clock' -> 'kitchen-clock'. "" if nothing usable is left."""
    out = ""
    for c in name.lower():
        if "a" <= c <= "z" or "0" <= c <= "9":
            out += c
        elif c != "'" and out and out[-1] != "-":
            out += "-"
    return out.strip("-")


def _load():
    d = settings._read_json(NAME_FILE)
    n = d.get("name") if isinstance(d, dict) else None
    return n if isinstance(n, str) and to_host(n) else None


_own = _load()


def custom():
    """True when the owner gave it a name."""
    return _own is not None


def name():
    return _own or config.DEVICE_NAME


def host():
    """The name in front of .local"""
    return to_host(_own) if _own else config.HOSTNAME


def save(text):
    """Set the name; empty goes back to the standard one. Returns an error
    message or None."""
    global _own
    n = " ".join(str(text or "").split())
    if n.lower().endswith(".local"):
        n = n[:-6]
    n = n[:MAX_NAME].strip()
    if n and not to_host(n):
        return "Use at least one letter (a-z) or number"
    _own = None if not n or n == config.DEVICE_NAME else n
    settings._write_json(NAME_FILE, {"name": _own})
    return None
