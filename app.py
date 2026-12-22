# app.py - ties settings, the pattern engine and WiFi together for the web page.
#
# A "look" is on/off, brightness, speed, both patterns and both colours.
#   self.settings  the normal look (saved to flash) + favourites, night config
#   self.live      only while night mode is active: a temporary copy of the
#                  night look. Changes made during the night go here, so the
#                  normal look comes back untouched when night mode ends.
#
# Cycle mode changes the normal look every so often. It waits while night mode
# is active, while the lights are off and during a wiring test.

import settings as settings_mod
import timekeeping
from engine import PATTERN_FN, PATTERNS, ticks_ms, ticks_diff

SAVE_DELAY_MS = 3000        # batch slider drags into one flash write
MAX_FAVORITES = 20
MAX_NAME = 30
MAX_CYCLE_ITEMS = 40
MAX_CYCLE_MINUTES = 24 * 60

LOOK_KEYS = ("on", "brightness", "speed", "tri_pattern", "line_pattern", "color1", "color2")
CYCLE_KEYS = ("speed", "color1", "color2")
FAV_KEYS = ("tri_pattern", "line_pattern", "speed", "color1", "color2")


def _minutes(hhmm):
    """'22:30' -> 1350. Raises ValueError if it isn't a time."""
    h, m = str(hhmm).split(":")
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError("bad time")
    return h * 60 + m


def _clean(k, v):
    """Checked value for a look key. Raises ValueError/TypeError if bad."""
    if k == "on":
        return bool(v)
    if k == "brightness":
        return max(1, min(100, int(v)))
    if k == "speed":
        return max(1, min(10, int(v)))
    if k in ("tri_pattern", "line_pattern"):
        if v in PATTERN_FN:
            return v
    elif k in ("color1", "color2"):
        v = str(v)
        if len(v) == 7 and v[0] == "#":
            int(v[1:], 16)
            return v.lower()
    raise ValueError(k)


def _apply_look(target, d):
    """Copy the valid look values of d into target. "pattern" sets both layers.
    Returns the keys that were set."""
    done = []
    d = dict(d)
    if "pattern" in d:
        both = d.pop("pattern")
        d["tri_pattern"] = both
        d["line_pattern"] = both
    for k in LOOK_KEYS:
        if k in d:
            try:
                target[k] = _clean(k, d[k])
                done.append(k)
            except (ValueError, TypeError):
                pass
    return done


class App:
    MAX_FAVORITES = MAX_FAVORITES
    LOOK_KEYS = LOOK_KEYS

    def __init__(self, layout, strips, engine, wifi=None, layout_error=None):
        self.layout = layout
        self.strips = strips
        self.engine = engine
        self.wifi = wifi
        self.layout_error = layout_error
        self.settings = settings_mod.load()
        self.ha = None              # Home Assistant link, set by main.py
        self.updater = None         # GitHub updates, set by main.py
        self.fav_ver = 0            # goes up when the favourites change
        self.live = None            # the night look while night mode is active
        self._manual = None         # night button: True/False, None = follow schedule
        self._sched = None          # last schedule result, None = time unknown
        self._night_at = None
        self._dirty_at = None
        self._cycle_at = None       # last tick_cycle()
        self._cycle_ms = 0          # how long the current item has been showing
        self._cycle_pos = -1        # its place in the list, -1 = none yet
        c = self.settings["cycle"]
        c["items"] = self._cycle_items(c["items"])
        c["minutes"] = max(1, min(MAX_CYCLE_MINUTES, c["minutes"]))
        self.engine.apply(self.settings)

    # ------------------------------------------------------------ the look
    def look(self):
        """The settings in effect right now."""
        return self.live if self.live is not None else self.settings

    def update(self, d, fav=None):
        """Apply a dict of changes from the web page. Unknown keys and bad
        values are ignored. During night mode they last until it ends.
        fav: the id, when d comes from a favourite."""
        done = _apply_look(self.look(), d)
        if self.live is None:
            self._cycle_changed(done, fav)
        self.engine.apply(self.look())
        if self.live is None:
            self._dirty_at = ticks_ms()
        return self.look_dict()

    def look_dict(self):
        s = self.look()
        return {k: s[k] for k in LOOK_KEYS}

    def save_if_due(self):
        if self._dirty_at is not None and ticks_diff(ticks_ms(), self._dirty_at) > SAVE_DELAY_MS:
            self.save()

    def save(self):
        self._dirty_at = None
        settings_mod.save(self.settings)

    def flush(self):
        """Write pending changes now (before a reboot)."""
        if self._dirty_at is not None:
            self.save()

    # ------------------------------------------------------------ favourites
    def favorite(self, d):
        """{"action": "add", "name"}      save the current look as a new favourite
        {"action": "apply" | "delete" | "update", "id"}   update = overwrite
        {"action": "rename", "id", "name"}
        Returns an error message or None."""
        favs = self.settings["favorites"]
        act = d.get("action")
        name = str(d.get("name") or "").strip()[:MAX_NAME]
        if act in ("add", "rename") and not name:
            return "Give the favourite a name"
        if act == "add":
            if len(favs) >= MAX_FAVORITES:
                return "Favourites are full (%d)" % MAX_FAVORITES
            used = [f["id"] for f in favs]      # lowest free number
            i = 1
            while i in used:
                i += 1
            fav = {"id": i, "name": name}
            favs.append(fav)
        else:
            fav = None
            for f in favs:
                if f["id"] == d.get("id"):
                    fav = f
            if fav is None:
                return "That favourite no longer exists"
        if act == "apply":
            self.update({k: fav[k] for k in FAV_KEYS if k in fav}, fav["id"])
            return None
        if act in ("add", "update"):
            look = self.look()
            for k in FAV_KEYS:
                fav[k] = look[k]
        elif act == "rename":
            fav["name"] = name
        elif act == "delete":
            favs.remove(fav)
            c = self.settings["cycle"]      # its number may be used again
            self._set_cycle_items([i for i in c["items"] if i != fav["id"]])
        else:
            return "unknown action"
        self.fav_ver += 1
        self.save()
        return None

    # ------------------------------------------------------------ night mode
    def set_night(self, d):
        """Change the night schedule / night look. Also takes "tz", and
        "active": true/false for the manual button."""
        n = self.settings["night"]
        changed = _apply_look(n, d)
        save = bool(changed)
        if "enabled" in d:
            n["enabled"] = bool(d["enabled"])
            save = True
        for k in ("start", "end"):
            if k in d:
                try:
                    m = _minutes(d[k])
                    n[k] = "%02d:%02d" % (m // 60, m % 60)
                    save = True
                except (ValueError, TypeError):
                    pass
        if timekeeping.is_timezone(d.get("tz")):
            self.settings["tz"] = d["tz"]
            save = True
        if save:
            self._dirty_at = ticks_ms()
        # Editing the night look while it is showing: show the edit too.
        if self.live is not None and changed:
            for k in changed:
                self.live[k] = n[k]
            self.engine.apply(self.live)
        if "active" in d:
            self._manual = bool(d["active"])
        self.tick_night(force=True)

    def _scheduled(self):
        """Should the schedule have night mode on now? None = time unknown."""
        n = self.settings["night"]
        if not n["enabled"]:
            return False
        if not timekeeping.synced:
            return None
        start, end = _minutes(n["start"]), _minutes(n["end"])
        h, m, _s = timekeeping.local_hms(self.settings["tz"])
        now = h * 60 + m
        if start <= end:                    # e.g. 01:00 -> 06:00 (equal = never)
            return start <= now < end
        return now >= start or now < end    # crosses midnight

    def tick_night(self, force=False):
        now = ticks_ms()
        if not force and self._night_at is not None and ticks_diff(now, self._night_at) < 1000:
            return
        self._night_at = now
        sched = self._scheduled()
        # The manual button wins until the schedule next starts or ends.
        if self._sched is not None and sched is not None and sched != self._sched \
                and not force:
            self._manual = None
        if sched is not None:
            self._sched = sched
        if self._manual is not None and self._manual == sched:
            self._manual = None
        night = self._manual if self._manual is not None else bool(sched)
        if night and self.live is None:
            n = self.settings["night"]
            self.live = {k: n[k] for k in LOOK_KEYS}
            self.engine.apply(self.live)
        elif not night and self.live is not None:
            self.live = None
            self.engine.apply(self.settings)

    # ------------------------------------------------------------ cycle mode
    def _cycle_items(self, items):
        """The valid ones of a list of pattern names and favourite ids."""
        ids = [f["id"] for f in self.settings["favorites"]]
        good = []
        for i in items:
            ok = i in ids if isinstance(i, int) else i in PATTERN_FN and i != "off"
            if ok and i not in good:
                good.append(i)
        return good[:MAX_CYCLE_ITEMS]

    def _set_cycle_items(self, items):
        c = self.settings["cycle"]
        pos = self._cycle_pos
        now = c["items"][pos] if 0 <= pos < len(c["items"]) else None
        c["items"] = items
        if now in items:
            self._cycle_pos = items.index(now)
        elif now is not None:
            self._cycle_pos = pos - 1       # it was removed: carry on from there
        if not items:
            c["enabled"] = False

    def set_cycle(self, d):
        """{"enabled": bool, "minutes": 1..1440, "items": [pattern | favourite id],
        "next": true}. Returns an error message or None."""
        c = self.settings["cycle"]
        items = c["items"]
        if isinstance(d.get("items"), list):
            items = self._cycle_items(d["items"])
        if d.get("enabled") and not items:
            return "Add at least one pattern or favourite first"
        if items != c["items"]:
            self._set_cycle_items(items)
        try:
            c["minutes"] = max(1, min(MAX_CYCLE_MINUTES, int(float(d["minutes"]))))
        except (KeyError, ValueError, TypeError):
            pass
        if "enabled" in d and bool(d["enabled"]) != c["enabled"]:
            c["enabled"] = bool(d["enabled"])
            if c["enabled"]:
                for k in CYCLE_KEYS:
                    c[k] = self.settings[k]
                self._cycle_pos = -1
                self._cycle_ms = MAX_CYCLE_MINUTES * 60000      # first one at once
        if d.get("next") and c["enabled"]:
            self._cycle_ms = MAX_CYCLE_MINUTES * 60000
        self._dirty_at = ticks_ms()
        self.tick_cycle(force=True)
        return None

    def _cycle_changed(self, done, fav):
        """Someone picked something by hand while cycling: it stays for a full
        turn, and the cycle carries on after it if it is in the list."""
        c = self.settings["cycle"]
        if not c["enabled"]:
            return
        s = self.settings
        if fav is None:
            for k in CYCLE_KEYS:
                if k in done:
                    c[k] = s[k]
        for k in done:
            if k not in ("on", "brightness", "speed"):
                self._cycle_ms = 0
        item = fav
        if fav is None and "tri_pattern" in done and s["tri_pattern"] == s["line_pattern"]:
            item = s["tri_pattern"]
        if item in c["items"]:
            self._cycle_pos = c["items"].index(item)

    def cycle_paused(self):
        """Why the cycle is waiting: "night", "off", "test" or None."""
        if self.live is not None:
            return "night"
        if not self.settings["on"]:
            return "off"
        return "test" if self.engine.test else None

    def tick_cycle(self, force=False):
        now = ticks_ms()
        if self._cycle_at is None:
            self._cycle_at = now
        dt = ticks_diff(now, self._cycle_at)
        if not force and 0 <= dt < 500:
            return
        self._cycle_at = now
        c = self.settings["cycle"]
        if not c["enabled"] or not c["items"] or self.cycle_paused():
            return
        self._cycle_ms += max(0, dt)
        if self._cycle_ms < c["minutes"] * 60000:
            return
        self._cycle_ms = 0
        self._cycle_pos = (self._cycle_pos + 1) % len(c["items"])
        item = c["items"][self._cycle_pos]
        look = {k: c[k] for k in CYCLE_KEYS}
        if isinstance(item, int):
            for f in self.settings["favorites"]:
                if f["id"] == item:
                    look.update({k: f[k] for k in FAV_KEYS if k in f})
        else:
            look["pattern"] = item
        _apply_look(self.settings, look)
        # Not saved: writing to flash at every change would wear it out.
        self.strips.soften()
        self.engine.apply(self.settings)

    def cycle_state(self):
        c = self.settings["cycle"]
        on = c["enabled"]
        left = max(0, c["minutes"] * 60000 - self._cycle_ms) // 1000
        return {"enabled": on, "minutes": c["minutes"], "items": c["items"],
                "paused": self.cycle_paused() if on else None,
                "left_s": left if on else None}

    # ------------------------------------------------------------ wiring test
    def set_test(self, d):
        e = self.engine
        mode = d.get("mode")
        if mode == "piece" and self.layout.find(d.get("piece", "")):
            e.test = ("piece", d["piece"])
        elif mode == "walk":
            e.test = ("walk", ticks_ms())
        elif mode == "outputs":
            e.test = ("outputs", None)
        else:
            e.test = None
        return e.test_info()

    # ------------------------------------------------------------ status
    def tick_status(self):
        """Mirror the WiFi state onto the status LEDs. Only until it has been
        connected once: a later WiFi drop-out must not disturb the lights."""
        w = self.wifi
        if w is None or w.was_connected:
            self.engine.status = None
        elif w.state == "setup":
            self.engine.status = "connecting" if w.joining else "setup"
        elif w.state in ("connecting", "lost"):
            self.engine.status = "connecting"
        else:
            self.engine.status = None

    def state(self):
        now = None
        if timekeeping.synced:
            now = "%02d:%02d" % timekeeping.local_hms(self.settings["tz"])[:2]
        return {"settings": self.look_dict(),
                "favorites": self.settings["favorites"],
                "night": {"active": self.live is not None,
                          "manual": self._manual is not None,
                          "config": self.settings["night"]},
                "cycle": self.cycle_state(),
                "tz": self.settings["tz"],
                "time": now,
                "patterns": [[k, label] for k, label, _f in PATTERNS],
                "wifi": self.wifi.status() if self.wifi else None,
                "ha": self.ha.status() if self.ha else None,
                "update": self.updater.status() if self.updater else None,
                "test": self.engine.test_info(),
                "power": [{"pin": o.pin, "ma": o.est_ma, "max_ma": o.max_ma,
                           "limited": o.limited} for o in self.strips.outputs],
                "layout_error": self.layout_error}
