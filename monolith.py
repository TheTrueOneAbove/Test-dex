"""Monolith: your Android phone's desktop, in a window on your PC.

Built on scrcpy (https://github.com/Genymobile/scrcpy, v3+ for virtual displays).
Run:  python monolith.py   -> opens the control panel in your browser.
No pip installs; standard library only.
"""
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

FROZEN = getattr(sys, "frozen", False)  # running as Monolith.exe
HERE = Path(sys.executable if FROZEN else __file__).resolve().parent  # where scrcpy gets unzipped
PAGE = (Path(getattr(sys, "_MEIPASS", HERE)) / "monolith.html").read_bytes()  # read once, not per request
IDLE_EXIT = 20  # seconds with no page open and nothing streaming before Monolith quits
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flashes on Windows

RESOLUTIONS = {"1280x720", "1920x1080", "2560x1440"}
FPS = {"30", "60", "90", "120"}
CODECS = {"h264", "h265"}
PACKAGE = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$")
SEP = "@@MONOLITH@@"
BATTERY_STATUS = {"2": "Charging", "3": "Discharging", "4": "Not charging", "5": "Full"}


def find_tool(name):
    """PATH first, then a scrcpy folder unzipped next to this file."""
    found = shutil.which(name)
    if found:
        return found
    for exe in HERE.glob(f"scrcpy*/{name}*"):
        if exe.name in (name, f"{name}.exe"):  # not scrcpy.png, which ships beside scrcpy.exe
            return str(exe)
    return None


def parse_devices(text):
    """`adb devices -l` body -> {serial: {state, model}}."""
    devices = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and not line.startswith("List of"):
            model = next((p[6:] for p in parts if p.startswith("model:")), parts[0])
            devices[parts[0]] = {"state": parts[1], "model": model.replace("_", " ")}
    return devices


def gb(kib):
    return f"{int(kib) / 1024 ** 2:.1f} GB"


def parse_specs(text):
    """Output of SPECS_CMD -> [{title, rows: [[label, value]]}], skipping anything missing."""
    chunks = (text.split(SEP) + [""] * 6)[:6]
    props = dict(re.findall(r"^\[(.+?)\]: \[(.*?)\]$", chunks[0], re.M))
    p = lambda *keys: next((props[k] for k in keys if props.get(k)), "")
    mem = re.search(r"MemTotal:\s+(\d+)", chunks[1])
    df = chunks[2].split()  # Filesystem 1K-blocks Used Available ...
    size = re.findall(r"(\d+x\d+)", chunks[3])
    dens = re.findall(r"density: (\d+)", chunks[3])
    bat = dict(re.findall(r"^\s*(\w[\w ]*): (.+)$", chunks[4], re.M))
    oneui = p("ro.build.version.oneui")
    soc = " ".join(filter(None, [p("ro.soc.manufacturer"), p("ro.soc.model")])) or p("ro.board.platform", "ro.hardware")

    groups = [
        ("System", [
            ("Model", f"{p('ro.product.manufacturer').title()} {p('ro.product.model')}".strip()),
            ("Codename", p("ro.product.device")),
            ("Android", f"{p('ro.build.version.release')} (API {p('ro.build.version.sdk')})" if p("ro.build.version.release") else ""),
            ("One UI", f"{int(oneui) // 10000}.{int(oneui) // 100 % 100}" if oneui.isdigit() else ""),
            ("Security patch", p("ro.build.version.security_patch")),
            ("Build", p("ro.build.display.id")),
        ]),
        ("Hardware", [
            ("Chipset", soc),
            ("CPU cores", chunks[5].strip()),
            ("Architecture", p("ro.product.cpu.abi")),
            ("RAM", gb(mem.group(1)) if mem else ""),
            ("Storage", f"{gb(df[-3])} free of {gb(df[-5])}" if len(df) >= 6 and df[-5].isdigit() else ""),
        ]),
        ("Display", [
            ("Resolution", " × ".join(size[-1].split("x")) if size else ""),
            ("Density", f"{dens[-1]} dpi" if dens else ""),
        ]),
        ("Battery", [
            ("Level", f"{bat['level']}%" if "level" in bat else ""),
            ("Status", BATTERY_STATUS.get(bat.get("status", ""), "")),
            ("Temperature", f"{int(bat['temperature']) / 10:.1f} °C" if bat.get("temperature", "").isdigit() else ""),
            ("Health", "Good" if bat.get("health") == "2" else ""),
        ]),
    ]
    return [{"title": t, "rows": [[k, v] for k, v in rows if v]} for t, rows in groups]


# One adb round-trip for every spec (each adb call costs ~50-100 ms).
SPECS_CMD = (f"getprop; echo {SEP}; grep MemTotal /proc/meminfo; echo {SEP}; df -k /data | tail -1; "
             f"echo {SEP}; wm size; wm density; echo {SEP}; dumpsys battery; echo {SEP}; nproc")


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
            f"--max-fps={fps}", "--stay-awake", "--window-title=Monolith"]
    if mode == "desktop":
        dpi = round(int(res.split("x")[1]) * 160 / 1080)  # desktop-sized UI at any resolution
        # -x: the Android desktop resizes with the window, like a real monitor
        args += [f"--new-display={res}/{dpi}", "-x", "--keep-active", "--display-ime-policy=local"]
        if app:
            args.append(f"--start-app={app}")
    else:
        args += [f"--max-size={max(map(int, res.split('x')))}", "--turn-screen-off"]
    return args


class Hub:
    """All live state. Every change bumps `version`, which wakes long-polling browsers."""

    def __init__(self):
        self.cond = threading.Condition()
        self.version, self.devices, self.specs = 0, {}, {}
        self.procs, self.logs = {}, {}
        self.tracker = None
        self.viewers, self.last_seen = 0, time.time() + 40  # extra grace while the browser starts

    def changed(self):
        with self.cond:
            self.version += 1
            self.cond.notify_all()

    def wait(self, since, timeout=25):
        with self.cond:
            self.cond.wait_for(lambda: self.version != since, timeout)

    def snapshot(self):
        with self.cond:
            return {"version": self.version, "scrcpy": bool(find_tool("scrcpy")), "adb": bool(find_tool("adb")),
                    "devices": [{"serial": s, **d} for s, d in self.devices.items()],
                    "specs": dict(self.specs),
                    "sessions": {s: {"running": p.poll() is None,
                                     "error": "\n".join(self.logs[s]) if p.poll() not in (None, 0) else ""}
                                 for s, p in self.procs.items()}}

    # -- phones --------------------------------------------------------------
    def track(self):
        """Push-based: adb tells us when a phone connects. No polling."""
        while True:
            adb = find_tool("adb")
            if adb:
                try:
                    self.tracker = subprocess.Popen([adb, "track-devices", "-l"], stdout=subprocess.PIPE,
                                                    stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
                    out = self.tracker.stdout
                    while len(head := out.read(4)) == 4:  # 4 hex digits of length, then the list
                        self.set_devices(parse_devices(out.read(int(head, 16)).decode(errors="replace")))
                except (OSError, ValueError):
                    pass
            self.set_devices({})
            time.sleep(2)  # adb missing or its server restarted; try again

    def set_devices(self, devices):
        with self.cond:
            if devices == self.devices:
                return
            self.devices = devices
            self.specs = {s: v for s, v in self.specs.items() if devices.get(s, {}).get("state") == "device"}
            new = [s for s, d in devices.items() if d["state"] == "device" and s not in self.specs]
            for s in new:
                self.specs[s] = None  # loading; fetched once per connection
        for s in new:
            threading.Thread(target=self.fetch_specs, args=(s,), daemon=True).start()
        self.changed()

    def fetch_specs(self, serial):
        try:
            out = subprocess.run([find_tool("adb"), "-s", serial, "shell", SPECS_CMD], capture_output=True,
                                 text=True, errors="replace", timeout=15, creationflags=NO_WINDOW).stdout
            specs = parse_specs(out)
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            specs = []
        with self.cond:
            if serial in self.specs:
                self.specs[serial] = specs
        self.changed()

    # -- scrcpy sessions -----------------------------------------------------
    def start(self, serial, args):
        self.stop(serial)
        proc = subprocess.Popen([find_tool("scrcpy"), *args], stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True, errors="replace", creationflags=NO_WINDOW)
        log = deque(maxlen=6)
        with self.cond:
            self.procs[serial], self.logs[serial] = proc, log

        def drain():  # keeps the pipe from filling and blocking scrcpy, then reports the exit
            log.extend(line.rstrip() for line in proc.stderr)
            proc.wait()
            self.changed()
        threading.Thread(target=drain, daemon=True).start()
        self.changed()

    def stop(self, serial):
        with self.cond:
            proc = self.procs.pop(serial, None)
        if proc and proc.poll() is None:
            proc.terminate()
        self.changed()

    def shutdown(self):
        for serial in list(self.procs):
            self.stop(serial)
        if self.tracker:
            self.tracker.kill()


HUB = Hub()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except ConnectionError:
            pass  # the page was closed mid long-poll

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            self.send(200, PAGE, "text/html; charset=utf-8")
        elif url.path == "/api/state":
            since = parse_qs(url.query).get("since", ["-1"])[0]
            with HUB.cond:
                HUB.viewers += 1  # an open page always has one long-poll in flight
            try:
                if since.lstrip("-").isdigit():
                    HUB.wait(int(since))  # long-poll: answers the moment anything changes
                self.send(200, HUB.snapshot())
            finally:
                with HUB.cond:
                    HUB.viewers -= 1
                    HUB.last_seen = max(HUB.last_seen, time.time())
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        # Only our own page may drive this server (blocks cross-site requests from other tabs).
        if self.headers.get("Origin") not in (None, f"http://{self.headers.get('Host')}"):
            return self.send(403, {"error": "forbidden"})
        try:
            opts = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            serial = opts.get("serial")
            if HUB.devices.get(serial, {}).get("state") != "device":
                raise ValueError("Phone not connected, or USB debugging not allowed on it yet.")
            if self.path == "/api/launch":
                if not find_tool("scrcpy"):
                    raise ValueError("scrcpy not found")
                HUB.start(serial, build_args(opts))
            elif self.path == "/api/stop":
                HUB.stop(serial)
            else:
                return self.send(404, {"error": "not found"})
            self.send(200, {"ok": True})
        except (ValueError, KeyError, json.JSONDecodeError, OSError) as e:
            self.send(400, {"error": str(e)})


def quit_when_idle(server):
    """The exe has no window to close: quit once the page is closed and nothing is streaming."""
    while True:
        time.sleep(5)
        streaming = any(p.poll() is None for p in list(HUB.procs.values()))
        if HUB.viewers == 0 and not streaming and time.time() - HUB.last_seen > IDLE_EXIT:
            return server.shutdown()


def main():
    threading.Thread(target=HUB.track, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)  # localhost only, free port
    threading.Thread(target=quit_when_idle, args=(server,), daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Monolith running at {url}  (Ctrl+C to quit)", flush=True)
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        HUB.shutdown()


if __name__ == "__main__":
    sys.exit(main())
