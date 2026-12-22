# layout.py - turns layout.json (pieces + wiring) into per-LED geometry.
#
# layout.json describes:
#   "pieces":  every triangle / line, its LED count and its shape as a "path"
#              of corner points listed IN DATA ORDER (first point = where the
#              data wire enters, then the way the pixels run).
#              OR exact per-LED coordinates in "pixels" (in data order) - this
#              is what PixelLayoutMapper exports; then "path" is just the outline.
#   "outputs": each Pico data pin and the order pieces are chained on it.
#
# Coordinates are in any unit you like (cm, inches, grid squares), x to the
# right and y DOWN, as seen from the FRONT. See LAYOUT_GUIDE.md.
#
# Every LED gets 0..255 values the patterns use:
#   x, y   position (aspect ratio kept)
#   rad    distance from the centre of the whole piece
#   ang    angle around the centre
#   pos    position along its own piece (0 at data-in .. 255 at the end)
#   piece  index of the piece it belongs to

import json
import math
from array import array

LAYOUT_FILE = "layout.json"


def _place(path, closed, n, counts=None):
    """Spread n LEDs along a polyline. Returns a list of (x, y)."""
    pts = [(float(p[0]), float(p[1])) for p in path]
    segs = list(zip(pts, pts[1:]))
    if closed:
        segs.append((pts[-1], pts[0]))
    if not segs or n <= 0:
        return [pts[0]] * max(0, n)
    if counts:
        if len(counts) != len(segs) or sum(counts) != n:
            raise ValueError("counts %r must have one entry per side and add up to %d"
                             % (counts, n))
        alloc = [int(c) for c in counts]
    else:
        lens = [math.sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) for a, b in segs]
        total = sum(lens) or 1.0
        raw = [n * l / total for l in lens]
        alloc = [int(r) for r in raw]
        order = sorted(range(len(raw)), key=lambda k: alloc[k] - raw[k])
        for k in order[:n - sum(alloc)]:
            alloc[k] += 1
    out = []
    for (a, b), c in zip(segs, alloc):
        for k in range(c):
            t = (k + 0.5) / c
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


class Layout:
    def __init__(self, data):
        pieces = data["pieces"]
        # y grows downwards here (like the screen); flip exports made with y up
        ysign = -1.0 if data.get("y_axis") == "up" else 1.0
        self.pieces = []
        self.outputs = []
        xy = []                 # (x, y) per LED, None for dark/skipped LEDs
        seen = set()
        idx = 0
        for oi, o in enumerate(data["outputs"]):
            ostart = idx
            for name in o["chain"]:
                if name in seen:
                    raise ValueError("%s appears twice in the chains" % name)
                if name not in pieces:
                    raise ValueError("chain lists %s but it isn't in pieces" % name)
                seen.add(name)
                p = pieces[name]
                skip = int(p.get("skip", 0))          # dark LEDs before the first lit one
                skip_end = int(p.get("skip_end", 0))  # dark LEDs after the last lit one
                pix = p.get("pixels")                 # exact per-LED coordinates
                if pix:                               # (PixelLayoutMapper export)
                    pix = [(float(q[0]), float(q[1]) * ysign) for q in pix]
                    n = int(p.get("leds", len(pix) + skip + skip_end))
                    if n != len(pix) + skip + skip_end:
                        raise ValueError("%s: leds=%d but %d pixels (+%d skipped)"
                                         % (name, n, len(pix), skip + skip_end))
                else:
                    n = int(p["leds"])
                path = [[float(q[0]), float(q[1]) * ysign] for q in p.get("path") or []]
                if not path and pix:
                    path = [list(pix[0]), list(pix[-1])] if len(pix) > 1 else [list(pix[0])]
                if not path:
                    raise ValueError("%s needs a path or pixels" % name)
                kind = p.get("type") or ("triangle" if len(path) == 3 else "line")
                closed = p.get("closed", kind == "triangle")
                lit = n - skip - skip_end
                if lit <= 0:
                    raise ValueError("%s has no lit LEDs" % name)
                xy.extend([None] * skip)
                xy.extend(pix if pix else _place(path, closed, lit, p.get("counts")))
                xy.extend([None] * skip_end)
                self.pieces.append({"name": name, "type": kind, "output": oi,
                                    "start": idx, "count": n, "skip": skip,
                                    "lit": lit, "closed": closed, "path": path})
                idx += n
            self.outputs.append({"pin": int(o["pin"]), "sm": int(o.get("sm", oi)),
                                 "start": ostart, "count": idx - ostart,
                                 "max_ma": int(o.get("max_ma", 0)),
                                 "chain": list(o["chain"])})
        unused = [k for k in pieces if k not in seen]
        if unused:
            print("layout: pieces not in any chain (ignored):", unused)
        self.n = idx
        self._geometry(xy)

    def _geometry(self, xy):
        n = self.n
        pts = [p for p in xy if p is not None] or [(0.0, 0.0)]
        allp = pts + [(float(q[0]), float(q[1])) for pc in self.pieces for q in pc["path"]]
        minx = min(p[0] for p in allp)
        maxx = max(p[0] for p in allp)
        miny = min(p[1] for p in allp)
        maxy = max(p[1] for p in allp)
        span = max(maxx - minx, maxy - miny) or 1.0
        self.bounds = (minx, miny, maxx, maxy)
        self._norm = (minx, miny, span)
        cx = (minx + maxx) / 2
        cy = (miny + maxy) / 2
        maxr = max(math.sqrt((p[0] - cx) ** 2 + (p[1] - cy) ** 2) for p in pts) or 1.0

        self.x = bytearray(n)
        self.y = bytearray(n)
        self.rad = bytearray(n)
        self.ang = bytearray(n)
        self.pos = bytearray(n)
        self.piece = bytearray(n)
        tri = []
        line = []
        for pi, pc in enumerate(self.pieces):
            first = pc["start"] + pc["skip"]
            for k in range(pc["lit"]):
                i = first + k
                px, py = xy[i]
                self.x[i] = min(255, int((px - minx) * 255 / span + 0.5))
                self.y[i] = min(255, int((py - miny) * 255 / span + 0.5))
                dx, dy = px - cx, py - cy
                self.rad[i] = min(255, int(math.sqrt(dx * dx + dy * dy) * 255 / maxr + 0.5))
                self.ang[i] = int((math.atan2(dy, dx) / (2 * math.pi) + 1.0) * 256) & 255
                self.pos[i] = k * 256 // pc["lit"]
                self.piece[i] = pi
                (tri if pc["type"] == "triangle" else line).append(i)
        self.tri_leds = array("H", tri)
        self.line_leds = array("H", line)

    def find(self, name):
        for pc in self.pieces:
            if pc["name"] == name:
                return pc
        return None

    def describe(self):
        """Compact JSON-able summary for the web page's layout preview."""
        minx, miny, span = self._norm

        def norm(p):
            return [round((p[0] - minx) * 1000 / span), round((p[1] - miny) * 1000 / span)]

        return {"n": self.n,
                "outputs": [{"pin": o["pin"], "start": o["start"], "count": o["count"],
                             "chain": o["chain"]} for o in self.outputs],
                "pieces": [{"name": pc["name"], "type": pc["type"], "output": pc["output"],
                            "start": pc["start"], "count": pc["count"], "skip": pc["skip"],
                            "lit": pc["lit"], "closed": pc["closed"],
                            "path": [norm(p) for p in pc["path"]]} for pc in self.pieces],
                # per-LED x,y 0..255 so the page can draw every pixel
                "x": list(self.x), "y": list(self.y)}


def load(path=LAYOUT_FILE):
    with open(path) as f:
        return Layout(json.load(f))
