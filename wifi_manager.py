# wifi_manager.py - keeps the Pico on your WiFi, and falls back to a setup
# network (captive portal) when it can't be.
#
#   boot ─┬─ saved WiFi joins ─────────────────────────────► CONNECTED
#         └─ no saved WiFi / join fails ──► SETUP (AP "NanoPixel-Setup" up)
#
#   CONNECTED ── link drops ──► LOST (retry quietly for WIFI_LOST_GRACE_S)
#   LOST ── rejoins ──► CONNECTED          LOST ── still down ──► SETUP
#
#   SETUP: every WIFI_RETRY_S, try to join the saved network and close the
#          setup network when that works. For as long as it takes. No scanning
#          here: a scan blocks for seconds and would freeze the patterns.
#          New details entered on the phone are tried immediately.
#
# Everything happens live - no reboots - so the light show keeps running.

import asyncio
import socket
import network
import config
import naming
import settings
from time import ticks_ms, ticks_diff, ticks_add

AP_IP = "192.168.4.1"

CONNECTING = "connecting"
CONNECTED = "connected"
LOST = "lost"
SETUP = "setup"


def _set_country_and_name():
    try:
        network.hostname(naming.host())
    except Exception:
        pass
    if config.WIFI_COUNTRY:
        try:
            network.country(config.WIFI_COUNTRY)
        except Exception:
            try:
                import rp2
                rp2.country(config.WIFI_COUNTRY)
            except Exception:
                pass


class WifiManager:
    def __init__(self, log=print):
        _set_country_and_name()
        self.log = log
        self.sta = network.WLAN(network.STA_IF)
        self.ap = network.WLAN(network.AP_IF)
        self.ap.active(False)
        self.state = CONNECTING
        self.ssid = None
        self.ip = None
        self.last_error = ""
        self.networks = []
        self.ap_on = False
        self._ap_off_at = None
        self._dns_task = None
        self._kick = asyncio.Event()
        self._kicked = False
        self._portal_seen = None
        self.was_connected = False   # has been on WiFi since power-up
        self._rejoin = False
        self._fresh = False          # restart the WiFi side before the next join
        self.joining = False         # a connection attempt is in progress
        self.seen = {}               # ssid -> (rssi dBm, channel, security) from last scan

    # ------------------------------------------------------------ public
    def status(self):
        return {"state": self.state, "ssid": self.ssid, "ip": self.ip,
                "ap": self.ap_on, "joining": self.joining, "ap_ssid": config.AP_SSID,
                "hostname": naming.host(), "name": naming.name(),
                "default_name": config.DEVICE_NAME, "default_host": config.HOSTNAME,
                "error": self.last_error}

    def portal_activity(self):
        """Called by the web server for every request from a setup-network
        client, so background scans don't disturb someone mid-setup."""
        self._portal_seen = ticks_ms()

    def phone_on_ap(self):
        """True while any device is joined to the setup network. Scanning or
        trying the home WiFi then would pull the radio off the setup
        network's channel and kick the phone off mid-setup."""
        if not self.ap_on:
            return False
        try:
            return len(self.ap.status("stations")) > 0
        except Exception:
            return False

    def submit(self, ssid, password):
        """New credentials from the web page: save and try them right away."""
        settings.save_wifi(ssid, password)
        self.last_error = ""
        self._kicked = True
        self._kick.set()

    def rejoin(self):
        """Drop and rejoin the WiFi: for a link that looks up but is dead."""
        self._rejoin = True

    def rename(self):
        """The name changed. The .local name is only read when the WiFi side
        starts, so restart it (the lights carry on)."""
        _set_country_and_name()
        self._restart()

    def _restart(self):
        self._fresh = True
        self._rejoin = self.state == CONNECTED

    def forget(self):
        settings.forget_wifi()
        self.was_connected = False      # show the setup status LEDs again
        self.sta.disconnect()
        self._start_ap()

    def scan(self):
        """Nearby SSIDs, strongest first."""
        try:
            self.sta.active(True)
            seen = {}
            for r in self.sta.scan():
                try:
                    name = r[0].decode() if isinstance(r[0], bytes) else r[0]
                except Exception:
                    continue
                if name and (name not in seen or r[3] > seen[name][0]):
                    seen[name] = (r[3], r[2], r[4])
            self.seen = seen
            self.networks = sorted(seen, key=lambda n: -seen[n][0])
        except Exception as e:
            print("WiFi scan failed:", e)
        return self.networks

    # ------------------------------------------------------------ supervisor
    async def boot(self):
        """Same start-up as the clock: join the saved WiFi, otherwise scan
        and open the setup network. Returns the IP or None."""
        creds = settings.load_wifi()
        if creds:
            for attempt in range(2):
                if await self._connect(*creds):
                    self._on_connected()
                    return self.ip
                if self.last_error in ("wrong password", "network not found"):
                    break
                self._reset_radio()
        else:
            self.state = SETUP
        self.scan()
        if creds:
            self._describe(creds[0])
        self._start_ap()
        return None

    async def supervise(self):
        """Background task: reconnect on loss, fall back to the setup network,
        retry the saved WiFi while in setup."""
        lost_at = 0
        while True:
            if self.state == CONNECTED:
                await asyncio.sleep(5)
                if self._kicked:            # WiFi changed from the control page
                    await self._try_saved(kicked=True)
                elif self._rejoin or not self.sta.isconnected():
                    self.log("WiFi rejoining" if self._rejoin else "WiFi lost")
                    self._rejoin = False
                    self.state = LOST
                    self.ip = None
                    lost_at = ticks_ms()
                elif self.ap_on and self._ap_off_at is not None \
                        and ticks_diff(ticks_ms(), self._ap_off_at) >= 0:
                    self._stop_ap()

            elif self.state == LOST:
                creds = settings.load_wifi()
                if creds and await self._connect(*creds):
                    self.log("WiFi back: %s" % self.ip)
                    self._on_connected()
                elif ticks_diff(ticks_ms(), lost_at) > config.WIFI_LOST_GRACE_S * 1000:
                    self.log("WiFi still down: opening setup network")
                    self.networks = []      # the setup page scans when opened
                    self._start_ap()
                else:
                    self._reset_radio()
                    await asyncio.sleep(5)

            else:   # SETUP
                try:
                    await asyncio.wait_for(self._kick.wait(), config.WIFI_RETRY_S)
                except asyncio.TimeoutError:
                    pass
                self._kick.clear()
                await self._try_saved(kicked=self._kicked)

    async def _try_saved(self, kicked):
        self._kicked = False
        creds = settings.load_wifi()
        if not creds:
            return
        if not kicked:
            # Background retry: stay out of the way of someone using the page.
            if self.phone_on_ap():
                return
            if self._portal_seen is not None and \
                    ticks_diff(ticks_ms(), self._portal_seen) < config.PORTAL_BUSY_S * 1000:
                return
        if await self._connect(*creds):
            self.log("WiFi joined %s: %s" % (creds[0], self.ip))
            self._on_connected(linger=config.AP_LINGER_S if kicked else 0)
            return
        self._reset_radio()
        if self.state != SETUP:
            self._start_ap()

    def _on_connected(self, linger=0):
        self.state = CONNECTED
        self.was_connected = True
        if self.ap_on:
            if linger:
                self._ap_off_at = ticks_add(ticks_ms(), linger * 1000)
            else:
                self._stop_ap()

    def _describe(self, ssid):
        """Print how the saved network looks from here (signal, channel)."""
        info = self.seen.get(ssid)
        if info is None:
            print("WiFi: '%s' not seen in scan (out of range, 5 GHz only, or hidden)" % ssid)
            return
        rssi, ch, sec = info
        q = ("strong" if rssi >= -60 else "ok" if rssi >= -70
             else "weak" if rssi >= -80 else "very weak")
        print("WiFi: '%s' seen: signal %d dBm (%s), channel %d, security %d"
              % (ssid, rssi, q, ch, sec))

    def _no_power_save(self):
        """A dozing WiFi chip makes the web page slow and misses messages meant
        for everyone, such as "who is rgbclock.local?"."""
        try:
            self.sta.config(pm=0xa11140)
        except Exception:
            pass

    def _reset_radio(self):
        """A failed join can leave the WiFi chip stuck; power-cycling the
        station interface clears it (the setup network stays up)."""
        try:
            self.sta.disconnect()
            self.sta.active(False)
            self.sta.active(True)
        except Exception as e:
            print("WiFi: radio reset failed:", e)

    async def _connect(self, ssid, password, timeout_s=None):
        """Join a network. Returns True on success (self.ip set)."""
        timeout_s = timeout_s or config.WIFI_CONNECT_TIMEOUT_S
        prev = self.state
        if prev != SETUP:
            self.state = CONNECTING
        self.ssid = ssid
        if self.ap_on or self._fresh:
            # The chip's network stack sends internet traffic through whichever
            # interface was switched on last. If that is the setup network, the
            # web page works but the internet doesn't (no time, no updates). So
            # switch the station side on again, to make it the last one.
            self._fresh = False
            self._reset_radio()
        sta = self.sta
        sta.active(True)
        self._no_power_save()
        try:
            sta.disconnect()
        except Exception:
            pass
        print("WiFi: connecting to", ssid)
        self.joining = True
        try:
            return await self._join(ssid, password, timeout_s, prev)
        finally:
            self.joining = False

    async def _join(self, ssid, password, timeout_s, prev):
        sta = self.sta
        try:
            sta.connect(ssid, password)
        except Exception as e:
            self.last_error = repr(e)
            self.state = prev if prev == SETUP else LOST
            return False
        st = None
        for _ in range(timeout_s * 4):
            if sta.isconnected():
                self.ip = sta.ifconfig()[0]
                self._no_power_save()   # again, now that it has joined
                self.last_error = ""
                print("WiFi: connected, IP", self.ip)
                return True
            st = sta.status()
            if st == network.STAT_WRONG_PASSWORD:
                self.last_error = "wrong password"
                break
            if st == network.STAT_NO_AP_FOUND:
                self.last_error = "network not found"
                break
            if st == network.STAT_CONNECT_FAIL:
                self.last_error = "connection failed"
                break
            await asyncio.sleep_ms(250)
        else:
            # Where it got stuck says why:
            #   1 = still authenticating: password/security mismatch (WPA3-only
            #       router?), weak signal, or the router is blocking this device
            #   2 = joined but the router never handed out an IP (DHCP)
            #   0 = never started
            self.last_error = {
                1: "timed out while joining (weak signal, WPA3-only router, or device blocked)",
                2: "joined but got no IP address from the router (DHCP)",
                0: "timed out before joining started",
            }.get(st, "timed out (status %r)" % st)
        print("WiFi: failed - %s [status %r]" % (self.last_error, st))
        try:
            sta.disconnect()
        except Exception:
            pass
        self.ip = None
        self.state = prev if prev == SETUP else LOST
        return False

    # ------------------------------------------------------------ access point
    def _start_ap(self):
        self.state = SETUP
        self._ap_off_at = None
        if self.ap_on:
            return
        if config.AP_PASSWORD:
            self.ap.config(essid=config.AP_SSID, password=config.AP_PASSWORD)
        else:
            self.ap.config(essid=config.AP_SSID, security=0)
        self.ap.active(True)
        self.ap_on = True
        self._dns_task = asyncio.create_task(_dns_server())
        self.log("Setup network '%s' up at http://%s" % (config.AP_SSID, AP_IP))

    def _stop_ap(self):
        if self._dns_task:
            self._dns_task.cancel()
            self._dns_task = None
        self.ap.active(False)
        self.ap_on = False
        self._ap_off_at = None
        print("Setup network off")
        # Both networks share one list in the chip of the group addresses to
        # listen to, and closing this one empties it. The Pico then no longer
        # hears anyone asking for its .local name. Rejoining fills it again.
        self._restart()


# ---------------------------------------------------------------- DNS
# Answers every lookup with our own address, so the iPhone's
# "is there internet?" check lands on our page and it pops the setup sheet.
def _dns_answer(query, ip_bytes):
    i = 12
    while i < len(query) and query[i] != 0:     # skip QNAME labels
        i += query[i] + 1
    end = i + 5                                 # null + QTYPE + QCLASS
    qtype = query[i + 1:i + 3]
    head = query[:2] + b"\x81\x80" + b"\x00\x01"
    if qtype != b"\x00\x01":
        # AAAA/HTTPS/etc: an honest "no records", so the phone falls back to
        # the A lookup right away instead of waiting on a bogus answer.
        return head + b"\x00\x00\x00\x00\x00\x00" + query[12:end]
    return (head + b"\x00\x01\x00\x00\x00\x00" + query[12:end]
            + b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04" + ip_bytes)


async def _dns_server(ip=AP_IP):
    ip_bytes = bytes([int(p) for p in ip.split(".")])
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", 53))
        s.setblocking(False)
        while True:
            try:
                data, addr = s.recvfrom(512)
            except OSError:
                await asyncio.sleep_ms(50)
                continue
            try:
                if len(data) > 12:
                    s.sendto(_dns_answer(data, ip_bytes), addr)
            except Exception:
                pass
    finally:
        s.close()
