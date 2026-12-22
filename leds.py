# leds.py - WS2812B output on one or more data pins.
#
# Each data pin gets its own PIO state machine fed by DMA, so all outputs
# transmit in parallel in the background and the CPU (and WiFi) stay free.
# ~600 pixels through the stock neopixel module would block interrupts for
# ~18 ms every frame, which makes WiFi flaky.
#
# Everything draws into one shared RGB frame (3 bytes per LED, in chain order
# across all outputs). show() eases every change in, applies brightness + the
# per-output power limit, and sends it.

from array import array
import config

try:
    import micropython
except ImportError:          # desktop Python (tests): decorators do nothing
    class micropython:
        @staticmethod
        def native(f):
            return f

try:
    import fast
except Exception as e:
    print("smooth output unavailable:", repr(e))
    fast = None

try:
    import rp2
    import uctypes
    from machine import Pin
    HW = True
except ImportError:
    HW = False


if HW:
    @rp2.asm_pio(sideset_init=rp2.PIO.OUT_LOW, out_shiftdir=rp2.PIO.SHIFT_LEFT,
                 autopull=True, pull_thresh=24, fifo_join=rp2.PIO.JOIN_TX)
    def _ws2812():
        T1 = 2
        T2 = 5
        T3 = 3
        wrap_target()
        label("bitloop")
        out(x, 1)               .side(0)    [T3 - 1]
        jmp(not_x, "do_zero")   .side(1)    [T1 - 1]
        jmp("bitloop")          .side(1)    [T2 - 1]
        label("do_zero")
        nop()                   .side(0)    [T2 - 1]
        wrap()


# Byte offsets inside each 32-bit word (little-endian, top 24 bits are sent
# MSB first): byte 3 goes out first, then 2, then 1.
_ORDER = {"GRB": (2, 3, 1), "RGB": (3, 2, 1), "BRG": (2, 1, 3),
          "RBG": (3, 1, 2), "GBR": (1, 3, 2), "BGR": (1, 2, 3)}


@micropython.native
def _convert(frame, start, count, dst, scale, ro, go, bo, stride):
    j = start * 3
    k = 0
    end = count * stride
    while k < end:
        dst[k + ro] = (frame[j] * scale) >> 8
        dst[k + go] = (frame[j + 1] * scale) >> 8
        dst[k + bo] = (frame[j + 2] * scale) >> 8
        j += 3
        k += stride


class _Output:
    """One data pin. Tries, in order: PIO+DMA, PIO, the stock neopixel module
    (what the clock uses), and finally no output - so an LED problem can never
    stop WiFi and the web page from starting."""

    def __init__(self, pin, sm_id, start, count, max_ma):
        self.pin = pin
        self.start = start
        self.count = count
        self.max_ma = max_ma or config.DEFAULT_MAX_MA
        self.est_ma = 0
        self.limited = False
        self.limit = 1.0        # power limiter: share of the brightness allowed
        self.cur = 0
        self.dma = None
        self.sm = None
        self.np = None
        self.stride = 4
        self.driver = "none"
        self.error = None
        n = max(1, count)
        want = getattr(config, "LED_DRIVER", "auto")
        if HW and want in ("auto", "pio"):
            try:
                self._init_pio(pin, sm_id, n)
                return
            except Exception as e:
                self.error = "PIO: %r" % e
                print("GP%d PIO driver failed (%r), trying neopixel" % (pin, e))
                self._release()
        if HW and want != "off":
            try:
                from neopixel import NeoPixel
                self.np = NeoPixel(Pin(pin, Pin.OUT), n)
                self.bytes = [self.np.buf, self.np.buf]
                self.stride = 3
                self.driver = "neopixel"
                return
            except Exception as e:
                self.error = (self.error + "; " if self.error else "") + "neopixel: %r" % e
                print("GP%d neopixel driver failed (%r): LEDs disabled" % (pin, e))
                self.np = None
        self.bytes = [bytearray(4 * n), bytearray(4 * n)]
        self.driver = ("off" if want == "off" else "none") if HW else "sim"

    def _init_pio(self, pin, sm_id, n):
        self.words = [array("I", [0] * n), array("I", [0] * n)]
        self.bytes = [uctypes.bytearray_at(uctypes.addressof(w), 4 * n) for w in self.words]
        self.sm = rp2.StateMachine(sm_id, _ws2812, freq=8_000_000, sideset_base=Pin(pin))
        self.sm.active(1)
        self.driver = "pio"
        if getattr(config, "LED_DRIVER", "auto") != "auto":
            return
        try:
            pio, smn = sm_id // 4, sm_id % 4
            self.fifo = 0x50200010 + pio * 0x100000 + smn * 4     # PIOx TXFn
            self.dma = rp2.DMA()
            self.ctrl = self.dma.pack_ctrl(size=2, inc_write=False, treq_sel=pio * 8 + smn)
            self.driver = "pio+dma"
        except Exception as e:
            print("DMA unavailable on GP%d, using PIO writes:" % pin, e)
            self.dma = None

    def _release(self):
        try:
            if self.dma:
                self.dma.close()
        except Exception:
            pass
        try:
            if self.sm:
                self.sm.active(0)
        except Exception:
            pass
        self.dma = None
        self.sm = None

    def offsets(self, order):
        """Byte offsets of r, g, b inside one LED's slot in the out buffer."""
        if self.stride == 4:
            return order
        return (3 - order[0], 3 - order[1], 3 - order[2])   # neopixel: wire order

    def send(self):
        if self.count == 0:
            return
        if self.np is not None:
            self.np.write()
            return
        if self.sm is None:
            return
        buf = self.words[self.cur]
        if self.dma is not None:
            while self.dma.active():     # previous frame still going out (rare)
                pass
            self.dma.config(read=buf, write=self.fifo, count=self.count,
                            ctrl=self.ctrl, trigger=True)
        else:
            self.sm.put(buf)
        self.cur ^= 1           # draw the next frame into the other buffer


EASE_MS = 60            # how long one LED takes to follow a sudden change
SCALE_MS = 250          # same for the overall brightness
SOFT_EASE_MS = 1200     # ... and after soften(), for a slow cross-fade
RELEASE_MS = 1500       # how slowly the power limiter lets go again


class Strips:
    def __init__(self, layout):
        self.n = layout.n
        self.frame = bytearray(3 * self.n)
        self._zero = bytes(3 * self.n)
        self._order = _ORDER.get(config.COLOR_ORDER, _ORDER["GRB"])
        self.outputs = [_Output(o["pin"], o["sm"], o["start"], o["count"], o["max_ma"])
                        for o in layout.outputs]
        self._scale = 0.0
        self._state = array("H", [0] * (3 * self.n))    # what is shown, 8.8 fixed point
        self._last = bytearray(3 * self.n)      # the level each LED has now
        self._p = array("i", [0] * 7)
        self._ease = EASE_MS
        self.smooth = fast is not None

    def soften(self):
        """Fade slowly into whatever is shown next, instead of quickly."""
        self._ease = SOFT_EASE_MS

    def clear_frame(self):
        self.frame[:] = self._zero

    def show(self, scale, dt=25):
        """Send the frame. scale: 0..4096 overall brightness, dt: ms since the
        previous frame. Every change is eased in, so nothing ever jumps."""
        self._scale += (scale - self._scale) * dt / (SCALE_MS + dt)
        if abs(scale - self._scale) < 1:
            self._scale = scale
        self._ease += (EASE_MS - self._ease) * dt / (SOFT_EASE_MS + dt)
        ease = int(self._ease)
        p = self._p
        mv = memoryview(self.frame)
        for o in self.outputs:
            if o.count == 0:
                continue
            p[0] = o.start * 3
            p[1] = (o.start + o.count) * 3
            if self.smooth:
                p[2] = max(1, dt * 256 // (ease + dt))
                total = fast.ease(self.frame, self._state, p) >> 8
            else:
                total = sum(mv[p[0]:p[1]])
            # Power limit: dims at once when needed, lets go slowly, so it
            # doesn't make the brightness pump along with the pattern.
            idle = o.count * config.IDLE_MA_PER_LED
            full = total * self._scale * config.MA_PER_CHANNEL / (255 * 4096)
            need = 1.0
            if full + idle > o.max_ma:
                need = max(0, o.max_ma - idle) / full
            if need < o.limit:
                o.limit = need
            else:
                o.limit += (need - o.limit) * dt / (RELEASE_MS + dt)
            o.limited = o.limit < 0.98
            o.est_ma = int(full * o.limit) + idle
            s = int(self._scale * o.limit)
            ro, go, bo = o.offsets(self._order)
            # Safe while DMA still sends the previous frame: it reads the other buffer.
            if self.smooth:
                p[2], p[3], p[4], p[5], p[6] = s, ro, go, bo, o.stride
                fast.output(self._state, self._last, o.bytes[o.cur], p)
            else:
                _convert(self.frame, o.start, o.count, o.bytes[o.cur], s >> 4,
                         ro, go, bo, o.stride)
        for o in self.outputs:
            o.send()

    def off(self):
        self.clear_frame()
        self.show(0)
