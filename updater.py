# updater.py - updates this Pico from its public GitHub repo. (Same file in every
# light project; the repo name is in config.py.)
#
# Nothing here runs by itself: GitHub is only contacted when someone presses
# "Check for updates" (web page) or "Install" (web page, Home Assistant).
#
# check()    downloads the newest commit as one compressed file (about 90 KB) to
#            ota/repo.tgz and compares every file in it with the one on the Pico.
#            So it is always right, also after uploading over USB, and there is
#            no version file to maintain: pushing to the branch is all it takes.
#            (GitHub's API would be smaller, but allows only 60 requests an hour
#            for everything that shares your internet address.)
# install()  unpacks the files that differ to ota/new, checks each one, and
#            restarts. boot.py then swaps them in, and puts the old ones back if
#            the new version doesn't call confirm() in time.
#
# Never name a module like a folder on the Pico (such as ota/): MicroPython would
# import the folder instead.
#
# Only program files are touched (see wanted()). WiFi, Home Assistant login,
# settings and favourites live in files that are never in the repo.

import asyncio
import binascii
import hashlib
import json
import os
import time
import boot
import config
import timekeeping

ARCHIVE = "codeload.github.com"
SITE = "github.com"
PACK = "ota/repo.tgz"
MAX_PACK = 1000000          # bytes
TIMEOUT_S = 20

# Never updated: the safety net itself, and files made on the Pico.
KEEP = ("boot.py", "settings.json", "wifi.json", "mqtt.json", "name.json")
INSTALLED = "ota/installed.json"
CHECKS = "ota/checks.json"      # when GitHub was last contacted, and how often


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

    requests = 0                # sent since the start, by all connections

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
        Https.requests += 1
        self.w.write(("GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: pico-light\r\n"
                      "Accept: */*\r\n"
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
            raise OtaError("GitHub is refusing downloads right now, try again later")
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


# ---------------------------------------------------------------- archive
def _gunzip(f):
    try:
        import deflate
        return deflate.DeflateIO(f, deflate.GZIP)
    except ImportError:                 # desktop Python (tests)
        import gzip
        return gzip.GzipFile(fileobj=f)


class Pack:
    """Reads ota/repo.tgz, file by file, in small steps."""

    def __init__(self):
        self.commit = ""
        self.time = 0

    async def walk(self, on_file):
        """on_file(path, size) returns a sink(bytes) for files it wants, or None.
        sink(None) means the file is complete."""
        with open(PACK, "rb") as f:
            z = _gunzip(f)
            while True:
                head = await self._exactly(z, 512)
                if not head[0]:
                    return                      # the end marker
                name = head[:100].split(b"\x00")[0].decode()
                folder = head[345:500].split(b"\x00")[0].decode()
                if folder:
                    name = folder + "/" + name
                size = int(head[124:135].decode(), 8)
                kind = head[156:157]
                sink = None
                if kind == b"g":                # git stores the commit here
                    info = await self._exactly(z, size)
                    at = info.find(b"comment=")
                    self.commit = info[at + 8:at + 48].decode() if at >= 0 else ""
                    await self._exactly(z, -size % 512)
                    continue
                if kind in (b"0", b"\x00"):
                    self.time = int(head[136:147].decode(), 8)
                    sink = on_file(name[name.find("/") + 1:], size)
                left = size
                while left:
                    data = await self._exactly(z, min(left, 1024))
                    left -= len(data)
                    if sink:
                        sink(data)
                if sink:
                    sink(None)
                await self._exactly(z, -size % 512)

    @staticmethod
    async def _exactly(z, n):
        data = b""
        while len(data) < n:
            more = z.read(n - len(data))
            if not more:
                raise OtaError("the download is damaged")
            data += more
        await asyncio.sleep(0)                  # let the lights carry on
        return data


# ---------------------------------------------------------------- updater
class Updater:
    def __init__(self, is_online, before_restart=None, tz=None):
        self.repo = getattr(config, "GITHUB_REPO", "")
        self.branch = getattr(config, "GITHUB_BRANCH", "main")
        self.is_online = is_online
        self.before_restart = before_restart    # e.g. save pending settings
        self.tz = tz or (lambda: "UTC")         # time zone for "last checked"
        self.checks = _read(CHECKS)             # {"count", "us", "requests"}
        self.busy = ""              # "" | "checking" | "installing" | "restarting"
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

    def last_check(self):
        c = self.checks
        if not c.get("count"):
            return None
        return {"count": c["count"], "requests": c["requests"],
                "time": timekeeping.local_stamp(self.tz(), c["us"])}

    def status(self):
        return {"last_check": self.last_check(), "repo": self.repo, "busy": self.busy, "percent": self.percent,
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
            # Certificates have dates, so the time comes first.
            if not timekeeping.synced and not await timekeeping.sync_now(config.NTP_HOST):
                raise OtaError("no time from the internet (%s)" % timekeeping.last_error)
            if self.trial:
                raise OtaError("still trying out the last update, wait a few minutes")
            # Install exactly what the last check showed, without a new download.
            if action != "install" or not self._todo or not _exists(PACK):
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
        before = Https.requests
        us = timekeeping.utc_us() or timekeeping.utc_now() * 1000000
        try:
            await self._compare()
        finally:                            # failed checks count too
            self.checks = {"count": self.checks.get("count", 0) + 1, "us": us,
                           "requests": Https.requests - before}
            boot._mkdirs(CHECKS)
            _write(CHECKS, self.checks)
            print("[ota] check %d: %s" % (self.checks["count"], self.last_check()["time"]))

    async def _compare(self):
        self.busy = "checking"
        self._todo = []
        self.changed = None
        boot._mkdirs(PACK)
        await self._download()
        files = []

        def on_file(path, size):
            if not wanted(path):
                return None
            h = hashlib.sha1(("blob %d\x00" % size).encode())

            def sink(data):
                if data is None:
                    files.append((path, _hex(h), size))
                else:
                    h.update(data)
            return sink

        pack = Pack()
        await pack.walk(on_file)
        if not pack.commit or not any(f[0] == "main.py" for f in files):
            raise OtaError("main.py is missing from the repo's top folder")
        todo = []
        for f in files:
            if await _git_sha(f[0]) != f[1]:
                todo.append(f)
        t = time.gmtime(pack.time - timekeeping._EPOCH_OFFSET)
        self.latest = {"commit": pack.commit, "date": "%04d-%02d-%02d" % tuple(t[:3]),
                       "message": await self._message(pack.commit) if todo else ""}
        self._todo = todo
        self.changed = [f[0] for f in todo]
        if not todo:
            os.remove(PACK)
            if not self.installed or self.installed["commit"] != pack.commit:
                self._set_installed(self.latest)    # uploaded by USB, or only docs changed

    async def _download(self):
        got = [0]
        c = Https(ARCHIVE)
        try:
            with open(PACK, "wb") as f:
                def sink(data):
                    got[0] += len(data)
                    if got[0] > MAX_PACK:
                        raise OtaError("the repo is too big for the Pico")
                    f.write(data)
                await c.get("/%s/tar.gz/refs/heads/%s" % (self.repo, self.branch), sink)
        finally:
            await c.close()

    async def _message(self, commit):
        """First line of the commit message. Only for show, so never an error."""
        text = [b""]

        def sink(data):
            text[0] += data
            if len(text[0]) > 2000:
                raise OtaError("enough")        # the rest is the whole change

        c = Https(SITE)
        try:
            await c.get("/%s/commit/%s.patch" % (self.repo, commit), sink)
        except Exception:
            pass
        await c.close()
        try:
            t = text[0].split(b"\nSubject: ", 1)[1].split(b"\n\n")[0].decode()
            t = t.split("\n---")[0].replace("\n ", " ")
            t = (t.split("] ", 1)[1] if t.startswith("[PATCH") else t)[:200]
            if not t.startswith("=?"):          # accents etc. arrive encoded
                return t
        except Exception:
            pass
        return "build " + commit[:7]

    def _set_installed(self, c):
        self.installed = c
        boot._mkdirs(INSTALLED)
        _write(INSTALLED, c)

    async def _install(self):
        self.busy = "installing"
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
        todo = {t[0]: t[1] for t in self._todo}
        got = [0]
        bad = list(todo)
        opened = []

        def on_file(path, size):
            if path not in todo:
                return None
            h = hashlib.sha1(("blob %d\x00" % size).encode())
            f = open("ota/new/" + boot._flat(path), "wb")
            opened.append(f)

            def sink(data):
                if data is None:
                    f.close()
                    if _hex(h) == todo[path]:
                        bad.remove(path)
                else:
                    f.write(data)
                    h.update(data)
                    got[0] += len(data)
                    self.percent = min(99, got[0] * 100 // total)
            return sink

        try:
            await Pack().walk(on_file)
            if bad:
                raise OtaError("%s arrived damaged, nothing was changed" % bad[0])
        except Exception:
            for f in opened:
                f.close()
            _clear("ota/new")
            self._todo = []                     # download it again next time
            raise
        os.remove(PACK)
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
        """Background task after an update: healthy() must be true for 30 s in a
        row before the new version is kept. Never contacts GitHub."""
        good = 0
        while self.trial:
            await asyncio.sleep(5)
            good = good + 5 if healthy() and self.is_online() else 0
            if good >= 30:
                self.confirm()
