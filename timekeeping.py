# timekeeping.py - (shared with the clock project, but the NTP sync is async)
# NTP sync, timezones and daylight saving, without any tz
# database (MicroPython has none). Also provides ticks_* fallbacks so the
# logic can be tested on desktop Python.

import time

try:
    from time import ticks_ms, ticks_diff, ticks_add
except ImportError:  # desktop Python
    def ticks_ms():
        return int(time.time() * 1000)

    def ticks_diff(a, b):
        return a - b

    def ticks_add(a, b):
        return a + b

# Some MicroPython ports count seconds from 2000-01-01 instead of 1970.
_EPOCH_OFFSET = 946684800 if time.gmtime(0)[0] == 2000 else 0

synced = False          # True once NTP has succeeded at least once
last_sync_utc = 0
last_error = ""         # why the last sync failed
BACKUP_HOSTS = ("time.cloudflare.com", "time.google.com")


def utc_now():
    return int(time.time()) + _EPOCH_OFFSET


_us_base = None         # (UTC in microseconds, ticks_us, time_ns / 1000) at a sync


def _ticks_us():
    try:
        return time.ticks_us()
    except AttributeError:              # desktop Python
        return time.monotonic_ns() // 1000


def utc_us():
    """UTC in microseconds, or None before the first sync. The microsecond
    counter starts over every 18 minutes; the slower clock says how often."""
    if _us_base is None:
        return None
    utc, us, coarse = _us_base
    try:
        d = time.ticks_diff(time.ticks_us(), us)
    except AttributeError:
        d = _ticks_us() - us
    turns = (time.time_ns() // 1000 - coarse - d + (1 << 29)) >> 30
    return utc + d + (turns << 30)


def local_stamp(tz_key, us):
    """Microseconds UTC -> '2026-12-22 13:10:38.123456 (UTC-05:00)'."""
    utc = us // 1000000
    off = utc_offset_s(tz_key, utc)
    t = time.gmtime(utc + off - _EPOCH_OFFSET)
    m = abs(off) // 60
    return "%04d-%02d-%02d %02d:%02d:%02d.%06d (UTC%s%02d:%02d)" % (
        tuple(t[:6]) + (us % 1000000, "-" if off < 0 else "+", m // 60, m % 60))


async def resolve(host, timeout_ms=3000):
    """Host name -> IP address. The built-in lookup stops the whole program for
    many seconds when the internet is down, which would freeze the lights."""
    import asyncio
    import socket
    try:
        import network
        server = network.WLAN(network.STA_IF).ifconfig()[3]
    except (ImportError, IndexError):       # desktop Python (tests)
        return socket.getaddrinfo(host, 80)[0][-1][0]
    q = b"\x4c\x44\x01\x00\x00\x01" + bytes(6)
    for part in host.split("."):
        q += bytes((len(part),)) + part.encode()
    q += b"\x00\x00\x01\x00\x01"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setblocking(False)
        s.connect((server, 53))             # only accept answers from there
        s.send(q)
        t0 = last = ticks_ms()
        while True:
            try:
                r = s.recv(512)
                if r[:2] == q[:2]:
                    break
            except OSError:
                pass
            now = ticks_ms()
            if ticks_diff(now, t0) > timeout_ms:
                raise OSError("no answer from the DNS server " + server)
            if ticks_diff(now, last) > 1000:
                last = now
                s.send(q)
            await asyncio.sleep_ms(20)
    finally:
        s.close()
    i = len(q)
    for _ in range(r[6] << 8 | r[7]):
        while r[i] and r[i] < 192:          # skip the name
            i += r[i] + 1
        i += 2 if r[i] else 1
        size = r[i + 8] << 8 | r[i + 9]
        if r[i + 1] == 1 and size == 4:     # an IPv4 address
            return "%d.%d.%d.%d" % tuple(r[i + 10:i + 14])
        i += 10 + size
    raise OSError("unknown host " + host)


async def sync_ntp(host, timeout_ms=3000):
    """Set the Pico's clock to UTC from NTP. Returns True on success. Waits
    for the reply without blocking, so the light show doesn't stutter."""
    global synced, last_sync_utc, last_error, _us_base
    import asyncio
    import socket
    import struct
    s = None
    try:
        addr = (await resolve(host), 123)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        s.sendto(b"\x1b" + bytes(47), addr)
        t0 = ticks_ms()
        sent = _ticks_us()
        while True:
            try:
                msg = s.recv(48)
                came = _ticks_us()
                break
            except OSError:
                if ticks_diff(ticks_ms(), t0) > timeout_ms:
                    raise OSError("no reply from the time server")
                await asyncio.sleep_ms(20)
        secs = struct.unpack("!I", msg[40:44])[0] if len(msg) == 48 else 0
        if not secs or msg[1] == 0:         # stratum 0 = server refusing us
            raise OSError("bad reply")
        # NTP counts from 1900 and wraps in 2036
        unix = secs - 2208988800 if secs >= 0x80000000 else secs + 2085978496
        t = time.gmtime(unix - _EPOCH_OFFSET)
        import machine
        machine.RTC().datetime((t[0], t[1], t[2], t[6] + 1, t[3], t[4], t[5], 0))
        # The server's fraction of a second, plus the way back (half the trip).
        frac = struct.unpack("!I", msg[44:48])[0] * 1000000 >> 32
        trip = came - sent
        if not 0 <= trip < timeout_ms * 1000:       # the counter started over
            trip = 0
        _us_base = (unix * 1000000 + frac + trip // 2, came, time.time_ns() // 1000)
        synced = True
        last_sync_utc = unix
        return True
    except Exception as e:      # network down, DNS failure, timeout ...
        last_error = "%s: %s" % (host, e)
        print("NTP sync failed:", last_error)
        return False
    finally:
        if s:
            s.close()


async def sync_now(host):
    """Try every time server once, for something that can't wait."""
    for h in (host,) + BACKUP_HOSTS:
        if await sync_ntp(h):
            return True
    return False


async def run(is_online, host, resync_s):
    """Background task: sync once WiFi is up, then every resync_s."""
    import asyncio
    fails = 0
    while True:
        if not is_online():
            await asyncio.sleep(2)
            continue
        first = not synced
        hosts = (host,) + BACKUP_HOSTS
        if await sync_ntp(hosts[fails % len(hosts)]):
            if first:
                print("[time] synced")
            fails = 0
            await asyncio.sleep(resync_s)
        else:
            fails += 1
            await asyncio.sleep(5 if fails < 6 else 60)


# ---------------------------------------------------------------- calendar
def days_from_civil(y, m, d):
    """Days since 1970-01-01 for a proleptic Gregorian date."""
    y -= 1 if m <= 2 else 0
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m - 3 if m > 2 else m + 9) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def year_of(epoch):
    days = epoch // 86400
    y = 1970 + days // 366
    while days_from_civil(y + 1, 1, 1) <= days:
        y += 1
    return y


def _weekday(days):        # 0 = Monday ... 6 = Sunday
    return (days + 3) % 7


def _nth_sunday(y, m, n):
    first = days_from_civil(y, m, 1)
    return first + (6 - _weekday(first)) % 7 + 7 * (n - 1)


def _last_sunday(y, m):
    nxt = days_from_civil(y + (1 if m == 12 else 0), m % 12 + 1, 1)
    last = nxt - 1
    return last - (_weekday(last) + 1) % 7


# ---------------------------------------------------------------- timezones
# (key, label, standard UTC offset in minutes, DST rule)
TIMEZONES = (
    ("UTC", "UTC", 0, None),
    ("US/Hawaii", "Hawaii (UTC-10)", -600, None),
    ("US/Alaska", "Alaska (UTC-9, DST)", -540, "US"),
    ("US/Pacific", "US Pacific (UTC-8, DST)", -480, "US"),
    ("US/Arizona", "Arizona (UTC-7, no DST)", -420, None),
    ("US/Mountain", "US Mountain (UTC-7, DST)", -420, "US"),
    ("US/Central", "US Central (UTC-6, DST)", -360, "US"),
    ("US/Eastern", "US Eastern (UTC-5, DST)", -300, "US"),
    ("Canada/Atlantic", "Atlantic (UTC-4, DST)", -240, "US"),
    ("America/Sao_Paulo", "Sao Paulo (UTC-3)", -180, None),
    ("Europe/London", "London / Dublin / Lisbon (UTC+0, DST)", 0, "EU"),
    ("Europe/Paris", "Central Europe (UTC+1, DST)", 60, "EU"),
    ("Europe/Athens", "Eastern Europe (UTC+2, DST)", 120, "EU"),
    ("Africa/Johannesburg", "South Africa (UTC+2)", 120, None),
    ("Europe/Moscow", "Moscow / Istanbul (UTC+3)", 180, None),
    ("Asia/Dubai", "Dubai (UTC+4)", 240, None),
    ("Asia/Karachi", "Pakistan (UTC+5)", 300, None),
    ("Asia/Kolkata", "India (UTC+5:30)", 330, None),
    ("Asia/Kathmandu", "Nepal (UTC+5:45)", 345, None),
    ("Asia/Dhaka", "Bangladesh (UTC+6)", 360, None),
    ("Asia/Bangkok", "Bangkok / Jakarta (UTC+7)", 420, None),
    ("Asia/Singapore", "Singapore / China / Perth (UTC+8)", 480, None),
    ("Asia/Tokyo", "Japan / Korea (UTC+9)", 540, None),
    ("Australia/Brisbane", "Brisbane (UTC+10)", 600, None),
    ("Australia/Sydney", "Sydney / Melbourne (UTC+10, DST)", 600, "AU"),
    ("Pacific/Auckland", "New Zealand (UTC+12, DST)", 720, "NZ"),
)

_TZ_BY_KEY = {}
for _tz in TIMEZONES:
    _TZ_BY_KEY[_tz[0]] = _tz


def is_timezone(key):
    return isinstance(key, str) and key in _TZ_BY_KEY


def _is_dst(utc, std_off_s, rule):
    if rule is None:
        return False
    y = year_of(utc + std_off_s)
    dst_off_s = std_off_s + 3600
    if rule == "US":    # 2nd Sun Mar 02:00 local -> 1st Sun Nov 02:00 local
        start = _nth_sunday(y, 3, 2) * 86400 + 7200 - std_off_s
        end = _nth_sunday(y, 11, 1) * 86400 + 7200 - dst_off_s
        return start <= utc < end
    if rule == "EU":    # last Sun Mar 01:00 UTC -> last Sun Oct 01:00 UTC
        start = _last_sunday(y, 3) * 86400 + 3600
        end = _last_sunday(y, 10) * 86400 + 3600
        return start <= utc < end
    if rule == "AU":    # southern: 1st Sun Oct 02:00 std -> 1st Sun Apr 03:00 dst
        end = _nth_sunday(y, 4, 1) * 86400 + 10800 - dst_off_s
        start = _nth_sunday(y, 10, 1) * 86400 + 7200 - std_off_s
        return utc < end or utc >= start
    if rule == "NZ":    # last Sun Sep 02:00 std -> 1st Sun Apr 03:00 dst
        end = _nth_sunday(y, 4, 1) * 86400 + 10800 - dst_off_s
        start = _last_sunday(y, 9) * 86400 + 7200 - std_off_s
        return utc < end or utc >= start
    return False


def utc_offset_s(tz_key, utc=None):
    if utc is None:
        utc = utc_now()
    tz = _TZ_BY_KEY.get(tz_key, TIMEZONES[0])
    std = tz[2] * 60
    return std + (3600 if _is_dst(utc, std, tz[3]) else 0)


def local_hms(tz_key, utc=None):
    """(hour, minute, second) local time for a timezone key."""
    if utc is None:
        utc = utc_now()
    t = utc + utc_offset_s(tz_key, utc)
    return (t // 3600) % 24, (t // 60) % 60, t % 60
