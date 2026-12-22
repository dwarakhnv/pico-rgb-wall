# settings.py - user preferences and WiFi credentials persisted as JSON.

import json

SETTINGS_FILE = "settings.json"
WIFI_FILE = "wifi.json"
MQTT_FILE = "mqtt.json"

DEFAULTS = {
    "on": True,
    "brightness": 40,            # 1..100 %
    "speed": 5,                  # 1..10
    "tri_pattern": "rainbow",    # pattern for the triangles (see engine.PATTERNS)
    "line_pattern": "comet",     # pattern for the lines
    "color1": "#ff3c00",
    "color2": "#0050ff",
    "tz": "US/Eastern",          # for the night schedule, see timekeeping.TIMEZONES
    "favorites": [],             # [{"id", "name", patterns, speed, colours}]
    # Night mode: this look replaces the normal one from start to end.
    "night": {
        "enabled": False,
        "start": "22:00",
        "end": "07:00",
        "on": True,
        "brightness": 10,
        "speed": 2,
        "tri_pattern": "breathe",
        "line_pattern": "off",
        "color1": "#ff3c00",
        "color2": "#200000",
    },
    # Cycle mode: shows the items in turn, a new one every "minutes". An item is
    # a pattern name or the id of a favourite. The speed and colours here are
    # the user's own, for the plain patterns (favourites bring theirs along).
    "cycle": {
        "enabled": False,
        "minutes": 30,
        "items": ["rainbow", "aurora", "wave", "plasma", "ripple"],
        "speed": 5,
        "color1": "#ff3c00",
        "color2": "#0050ff",
    },
}


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    # Write a new file, then swap it in: losing power half-way through can't
    # wipe the saved favourites.
    import os
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    try:
        os.rename(tmp, path)
    except OSError:             # desktop Windows won't rename over a file
        os.remove(path)
        os.rename(tmp, path)


def load():
    s = dict(DEFAULTS)
    for k in ("night", "cycle"):
        s[k] = dict(DEFAULTS[k])
    s["cycle"]["items"] = list(DEFAULTS["cycle"]["items"])
    s["favorites"] = []
    saved = _read_json(SETTINGS_FILE)
    if isinstance(saved, dict):
        for k in DEFAULTS:
            if k in saved and isinstance(saved[k], type(DEFAULTS[k])):
                if k in ("night", "cycle"):
                    for nk in s[k]:
                        if nk in saved[k] and isinstance(saved[k][nk], type(s[k][nk])):
                            s[k][nk] = saved[k][nk]
                else:
                    s[k] = saved[k]
    return s


def save(s):
    _write_json(SETTINGS_FILE, s)


def load_wifi():
    """(ssid, password) or None."""
    w = _read_json(WIFI_FILE)
    if isinstance(w, dict) and w.get("ssid"):
        return w["ssid"], w.get("password", "")
    return None


def save_wifi(ssid, password):
    _write_json(WIFI_FILE, {"ssid": ssid, "password": password})


def forget_wifi():
    import os
    try:
        os.remove(WIFI_FILE)
    except OSError:
        pass


def load_mqtt():
    """Home Assistant's MQTT broker {host, port, user, password} or None."""
    m = _read_json(MQTT_FILE)
    if isinstance(m, dict) and m.get("host"):
        return {"host": m["host"], "port": m.get("port", 1883),
                "user": m.get("user", ""), "password": m.get("password", "")}
    return None


def save_mqtt(m):
    _write_json(MQTT_FILE, m or {})


def hex_to_rgb(h):
    h = str(h).lstrip("#")
    if len(h) != 6:
        return (255, 255, 255)
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return (255, 255, 255)
