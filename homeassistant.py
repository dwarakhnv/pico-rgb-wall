# homeassistant.py - what the NanoPixel offers in Home Assistant (ha_link.py
# does the talking):
#
#   light    on/off, brightness, colour 1, patterns as "effects"
#   selects  Pattern (both layers), Triangles, Lines
#   numbers  Speed, Cycle interval (minutes)
#   switches Night mode, Cycle mode                update  Firmware
#   scenes   one per favourite

import json
import naming
from engine import PATTERNS, IGNORES_COLOR1
from ha_link import HaLink
from settings import hex_to_rgb


def _pattern_name(key):
    n = key.replace("_", " ")
    return n[0].upper() + n[1:]


NAME = {k: _pattern_name(k) for k, _l, _f in PATTERNS}
KEY = {NAME[k]: k for k in NAME}
LAYER_OPTIONS = [NAME[k] for k, _l, _f in PATTERNS]
BOTH_OPTIONS = [n for n in LAYER_OPTIONS if KEY[n] != "off"]


class HomeAssistant(HaLink):
    BASE = "nanopixel"

    def __init__(self, app, wifi, updater=None):
        super().__init__(wifi, updater)
        self.app = app

    def look(self):
        d = self.app.look()
        return [d[k] for k in self.app.LOOK_KEYS] + [self.app.live is not None] + self._cycle()

    def _cycle(self):
        c = self.app.settings["cycle"]
        return [c["enabled"], c["minutes"]]

    def values(self):
        s = self.app.look_dict()
        tri, line = s["tri_pattern"], s["line_pattern"]
        both = NAME[tri] if tri == line and tri != "off" else None
        r, g, b = hex_to_rgb(s["color1"])
        return {"state": "ON" if s["on"] else "OFF",
                "brightness": s["brightness"],
                "color_mode": "rgb",
                "color": {"r": r, "g": g, "b": b},
                "effect": both,
                "pattern": both or "None",      # "None" = unknown (they differ)
                "tri": NAME[tri],
                "line": NAME[line],
                "speed": s["speed"],
                "night": "ON" if self.app.live is not None else "OFF",
                "cycle": "ON" if self._cycle()[0] else "OFF",
                "cycle_minutes": self._cycle()[1]}

    def entities(self):
        yield "light", "light", {
            "name": None, "schema": "json", "brightness": True,
            "brightness_scale": 100, "supported_color_modes": ["rgb"],
            "effect": True, "effect_list": BOTH_OPTIONS,
            "flash": False, "transition": False, "icon": "mdi:triangle-outline"}
        yield "select", "pattern", {"name": "Pattern", "options": BOTH_OPTIONS,
                                    "icon": "mdi:palette"}
        yield "select", "tri", {"name": "Triangles", "options": LAYER_OPTIONS,
                                "icon": "mdi:triangle-outline"}
        yield "select", "line", {"name": "Lines", "options": LAYER_OPTIONS,
                                 "icon": "mdi:vector-line"}
        yield "number", "speed", {"name": "Speed", "min": 1, "max": 10, "step": 1,
                                  "icon": "mdi:speedometer"}
        yield "switch", "night", {"name": "Night mode", "icon": "mdi:weather-night"}
        yield "switch", "cycle", {"name": "Cycle mode", "icon": "mdi:autorenew"}
        yield "number", "cycle_minutes", {
            "name": "Cycle interval", "min": 1, "max": 1440, "step": 1, "mode": "box",
            "unit_of_measurement": "min", "icon": "mdi:timer-sync-outline"}

    def extras_version(self):
        return self.app.fav_ver + 1

    def extras(self):
        """One scene per favourite; None removes unused ones, also those deleted
        while Home Assistant was unreachable."""
        me = naming.name() + " " if naming.custom() else ""
        favs = {f["id"]: f["name"] for f in self.app.settings["favorites"]}
        for i in range(1, max([self.app.MAX_FAVORITES] + list(favs)) + 1):
            # No "device" here: Home Assistant would put its name in front, and
            # "activate Movie Night" is nicer to say. Lights with a name
            # of their own do get it: there may be several with a "Movie Night".
            yield "scene", "fav%d" % i, {
                "name": me + favs[i], "unique_id": "%s_fav%d" % (self.id, i),
                "command_topic": self.id + "/favorite/set", "payload_on": str(i),
                "availability_topic": self.status_topic,
                "icon": "mdi:star"} if i in favs else None

    def command(self, what, payload):
        app = self.app
        if what == "light":
            d = json.loads(payload)
            ch = {}
            if "state" in d:
                ch["on"] = d["state"] == "ON"
            if "brightness" in d:
                ch["brightness"] = d["brightness"]
            if d.get("effect") in KEY:
                ch["pattern"] = KEY[d["effect"]]
            col = d.get("color")
            if isinstance(col, dict):
                ch["color1"] = "#%02x%02x%02x" % tuple(
                    max(0, min(255, int(col[k]))) for k in ("r", "g", "b"))
                if "pattern" not in ch:
                    # Rainbow-type patterns ignore the colour: go solid there,
                    # so "make it blue" really does.
                    look = app.look()
                    for k in ("tri_pattern", "line_pattern"):
                        if look[k] in IGNORES_COLOR1:
                            ch[k] = "solid"
            app.update(ch)
        elif what == "pattern":
            app.update({"pattern": KEY[payload]})
        elif what in ("tri", "line"):
            app.update({what + "_pattern": KEY[payload]})
        elif what == "speed":
            app.update({"speed": int(float(payload))})
        elif what == "night":
            app.set_night({"active": payload == "ON"})
        elif what == "cycle":
            err = app.set_cycle({"enabled": payload == "ON"})
            if err:
                print("[ha] cycle:", err)
        elif what == "cycle_minutes":
            app.set_cycle({"minutes": payload})
        elif what == "favorite":
            if app.favorite({"action": "apply", "id": int(payload)}) is None:
                app.update({"on": True})
