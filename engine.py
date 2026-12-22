# engine.py - patterns and show modes.
#
# Triangles and lines each run their own pattern. Every pattern draws into
# the shared RGB frame using the per-LED geometry from layout.py
# (x, y, rad, ang, pos, piece - all 0..255), so the same pattern works with
# whatever layout.json describes.
#
# Adding a pattern: write  def p_name(e, idx, ph)  below, then add it to
# PATTERNS. idx = LED indices to draw, ph = phase that advances with speed.

import math
import config
from settings import hex_to_rgb

try:
    import micropython
except ImportError:          # desktop Python (tests): decorators do nothing
    class micropython:
        @staticmethod
        def native(f):
            return f

try:
    from random import getrandbits
except ImportError:
    from urandom import getrandbits

try:
    from time import ticks_ms, ticks_diff
except ImportError:      # desktop Python
    import time

    def ticks_ms():
        return int(time.time() * 1000)

    def ticks_diff(a, b):
        return a - b


# Hue wheel 0..255 -> r,g,b (3 bytes per hue), built once.
WHEEL = bytearray(768)
for _h in range(256):
    if _h < 85:
        _c = (255 - _h * 3, _h * 3, 0)
    elif _h < 170:
        _c = (0, 255 - (_h - 85) * 3, (_h - 85) * 3)
    else:
        _c = ((_h - 170) * 3, 0, 255 - (_h - 170) * 3)
    WHEEL[_h * 3], WHEEL[_h * 3 + 1], WHEEL[_h * 3 + 2] = _c

# One sine period over 0..255 -> 0..255.
SIN = bytearray(int(127.5 + 127.5 * math.sin(_h * math.pi / 128)) for _h in range(256))


# ---------------------------------------------------------------- patterns
@micropython.native
def _fill(f, idx, r, g, b):
    for i in idx:
        j = i * 3
        f[j] = r
        f[j + 1] = g
        f[j + 2] = b


@micropython.native
def _hue_by(f, idx, coord, ph, mul):
    W = WHEEL
    for i in idx:
        h = ((coord[i] * mul >> 2) - ph) & 255
        h *= 3
        j = i * 3
        f[j] = W[h]
        f[j + 1] = W[h + 1]
        f[j + 2] = W[h + 2]


@micropython.native
def _blend_by(f, idx, coord, ph, c1, c2, sharp):
    """Mix c1/c2 with a moving triangle wave over coord. sharp>1 -> thin bands."""
    r1, g1, b1 = c1
    r2, g2, b2 = c2
    for i in idx:
        v = ((coord[i] << 1) - ph) & 511
        if v > 255:
            v = 511 - v
        v = v * sharp - (sharp - 1) * 255
        if v < 0:
            v = 0
        j = i * 3
        f[j] = r2 + (r1 - r2) * v // 255
        f[j + 1] = g2 + (g1 - g2) * v // 255
        f[j + 2] = b2 + (b1 - b2) * v // 255


@micropython.native
def _glow(f, i, v, c1, c2):
    """One LED: colour 1 at strength v (0..255) over dimmed colour 2."""
    r = c2[0] >> 3
    g = c2[1] >> 3
    b = c2[2] >> 3
    j = i * 3
    f[j] = r + (c1[0] - r) * v // 255
    f[j + 1] = g + (c1[1] - g) * v // 255
    f[j + 2] = b + (c1[2] - b) * v // 255


@micropython.native
def _tail(d, fade):
    """Strength 0..255 at distance d (0..255) behind a moving head: a soft
    front edge, then a tail. Bigger fade = shorter tail."""
    if d > 227:
        return (d - 227) * 9           # just ahead of the head: fading in
    v = 255 - d * fade
    return 0 if v < 0 else v


def p_off(e, idx, ph):
    _fill(e.frame, idx, 0, 0, 0)


def p_solid(e, idx, ph):
    _fill(e.frame, idx, *e.c1)


@micropython.native
def p_gradient(e, idx, ph):
    f = e.frame
    xs = e.lay.x
    r1, g1, b1 = e.c1
    r2, g2, b2 = e.c2
    for i in idx:
        t = xs[i]
        j = i * 3
        f[j] = r1 + (r2 - r1) * t // 255
        f[j + 1] = g1 + (g2 - g1) * t // 255
        f[j + 2] = b1 + (b2 - b1) * t // 255


def p_rainbow(e, idx, ph):
    _hue_by(e.frame, idx, e.lay.x, ph, 4)


def p_rainbow_vertical(e, idx, ph):
    _hue_by(e.frame, idx, e.lay.y, ph, 4)


def p_rainbow_radial(e, idx, ph):
    _hue_by(e.frame, idx, e.lay.rad, ph, 4)


def p_rainbow_spin(e, idx, ph):
    _hue_by(e.frame, idx, e.lay.ang, ph, 4)


def p_rainbow_pieces(e, idx, ph):
    # each piece its own colour, spread evenly round the wheel, slowly rotating
    _hue_by(e.frame, idx, e.lay.piece, ph, e.piece_mul)


def p_color_cycle(e, idx, ph):
    h = (ph & 255) * 3
    _fill(e.frame, idx, WHEEL[h], WHEEL[h + 1], WHEEL[h + 2])


def p_breathe(e, idx, ph):
    v = (e.ph * 2 >> 6) & 511
    v = v if v < 256 else 511 - v
    v = 10 + v * 245 // 255
    r, g, b = e.c1
    _fill(e.frame, idx, r * v // 255, g * v // 255, b * v // 255)


def p_wave(e, idx, ph):
    _blend_by(e.frame, idx, e.lay.x, e.ph * 2 >> 6, e.c1, e.c2, 1)


def p_ripple(e, idx, ph):
    _blend_by(e.frame, idx, e.lay.rad, e.ph * 3 >> 6, e.c1, e.c2, 4)


@micropython.native
def p_comet(e, idx, ph):
    """A colour-1 comet with a fading tail runs along every piece, on colour 2
    dimmed. Follows each piece's data direction."""
    f = e.frame
    pos = e.lay.pos
    c1 = e.c1
    c2 = e.c2
    p = e.ph * 3 >> 6
    for i in idx:
        _glow(f, i, _tail((p - pos[i]) & 255, 3), c1, c2)


@micropython.native
def p_twinkle(e, idx, ph):
    f = e.frame
    sp = e.spark
    r1, g1, b1 = e.c1
    r2, g2, b2 = e.c2
    decay = e.per_frame(4 + e.speed * 2)
    for i in idx:
        s = sp[i]
        s = s - decay if s > decay else 0
        if s == 0 and getrandbits(8) == 0:
            s = 255
        sp[i] = s
        s = (255 - s) * 5 if s > 205 else s * 5 >> 2    # fade in, then out
        if s > 255:
            s = 255
        j = i * 3
        f[j] = r1 + (r2 - r1) * s // 255
        f[j + 1] = g1 + (g2 - g1) * s // 255
        f[j + 2] = b1 + (b2 - b1) * s // 255


@micropython.native
def p_fire(e, idx, ph):
    """Flames licking upwards, hottest at the bottom of the whole piece."""
    f = e.frame
    S = SIN
    xs = e.lay.x
    ys = e.lay.y
    ymul = 51200 // e.ymax          # 200 * 256: scales y so the bottom is 200
    p1 = e.ph * 3 >> 6
    p2 = e.ph * 5 >> 6
    for i in idx:
        x = xs[i]
        y = ys[i]
        h = ((y * ymul >> 8) - 70
             + ((S[(x * 5 + y * 2 + p1) & 255] + S[(y * 4 - x * 9 + p2) & 255]) >> 2))
        if h < 0:
            h = 0
        elif h > 255:
            h = 255
        r = h * 3
        g = (h - 60) * 2
        b = (h - 200) * 2
        j = i * 3
        f[j] = 255 if r > 255 else r
        f[j + 1] = 0 if g < 0 else (200 if g > 200 else g)
        f[j + 2] = 0 if b < 0 else b


@micropython.native
def p_plasma(e, idx, ph):
    """Soft blobs of rainbow colour drifting through each other."""
    f = e.frame
    W = WHEEL
    S = SIN
    xs = e.lay.x
    ys = e.lay.y
    rad = e.lay.rad
    p2 = ph >> 1
    for i in idx:
        h = (S[(xs[i] + ph) & 255] + S[(ys[i] * 2 - p2) & 255]
             + S[(rad[i] + xs[i] - ph) & 255]) >> 1
        h = (h + p2 & 255) * 3
        j = i * 3
        f[j] = W[h]
        f[j + 1] = W[h + 1]
        f[j + 2] = W[h + 2]


@micropython.native
def p_aurora(e, idx, ph):
    """Northern lights: green, teal and violet curtains."""
    f = e.frame
    W = WHEEL
    S = SIN
    xs = e.lay.x
    ys = e.lay.y
    p2 = ph >> 1
    for i in idx:
        x = xs[i]
        y = ys[i]
        a = S[(x + (y >> 1) + p2) & 255]
        v = S[(x * 2 - y - ph) & 255]
        v = 25 + (v * v >> 8) * 230 // 255
        h = (85 + (a * 115 >> 8)) * 3       # green .. violet
        j = i * 3
        f[j] = W[h] * v >> 8
        f[j + 1] = W[h + 1] * v >> 8
        f[j + 2] = W[h + 2] * v >> 8


@micropython.native
def p_spiral(e, idx, ph):
    """Rainbow spiral winding out from the centre."""
    f = e.frame
    W = WHEEL
    ang = e.lay.ang
    rad = e.lay.rad
    for i in idx:
        h = ((ang[i] + rad[i] - ph) & 255) * 3
        j = i * 3
        f[j] = W[h]
        f[j + 1] = W[h + 1]
        f[j + 2] = W[h + 2]


@micropython.native
def p_radar(e, idx, ph):
    """A beam sweeping round the centre with a fading trail."""
    f = e.frame
    ang = e.lay.ang
    c1 = e.c1
    c2 = e.c2
    p = e.ph * 2 >> 6
    for i in idx:
        _glow(f, i, _tail((p - ang[i]) & 255, 2), c1, c2)


@micropython.native
def p_scanner(e, idx, ph):
    """A bright bar gliding left and right."""
    f = e.frame
    xs = e.lay.x
    c1 = e.c1
    c2 = e.c2
    p = (e.ph * 2 >> 6) & 511
    if p > 255:
        p = 511 - p
    c = p * e.xmax // 255
    for i in idx:
        d = xs[i] - c
        if d < 0:
            d = -d
        v = 255 - d * 7
        _glow(f, i, 0 if v < 0 else v, c1, c2)


@micropython.native
def p_rain(e, idx, ph):
    """Drops falling from top to bottom, each column at its own time."""
    f = e.frame
    xs = e.lay.x
    ys = e.lay.y
    c1 = e.c1
    c2 = e.c2
    p = e.ph * 2 >> 6
    for i in idx:
        _glow(f, i, _tail((p + (xs[i] >> 3) * 103 - ys[i]) & 255, 4), c1, c2)


@micropython.native
def p_confetti(e, idx, ph):
    """Random colours popping up everywhere and fading out."""
    f = e.frame
    W = WHEEL
    sp = e.spark
    hue = e.hue
    decay = e.per_frame(2 + e.speed)
    for i in idx:
        s = sp[i]
        s = s - decay if s > decay else 0
        if s == 0 and getrandbits(6) == 0:
            s = 255
            hue[i] = getrandbits(8)
        sp[i] = s
        s = (255 - s) * 5 if s > 205 else s * 5 >> 2    # fade in, then out
        if s > 255:
            s = 255
        h = hue[i] * 3
        j = i * 3
        f[j] = W[h] * s >> 8
        f[j + 1] = W[h + 1] * s >> 8
        f[j + 2] = W[h + 2] * s >> 8


@micropython.native
def p_piece_fade(e, idx, ph):
    """Every piece fades from one random colour to the next, out of step."""
    ph_ = e.piece_hue
    for k in range(len(ph_)):
        t = (ph >> 1) + k * 97
        n = (t >> 8) & 127              # which colour this piece is on
        t = (t & 255) * 2 - 255         # hold for half the time, then fade
        if t < 0:
            t = 0
        a = (n * 89 + k * 57) & 255
        b = (((n + 1) & 127) * 89 + k * 57) & 255
        d = (b - a) & 255               # the short way round the wheel
        if d > 127:
            d -= 256
        ph_[k] = (a + d * t // 255) & 255
    f = e.frame
    W = WHEEL
    pc = e.lay.piece
    for i in idx:
        h = ph_[pc[i]] * 3
        j = i * 3
        f[j] = W[h]
        f[j + 1] = W[h + 1]
        f[j + 2] = W[h + 2]


def p_heartbeat(e, idx, ph):
    # two beats, then a rest
    p = (e.ph * 2 >> 6) & 255
    if p < 50:
        v = SIN[(p * 128 // 50) & 255] * 2 - 255
    elif 60 <= p < 120:
        v = (SIN[((p - 60) * 128 // 60) & 255] * 2 - 255) * 6 // 10
    else:
        v = 0
    v = 12 + max(0, v) * 243 // 255
    r, g, b = e.c1
    _fill(e.frame, idx, r * v // 255, g * v // 255, b * v // 255)


# ---------------------------------------------------------------- transitions
@micropython.native
def _intro(f, idx, xs, ph, edge, mix):
    """Start-up rainbow over the finished frame. LEDs right of edge are dark;
    mix 0 = all rainbow .. 256 = all pattern."""
    W = WHEEL
    for i in idx:
        x = xs[i]
        v = (edge - x) * 8              # soft leading edge
        if v < 0:
            v = 0
        elif v > 256:
            v = 256
        h = ((x - ph) & 255) * 3
        j = i * 3
        for c in range(3):
            a = W[h + c] * v >> 8
            f[j + c] = a + ((f[j + c] - a) * mix >> 8)


@micropython.native
def _wipe(f, idx, xs, edge):
    """Darken everything right of edge, with a soft border."""
    for i in idx:
        v = (edge - xs[i]) * 8
        if v < 256:
            if v < 0:
                v = 0
            j = i * 3
            f[j] = f[j] * v >> 8
            f[j + 1] = f[j + 1] * v >> 8
            f[j + 2] = f[j + 2] * v >> 8


SOFT = 32           # width of the soft edge, in x units (256 / 8)


# (key, label, function) - shown in the web page in this order.
PATTERNS = (
    ("off", "Off", p_off),
    ("solid", "Solid (colour 1)", p_solid),
    ("gradient", "Gradient left to right (colour 1 to 2)", p_gradient),
    ("rainbow", "Rainbow sweep - left to right", p_rainbow),
    ("rainbow_vertical", "Rainbow sweep - top to bottom", p_rainbow_vertical),
    ("rainbow_radial", "Rainbow rings from the centre", p_rainbow_radial),
    ("rainbow_spin", "Rainbow spinning around the centre", p_rainbow_spin),
    ("rainbow_pieces", "Rainbow - one colour per piece", p_rainbow_pieces),
    ("color_cycle", "Colour cycle (everything together)", p_color_cycle),
    ("breathe", "Breathe (colour 1)", p_breathe),
    ("wave", "Wave (colour 1 / 2 flowing)", p_wave),
    ("ripple", "Ripple rings (colour 1 on colour 2)", p_ripple),
    ("comet", "Comet chasing around each piece", p_comet),
    ("twinkle", "Twinkle (colour 2 sparkles on colour 1)", p_twinkle),
    ("fire", "Fire - flames from the bottom", p_fire),
    ("plasma", "Plasma - drifting rainbow blobs", p_plasma),
    ("aurora", "Aurora - green and violet curtains", p_aurora),
    ("spiral", "Rainbow spiral from the centre", p_spiral),
    ("radar", "Radar beam (colour 1 on colour 2)", p_radar),
    ("scanner", "Scanner bar left and right (colour 1 on colour 2)", p_scanner),
    ("rain", "Rain falling (colour 1 on colour 2)", p_rain),
    ("confetti", "Confetti - random colour pops", p_confetti),
    ("piece_fade", "Colour shuffle - each piece fades on its own", p_piece_fade),
    ("heartbeat", "Heartbeat (colour 1)", p_heartbeat),
)
# Patterns that don't use colour 1.
IGNORES_COLOR1 = ("rainbow", "rainbow_vertical", "rainbow_radial", "rainbow_spin",
                  "rainbow_pieces", "color_cycle", "fire", "plasma", "aurora",
                  "spiral", "confetti", "piece_fade")
PATTERN_FN = {k: fn for k, _l, fn in PATTERNS}


def brightness_scale(pct):
    """1..100 % -> 0..4096. Mostly a perceptual (squared) curve. The linear part
    gives low settings more than the one or two steps the LEDs would otherwise
    have there, which is what makes dim fades look like blinking."""
    pct = max(1, min(100, int(pct)))
    return int((1 + 0.2 * pct + 0.0234 * pct * pct) * 4096 / 255)


class Engine:
    def __init__(self, layout, strips):
        self.lay = layout
        self.strips = strips
        self.frame = strips.frame
        self.spark = bytearray(layout.n)
        self.hue = bytearray(layout.n)                  # confetti colours
        self.piece_hue = bytearray(len(layout.pieces))  # colour shuffle
        self.xmax = max(1, max(layout.x))
        self.ymax = max(1, max(layout.y))
        self.piece_mul = 1024 // max(1, len(layout.pieces))
        self.c1 = (255, 60, 0)
        self.c2 = (0, 80, 255)
        self.speed = 5
        self.on = True
        self.scale = 1024
        self.tri_fn = p_rainbow
        self.line_fn = p_comet
        self.ph = 0               # phase accumulator (x64)
        self._last = ticks_ms()
        self.dt = 25              # ms since the previous frame
        # Test modes: None | ("piece", name) | ("walk", start_ms)
        self.test = None
        self.status = None        # None | "setup" | "connecting" (wifi indicator)
        # Start-up rainbow: "wait" until the lights first come on, then the
        # start time in ms, then None for good.
        self._intro_at = "wait" if config.INTRO_SWEEP_MS > 0 else None
        self._off_at = None       # start time of a power-off sweep, or None
        self._next = None         # settings to take over after that sweep
        self._applied = False

    def per_frame(self, amount):
        """An amount meant for a 25 ms frame, adjusted to the real frame time."""
        return max(1, (amount * self.dt + 12) // 25)

    def intro_running(self):
        return self.on and self._intro_at is not None

    def apply(self, s):
        """Take over new settings. Turning off starts the right-to-left sweep,
        during which the old look keeps running."""
        on = bool(s["on"])
        if on:
            self._off_at = None
            self._next = None
        elif self._applied and (self.on or self._off_at is not None):
            if self._off_at is None and config.OFF_SWEEP_MS > 0 and self.test is None:
                self._off_at = ticks_ms()
            self.on = False
            if self._off_at is not None:
                self._next = dict(s)
                return
        self._applied = True
        self.on = on
        self.scale = brightness_scale(s["brightness"])
        self.speed = max(1, min(10, int(s["speed"])))
        self.c1 = hex_to_rgb(s["color1"])
        self.c2 = hex_to_rgb(s["color2"])
        self.tri_fn = PATTERN_FN.get(s["tri_pattern"], p_rainbow)
        self.line_fn = PATTERN_FN.get(s["line_pattern"], p_comet)

    def render(self):
        now = ticks_ms()
        dt = ticks_diff(now, self._last)
        self._last = now
        if dt < 0 or dt > 500:
            dt = 30
        self.dt = dt
        self.ph = (self.ph + dt * self.speed) & 0xFFFFFF
        ph = (self.ph >> 6) & 0xFFFF

        if self.test is not None:
            self._render_test(now)
            self.strips.show(self.scale if self.on else 1024, dt)
            return

        if self._off_at is not None and \
                ticks_diff(now, self._off_at) >= config.OFF_SWEEP_MS:
            self._off_at = None                 # sweep finished: now really off
            nxt = self._next
            self._next = None
            self.apply(nxt)

        if not self.on and self._off_at is None:
            self.strips.clear_frame()
            self._status_overlay(now)
            self.strips.show(1024 if self.status else self.scale, dt)
            return
        self.tri_fn(self, self.lay.tri_leds, ph)
        self.line_fn(self, self.lay.line_leds, ph)
        if self._intro_at is not None:
            self._render_intro(now)
        if self._off_at is not None:
            t = ticks_diff(now, self._off_at)
            edge = (self.xmax + SOFT) - (self.xmax + SOFT) * t // config.OFF_SWEEP_MS
            _wipe(self.frame, self.lay.tri_leds, self.lay.x, edge)
            _wipe(self.frame, self.lay.line_leds, self.lay.x, edge)
        self._status_overlay(now)
        self.strips.show(self.scale, dt)

    def _render_intro(self, now):
        if self._intro_at == "wait":
            self._intro_at = now
        t = ticks_diff(now, self._intro_at)
        sweep = config.INTRO_SWEEP_MS
        full = self.xmax + SOFT
        if t < sweep:
            edge, mix = full * t // sweep, 0
        elif t < sweep + config.INTRO_FADE_MS:
            edge, mix = full, (t - sweep) * 256 // config.INTRO_FADE_MS
        else:
            self._intro_at = None
            return
        for idx in (self.lay.tri_leds, self.lay.line_leds):
            _intro(self.frame, idx, self.lay.x, t >> 3, edge, mix)

    # ------------------------------------------------------------ overlays
    def _status_overlay(self, now):
        if not self.status:
            return
        n = min(config.STATUS_LEDS, self.lay.n)
        v = (now >> 2) & 511
        v = v if v < 256 else 511 - v
        if self.status == "setup":
            c = (0, 0, v)                     # slow blue pulse
        else:
            c = (255, 120, 0) if (now >> 8) & 1 else (0, 0, 0)   # amber blink
        f = self.frame
        for i in range(n):
            f[i * 3], f[i * 3 + 1], f[i * 3 + 2] = c

    def _paint_piece(self, pc, dim=(40, 40, 40)):
        """White body, GREEN first lit LED (data in), RED last LED (data out)."""
        f = self.frame
        first = pc["start"] + pc["skip"]
        for i in range(first, first + pc["lit"]):
            f[i * 3], f[i * 3 + 1], f[i * 3 + 2] = dim
        f[first * 3:first * 3 + 3] = bytes((0, 255, 0))
        last = first + pc["lit"] - 1
        f[last * 3:last * 3 + 3] = bytes((255, 0, 0))

    def _render_test(self, now):
        self.strips.clear_frame()
        kind, arg = self.test
        if kind == "piece":
            pc = self.lay.find(arg)
            if pc:
                self._paint_piece(pc, (120, 120, 120))
        elif kind == "walk":
            k = (ticks_diff(now, arg) // 1500) % max(1, len(self.lay.pieces))
            self._paint_piece(self.lay.pieces[k], (120, 120, 120))
        elif kind == "outputs":
            # every piece on output 0 red, 1 green, 2 blue, 3 white
            cols = ((80, 0, 0), (0, 80, 0), (0, 0, 80), (60, 60, 60))
            for pc in self.lay.pieces:
                self._paint_piece(pc, cols[pc["output"] % 4])

    def test_info(self, now=None):
        """What the wiring test is currently showing (for the web page)."""
        if not self.test:
            return None
        kind, arg = self.test
        if kind == "walk":
            k = (ticks_diff(now or ticks_ms(), arg) // 1500) % max(1, len(self.lay.pieces))
            return {"mode": "walk", "piece": self.lay.pieces[k]["name"], "index": k}
        return {"mode": kind, "piece": arg}
