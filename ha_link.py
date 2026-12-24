# ha_link.py - connects a light project to Home Assistant through an MQTT
# broker. (Same file in every light project; what the project offers is in
# homeassistant.py.)
#
# Entirely optional and in the background: with no broker, no WiFi or a server
# that is down, the lights carry on as normal and this keeps retrying.
#
# Includes its own small MQTT 3.1.1 client (QoS 0), because the stock umqtt
# library blocks, which would freeze the lights whenever the server is away.

import asyncio
import json
import struct
import naming
import settings
from timekeeping import ticks_ms, ticks_diff

DISCOVERY = "homeassistant"         # Home Assistant's default discovery prefix

KEEPALIVE_S = 30
CONNECT_TIMEOUT_S = 8
RETRY_MIN_S = 5
RETRY_MAX_S = 60
# No contact with the server for this long although WiFi looks fine: the WiFi
# link may be stale, so rejoin it (at most this often).
STALE_LINK_MS = 5 * 60 * 1000
REJOIN_EVERY_MS = 30 * 60 * 1000


class MQTTError(Exception):
    pass


# ---------------------------------------------------------------- MQTT
def _s(text):
    b = text.encode() if isinstance(text, str) else text
    return struct.pack("!H", len(b)) + b


class MQTT:
    """One connection to the broker. Any problem raises, and the caller makes
    a new one."""

    def __init__(self, on_message, status_topic):
        self.on_message = on_message
        self.status_topic = status_topic
        self.r = None
        self.w = None
        self.task = None
        self.error = None
        self.last_rx = 0

    async def connect(self, host, port, user, password, client_id):
        self.r, self.w = await asyncio.wait_for(
            asyncio.open_connection(host, port), CONNECT_TIMEOUT_S)
        flags = 0x02 | 0x04 | 0x20                  # clean session, retained last will
        body = _s(client_id) + _s(self.status_topic) + _s("offline")
        if user:
            flags |= 0x80 | 0x40
            body += _s(user) + _s(password)
        await self._send(0x10, _s("MQTT") + bytes((4, flags))
                         + struct.pack("!H", KEEPALIVE_S) + body)
        kind, data = await asyncio.wait_for(self._packet(), CONNECT_TIMEOUT_S)
        if kind >> 4 != 2 or len(data) < 2:
            raise MQTTError("that address is not an MQTT broker")
        if data[1] in (4, 5):
            raise MQTTError("wrong username or password")
        if data[1]:
            raise MQTTError("broker refused the connection (%d)" % data[1])
        self.last_rx = ticks_ms()
        self.task = asyncio.create_task(self._read_loop())

    async def _packet(self):
        kind = (await self.r.readexactly(1))[0]
        size = shift = 0
        while True:
            b = (await self.r.readexactly(1))[0]
            size |= (b & 127) << shift
            if not b & 128:
                break
            shift += 7
            if shift > 21:
                raise MQTTError("bad packet")
        if size > 4096:
            raise MQTTError("packet too big")
        return kind, (await self.r.readexactly(size) if size else b"")

    async def _read_loop(self):
        try:
            while True:
                kind, data = await self._packet()
                self.last_rx = ticks_ms()
                if kind >> 4 == 3 and len(data) >= 2:
                    n = struct.unpack("!H", data[:2])[0]
                    at = 2 + n + (2 if kind & 6 else 0)
                    if not kind & 1:        # skip old retained commands
                        try:
                            self.on_message(data[2:2 + n].decode(), data[at:].decode())
                        except Exception as e:
                            print("[ha] ignored a bad command:", repr(e))
        except Exception as e:
            self.error = e

    async def _send(self, kind, body=b""):
        n = len(body)
        head = bytearray((kind,))
        while True:
            b = n & 127
            n >>= 7
            head.append(b | 128 if n else b)
            if not n:
                break
        self.w.write(bytes(head) + body)
        await asyncio.wait_for(self.w.drain(), CONNECT_TIMEOUT_S)

    async def publish(self, topic, payload, retain=True):
        if isinstance(payload, str):
            payload = payload.encode()
        await self._send(0x31 if retain else 0x30, _s(topic) + payload)

    async def subscribe(self, topic):
        await self._send(0x82, b"\x00\x01" + _s(topic) + b"\x00")

    async def ping(self):
        await self._send(0xC0)

    def check(self):
        """Raise if the connection has died."""
        if self.error is not None:
            raise self.error
        if ticks_diff(ticks_ms(), self.last_rx) > KEEPALIVE_S * 1500:
            raise OSError("server stopped answering")

    async def close(self):
        if self.task:
            self.task.cancel()
            self.task = None
        if self.w:
            try:
                self.w.close()
                await asyncio.wait_for(self.w.wait_closed(), 2)
            except Exception:
                pass
            self.w = None


# ---------------------------------------------------------------- the link
class HaLink:
    """Base class. A project sets BASE and fills in the methods under "for the
    project" below. The device name in Home Assistant comes from naming.py."""

    BASE = "light"              # kind of device, the start of its id

    def __init__(self, wifi, updater=None):
        self.wifi = wifi
        self.updater = updater
        self.id = self._device_id()
        # Topics start with the id: two Picos running the same project must not
        # hear each other's commands.
        self.status_topic = self.id + "/status"
        self.state_topic = self.id + "/state"
        self.state = "off"          # off | waiting | connecting | connected | error
        self.error = ""
        self.cfg = settings.load_mqtt()
        self._reload = False
        self._wake = asyncio.Event()

    def _device_id(self):
        try:
            import machine
            return self.BASE + "_" + "".join("%02x" % b for b in machine.unique_id())
        except Exception:
            return self.BASE + "_sim"

    # ------------------------------------------------------------ for the project
    def look(self):
        """Something cheap that changes whenever values() would."""
        return self.values()

    def values(self):
        """The state as a dict, sent as JSON to <id>/state."""
        return {}

    def entities(self):
        """Yield (component, object id, extra config). The state topic, command
        topic <id>/<object id>/set etc. are filled in here."""
        return ()

    def extras_version(self):
        """Changes when extras() has to be sent again."""
        return 0

    def extras(self):
        """Yield (component, object id, config or None to remove)."""
        return ()

    def command(self, what, payload):
        """A message arrived on <id>/<what>/set."""

    # ------------------------------------------------------------ web page
    def status(self):
        c = self.cfg or {}
        return {"state": self.state, "error": self.error, "host": c.get("host", ""),
                "port": c.get("port", 1883), "user": c.get("user", "")}

    def configure(self, d):
        """Broker details from the web page. Empty host = switch off. A missing
        or empty password keeps the saved one. Returns an error or None."""
        host = str(d.get("host") or "").strip()
        if not host:
            self.cfg = None
        else:
            if "/" in host or ":" in host or " " in host:
                return "Enter only the server's IP address, e.g. 192.168.1.20"
            try:
                port = int(d.get("port") or 1883)
            except (ValueError, TypeError):
                port = 0
            if not 0 < port < 65536:
                return "The port must be a number (normally 1883)"
            old = self.cfg or {}
            self.cfg = {"host": host, "port": port,
                        "user": str(d.get("user") or "").strip(),
                        "password": str(d.get("password") or old.get("password", ""))}
        settings.save_mqtt(self.cfg)
        self.state = "connecting" if self.cfg else "off"
        self.error = ""
        self._reload = True
        self._wake.set()
        return None

    def renamed(self):
        """Send everything again, with the new name."""
        self._reload = True
        self._wake.set()

    # ------------------------------------------------------------ connection
    def _online(self):
        return self.wifi.state == "connected"

    async def _pause(self, seconds):
        """Sleep, but wake at once when the settings change."""
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    async def run(self):
        """Background task, runs for ever."""
        delay = RETRY_MIN_S
        silent_since = None         # when the server went silent on good WiFi
        rejoined_at = None
        was_up = False
        while True:
            if not self.cfg:
                self.state = "off"
                await self._pause(3600)
                continue
            if not self._online():
                self.state = "waiting"
                self.error = ""
                delay = RETRY_MIN_S
                silent_since = None
                await self._pause(2)
                continue
            self._reload = False
            if not self.error:          # keep showing why while retrying
                self.state = "connecting"
            m = MQTT(self._incoming, self.status_topic)
            silent = False
            try:
                await self._session(m)
            except asyncio.TimeoutError:
                silent = True
                self.error = "no answer from %s" % self.cfg["host"] if self.cfg else ""
            except MQTTError as e:
                self.error = str(e)
            except EOFError:
                self.error = "the server closed the connection"
            except OSError as e:
                code = e.args[0] if e.args else None
                # refused / reset: something answered, so the WiFi link is fine
                silent = code not in (104, 111)
                self.error = ("nothing is listening on port %d" % self.cfg["port"]
                              if code == 111 and self.cfg else
                              "connection problem: %s" % (e,))
            except Exception as e:
                self.error = repr(e)
            finally:
                up = self.state == "connected"
                await m.close()
            if self._reload:
                self.error = ""
                delay = RETRY_MIN_S
                continue
            self.state = "error"
            if up:
                was_up = True
                delay = RETRY_MIN_S
                silent_since = None
            print("[ha] %s, retrying in %d s" % (self.error, delay))

            now = ticks_ms()
            if not silent or not was_up:
                silent_since = None
            elif silent_since is None:
                silent_since = now
            elif ticks_diff(now, silent_since) > STALE_LINK_MS and (
                    rejoined_at is None or ticks_diff(now, rejoined_at) > REJOIN_EVERY_MS):
                rejoined_at = now
                silent_since = None
                print("[ha] server silent, refreshing the WiFi link")
                self.wifi.rejoin()
            await self._pause(delay)
            delay = min(RETRY_MAX_S, delay * 2)

    async def _session(self, m):
        c = self.cfg
        await m.connect(c["host"], c["port"], c["user"], c["password"], self.id)
        await m.subscribe(self.id + "/+/set")
        for topic, payload in self._discovery():
            await m.publish(topic, payload)
        extras = sent = sent_upd = None
        self.state = "connected"
        self.error = ""
        print("[ha] connected to", c["host"])
        pinged = ticks_ms()
        first = True
        while not self._reload and self._online():
            m.check()
            if extras != self.extras_version():
                extras = self.extras_version()
                for kind, obj, cfg in self.extras():
                    await m.publish(self._topic(kind, obj), json.dumps(cfg) if cfg else "")
            now = self.look()
            if now != sent:
                sent = now
                await m.publish(self.state_topic, json.dumps(self.values()))
            if self.updater:
                upd = self._update_state()
                if upd != sent_upd:
                    sent_upd = upd
                    await m.publish(self.id + "/update", json.dumps(upd))
            if first:                       # only once everything is in place
                first = False
                await m.publish(self.status_topic, "online")
            if ticks_diff(ticks_ms(), pinged) > KEEPALIVE_S * 500:
                pinged = ticks_ms()
                await m.ping()
            await asyncio.sleep_ms(300)
        if self._online():                  # leaving on purpose
            await m.publish(self.status_topic, "offline")

    def _topic(self, kind, obj):
        return "%s/%s/%s/%s/config" % (DISCOVERY, kind, self.id, obj)

    def _discovery(self):
        dev = {"identifiers": [self.id], "name": naming.name(),
               "manufacturer": "DIY", "model": "Pico 2 W",
               "configuration_url": "http://%s/" % self.wifi.ip}
        for kind, obj, extra in self.entities():
            cfg = {"unique_id": "%s_%s" % (self.id, obj),
                   "availability_topic": self.status_topic,
                   "device": dev}
            if kind not in ("button", "scene"):
                cfg["state_topic"] = self.state_topic
                if kind != "light":
                    cfg["value_template"] = "{{ value_json.%s }}" % obj
            if kind != "sensor":
                cfg["command_topic"] = "%s/%s/set" % (self.id, obj)
            cfg.update(extra)
            yield self._topic(kind, obj), json.dumps(cfg)
        if self.updater:
            yield self._topic("update", "update"), json.dumps({
                "name": "Firmware", "unique_id": self.id + "_update",
                "availability_topic": self.status_topic, "device": dev,
                "state_topic": self.id + "/update",
                "command_topic": self.id + "/update/set",
                "payload_install": "install", "device_class": "firmware",
                "entity_category": "config"})

    def _update_state(self):
        u = self.updater
        busy = u.busy in ("installing", "restarting")
        d = {"installed_version": u.installed_name(), "latest_version": u.latest_name(),
             "title": naming.name(), "in_progress": busy,
             "update_percentage": u.percent if busy else None}
        if u.changed:
            d["release_summary"] = u.latest["message"]
            d["release_url"] = "https://github.com/%s/commit/%s" % (u.repo, u.latest["commit"])
        return d

    def _incoming(self, topic, payload):
        what = topic.split("/")[1]
        if what == "update":
            if payload == "install" and self.updater:
                self.updater.start("install")
        else:
            self.command(what, payload)
