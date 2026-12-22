# ota.py - updates this Pico from its public GitHub repo. (Same file in every
# light project; the repo name is in config.py.)
#
# check()    asks GitHub for the newest commit and compares every file with the
#            one on the Pico, using Git's own checksums. So it is always right,
#            also after uploading over USB, and there is no version file to
#            maintain: pushing to the branch is all it takes.
# install()  downloads the files that differ to ota/new, checks each one, and
#            restarts. boot.py then swaps them in, and puts the old ones back if
#            the new version doesn't call confirm() in time.
#
# Only program files are touched (see wanted()). WiFi, Home Assistant login,
# settings and favourites live in files that are never in the repo.

import asyncio
import binascii
import hashlib
import json
import os
import boot
import config
import timekeeping

API = "api.github.com"
RAW = "raw.githubusercontent.com"
CHECK_EVERY_S = 24 * 3600
TIMEOUT_S = 20

# Never updated: the safety net itself, and files made on the Pico.
KEEP = ("boot.py", "settings.json", "wifi.json", "mqtt.json")
INSTALLED = "ota/installed.json"


def wanted(path):
    """Which files of the repo belong on the Pico."""
    if path in KEEP:
        return False
    if path.startswith("www/"):
        return path.count("/") == 1
    if "/" in path:
        return False                    # PixelLayoutMapper, tools, ...
    return path.endswith(".py") or path == "layout.json"


class OtaError(Exception):
    pass


def _exists(p):
    return boot._exists(p)


def _read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write(path, data):
    with open(path, "w") as f:
        json.dump(data, f)


def _hex(h):
    return binascii.hexlify(h.digest()).decode()


async def _git_sha(path):
    """Git's checksum of a local file, or None if there is no such file."""
    try:
        size = os.stat(path)[6]
    except OSError:
        return None
    h = hashlib.sha1(("blob %d\x00" % size).encode())
    buf = bytearray(2048)
    mv = memoryview(buf)
    with open(path, "rb") as f:
        while True:
            n = f.readinto(buf)
            if not n:
                break
            h.update(mv[:n])
            await asyncio.sleep(0)
    return _hex(h)


def _clear(folder):
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for n in names:
        os.remove(folder + "/" + n)


# ---------------------------------------------------------------- HTTPS
def _tls():
    import ssl
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if getattr(config, "UPDATE_CHECK_CERT", True):
        import ca_certs
        ctx.verify_mode = ssl.CERT_REQUIRED
        for der in ca_certs.ROOTS:
            ctx.load_verify_locations(cadata=binascii.a2b_base64(der))
    else:
        try:
            ctx.check_hostname = False      # desktop Python insists on this
        except AttributeError:
            pass
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


class Https:
    """One connection, used for several requests (connecting is the slow part)."""

    def __init__(self, host):
        self.host = host
        self.r = self.w = None

    async def open(self):
        ip = await timekeeping.resolve(self.host)
        self.r, self.w = await asyncio.wait_for(asyncio.open_connection(
            ip, 443, ssl=_tls(), server_hostname=self.host), TIMEOUT_S)

    async def close(self):
        if self.w:
            try:
                self.w.close()
                await asyncio.wait_for(self.w.wait_closed(), 2)
            except Exception:
                pass
            self.r = self.w = None

    async def _line(self):
        return await asyncio.wait_for(self.r.readline(), TIMEOUT_S)

    async def _body(self, size, sink):
        while size > 0:
            data = await asyncio.wait_for(self.r.read(min(size, 2048)), TIMEOUT_S)
            if not data:
                raise OtaError("the download was cut off")
            sink(data)
            size -= len(data)

    async def get(self, path, sink):
        """Send the response body to sink(bytes) in small pieces."""
        if self.w is None:
            await self.open()
        self.w.write(("GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: pico-light\r\n"
                      "Accept: application/vnd.github+json, */*\r\n"
                      "Accept-Encoding: identity\r\n\r\n" % (path, self.host)).encode())
        await asyncio.wait_for(self.w.drain(), TIMEOUT_S)
        status = int((await self._line()).split(b" ")[1])
        size, chunked, close = None, False, False
        while True:
            h = (await self._line()).strip().lower()
            if not h:
                break
            if h.startswith(b"content-length:"):
                size = int(h[15:].decode().strip())
            elif h.startswith(b"transfer-encoding:") and b"chunked" in h:
                chunked = True
            elif h == b"connection: close":
                close = True
        if status == 404:
            raise OtaError("not found on GitHub: check the repo name and that it is public")
        if status in (403, 429):
            raise OtaError("GitHub says: too many checks, try again in an hour")
        if status != 200:
            raise OtaError("GitHub answered with error %d" % status)
        if chunked:
            while True:
                n = int((await self._line()).split(b";")[0].strip().decode(), 16)
                await self._body(n, sink)
                await self._line()
                if not n:
                    break
        elif size is None:
            raise OtaError("unexpected answer from GitHub")
        else:
            await self._body(size, sink)
        if close:
            await self.close()

    async def json(self, path):
        parts = []
        await self.get(path, parts.append)
        return json.loads(b"".join(parts).decode())


# ---------------------------------------------------------------- updater
class Updater:
    def __init__(self, is_online, before_restart=None):
        self.repo = getattr(config, "GITHUB_REPO", "")
        self.branch = getattr(config, "GITHUB_BRANCH", "main")
        self.is_online = is_online
        self.before_restart = before_restart    # e.g. save pending settings
        self.busy = ""              # "" | "checking" | "downloading" | "restarting"
        self.percent = 0
        self.error = ""
        self.latest = None          # {"commit", "message", "date"}
        self.changed = None         # files to update, None = not checked yet
        self._todo = []
        inst = _read(INSTALLED)
        self.installed = inst if inst.get("commit") else None
        self.trial = _exists(boot.STATE)
        self.failed = _read("ota/failed.json").get("commit")

    # ------------------------------------------------------------ status
    @staticmethod
    def _name(c):
        return "build " + c["commit"][:7]

    def installed_name(self):
        return self._name(self.installed) if self.installed else "uploaded by USB"

    def latest_name(self):
        """For Home Assistant: the same as installed when up to date."""
        return self._name(self.latest) if self.changed else self.installed_name()

    def status(self):
        return {"repo": self.repo, "busy": self.busy, "percent": self.percent,
                "error": self.error, "installed": self.installed, "latest": self.latest,
                "installed_name": self.installed_name(),
                "changed": self.changed, "trial": self.trial,
                "failed": self.failed}

    # ------------------------------------------------------------ actions
    def start(self, action):
        """Start "check" or "install" in the background."""
        if self.busy:
            return
        self.busy = "checking"
        self.error = ""
        asyncio.create_task(self._run(action))

    async def _run(self, action):
        try:
            if not self.repo:
                raise OtaError("no GitHub repo set in config.py")
            if not self.is_online():
                raise OtaError("not on WiFi")
            if not timekeeping.synced:      # certificates have dates
                raise OtaError("still waiting for the time from the internet")
            if self.trial:
                raise OtaError("still trying out the last update, wait a few minutes")
            await self._check()
            if action == "install" and self.changed:
                await self._install()
        except asyncio.TimeoutError:
            self.error = "GitHub didn't answer in time"
        except OtaError as e:
            self.error = str(e)
        except Exception as e:
            self.error = "update problem: %r" % e
        if self.error:
            print("[ota]", self.error)
        self.busy = ""

    async def _check(self):
        self.busy = "checking"
        c = Https(API)
        try:
            base = "/repos/%s/git/" % self.repo
            head = (await c.json(base + "ref/heads/" + self.branch))["object"]["sha"]
            info = await c.json(base + "commits/" + head)
            tree = await c.json(base + "trees/%s?recursive=1" % info["tree"]["sha"])
        finally:
            await c.close()
        files = [(t["path"], t["sha"], t.get("size", 0)) for t in tree["tree"]
                 if t["type"] == "blob" and wanted(t["path"])]
        del tree
        if not any(f[0] == "main.py" for f in files):
            raise OtaError("main.py is missing from the repo's top folder")
        todo = []
        for path, sha, size in files:
            if await _git_sha(path) != sha:
                todo.append((path, sha, size))
        self.latest = {"commit": head, "message": info["message"][:200],
                       "date": info["committer"]["date"][:10]}
        self._todo = todo
        self.changed = [t[0] for t in todo]
        if not todo and (not self.installed or self.installed["commit"] != head):
            self._set_installed(self.latest)    # e.g. uploaded by USB, or only docs changed

    def _set_installed(self, c):
        self.installed = c
        boot._mkdirs(INSTALLED)
        _write(INSTALLED, c)

    async def _install(self):
        self.busy = "downloading"
        self.percent = 0
        for d in ("ota/new/", "ota/old/"):
            boot._mkdirs(d)
            _clear(d[:-1])
        total = sum(t[2] for t in self._todo) or 1
        try:
            fs = os.statvfs("/")
            if fs[0] * fs[3] < total + 65536:
                raise OtaError("not enough free space on the Pico")
        except AttributeError:
            pass                        # desktop Windows
        got = [0]
        c = Https(RAW)
        try:
            for path, sha, size in self._todo:
                h = hashlib.sha1(("blob %d\x00" % size).encode())
                with open("ota/new/" + boot._flat(path), "wb") as f:
                    def sink(data):
                        f.write(data)
                        h.update(data)
                        got[0] += len(data)
                        self.percent = min(99, got[0] * 100 // total)
                    await c.get("/%s/%s/%s" % (self.repo, self.latest["commit"], path), sink)
                if _hex(h) != sha:
                    raise OtaError("%s arrived damaged, nothing was changed" % path)
        except Exception:
            _clear("ota/new")
            raise
        finally:
            await c.close()
        self.busy = "restarting"
        self.percent = 100
        if self.before_restart:
            self.before_restart()
        try:
            os.remove("ota/failed.json")
        except OSError:
            pass
        _write("ota/next.json", self.latest)
        # From here on boot.py takes over, whatever happens.
        boot._save({"step": "ready", "commit": self.latest["commit"],
                    "files": self.changed,
                    "added": [p for p in self.changed if not _exists(p)]})
        await asyncio.sleep(2)          # let the web page show "restarting"
        import machine
        machine.reset()

    # ------------------------------------------------------------ background
    def confirm(self):
        """The new version works: keep it."""
        nxt = _read("ota/next.json")
        os.remove(boot.STATE)
        self.trial = False
        if nxt.get("commit"):
            self._set_installed(nxt)
        _clear("ota/old")
        print("[ota] update confirmed:", self.installed_name())

    async def run(self, healthy):
        """Background task. healthy() must be true for 30 s in a row before a
        new version is kept; then GitHub is checked once a day."""
        good = 0
        while self.trial:
            await asyncio.sleep(5)
            good = good + 5 if healthy() and self.is_online() else 0
            if good >= 30:
                self.confirm()
        await asyncio.sleep(60)
        while True:
            if self.repo and self.is_online():
                self.start("check")
                await asyncio.sleep(CHECK_EVERY_S)
            else:
                await asyncio.sleep(300)
