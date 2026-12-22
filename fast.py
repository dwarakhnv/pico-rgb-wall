# fast.py - the two inner loops that keep the light smooth. They run for every
# LED on every frame, so they are compiled to machine code ("viper").
#
# Kept apart from leds.py so that if a MicroPython version can't compile them,
# leds.py notices and uses its plain (unsmoothed) output instead.

try:
    import micropython
except ImportError:             # desktop Python (tests)
    ptr8 = ptr16 = ptr32 = int

    class micropython:
        @staticmethod
        def viper(f):
            return f


@micropython.viper
def ease(target: ptr8, state: ptr16, p: ptr32) -> int:
    """Move state (8.8 fixed point) part of the way to target, so nothing can
    jump from one frame to the next. p = first, end, amount (0..256).
    Returns the sum of the new state."""
    i = p[0]
    end = p[1]
    k = p[2]
    total = 0
    while i < end:
        s = state[i]
        s = s + ((((target[i] << 8) - s) * k) >> 8)
        state[i] = s
        total = total + s
        i += 1
    return total


@micropython.viper
def output(state: ptr16, last: ptr8, dst: ptr8, p: ptr32) -> int:
    """Scale by brightness (0..4096) and write the LED buffer. An LED only
    changes level when the wanted value is clearly past the halfway point, so
    a value sitting between two levels can't flip back and forth.
    p = first, end, brightness, 3 byte offsets, bytes per LED."""
    j = p[0]
    end = p[1]
    sc = p[2]
    stride = p[6]
    k = 0
    while j < end:
        c = 0
        while c < 3:
            x = (state[j] * sc) >> 12
            v = last[j]
            d = x - (v << 8)
            if d > 160:
                v = (x + 128) >> 8
                last[j] = v
            elif d < -160:
                v = (x + 128) >> 8
                last[j] = v
            dst[k + p[3 + c]] = v
            j += 1
            c += 1
        k += stride
    return 0
