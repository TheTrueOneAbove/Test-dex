"""Monolith: your Android phone's desktop, in a window on your PC.

Streams through our own pipeline (stream.py) from scrcpy's phone-side server, and renders in an app window
with hardware video decode (view.html). Run:  python monolith.py   (standard library only).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tempfile
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import applog
import logging
import lsfg
import native
import stream
import ws
from stream import Stream

log = logging.getLogger("monolith")
LOG_DIR = lsfg.config_file().with_name("logs")
NATIVE = False  # True once Monolith's own window is up; every other window then opens the same way

FROZEN = getattr(sys, "frozen", False)  # running as Monolith.exe
HERE = Path(sys.executable if FROZEN else __file__).resolve().parent  # where scrcpy gets unzipped
ASSETS = Path(getattr(sys, "_MEIPASS", HERE))
PAGE = (ASSETS / "monolith.html").read_bytes()  # read once, not per request
VIEW = (ASSETS / "view.html").read_bytes()
CAPTURE = (ASSETS / "capture.html").read_bytes()
THEME = (ASSETS / "theme.css").read_bytes()  # tokens + the three themes, shared by every page
FONT = ASSETS / "fonts" / "InterVariable.woff2"
ICONS_DIR = ASSETS / "icons"
ICONS = json.loads((ICONS_DIR / "icons.json").read_text())  # [[id, name]]: the 10 app icon designs
ICON_IDS = {k for k, _ in ICONS}
PORT = 47831
IDLE_EXIT = 20  # seconds with no page open and nothing streaming before Monolith quits
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flashes on Windows

RESOLUTIONS = {"1280x720", "1920x1080", "2560x1440"}
FPS = {"30", "60", "90", "120"}
BITRATES = {"auto", "8", "16", "24", "40"}  # Mbps
PACKAGE = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$")
SEP = "@@MONOLITH@@"
BATTERY_STATUS = {"2": "Charging", "3": "Discharging", "4": "Not charging", "5": "Full"}


def app_version():
    ver = Path(sys.executable).with_name("version.txt")
    return ver.read_text().strip() if FROZEN and ver.exists() else "dev"


def phone_servers():
    """Monolith Server first, scrcpy's own server as the fallback (either alone works)."""
    return [(p, v) for n, v in (("monolith-server", stream.MONOLITH_VERSION), ("scrcpy-server", stream.SERVER_VERSION))
            if (p := find_tool(n))]


def find_tool(name):
    """PATH first, then the scrcpy folder bundled next to this file (or a system install, for the phone server)."""
    found = shutil.which(name)
    if found:
        return found
    spots = [HERE / name, *HERE.glob(f"scrcpy*/{name}*")]
    if name == "scrcpy-server":
        scrcpy = shutil.which("scrcpy")
        spots += [Path(scrcpy).parent / name] if scrcpy else []
        spots += [Path("/usr/share/scrcpy") / name, Path("/usr/local/share/scrcpy") / name]
    for exe in spots:
        if exe.is_file() and exe.name in (name, f"{name}.exe"):  # not scrcpy.png, which ships beside scrcpy.exe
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


def parse_opts(q):
    """Query-string/JSON options -> validated launch options. Raises ValueError on bad input."""
    q = {k: v[0] if isinstance(v, list) else v for k, v in q.items()}  # parse_qs gives lists, JSON gives scalars
    mode, res, fps = q.get("mode"), q.get("res", "1920x1080"), str(q.get("fps", "60"))
    bitrate, app = str(q.get("bitrate", "auto")), (q.get("app") or "").strip()
    audio = str(q.get("audio", "1")).lower() in ("1", "true")
    if mode == "keys":
        audio = False  # keyboard + mouse only: the capture card brings picture and sound
    if mode not in ("desktop", "mirror", "keys") or res not in RESOLUTIONS or fps not in FPS or bitrate not in BITRATES:
        raise ValueError("One of the settings isn't valid.")
    if app and not PACKAGE.match(app):
        raise ValueError("App to open first must be a package name, like com.sec.android.app.launcher.")
    w, h = map(int, res.split("x"))
    # ~0.12 bits per pixel per frame at 60 fps. Above 60, consecutive frames differ less, so bits grow with the square
    # root of the rate, not linearly: 1080p120 gets 21 Mbps instead of 30 (smaller frames = less delay per frame)
    bps = int(bitrate) * 1_000_000 if bitrate != "auto" else int(w * h * 60 * 0.12 * (int(fps) / 60) ** 0.5)
    return {"serial": q.get("serial"), "mode": mode, "res": res, "fps": fps, "bitrate": bps, "app": app, "audio": audio,
            "dpi": round(h * 160 / 1080)}  # desktop-sized UI at any resolution


def app_window(url, size, title="Monolith"):
    """Open url in Monolith's own window; without WebView2, as a chromeless Edge/Chrome window or the default browser."""
    if NATIVE:
        native.open_window(title, url, *map(int, size.split(",")))
        return
    pf = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")]
    candidates = [shutil.which(n) for n in ("msedge", "google-chrome", "chromium", "chrome")]
    candidates += [Path(b) / rel for b in pf if b for rel in
                   ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")]
    for exe in candidates:
        if exe and Path(exe).is_file():
            # autoplay flag: the phone's audio must start without the user having to click the window first
            subprocess.Popen([str(exe), f"--app={url}", f"--window-size={size}", "--autoplay-policy=no-user-gesture-required"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            return
    webbrowser.open(url)


class Hub:
    """All live state. Every change bumps `version`, which wakes long-polling browsers."""

    def __init__(self):
        self.cond = threading.Condition()
        self.version, self.devices, self.specs = 0, {}, {}
        self.streams, self.errors = {}, {}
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
            return {"version": self.version, "server": bool(phone_servers()), "adb": bool(find_tool("adb")),
                    "app": app_version(), "phone_servers": [Path(p).name for p, _ in phone_servers()],
                    "devices": [{"serial": s, **d} for s, d in self.devices.items()],
                    "specs": dict(self.specs),
                    "sessions": {s: {"running": s in self.streams, "error": self.errors.get(s, "")}
                                 for s in {*self.streams, *self.errors}}}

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
            for s_ in devices.keys() - self.devices.keys():
                log.info("phone %s: %s (%s)", s_, devices[s_]["state"], devices[s_]["model"])
            for s_ in self.devices.keys() - devices.keys():
                log.info("phone %s: gone", s_)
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

    # -- streams -------------------------------------------------------------
    def attach(self, serial, stream):
        with self.cond:
            old, self.streams[serial] = self.streams.get(serial), stream
            self.errors.pop(serial, None)
        if old:
            old.stop()
        self.changed()

    def detach(self, serial, stream):
        with self.cond:
            if self.streams.get(serial) is stream:
                del self.streams[serial]
                if stream.error:
                    self.errors[serial] = stream.error
        self.changed()

    def stop(self, serial):
        stream = self.streams.get(serial)
        if stream:
            stream.stop()

    def shutdown(self):
        for serial in list(self.streams):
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

    def same_origin(self):
        # Only our own pages may drive this server (blocks other websites in the same browser).
        return self.headers.get("Origin") in (None, f"http://{self.headers.get('Host')}")

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            self.send(200, PAGE, "text/html; charset=utf-8")
        elif url.path == "/view":
            self.send(200, VIEW, "text/html; charset=utf-8")
        elif url.path == "/theme.css":
            self.send(200, THEME, "text/css; charset=utf-8")
        elif url.path == "/fonts/InterVariable.woff2":
            self.send(200, FONT.read_bytes(), "font/woff2")
        elif re.fullmatch(r"/(?:vendor/)?[\w-]+(?:\.[\w-]+)*\.js", url.path) and (ASSETS / url.path[1:]).is_file():
            self.send(200, (ASSETS / url.path[1:]).read_bytes(), "text/javascript; charset=utf-8")  # explicit type: Windows' registry MIME can break modules
        elif url.path in ("/icon.png", "/favicon.ico"):
            self.send(200, (ICONS_DIR / f"{current_icon()}.png").read_bytes(), "image/png")
        elif re.fullmatch(r"/icons/(\w+)\.png", url.path) and url.path[7:-4] in ICON_IDS:
            self.send(200, (ICONS_DIR / f"{url.path[7:-4]}.png").read_bytes(), "image/png")
        elif url.path == "/api/app":
            self.send(200, app_state())
        elif url.path == "/api/update":
            self.send(200, update_check())
        elif url.path == "/api/logs":
            after = parse_qs(url.query).get("after", ["0"])[0]
            self.send(200, {"lines": applog.since(int(after) if after.isdigit() else 0), "folder": str(LOG_DIR)})
        elif url.path == "/capture":
            self.send(200, CAPTURE, "text/html; charset=utf-8")
        elif url.path == "/api/capmodes":
            self.send(200, {"modes": capture_modes(parse_qs(url.query).get("name", [""])[0])})
        elif url.path == "/ws":
            self.serve_stream(parse_qs(url.query))
        elif url.path == "/api/devices":
            self.send(200, {"devices": load_devices()})
        elif url.path == "/api/lsfg":
            self.send(200, lsfg.status())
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

    def serve_stream(self, q):
        """The viewer's WebSocket: video down, input up."""
        key = self.headers.get("Sec-WebSocket-Key")
        try:
            if not (key and self.same_origin()):
                raise ValueError("forbidden")
            opts = parse_opts(q)
            if HUB.devices.get(opts["serial"], {}).get("state") != "device":
                raise ValueError("Phone not connected, or you haven't tapped Allow on it yet.")
            adb, jar = find_tool("adb"), phone_servers()
            if not (adb and jar):
                raise ValueError("Monolith is missing files. Reinstall it.")
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        self.send_response(101, "Switching Protocols")
        for k, v in (("Upgrade", "websocket"), ("Connection", "Upgrade"), ("Sec-WebSocket-Accept", ws.accept_key(key))):
            self.send_header(k, v)
        self.end_headers()
        self.close_connection = True
        sock = ws.WebSocket(self.connection, self.rfile)
        serial = opts["serial"]
        stream = Stream(adb, jar, serial, opts, sock.send, sock.close)
        if opts["mode"] == "keys":
            serial += " keys"  # its own slot: it must not stop (or be stopped by) a video stream of the same phone
        HUB.attach(serial, stream)
        try:
            stream.start()
            while msg := sock.recv():
                if msg[0] == 1:
                    try:
                        stream.handle(json.loads(msg[1]))
                    except json.JSONDecodeError:
                        pass
        except (RuntimeError, OSError) as e:
            stream.error = stream.error or str(e)
            try:
                sock.send(json.dumps({"k": "error", "text": stream.error}))
            except OSError:
                pass
        finally:
            stream.stop()
            sock.close()
            HUB.detach(serial, stream)

    def lsfg_action(self, body):
        """Lossless Scaling: launch it, choose its exe, apply a preset/custom settings to Settings.xml, restore the backup."""
        act, cfg = body.get("action"), lsfg.load_config()
        if act == "setpath":
            path = str(body.get("path", "")).strip().strip('"')
            if not lsfg.valid_exe(path):
                raise ValueError(f"That isn't {lsfg.EXE_NAME}.")
            lsfg.save_config({**cfg, "exe": path})
            return {"ok": True, "message": "Saved."}
        if act in ("apply", "launch"):
            done = []
            if act == "apply":
                values = lsfg.clean(lsfg.PRESETS[body["preset"]] if body.get("preset") in lsfg.PRESETS else body.get("values", {}))
                sp = lsfg.settings_path()
                if not (sp and sp.is_file()):
                    raise ValueError("Open Lossless Scaling once so it makes its settings file, then close it.")
                try:
                    done = lsfg.apply(sp, values, int(body.get("profile", 0)))
                except RuntimeError as e:
                    raise ValueError(str(e))
            if act == "launch" or body.get("launch"):
                lsfg.launch(lsfg.find_exe(cfg.get("exe")))
                done.append("Opening Lossless Scaling.")
            return {"ok": True, "message": "\n".join(done)}
        if act == "restore":
            if not lsfg.settings_path():  # no LOCALAPPDATA: not Windows
                raise ValueError("Lossless Scaling is a Windows program.")
            try:
                return {"ok": True, "message": "Restored " + lsfg.restore(lsfg.settings_path())}
            except RuntimeError as e:
                raise ValueError(str(e))
        raise ValueError("Unknown action.")

    def do_POST(self):
        if not self.same_origin():
            return self.send(403, {"error": "forbidden"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/capture":  # HDMI capture card: no phone connection needed, the PC just reads the card
                app_window(f"http://{self.headers['Host']}/capture", "1280,760", "Monolith · Capture card")
                return self.send(200, {"ok": True})
            if self.path == "/api/log":   # an error from one of our pages
                applog.from_page(body.get("text", ""), time.time())
                return self.send(200, {"ok": True})
            if self.path == "/api/logs":  # open the log folder in Explorer
                if not hasattr(os, "startfile"):
                    raise ValueError(f"The logs are in {LOG_DIR}")
                LOG_DIR.mkdir(parents=True, exist_ok=True)
                os.startfile(LOG_DIR)
                return self.send(200, {"ok": True})
            if self.path == "/api/show":  # a second launch of Monolith: bring this one to the front instead
                native.show_main() if NATIVE else app_window(f"http://{self.headers['Host']}/", "1100,760")
                return self.send(200, {"ok": True})
            if self.path == "/api/adb":
                return self.send(200, adb_wifi(body))
            if self.path == "/api/app":
                return self.send(200, app_action(body))
            if self.path == "/api/update":
                return self.send(200, update_install())
            if self.path == "/api/devices":
                return self.send(200, devices_action(body))
            if self.path == "/api/lsfg":
                return self.send(200, self.lsfg_action(body))
            serial = body.get("serial")
            if HUB.devices.get(serial, {}).get("state") != "device":
                raise ValueError("Phone not connected, or you haven't tapped Allow on it yet.")
            if self.path == "/api/open":
                opts = parse_opts(body)
                if not (find_tool("adb") and phone_servers()):
                    raise ValueError("Monolith is missing files. Reinstall it.")
                url = f"http://{self.headers['Host']}/view?" + urlencode({**body, "serial": serial})
                app_window(url, "1280,760" if opts["mode"] == "desktop" else "520,900", "Monolith · " + HUB.devices.get(serial, {}).get("model", "Phone"))
            elif self.path == "/api/desktopmode":  # Android's own desktop mode, for phones without DeX (Pixel and others)
                on = "1" if body.get("on") else "0"
                cmd = (f"settings put global force_desktop_mode_on_external_displays {on}; "
                       f"settings put global enable_freeform_support {on}; settings put global force_resizable_activities {on}")
                r = subprocess.run([find_tool("adb") or "adb", "-s", serial, "shell", cmd], capture_output=True, text=True,
                                   timeout=10, creationflags=NO_WINDOW)
                if r.returncode:
                    raise ValueError("The phone refused: " + (r.stderr or r.stdout).strip())
            elif self.path == "/api/stop":
                HUB.stop(serial)
            else:
                return self.send(404, {"error": "not found"})
            self.send(200, {"ok": True})
        except (ValueError, KeyError, json.JSONDecodeError, OSError, RuntimeError) as e:
            log.warning("%s refused: %s", self.path, e)
            self.send(400, {"error": str(e)})


ADDR = re.compile(r"^[A-Za-z0-9.\-]{1,253}:\d{1,5}$")


def adb_wifi(body):
    """Wireless debugging: `adb pair` (once per PC) and `adb connect`. For a phone that is only on a hub + capture card."""
    adb = find_tool("adb")
    if not adb:
        raise ValueError("Monolith is missing files. Reinstall it.")
    addr = str(body.get("addr", "")).strip()
    if not ADDR.match(addr):
        raise ValueError("Type the IP address and port the phone shows, like 192.168.1.20:37123.")
    if body.get("action") == "pair":
        code = str(body.get("code", "")).strip()
        if not re.fullmatch(r"\d{6}", code):
            raise ValueError("The pairing code is the 6 digits the phone shows.")
        args = ["pair", addr, code]
    elif body.get("action") == "connect":
        args = ["connect", addr]
    else:
        raise ValueError("Unknown action.")
    try:
        r = subprocess.run([adb, *args], capture_output=True, text=True, errors="replace", timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": "The phone did not answer. Check both are on the same Wi-Fi."}
    out = (r.stdout + r.stderr).strip()
    log.info("adb %s %s: %s", args[0], addr, out.splitlines()[-1] if out else r.returncode)
    return {"ok": r.returncode == 0 and not re.search(r"fail|unable|cannot|refused|error", out, re.I), "text": out}


def devices_file():
    return lsfg.config_file().with_name("devices.json")


def load_devices():
    try:
        return json.loads(devices_file().read_text())
    except (OSError, ValueError):
        return {}


def save_devices(data):
    f = devices_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data))


def devices_action(body):
    """Saved devices: each phone's launch options and frame-gen preset, kept on disk so they survive restarts."""
    data, serial = load_devices(), str(body.get("serial", ""))[:64]
    if not serial:
        raise ValueError("No phone connected.")
    if body.get("action") == "delete":
        data.pop(serial, None)
    elif body.get("action") == "save":
        o = body.get("options") or {}
        parse_opts({**o, "serial": serial})  # raises ValueError on anything invalid
        preset = body.get("preset")
        if preset not in lsfg.PRESETS:
            preset = None
        data[serial] = {"name": str(body.get("name", ""))[:80] or serial, "preset": preset,
                        "options": {k: str(o.get(k, "")) for k in ("mode", "res", "fps", "bitrate", "audio", "app")}}
    else:
        raise ValueError("Unknown action.")
    save_devices(data)
    return {"ok": True, "devices": data}


def app_file():
    return lsfg.config_file().with_name("app.json")


def app_config():
    try:
        return json.loads(app_file().read_text())
    except (OSError, ValueError):
        return {}


def save_app_config(cfg):
    app_file().parent.mkdir(parents=True, exist_ok=True)
    app_file().write_text(json.dumps(cfg))


def current_icon():
    icon = app_config().get("icon")
    return icon if icon in ICON_IDS else "blue"


CAN_SHORTCUT = FROZEN and sys.platform == "win32"
_desktop = None


def _ps(script):
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, text=True,
                       timeout=20, creationflags=NO_WINDOW)
    if r.returncode:
        raise ValueError("Windows refused: " + (r.stderr or r.stdout).strip()[:300])
    return r.stdout.strip()


def desktop_link():
    """Monolith.lnk on the desktop (asks Windows where the desktop is: it may be in OneDrive)."""
    global _desktop
    if _desktop is None:
        _desktop = Path(_ps("[Environment]::GetFolderPath('Desktop')"))
    return _desktop / "Monolith.lnk"


def write_shortcuts(desktop):
    """Start-menu shortcut always, desktop shortcut only if `desktop`; both use the chosen icon."""
    if not CAN_SHORTCUT:
        raise ValueError("Shortcuts are made by the Windows app (Monolith.exe).")
    q = lambda s: str(s).replace("'", "''")
    exe, ico = q(sys.executable), q(ICONS_DIR / f"{current_icon()}.ico")
    places = "'Desktop', 'Programs'" if desktop else "'Programs'"
    _ps("$w = New-Object -ComObject WScript.Shell; foreach ($f in " + places + ") {"
        " $s = $w.CreateShortcut((Join-Path ([Environment]::GetFolderPath($f)) 'Monolith.lnk'));"
        f" $s.TargetPath = '{exe}'; $s.WorkingDirectory = (Split-Path '{exe}'); $s.IconLocation = '{ico},0';"
        " $s.Description = 'Monolith: your phone on your PC'; $s.Save() }")
    if not desktop:
        desktop_link().unlink(missing_ok=True)


def app_state():
    on = False
    if CAN_SHORTCUT:
        try:
            on = desktop_link().exists()
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass
    return {"icon": current_icon(), "icons": ICONS, "desktop": on, "can_shortcut": CAN_SHORTCUT}


def app_action(body):
    """Pick the app icon (used in the app, its windows, and its shortcuts) or put Monolith on / off the desktop."""
    cfg = app_config()
    if "icon" in body:
        if body["icon"] not in ICON_IDS:
            raise ValueError("Unknown icon.")
        save_app_config({**cfg, "icon": body["icon"]})
        if CAN_SHORTCUT:
            try:
                write_shortcuts(desktop_link().exists())  # existing shortcuts take the new icon
            except (ValueError, OSError, subprocess.TimeoutExpired):
                pass
    if "desktop" in body:
        write_shortcuts(bool(body["desktop"]))
    return {"ok": True, **app_state()}


def first_run():
    """The first time the packaged app starts, put it on the desktop (once; removing it later is respected)."""
    flag = lsfg.config_file().with_name("installed")
    if Path(sys.executable).with_name("unins000.exe").exists():
        return  # installed with Monolith-Setup.exe: the installer made the shortcuts the user asked for
    if CAN_SHORTCUT and not flag.exists():
        try:
            write_shortcuts(True)
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("1")
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass


# Capture-card modes. Chromium picks NV12/YUY2 over MJPEG only at the same size and fps, and a page can't ask for a
# pixel format, so ffmpeg tells us which modes the card sends uncompressed and the page asks for one of those exactly.
UNCOMPRESSED = {"nv12": "NV12", "yuyv422": "YUY2", "uyvy422": "UYVY"}
CAPMODES = {}


def parse_modes(text):
    """`ffmpeg -f dshow -list_options true` output -> [{w, h, fps, fmt}], one per size+fps, uncompressed wins."""
    best = {}
    for kind, w, h, fps in re.findall(r"(pixel_format=\w+|vcodec=mjpeg)\s+min s=\S+ fps=\S+ max s=(\d+)x(\d+) fps=([\d.]+)", text):
        fmt = "MJPEG" if kind == "vcodec=mjpeg" else UNCOMPRESSED.get(kind.split("=")[1])
        key = (int(w), int(h), round(float(fps), 2))
        if fmt and (key not in best or best[key] == "MJPEG"):
            best[key] = fmt
    return [{"w": w, "h": h, "fps": fps, "fmt": f} for (w, h, fps), f in sorted(best.items(), reverse=True)]


def capture_modes(label):
    # Chrome labels a card "Name (vid:pid)"; DirectShow knows it as "Name". ':' would split ffmpeg's device spec.
    # shortcut: two cards with the same name both read as the first; use ffmpeg's @device_pnp_ path if that comes up.
    name = re.sub(r"\s*\([0-9a-fA-F]{4}:[0-9a-fA-F]{4}\)$", "", label or "").strip()
    ffmpeg = find_tool("ffmpeg")
    if not name or ":" in name or sys.platform != "win32" or not ffmpeg:
        return []
    if name not in CAPMODES:
        try:
            r = subprocess.run([ffmpeg, "-hide_banner", "-f", "dshow", "-list_options", "true", "-i", f"video={name}"],
                               capture_output=True, text=True, errors="replace", timeout=10, creationflags=NO_WINDOW)
            CAPMODES[name] = parse_modes(r.stderr)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("capture modes for %s: %s", name, e)
            return []
        log.info("capture modes for %s: %s", name, CAPMODES[name])
    return CAPMODES[name]


RELEASES = "https://api.github.com/repos/TheTrueOneAbove/Test-dex/releases/latest"
UPDATE = {}  # checked once per run: GitHub allows 60 unauthenticated calls an hour
UPDATE_LOCK = threading.Lock()


def newer_build(current, tag):
    """The release's build number if it is newer than ours ("1.0.36" vs "build-37"), else None. Source runs never update."""
    m, t = re.fullmatch(r"\d+\.\d+\.(\d+)", current or ""), re.fullmatch(r"build-(\d+)", tag or "")
    return int(t[1]) if m and t and int(t[1]) > int(m[1]) else None


def update_check():
    with UPDATE_LOCK:  # two page loads at once share one request
        if not UPDATE:
            try:
                req = urllib.request.Request(RELEASES, headers={"User-Agent": "Monolith", "Accept": "application/vnd.github+json"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    rel = json.load(r)
                setup = next((a["browser_download_url"] for a in rel.get("assets", []) if a["name"] == "Monolith-Setup.exe"), None)
                build = newer_build(app_version(), rel.get("tag_name"))
                UPDATE.update(available=bool(build and setup), build=build, url=setup, page=rel.get("html_url"))
                log.info("update check: latest %s, running %s", rel.get("tag_name"), app_version())
            except (OSError, ValueError, KeyError) as e:  # offline or rate-limited: just no banner, ask again next launch
                log.info("update check failed: %s", e)
                return {"available": False}
        return UPDATE


def update_install():
    """Download the new installer, start it, and quit so it can replace our files. Its last page offers to reopen Monolith."""
    info = update_check()
    if not info.get("available") or sys.platform != "win32" or not info["url"].startswith("https://github.com/"):
        raise ValueError("No update to install here.")
    dest = Path(tempfile.gettempdir()) / f"Monolith-Setup-{info['build']}.exe"
    req = urllib.request.Request(info["url"], headers={"User-Agent": "Monolith"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)
    log.info("update: starting %s", dest)
    subprocess.Popen([str(dest)], close_fds=True)
    # quit after this reply is sent; streams stop first so scrcpy/adb let go of our files
    threading.Timer(1.0, lambda: (HUB.shutdown(), applog.stop(), os._exit(0))).start()
    return {"ok": True}


def quit_when_idle(server):
    """The exe has no window to close: quit once the page is closed and nothing is streaming."""
    while True:
        time.sleep(5)
        if HUB.viewers == 0 and not HUB.streams and time.time() - HUB.last_seen > IDLE_EXIT:
            return server.shutdown()


def unblock_self(folder):
    """Windows tags downloaded files ("from the internet", a hidden Zone.Identifier stream), and unzipping the download
    copies that tag to every file, so SmartScreen asks on every launch. Once the user has chosen to run Monolith,
    drop the tag from Monolith's own files so it doesn't ask again. (The installer's files never carry it.)"""
    n = 0
    for f in folder.rglob("*"):
        try:
            os.remove(f"{f}:Zone.Identifier")
            n += 1
        except OSError:
            pass  # not tagged (the usual case), or not NTFS
    if n:
        log.info("removed the downloaded-file mark from %d of Monolith's files", n)
    return n


def already_running():
    """If Monolith is already open, bring it to the front and say so (one Monolith at a time)."""
    import urllib.request
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/show", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(req, timeout=2).status == 200
    except OSError:
        return False


def smoke(win, out):
    """CI check of the packaged app: our window loads our page, and WebView2 has the decoders the viewers need."""
    try:
        res = win.evaluate_js("document.title + '|' + typeof VideoDecoder + '|' + typeof AudioDecoder + '|' "
                              "+ typeof MediaStreamTrackProcessor + '|' + !!document.getElementById('icons')")
    except Exception as e:  # report, don't hang
        res = f"error: {e}"
    native.EscHook.set(win)  # the Esc hook must install on real Windows (its log lines show in CI)
    time.sleep(1)
    res = f"{res}|{native.EscHook._tid is not None and native.EscHook._tid > 0}"
    native.EscHook.set(None)
    Path(out).write_text(str(res), encoding="utf-8")
    log.info("smoke test: %s", res)
    win.destroy()


def main():
    applog.setup(LOG_DIR)
    log.info("Monolith %s starting (%s, Python %s, %s)", app_version(),
             sys.platform, sys.version.split()[0], "packaged" if FROZEN else "source")
    smoke_out = sys.argv[sys.argv.index("--smoke") + 1] if "--smoke" in sys.argv else None
    try:  # a fixed port keeps the pages' saved settings (accent color) between launches; any free port if it's taken
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        if not smoke_out and already_running():
            log.info("already running: brought the open Monolith to the front")
            return 0
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)  # localhost only
    server.daemon_threads = True  # a connected viewer must not keep the process alive on exit
    threading.Thread(target=HUB.track, daemon=True).start()
    if not smoke_out:
        threading.Thread(target=first_run, daemon=True).start()
    if FROZEN and sys.platform == "win32":
        threading.Thread(target=unblock_self, args=(Path(sys.executable).parent,), daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Monolith running at {url}  (Ctrl+C to quit)", flush=True)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    global NATIVE
    try:
        if native.AVAILABLE:
            try:
                NATIVE = True
                native.run(url, ICONS_DIR / f"{current_icon()}.ico", LOG_DIR.with_name("webview"),
                           on_ready=(lambda w: smoke(w, smoke_out)) if smoke_out else None)
                log.info("main window closed: quitting")
                return 0
            except Exception:  # no WebView2 runtime, or pywebview failed: a browser window instead
                NATIVE = False
                log.exception("native window failed; using a browser window")
                if smoke_out:
                    Path(smoke_out).write_text("error: native window failed", encoding="utf-8")
                    return 1
        else:
            log.info("no native window here: using a browser window")
        # browser window: there is no window of ours to close, so quit once the page is gone and nothing streams
        threading.Thread(target=quit_when_idle, args=(server,), daemon=True).start()
        app_window(url, "1100,760")
        while serving.is_alive():
            serving.join(1)
    except KeyboardInterrupt:
        pass
    finally:
        HUB.shutdown()
        applog.stop()


if __name__ == "__main__":
    sys.exit(main())
