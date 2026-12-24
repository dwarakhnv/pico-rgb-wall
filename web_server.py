# web_server.py - small asyncio HTTP server + JSON API.
#
# Phones on the setup network (192.168.4.x) get the WiFi setup page, and any
# unknown URL is redirected there - that is what makes an iPhone pop up the
# "Sign in to network" sheet automatically. Everyone on your home WiFi gets
# the control page. The pages live in www/ and talk to the /api/* endpoints.

import asyncio
import json
import os
import machine
import naming
import timekeeping
import wifi_manager

PORTAL_PREFIX = wifi_manager.AP_IP.rsplit(".", 1)[0] + "."
WWW = "www/"


class WebServer:
    def __init__(self, app):
        self.app = app
        self._layout_json = None

    async def start(self, port=80):
        await asyncio.start_server(self._handle, "0.0.0.0", port, backlog=4)
        print("HTTP server on port", port)

    # ------------------------------------------------------------ responses
    async def _send(self, w, status, body="", ctype="text/html; charset=utf-8", headers=""):
        if isinstance(body, str):
            body = body.encode()
        w.write(("HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                 "Cache-Control: no-store\r\nConnection: close\r\n%s\r\n"
                 % (status, ctype, len(body), headers)).encode())
        w.write(body)
        await w.drain()

    async def _json(self, w, obj, status="200 OK"):
        await self._send(w, status, json.dumps(obj), "application/json")

    async def _file(self, w, name):
        path = WWW + name
        try:
            size = os.stat(path)[6]
        except OSError:
            await self._send(w, "404 Not Found", "missing " + path, "text/plain")
            return
        w.write(("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                 "Content-Length: %d\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
                 % size).encode())
        buf = bytearray(1024)
        with open(path, "rb") as f:
            while True:
                n = f.readinto(buf)
                if not n:
                    break
                w.write(buf[:n])
                await w.drain()

    async def _redirect(self, w, location):
        await self._send(w, "302 Found", "", headers="Location: %s\r\n" % location)

    # ------------------------------------------------------------ request
    async def _handle(self, r, w):
        try:
            line = await r.readline()
            if not line:
                return
            parts = line.decode().split(" ")
            if len(parts) < 2:
                return
            method = parts[0]
            pq = parts[1].split("?", 1)
            path = pq[0]
            query = pq[1] if len(pq) > 1 else ""
            length = 0
            while True:
                h = await r.readline()
                if not h or h == b"\r\n":
                    break
                if h.lower().startswith(b"content-length:"):
                    length = int(h[15:].decode().strip())
            body = None
            if method == "POST" and 0 < length < 8192:
                raw = await r.readexactly(length)
                try:
                    body = json.loads(raw.decode())
                except ValueError:
                    body = None
            try:
                peer = w.get_extra_info("peername")[0]
            except Exception:
                peer = ""
            # On the setup network? (only while that network is on: home networks may use 192.168.4.x as well)
            portal = bool(self.app.wifi) and self.app.wifi.ap_on and peer.startswith(PORTAL_PREFIX)
            if portal and self.app.wifi:
                self.app.wifi.portal_activity()
            await self._route(w, method, path, query, body, portal)
        except Exception as e:
            print("HTTP error:", repr(e))
            try:
                await self._json(w, {"error": repr(e)}, "500 Internal Server Error")
            except Exception:
                pass
        finally:
            try:
                w.close()
                await w.wait_closed()
            except Exception:
                pass

    async def _route(self, w, method, path, query, body, portal):
        app = self.app
        wifi = app.wifi
        if path.startswith("/api/"):
            await self._api(w, method, path[5:], query, body)
        elif path == "/":
            await self._file(w, "setup.html" if portal else "index.html")
        elif path == "/control":
            await self._file(w, "index.html")
        elif path == "/setup":
            await self._file(w, "setup.html")
        elif portal:
            # iPhone/Android "internet?" checks and anything else -> setup page
            await self._redirect(w, "http://%s/" % wifi_manager.AP_IP)
        else:
            await self._send(w, "404 Not Found", "Not found", "text/plain")

    async def _api(self, w, method, ep, query, body):
        app = self.app
        wifi = app.wifi
        if ep == "state":
            await self._json(w, app.state())
        elif ep == "layout":
            if self._layout_json is None:
                self._layout_json = json.dumps(app.layout.describe())
            await self._send(w, "200 OK", self._layout_json, "application/json")
        elif ep == "frame":
            # raw RGB of every LED (before brightness) for the live preview
            await self._send(w, "200 OK", bytes(app.strips.frame), "application/octet-stream")
        elif ep == "set" and method == "POST" and isinstance(body, dict):
            await self._json(w, app.update(body))
        elif ep == "favorites" and method == "POST" and isinstance(body, dict):
            err = app.favorite(body)
            if err:
                await self._json(w, {"error": err}, "400 Bad Request")
            else:
                await self._json(w, app.state())
        elif ep == "night" and method == "POST" and isinstance(body, dict):
            app.set_night(body)
            await self._json(w, app.state())
        elif ep == "cycle" and method == "POST" and isinstance(body, dict):
            err = app.set_cycle(body)
            if err:
                await self._json(w, {"error": err}, "400 Bad Request")
            else:
                await self._json(w, app.state())
        elif ep == "homeassistant" and method == "POST" and isinstance(body, dict) and app.ha:
            err = app.ha.configure(body)
            if err:
                await self._json(w, {"error": err}, "400 Bad Request")
            else:
                await self._json(w, app.state())
        elif ep == "name" and method == "POST" and isinstance(body, dict) and wifi:
            err = naming.save(body.get("name"))
            if err:
                await self._json(w, {"error": err}, "400 Bad Request")
                return
            wifi.rename()
            if app.ha:
                app.ha.renamed()
            await self._json(w, app.state())
        elif ep == "update" and method == "POST" and isinstance(body, dict) and app.updater:
            app.updater.start("install" if body.get("action") == "install" else "check")
            await self._json(w, app.updater.status())
        elif ep == "timezones":
            await self._json(w, [[t[0], t[1]] for t in timekeeping.TIMEZONES])
        elif ep == "test" and method == "POST" and isinstance(body, dict):
            await self._json(w, {"test": app.set_test(body)})
        elif ep == "wifi" and method == "GET":
            await self._json(w, wifi.status() if wifi else {})
        elif ep == "wifi" and method == "POST" and isinstance(body, dict) and wifi:
            ssid = str(body.get("ssid", "")).strip()
            if not ssid:
                await self._json(w, {"error": "network name missing"}, "400 Bad Request")
                return
            wifi.submit(ssid, str(body.get("password", "")))
            await self._json(w, {"ok": True})
        elif ep == "scan" and wifi:
            nets = wifi.scan() if ("refresh" in query or not wifi.networks) else wifi.networks
            await self._json(w, {"networks": nets})
        elif ep == "forget" and method == "POST" and wifi:
            await self._json(w, {"ok": True})
            await asyncio.sleep_ms(300)
            wifi.forget()
        elif ep == "reboot" and method == "POST":
            await self._json(w, {"ok": True})
            app.flush()
            await asyncio.sleep(1)
            machine.reset()
        else:
            await self._json(w, {"error": "unknown endpoint"}, "404 Not Found")
