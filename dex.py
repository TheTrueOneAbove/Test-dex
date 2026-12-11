"""DeX for PC: run your Android phone's desktop mode in a window on your PC.

Built on scrcpy (https://github.com/Genymobile/scrcpy, v3+ for virtual displays).
Run:  python dex.py   -> opens the control panel in your browser.
No pip installs; standard library only.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flashes on Windows

RESOLUTIONS = {"1280x720", "1920x1080", "2560x1440"}
FPS = {"30", "60", "90", "120"}
CODECS = {"h264", "h265"}
PACKAGE = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$")


def find_tool(name):
    """PATH first, then a scrcpy folder unzipped next to this file."""
    found = shutil.which(name)
    if found:
        return found
    for exe in HERE.glob(f"scrcpy*/{name}*"):
        if exe.stem == name:
            return str(exe)
    return None


def list_devices():
    adb = find_tool("adb")
    if not adb:
        return []
    try:
        out = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True,
                             timeout=5, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    devices = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            model = next((p[6:] for p in parts if p.startswith("model:")), parts[0])
            devices.append({"serial": parts[0], "state": parts[1], "model": model.replace("_", " ")})
    return devices


def build_args(opts):
    """Validated launch options -> scrcpy argv. Raises ValueError on bad input."""
    mode, res = opts.get("mode"), opts.get("res", "1920x1080")
    fps, codec = str(opts.get("fps", "60")), opts.get("codec", "h265")
    app = (opts.get("app") or "").strip()
    if mode not in ("desktop", "mirror") or res not in RESOLUTIONS or fps not in FPS or codec not in CODECS:
        raise ValueError("invalid option")
    if app and not PACKAGE.match(app):
        raise ValueError("app must be a package name like com.sec.android.app.launcher")

    args = ["--serial", opts["serial"], f"--video-codec={codec}", "--video-bit-rate=16M",
            f"--max-fps={fps}", "--stay-awake", "--window-title=DeX"]
    if mode == "desktop":
        height = int(res.split("x")[1])
        dpi = round(height * 160 / 1080)  # desktop-sized UI at any resolution
        # -x: the Android desktop resizes with the window, like a real monitor
        args += [f"--new-display={res}/{dpi}", "-x", "--keep-active", "--display-ime-policy=local"]
        if app:
            args.append(f"--start-app={app}")
    else:
        args += [f"--max-size={max(map(int, res.split('x')))}", "--turn-screen-off"]
    return args


class Sessions:
    """One scrcpy process per device; keeps its last log lines for error reporting."""

    def __init__(self):
        self.procs, self.logs, self.lock = {}, {}, threading.Lock()

    def start(self, serial, args):
        self.stop(serial)
        proc = subprocess.Popen([find_tool("scrcpy"), *args], stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True, errors="replace",
                                creationflags=NO_WINDOW)
        log = deque(maxlen=6)
        with self.lock:
            self.procs[serial], self.logs[serial] = proc, log
        # drain stderr so the pipe never fills and blocks scrcpy
        threading.Thread(target=lambda: log.extend(l.rstrip() for l in proc.stderr), daemon=True).start()

    def stop(self, serial):
        with self.lock:
            proc = self.procs.pop(serial, None)
        if proc and proc.poll() is None:
            proc.terminate()

    def status(self):
        with self.lock:
            return {s: {"running": p.poll() is None,
                        "error": p.poll() not in (None, 0) and "\n".join(self.logs[s]) or ""}
                    for s, p in self.procs.items()}


SESSIONS = Sessions()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            self.send(200, (HERE / "dex.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/state":
            self.send(200, {"scrcpy": bool(find_tool("scrcpy")), "adb": bool(find_tool("adb")),
                            "devices": list_devices(), "sessions": SESSIONS.status()})
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        # Only our own page may drive this server (blocks cross-site requests from other tabs).
        if self.headers.get("Origin") not in (None, f"http://{self.headers.get('Host')}"):
            return self.send(403, {"error": "forbidden"})
        try:
            opts = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            serial = opts.get("serial")
            if serial not in {d["serial"] for d in list_devices() if d["state"] == "device"}:
                raise ValueError("device not connected or not authorized")
            if self.path == "/api/launch":
                if not find_tool("scrcpy"):
                    raise ValueError("scrcpy not found")
                SESSIONS.start(serial, build_args(opts))
            elif self.path == "/api/stop":
                SESSIONS.stop(serial)
            else:
                return self.send(404, {"error": "not found"})
            self.send(200, {"ok": True})
        except (ValueError, KeyError, json.JSONDecodeError, OSError) as e:
            self.send(400, {"error": str(e)})


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)  # localhost only, free port
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"DeX for PC running at {url}  (Ctrl+C to quit)")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for serial in list(SESSIONS.procs):
            SESSIONS.stop(serial)


if __name__ == "__main__":
    sys.exit(main())
