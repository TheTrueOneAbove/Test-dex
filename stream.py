"""Monolith's own client for the phone-side capture server.

The phone runs scrcpy's official server (Apache-2.0): it is the only thing that can capture and encode the screen
from inside Android. Everything on the PC is ours: tunnel, protocol, input, and a low-latency relay to the viewer.
No scrcpy client, no SDL window, no ffmpeg. Protocol: scrcpy v5.0.1 (server Streamer/DesktopConnection and the byte
vectors in app/tests/test_control_msg_serialize.c, which test_monolith.py checks against).

Why this stays lag-free: nothing is queued. Every packet is stamped on arrival; if arrival drifts away from the
phone's capture clock (phone or USB stalled), or the PC side backs up, we drop the stale pictures, ask the encoder
for a fresh keyframe (RESET_VIDEO) and resume live. Delay cannot accumulate; it gets cut.
"""
import json
import logging
import random
import socket
import struct
import subprocess
import threading
import time
from collections import deque

log = logging.getLogger("monolith.stream")  # lifecycle and problems only: never per frame or per input event
SERVER_VERSION = "5.0.1"  # must equal the bundled scrcpy-server exactly or the server refuses to start
# Monolith Server: scrcpy-server 5.0.1 built from source with Monolith's patches (server/monolith-server.patch).
# Same wire protocol; tried first, and scrcpy's own server is the fallback.
MONOLITH_VERSION = "5.0.1-monolith1"
MONOLITH_FAILED = set()  # serials whose phone would not run Monolith Server this session: go straight to the fallback
REMOTE_JAR = "/data/local/tmp/monolith-server.jar"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

H264, OPUS = 0x68323634, 0x6F707573
CONFIG, KEYFRAME, PTS_MASK = 1 << 62, 1 << 61, (1 << 61) - 1
LAG_MS = 250       # behind the phone's clock by more than this...
LAG_HOLD = 0.6     # ...for this long (a game loading, one slow encode, a USB hiccup are not lag that builds up)
LAG_COOLDOWN = 3.0 # at most one lag-triggered reset per this many seconds: every reset costs a big keyframe
BACKLOG_S = 0.135  # this much video waiting for the viewer (8 frames at 60 fps) and we give up on it
RESET_EVERY = 0.5  # seconds between keyframe requests while waiting for one
AWAKE_S = 2.0      # after input, keep the phone's Wi-Fi out of power save this long (0 = off)...
PING_S = 0.05      # ...by re-sending the unchanged mouse/keyboard state this often
CTL_SNDBUF = 4096  # small: on a stalled link input waits in our queue, where moves merge, not in the kernel's
LOWLAT_ON = "cmd wifi force-low-latency-mode enabled"
LOWLAT_OFF = "cmd wifi force-low-latency-mode disabled"

TUNING = "video_codec_options="  # encoder options (see server_args)
CONFIG_WAIT = 10   # seconds to wait for the encoder's first output before carrying on without that proof

# The phone's own screen rate caps everything: the desktop's virtual display refreshes at the physical display's
# current rate, and adaptive refresh drops that to 60 Hz (or lower) whenever the phone's screen is idle. While a
# stream above 60 fps runs we pin it with Android's min/peak refresh settings. The originals are parked in a setting
# on the phone itself, so even if Monolith is killed mid-stream the next stream still restores the real values.
REFRESH_KEY = "monolith_refresh"
def refresh_pin(fps):
    return (f'r=$(settings get global {REFRESH_KEY}); if [ "$r" = null ]; then '
            f'settings put global {REFRESH_KEY} "$(settings get system min_refresh_rate),$(settings get system peak_refresh_rate)"; fi; '
            f"settings put system min_refresh_rate {fps}.0; settings put system peak_refresh_rate {fps}.0")
REFRESH_RESTORE = (f'r=$(settings get global {REFRESH_KEY}); if [ "$r" != null ]; then '
                   'for kv in min_refresh_rate=${r%%,*} peak_refresh_rate=${r#*,}; do k=${kv%%=*}; v=${kv#*=}; '
                   'if [ "$v" = null ]; then settings delete system $k; else settings put system $k $v; fi; done; '
                   f"settings delete global {REFRESH_KEY}; fi")

ACTION_DOWN, ACTION_UP, ACTION_MOVE, ACTION_CANCEL, ACTION_HOVER = 0, 1, 2, 3, 7
KEY_BACK, KEY_HOME, KEY_RECENTS = 4, 3, 187


# ---- control messages (client -> phone), byte-exact with scrcpy's serializer ----------------------------------
def _fixed_u16(v):
    return min(int(v * 65536), 0xFFFF)


def _fixed_i16(v):  # [-1, 1] -> i16
    return max(-32768, min(32767, int(max(-1.0, min(1.0, v)) * 32768)))


def key(action, keycode, meta=0, repeat=0):
    return struct.pack(">BBiii", 0, action, keycode, repeat, meta)


def text(s):
    b = s.encode()[:300]
    return struct.pack(">BI", 1, len(b)) + b


def touch(action, pointer_id, x, y, w, h, pressure=1.0, action_button=0, buttons=0):
    return struct.pack(">BBQiiHHHii", 2, action, pointer_id & 0xFFFFFFFFFFFFFFFF, x, y, w, h,
                       _fixed_u16(pressure), action_button, buttons)


def scroll(x, y, w, h, hscroll, vscroll, buttons=0):  # scroll amounts are in [-16, 16]
    return struct.pack(">BiiHHhhi", 3, x, y, w, h, _fixed_i16(hscroll / 16), _fixed_i16(vscroll / 16), buttons)


def set_clipboard(seq, s, paste=True):  # puts s on the phone's clipboard and (paste=True) pastes it
    b = s.encode()[:(1 << 18) - 14]
    return struct.pack(">BQBI", 9, seq, 1 if paste else 0, len(b)) + b


def expand_notifications():
    return b"\x05"


def display_power(on):
    return bytes([10, 1 if on else 0])


def start_app(name):
    b = name.encode()[:255]
    return bytes([16, len(b)]) + b


def reset_video():
    return b"\x11"


def resize_display(w, h):
    return struct.pack(">BHH", 21, w, h)


# ---- virtual HID devices (UHID): a real Android mouse and gamepad ----------------------------------------------------
# Descriptors are copied byte for byte from scrcpy v5.0.1 (hid_mouse.c / hid_gamepad.c).
HID_KB, HID_MOUSE, HID_PAD = 1, 2, 3
# standard boot keyboard (HID 1.11 appendix B.1): modifier byte, reserved byte, six key usages; LED output report
KB_DESC = bytes.fromhex(
    "05010906a101050719e029e715002501750195088102950175088101950575010508190129059102950175039101950675081500256505071900296581"
    "00c0")
MOUSE_DESC = bytes.fromhex(
    "05010902a1010901a1000509190129051500250195057501810295017503810105010930093109381581257f750895038106050c0a38021581257f750895018106c0c0")
PAD_DESC = bytes.fromhex(
    "05010905a101a10005010930093109330934150027ffff0000751095048102050109320935150026ff7f751095028102050919012910150025019510750181020501093915012508750495018142c0c0")


def uhid_create(hid_id, desc, name=b"", vendor=0, product=0):
    return struct.pack(">BHHHB", 12, hid_id, vendor, product, len(name)) + name + struct.pack(">H", len(desc)) + desc


def uhid_input(hid_id, data):
    return struct.pack(">BHH", 13, hid_id, len(data)) + data


def uhid_destroy(hid_id):
    return struct.pack(">BH", 14, hid_id)


def kb_report(mods, keys):
    """8-byte keyboard report: the full state (modifier bits + up to six held keys), so a lost one can't stick a key."""
    keys = [k for k in keys if 4 <= k <= 0x65][:6]
    return bytes([mods & 0xFF, 0, *keys, *[0] * (6 - len(keys))])


def mouse_reports(buttons, dx, dy, wheel=0, hpan=0):
    """5-byte mouse reports; a move bigger than a signed byte is split, so no motion is lost."""
    out = []
    buttons &= 0x1F
    while True:
        sx, sy = max(-127, min(127, dx)), max(-127, min(127, dy))
        out.append(struct.pack("<Bbbbb", buttons, sx, sy, max(-127, min(127, wheel)), max(-127, min(127, hpan))))
        dx, dy, wheel, hpan = dx - sx, dy - sy, 0, 0
        if not (dx or dy):
            return out


# standard Gamepad API buttons (PS5: cross, circle, square, triangle, L1, R1, ..., share, options, L3, R3, d-pad, PS)
# -> bits of scrcpy's 16-bit button field (an Xbox 360 pad layout, which every Android game understands)
PAD_BITS = {0: 0x1, 1: 0x2, 2: 0x8, 3: 0x10, 4: 0x40, 5: 0x80, 8: 0x400, 9: 0x800, 10: 0x2000, 11: 0x4000, 16: 0x1000}
HAT = {(0, 1): 1, (1, 1): 2, (1, 0): 3, (1, -1): 4, (0, -1): 5, (-1, -1): 6, (-1, 0): 7, (-1, 1): 8}  # (x, up) -> position


def pad_report(axes, lt, rt, mask):
    """15-byte gamepad report. axes = lx, ly, rx, ry in -1..1; triggers 0..1; mask = Gamepad API buttons 0..16."""
    ax = [max(0, min(65535, int(max(-1.0, min(1.0, float(a))) * 32767) + 0x8000)) for a in axes]
    trig = [max(0, min(32767, int(max(0.0, min(1.0, float(t))) * 32767))) for t in (lt, rt)]
    bits = sum(v for k, v in PAD_BITS.items() if mask >> k & 1)
    x = (mask >> 15 & 1) - (mask >> 14 & 1)
    y = (mask >> 12 & 1) - (mask >> 13 & 1)
    return struct.pack("<HHHHHHHB", *ax, *trig, bits, HAT.get((x, y), 0))


# ---- server launch options -------------------------------------------------------------------------------------
def server_args(opts, scid):
    """Validated launch options -> `key=value` args for the phone-side server."""
    if opts["mode"] == "keys":  # keyboard + mouse only (the picture comes from a capture card): no video, no audio
        # power_on=false: by default the server presses POWER when the phone's own screen is off, which it usually is
        # while DeX runs on HDMI. On a Samsung that can put the phone to sleep: the HDMI picture goes black and the
        # Wi-Fi connection drops; the viewer reconnects, POWER is pressed again, and it repeats every few seconds.
        return [f"scid={scid:x}", "log_level=info", "video=false", "audio=false", "control=true", "clipboard_autosync=false",
                "power_on=false"]
    a = [f"scid={scid:x}", "log_level=info", f"audio={'true' if opts['audio'] else 'false'}", "control=true", "video_codec=h264",
         "clipboard_autosync=false", "stay_awake=true", f"max_fps={opts['fps']}", f"video_bit_rate={opts['bitrate']}"]
    if opts.get("tuned", True):
        # Standard MediaCodec keys. The server always tells the encoder "60 fps" (frame-rate), so at 90/120 its rate
        # control budgets each frame for 60 (frames twice too big) and the chip is clocked for 60 (it falls behind).
        # operating-rate asks for clocks fast enough for the real rate; max-bframes=0: no frame is held back.
        # A phone whose encoder refuses these is restarted without them (Stream.start).
        a.append(f"{TUNING}frame-rate={opts['fps']},operating-rate={opts['fps']},max-bframes=0")
    else:  # frame-rate alone is always safe: the server sets that key itself (to 60)
        a.append(f"{TUNING}frame-rate={opts['fps']}")
    if opts["mode"] == "desktop":
        # flex display: the Android desktop is resized to the viewer window, like a real monitor
        a += [f"new_display={opts['res']}/{opts['dpi']}", "flex_display=true", "keep_active=true",
              "display_ime_policy=local"]
    else:
        a.append(f"max_size={max(map(int, opts['res'].split('x')))}")
    return a


def recv_exact(sock, n):
    buf = bytearray(n)
    view, got = memoryview(buf), 0
    while got < n:
        k = sock.recv_into(view[got:], n - got)
        if not k:
            raise EOFError
        got += k
    return buf


class ServerDied(RuntimeError):
    """The phone-side server quit during startup (it refused its options, or its encoder did)."""


def adb_run(adb, *args, timeout=15):
    return subprocess.run([adb, *args], capture_output=True, text=True, errors="replace", timeout=timeout,
                          creationflags=NO_WINDOW)


class Stream:
    """One phone, one viewer. `send(bytes|str)` delivers to the viewer; `close()` ends the viewer connection."""

    def __init__(self, adb, servers, serial, opts, send, close):
        """servers: [(jar path, version)] in the order to try them (a bare path = scrcpy-server)."""
        self.adb, self.serial, self.opts, self.send, self.close = adb, serial, opts, send, close
        self.servers = [(servers, SERVER_VERSION)] if isinstance(servers, str) else list(servers)
        self.jar, self.version = self.servers[0]
        self.scid = random.getrandbits(31)
        self.alive = False
        self.size = (0, 0)
        self.error = ""
        self.cond = threading.Condition()
        self.q = deque()
        self.max_backlog = max(8, round(int(opts["fps"]) * BACKLOG_S))  # in time, not frames: 120 fps gets 16
        self.ctl_lock = threading.Lock()
        self.config = b""
        self.dropping, self.lag_since, self.lag_ms, self.last_reset, self.last_catch = False, None, 0.0, 0.0, 0.0
        self.frames = self.nbytes = self.dropped = 0
        self.mins = deque(maxlen=6)  # per-second minimum of (arrival - capture time): the "healthy" baseline
        self.proc = self.listener = self.video = self.audio = self.ctl = None
        self.screen_off = False
        self.refresh_pinned = False
        self.clip_seq = 0
        self.hids = set()  # virtual HID devices (mouse, gamepad) created on the phone so far
        self.inq, self.in_cond = deque(), threading.Condition()  # input for the writer thread (see _write)
        self.q_buttons, self.kb_state, self.last_input = 0, b"", 0.0
        self.awake_s, self.lowlat = AWAKE_S, False

    # -- startup ------------------------------------------------------------------------------------------------
    def start(self):
        servers = [sv for sv in self.servers if not (sv[1] == MONOLITH_VERSION and self.serial in MONOLITH_FAILED)]
        tuned = self.opts.get("tuned", True)
        # each server with the low-latency encoder options, then without (an encoder may refuse them)
        tries = [(sv, t) for sv in servers or self.servers for t in ((True, False) if tuned else (False,))]
        try:
            for i, ((self.jar, self.version), t) in enumerate(tries):
                self.opts = {**self.opts, "tuned": t}
                try:
                    if i:
                        self.stop()
                        self.scid, self.q, self.config, self.size = random.getrandbits(31), deque(), b"", (0, 0)
                    self._start()
                    log.info("%s: streaming with %s", self.serial,
                             "Monolith Server" if self.version == MONOLITH_VERSION else "scrcpy's server")
                    return
                except ServerDied as e:
                    if i == len(tries) - 1:
                        raise
                    nxt = tries[i + 1]
                    if self.version == MONOLITH_VERSION and nxt[0][1] != MONOLITH_VERSION:
                        MONOLITH_FAILED.add(self.serial)
                        what = "falling back to scrcpy's server"
                    else:
                        what = "retrying without the low-latency encoder options"
                    log.warning("%s: phone-side server quit at startup, %s: %s", self.serial, what,
                                str(e).splitlines()[-1] if str(e) else "")
        except BaseException as e:
            log.error("%s: could not start (%s): %s", self.serial, self.opts["mode"], e)
            self.stop()
            raise

    def _start(self):
        r = adb_run(self.adb, "-s", self.serial, "push", self.jar, REMOTE_JAR)
        if r.returncode:
            raise RuntimeError("Could not copy the Monolith server to the phone:\n" + (r.stderr or r.stdout).strip())
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)  # video, audio and control connect back to back; Windows refuses beyond the backlog
        r = adb_run(self.adb, "-s", self.serial, "reverse", f"localabstract:scrcpy_{self.scid:08x}",
                    f"tcp:{self.listener.getsockname()[1]}")
        if r.returncode:
            raise RuntimeError("adb reverse failed:\n" + (r.stderr or r.stdout).strip())
        if int(self.opts["fps"]) > 60:
            self.refresh_pinned = True  # set first: a half-applied pin is still restored by stop()
            try:
                adb_run(self.adb, "-s", self.serial, "shell", refresh_pin(int(self.opts["fps"])), timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                pass  # the stream still works, just at whatever rate the phone picks
        self._spawn()
        if self.opts["mode"] == "keys":
            # only the control socket; it also carries the 64-byte device name (the server's "first socket")
            self.ctl = self._accept()
            self.ctl.settimeout(None)
            self.ctl.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.ctl.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, CTL_SNDBUF)
            name = bytes(recv_exact(self.ctl, 64)).split(b"\0")[0].decode(errors="replace")
            self.alive = True
            log.info("%s: keyboard & mouse connected (%s)", self.serial, name)
            self.send(json.dumps({"k": "hello", "name": name}))
            for target in (self._read_control, self._write, self._low_latency):
                threading.Thread(target=target, daemon=True).start()
            return
        # the server connects video first, then audio (only if asked for), then control
        self.video = self._accept()
        self.audio = self._accept() if self.opts["audio"] else None
        self.ctl = self._accept()
        for s in (self.video, self.audio, self.ctl):
            if s is None:
                continue
            s.settimeout(None)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.ctl.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, CTL_SNDBUF)
        name = bytes(recv_exact(self.video, 64)).split(b"\0")[0].decode(errors="replace")
        if struct.unpack(">I", recv_exact(self.video, 4))[0] != H264:
            raise RuntimeError("The phone did not start an H.264 stream.")
        self._await_encoder()
        self.alive = True
        log.info("%s: streaming %s (%s, %s fps)", self.serial, name, self.opts["mode"], self.opts["fps"])
        self.send(json.dumps({"k": "hello", "name": name}))
        for target in (self._read_video, self._pump, self._read_control, self._read_audio, self._write):
            threading.Thread(target=target, daemon=True).start()
        if self.opts["mode"] == "mirror":
            self.screen_off = True
            self.ctl_send(display_power(False))  # save the phone's battery while mirroring
        elif self.opts.get("app"):
            self.ctl_send(start_app(self.opts["app"]))

    def _await_encoder(self):
        """Reads up to the encoder's first output. The stream ending before that means the encoder refused to start."""
        try:
            while True:
                self.video.settimeout(CONFIG_WAIT)
                try:
                    if not self.video.recv(1, socket.MSG_PEEK):  # wait for a packet without consuming any of it
                        raise EOFError
                except socket.timeout:
                    return  # slow to start is not a refusal: carry on, the reader thread takes over
                self.video.settimeout(None)
                head = recv_exact(self.video, 12)
                if head[0] & 0x80:  # picture size (sent before the encoder is configured)
                    self.size = struct.unpack(">II", head[4:])
                    self.q.append(b"\x01" + struct.pack(">HH", *self.size))
                    continue
                flags, size = struct.unpack(">QI", head)
                data = recv_exact(self.video, size)
                if flags & CONFIG:
                    self.config = bytes(data)
                else:
                    self._packet(bool(flags & KEYFRAME), flags & PTS_MASK, data)
                return
        except (OSError, EOFError):
            raise ServerDied(self._why()) from None
        finally:
            self.video.settimeout(None)

    def _spawn(self):
        cmd = (f"CLASSPATH={REMOTE_JAR} app_process / com.genymobile.scrcpy.Server {self.version} "
               + " ".join(server_args(self.opts, self.scid)))
        log.info("%s: starting phone-side server: %s", self.serial, " ".join(server_args(self.opts, self.scid)[1:]))
        self.proc = subprocess.Popen([self.adb, "-s", self.serial, "shell", cmd], stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, errors="replace", creationflags=NO_WINDOW)
        self.log = deque(maxlen=8)
        threading.Thread(target=lambda: self.log.extend(l.rstrip() for l in self.proc.stdout), daemon=True).start()

    def _accept(self):
        deadline = time.monotonic() + 20
        self.listener.settimeout(0.25)
        while time.monotonic() < deadline:
            try:
                return self.listener.accept()[0]
            except socket.timeout:
                if self.proc.poll() is not None:
                    raise ServerDied(self._why())
        raise RuntimeError("The phone did not respond in time.\n" + "\n".join(self.log))

    def _why(self):
        log = "\n".join(self.log)
        if "does not match" in log:
            return f"Monolith's phone files are the wrong version (needs {self.version}). Reinstall Monolith.\n{log}"
        return "The stream stopped on the phone.\n" + log

    # -- video: phone -> viewer --------------------------------------------------------------------------------
    def _read_video(self):
        try:
            while self.alive:
                head = recv_exact(self.video, 12)
                if head[0] & 0x80:  # session packet: the picture size changed (rotation, flex resize, reset)
                    self.size = struct.unpack(">II", head[4:])
                    self._enqueue(b"\x01" + struct.pack(">HH", *self.size))
                    continue
                flags, size = struct.unpack(">QI", head)
                data = recv_exact(self.video, size)
                if flags & CONFIG:
                    self.config = bytes(data)
                else:
                    self._packet(bool(flags & KEYFRAME), flags & PTS_MASK, data)
        except (OSError, EOFError):
            pass
        self._ended("The phone stopped streaming." if self.alive else "")

    def _lag(self, now, pts_us):
        """How far arrival has drifted behind the phone's capture clock, relative to the best the last 5 s did."""
        off, sec = now - pts_us / 1e6, int(now)
        if self.mins and self.mins[-1][0] == sec:
            self.mins[-1][1] = min(self.mins[-1][1], off)
        else:
            self.mins.append([sec, off])
        return (off - min(m[1] for m in self.mins)) * 1000

    def _packet(self, key, pts, data):
        now = time.monotonic()
        self.lag_ms = self._lag(now, pts)
        if self.lag_ms > LAG_MS and not key:
            self.lag_since = self.lag_since or now
            if now - self.lag_since >= LAG_HOLD and now - self.last_catch >= LAG_COOLDOWN:
                self.lag_since = None
                self.catch_up()
        elif self.lag_ms <= LAG_MS:
            self.lag_since = None
        with self.cond:
            self.frames += 1
            self.nbytes += len(data)
            if key:
                # everything queued before a keyframe is stale: showing it would only add delay
                self._flush()
                self.dropping = False
                parts = (b"\x02\x01", self.config, data)
            elif self.dropping:
                self.dropped += 1
                if now - self.last_reset > RESET_EVERY:  # the keyframe we asked for has not come: ask again
                    self._request_keyframe(now)
                return
            else:
                parts = (b"\x02\x00", data)
            self.q.append(parts)  # joined once, on the pump thread (no copy per step)
            overflow = len(self.q) > self.max_backlog
            self.cond.notify()
        if overflow:
            self.catch_up()

    def catch_up(self):
        """Drop stale frames and resume at a fresh keyframe."""
        log.info("%s: resync (behind by %d ms, %d frames waiting)", self.serial, self.lag_ms, len(self.q))
        with self.cond:
            self._flush()
            self.dropping = True
            self.last_catch = time.monotonic()
            self.mins.clear()  # re-learn the baseline from fresh frames, so one bad reading cannot cause reset loops
            self._request_keyframe(time.monotonic())

    def _flush(self):
        """Drop queued pictures (caller holds cond). Size-change messages stay: the viewer needs every one."""
        keep = [m for m in self.q if not isinstance(m, tuple)]
        self.dropped += len(self.q) - len(keep)
        self.q = deque(keep)

    def _request_keyframe(self, now):
        self.last_reset = now
        self.ctl_send(reset_video())

    def _enqueue(self, msg):
        with self.cond:
            self.q.append(msg)
            self.cond.notify()

    def _pump(self):
        """Sends queued messages to the viewer on its own thread, so a slow viewer can never stall the socket."""
        last = time.monotonic()
        try:
            while self.alive:
                with self.cond:
                    if not self.q:
                        self.cond.wait(0.5)
                    msg = self.q.popleft() if self.q else None
                if msg is not None:
                    self.send(b"".join(msg) if isinstance(msg, tuple) else msg)
                now = time.monotonic()
                if now - last >= 1:
                    with self.cond:
                        stats = {"k": "stats", "fps": round(self.frames / (now - last)), "mbps": round(self.nbytes * 8 / (now - last) / 1e6, 1),
                                 "lag": round(self.lag_ms), "dropped": self.dropped, "w": self.size[0], "h": self.size[1]}
                        self.frames = self.nbytes = 0
                    last = now
                    self.send(json.dumps(stats))
        except OSError:
            pass
        self._ended("")

    # -- audio: phone -> viewer --------------------------------------------------------------------------------
    def _read_audio(self):
        """Opus packets go straight to the viewer, which keeps its own small, self-trimming buffer."""
        if not self.audio:
            return
        try:
            codec = struct.unpack(">I", recv_exact(self.audio, 4))[0]
            if codec != OPUS:  # 0: the phone could not capture audio (e.g. Android 10 or older), 1: error
                self.send(json.dumps({"k": "audio", "on": False, "why": "This phone can't share its audio: that needs Android 11 or newer (on Android 11, unlock the phone before starting)."
                                      if codec == 0 else "The phone could not start audio capture."}))
                return
            self.send(json.dumps({"k": "audio", "on": True}))
            while self.alive:
                flags, size = struct.unpack(">QI", recv_exact(self.audio, 12))
                data = recv_exact(self.audio, size)
                self.send(b"\x03" + (b"\x01" if flags & CONFIG else b"\x00") + bytes(data))
        except (OSError, EOFError):
            pass  # audio ending must never end the video; the video thread decides when the session is over

    # -- control: viewer -> phone ------------------------------------------------------------------------------
    def ctl_send(self, data):
        try:
            with self.ctl_lock:
                self.ctl.sendall(data)
        except (OSError, AttributeError):
            pass

    def _read_control(self):
        try:
            while self.alive and self.ctl.recv(4096):  # phone -> PC messages (clipboard); we don't use them
                pass
        except OSError:
            pass
        self._ended("The phone closed the connection.")

    def handle(self, m):
        """One input message from the viewer (already JSON-decoded)."""
        w, h = self.size
        try:
            t = m["t"]
            if t in ("p", "s", "rs") and not (w and h):
                return  # needs the picture size, which comes with the first video packet
            if t == "kb":  # full keyboard state -> a real HID keyboard on the phone (works in DeX, games, any layout)
                self._hid(HID_KB, KB_DESC, b"Monolith Keyboard")
                self._queue(uhid_input(HID_KB, kb_report(int(m.get("m", 0)), [int(k) for k in m.get("k", [])][:6])))
            elif t == "p":
                self.ctl_send(touch(int(m["a"]), int(m["i"]), int(m["x"]), int(m["y"]), w, h,
                                    float(m.get("p", 1)), int(m.get("ab", 0)), int(m.get("b", 0))))
            elif t == "k":
                self.ctl_send(key(int(m["a"]), int(m["c"]), int(m.get("m", 0)), int(m.get("r", 0))))
            elif t == "s":
                self.ctl_send(scroll(int(m["x"]), int(m["y"]), w, h, float(m.get("h", 0)), float(m["v"])))
            elif t == "txt":
                self.ctl_send(text(str(m["s"])))
            elif t == "paste":  # the PC's clipboard text, from the viewer's paste event
                self.clip_seq += 1
                self.ctl_send(set_clipboard(self.clip_seq, str(m["s"])))
            elif t == "nav":
                code = {"back": KEY_BACK, "home": KEY_HOME, "recents": KEY_RECENTS}.get(m["k"])
                if code:
                    self.ctl_send(key(ACTION_DOWN, code) + key(ACTION_UP, code))
                elif m["k"] == "notif":
                    self.ctl_send(expand_notifications())
            elif t == "rs" and self.opts["mode"] == "desktop":
                self.ctl_send(resize_display(max(2, min(int(m["w"]), 4096)) & ~1, max(2, min(int(m["h"]), 4096)) & ~1))
            elif t == "sync":
                self.catch_up()
            elif t == "m":  # game mouse: relative motion from the browser's pointer lock -> a real Android mouse
                self._hid(HID_MOUSE, MOUSE_DESC, b"Monolith Mouse")
                self._queue([int(m.get("b", 0)) & 0x1F, int(m.get("x", 0)), int(m.get("y", 0)),
                             int(m.get("w", 0)), int(m.get("h", 0))])
            elif t == "g":  # gamepad state (Gamepad API) -> a virtual Xbox-style pad
                self._hid(HID_PAD, PAD_DESC, b"Microsoft X-Box 360 Pad", 0x045E, 0x028E)
                a = m["a"]
                self._queue(("pad", uhid_input(HID_PAD, pad_report(a[:4] + [0] * (4 - len(a[:4])), float(m.get("l", 0)),
                                                                   float(m.get("r", 0)), int(m.get("b", 0))))))
        except (KeyError, TypeError, ValueError):
            pass  # a malformed message from the page must never take the stream down

    def _queue(self, item):
        """Input for the writer. item: keyboard bytes, ("pad"|"raw", bytes) or [buttons, dx, dy, wheel, hpan].
        While the link is slow, mouse moves with unchanged buttons merge (their sum is kept) and only the newest
        gamepad state is kept. Keyboard states and button presses/releases never merge: every tap arrives, in order."""
        with self.in_cond:
            q, last = self.inq, self.inq[-1] if self.inq else None
            if isinstance(item, list):
                moving = item[0] == self.q_buttons  # a press or release stays its own report
                self.q_buttons = item[0]
                if moving and isinstance(last, list) and last[0] == item[0] and last[5]:
                    last[1:5] = [a + b for a, b in zip(last[1:5], item[1:5])]
                else:
                    q.append(item + [moving])
            elif isinstance(item, tuple) and item[0] == "pad" and isinstance(last, tuple) and last[0] == "pad":
                q[-1] = item
            else:
                q.append(item)
                if isinstance(item, bytes):
                    self.kb_state = item
            self.last_input = time.monotonic()
            self.in_cond.notify()

    def _write(self):
        """Sends queued input in one write per batch, and keeps the phone's Wi-Fi awake for a moment after input."""
        worst, since = 0.0, time.monotonic()
        while self.alive:
            with self.in_cond:
                if not self.inq:
                    self.in_cond.wait(PING_S)
                items, self.inq = list(self.inq), deque()
            now = time.monotonic()
            if not items and now - self.last_input < self.awake_s:
                # shortcut: phones doze their Wi-Fi between packets (+100-300 ms on the next key); an unchanged report
                # keeps it awake without any effect on the phone. Replace with a real ping if Monolith Server gets one.
                if HID_MOUSE in self.hids:
                    items = [[self.q_buttons, 0, 0, 0, 0, True]]
                elif self.kb_state:
                    items = [self.kb_state]
            if not items:
                continue
            data = b"".join(b"".join(uhid_input(HID_MOUSE, r) for r in mouse_reports(*i[:5])) if isinstance(i, list)
                            else i[1] if isinstance(i, tuple) else i for i in items)
            self.ctl_send(data)
            worst = max(worst, time.monotonic() - now)
            if now - since >= 60:
                if worst > 0.03:
                    log.info("%s: slowest input send in the last minute: %d ms (the Wi-Fi link was stalled)",
                             self.serial, worst * 1000)
                worst, since = 0.0, now

    def _low_latency(self):
        """Asks the phone's Wi-Fi for its low-latency mode (no power save) while keyboard and mouse are in use."""
        try:
            r = adb_run(self.adb, "-s", self.serial, "shell", LOWLAT_ON, timeout=8)
            out = (r.stdout + r.stderr).strip()
            self.lowlat = not r.returncode and not any(w in out for w in ("rror", "xception", "nknown"))
            log.info("%s: Wi-Fi low-latency mode %s%s", self.serial, "on" if self.lowlat else "refused by the phone",
                     "" if self.lowlat else f" ({out.splitlines()[-1][:120] if out else r.returncode})")
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _hid(self, hid_id, desc, name, vendor=0, product=0):
        """Create the virtual device the first time it is used (a phone with none attached never sees it)."""
        if hid_id not in self.hids:
            self.hids.add(hid_id)
            self._queue(("raw", uhid_create(hid_id, desc, name, vendor, product)))  # queued: stays before its input

    # -- shutdown -----------------------------------------------------------------------------------------------
    def _ended(self, why):
        if why and not self.error and self.alive:
            self.error = why
            log.warning("%s: %s", self.serial, why)
        if self.alive or why:
            self.stop()

    def stop(self):
        was_alive, self.alive = self.alive, False
        if was_alive:
            log.info("%s: stream stopped (%d frames dropped in total)", self.serial, self.dropped)
        if was_alive:
            for hid_id in sorted(self.hids):
                self.ctl_send(uhid_destroy(hid_id))
        if was_alive and self.screen_off:
            self.ctl_send(display_power(True))
        with self.cond:
            self.cond.notify_all()
        with self.in_cond:
            self.in_cond.notify_all()
        for s in (self.video, self.audio, self.ctl, self.listener):
            try:
                s.close()
            except (OSError, AttributeError):
                pass
        if self.refresh_pinned:
            self.refresh_pinned = False
            try:
                adb_run(self.adb, "-s", self.serial, "shell", REFRESH_RESTORE, timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self.lowlat:
            self.lowlat = False
            try:
                adb_run(self.adb, "-s", self.serial, "shell", LOWLAT_OFF, timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        try:
            adb_run(self.adb, "-s", self.serial, "reverse", "--remove", f"localabstract:scrcpy_{self.scid:08x}", timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if was_alive:
            if self.error:
                try:
                    self.send(json.dumps({"k": "error", "text": self.error}))
                except OSError:
                    pass
            self.close()
