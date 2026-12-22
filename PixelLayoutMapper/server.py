"""PixelLayoutMapper - local web app for laying out LED pixel maps.

Run:   python server.py            (opens http://127.0.0.1:8077)
       python server.py --port 9000 --no-browser
       python server.py --firmware-dir ..   (the project folder, default)

Standard library only - nothing to pip install. Everything you make is
stored as JSON under ./data:
    data/library.json        your components (triangle, line, hex, ...)
    data/maps/<name>.json    each map / layout you build
    data/exports/<name>.json pixel-map exports
"""

import argparse
import json
import os
import re
import shutil
import sys
import threading
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")
DATA = os.path.join(ROOT, "data")
MAPS = os.path.join(DATA, "maps")
EXPORTS = os.path.join(DATA, "exports")
LIBRARY = os.path.join(DATA, "library.json")
FIRMWARE_DIR = None          # set from --firmware-dir


def safe_name(name):
    name = re.sub(r"[^A-Za-z0-9 _.\-]", "", unquote(name)).strip().strip(".")
    return name[:80]


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data, pretty_text=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        if pretty_text is not None:
            f.write(pretty_text)
        else:
            json.dump(data, f, indent=1)
    os.replace(tmp, path)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=STATIC, **kw)

    def log_message(self, fmt, *args):      # quieter console
        if not self.path.startswith("/api/"):
            return
        sys.stderr.write("%s %s\n" % (self.command, self.path))

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    # ------------------------------------------------------------ helpers
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        return raw.decode("utf-8")

    def _route(self):
        parts = [p for p in self.path.split("?")[0].split("/") if p]
        return parts[1:] if parts[:1] == ["api"] else None

    # ------------------------------------------------------------ verbs
    def do_GET(self):
        r = self._route()
        if r is None:
            return super().do_GET()
        if r == ["info"]:
            fw = FIRMWARE_DIR if FIRMWARE_DIR and os.path.isdir(FIRMWARE_DIR) else None
            return self._json({"firmware_dir": fw})
        if r == ["library"]:
            return self._json(read_json(LIBRARY, {"components": []}))
        if r == ["maps"]:
            os.makedirs(MAPS, exist_ok=True)
            names = sorted(f[:-5] for f in os.listdir(MAPS) if f.endswith(".json"))
            return self._json({"maps": names})
        if len(r) == 2 and r[0] == "maps":
            data = read_json(os.path.join(MAPS, safe_name(r[1]) + ".json"), None)
            return self._json(data) if data is not None else self._json({"error": "not found"}, 404)
        self._json({"error": "unknown"}, 404)

    def do_PUT(self):
        r = self._route()
        try:
            text = self._body()
            data = json.loads(text)
        except ValueError:
            return self._json({"error": "bad json"}, 400)
        if r == ["library"]:
            write_json(LIBRARY, data)
            return self._json({"ok": True})
        if len(r) == 2 and r[0] in ("maps", "exports"):
            name = safe_name(r[1])
            if not name:
                return self._json({"error": "bad name"}, 400)
            folder = MAPS if r[0] == "maps" else EXPORTS
            path = os.path.join(folder, name + ".json")
            write_json(path, data, pretty_text=text if r[0] == "exports" else None)
            return self._json({"ok": True, "path": path})
        if r == ["firmware-layout"]:
            if not FIRMWARE_DIR or not os.path.isdir(FIRMWARE_DIR):
                return self._json({"error": "no firmware folder configured"}, 400)
            target = os.path.join(FIRMWARE_DIR, "layout.json")
            backup = None
            if os.path.exists(target):
                backup = os.path.join(FIRMWARE_DIR, "layout.backup.json")
                shutil.copyfile(target, backup)
            write_json(target, data, pretty_text=text)
            return self._json({"ok": True, "path": target, "backup": backup})
        self._json({"error": "unknown"}, 404)

    def do_DELETE(self):
        r = self._route()
        if r and len(r) == 2 and r[0] == "maps":
            path = os.path.join(MAPS, safe_name(r[1]) + ".json")
            if os.path.exists(path):
                os.remove(path)
            return self._json({"ok": True})
        self._json({"error": "unknown"}, 404)


def main():
    global FIRMWARE_DIR
    ap = argparse.ArgumentParser(description="PixelLayoutMapper")
    ap.add_argument("--port", type=int, default=8077)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--firmware-dir",
                    default=os.path.join(ROOT, ".."),
                    help="folder whose layout.json the 'Send to NanoPixel' button writes")
    args = ap.parse_args()
    FIRMWARE_DIR = os.path.abspath(args.firmware_dir)
    for d in (MAPS, EXPORTS):
        os.makedirs(d, exist_ok=True)

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = "http://127.0.0.1:%d/" % args.port
    print("PixelLayoutMapper running at", url)
    print("Data folder:", DATA)
    if os.path.isdir(FIRMWARE_DIR):
        print("NanoPixel firmware folder:", FIRMWARE_DIR)
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
