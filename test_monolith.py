import io
import tempfile
import os
import unittest
from pathlib import Path
from unittest import mock

import json
import socket
import struct
import threading
import time

import monolith
import stream
import ws
from monolith import parse_devices, parse_opts, parse_specs, SEP

SPECS = f"""[ro.build.version.release]: [14]
[ro.build.version.sdk]: [34]
[ro.build.version.oneui]: [60100]
[ro.product.manufacturer]: [samsung]
[ro.product.model]: [SM-S928B]
[ro.soc.manufacturer]: [QTI]
[ro.soc.model]: [SM8650]
{SEP}
MemTotal:       11583472 kB
{SEP}
/dev/block/dm-50 238383624 98765432 139618192  42% /data
{SEP}
Physical size: 1440x3120
Override size: 1080x2340
Physical density: 600
{SEP}
  status: 2
  level: 83
  temperature: 312
{SEP}
8
"""


class Options(unittest.TestCase):
    def test_desktop_defaults(self):
        o = parse_opts({"serial": "R5", "mode": "desktop"})
        self.assertEqual((o["res"], o["fps"], o["dpi"], o["bitrate"]), ("1920x1080", "60", 160, 14929920))
        o120 = parse_opts({"serial": "R5", "mode": "desktop", "fps": "120"})
        self.assertEqual(o120["bitrate"], int(14929920 * 2 ** 0.5))  # grows with the square root of the frame rate
        a = stream.server_args(o120, 1)
        self.assertIn("max_fps=120", a)
        self.assertIn("video_codec_options=frame-rate=120,operating-rate=120,max-bframes=0", a)
        self.assertEqual(stream.Stream("adb", "j", "R5", o120, None, None).max_backlog, 16)  # same 135 ms as 8 at 60
        a = stream.server_args(o, 0xABC)
        for want in ("scid=abc", "video_codec=h264", "audio=true", "new_display=1920x1080/160", "flex_display=true",
                     "max_fps=60", "video_bit_rate=14929920"):
            self.assertIn(want, a)

    def test_mirror_and_query_lists(self):  # parse_qs gives lists
        o = parse_opts({"serial": ["R5"], "mode": ["mirror"], "res": ["1280x720"], "fps": ["120"], "bitrate": ["24"]})
        a = stream.server_args(o, 1)
        self.assertIn("max_size=1280", a)
        self.assertIn("video_bit_rate=24000000", a)
        self.assertFalse(any(x.startswith("new_display") for x in a))

    def test_audio_option(self):
        on = lambda **kw: parse_opts({"serial": "R5", "mode": "desktop", **kw})
        self.assertTrue(on()["audio"])                       # default: phone audio plays on the PC
        self.assertFalse(on(audio="0")["audio"])
        self.assertIn("audio=true", stream.server_args(on(), 1))
        self.assertIn("audio=false", stream.server_args(on(audio="0"), 1))

    def test_rejects_bad_input(self):
        for bad in ({"mode": "x"}, {"res": "9x9"}, {"fps": "1"}, {"bitrate": "9999"},
                    {"app": "--record=x"}, {"app": "a; rm -rf /"}):
            with self.assertRaises(ValueError):
                parse_opts({"serial": "R5", "mode": "desktop", **bad})


class ControlMessages(unittest.TestCase):
    """Byte vectors copied from scrcpy v5.0.1 app/tests/test_control_msg_serialize.c."""

    def test_uhid(self):  # vectors from test_serialize_uhid_create / _input / _destroy
        d = bytes(range(1, 12))
        self.assertEqual(stream.uhid_create(42, d, b"ABC", 0x1234, 0x5678),
                         bytes([12, 0, 42, 0x12, 0x34, 0x56, 0x78, 3, 65, 66, 67, 0, 11]) + d)
        self.assertEqual(stream.uhid_input(42, bytes([1, 2, 3, 4, 5])), bytes([13, 0, 42, 0, 5, 1, 2, 3, 4, 5]))
        self.assertEqual(stream.uhid_destroy(42), bytes([14, 0, 42]))

    def test_mouse_reports(self):
        self.assertEqual(stream.mouse_reports(1, 3, -4, 1), [bytes([1, 3, 252, 1, 0])])
        self.assertEqual(stream.mouse_reports(0, 300, 0), [bytes([0, 127, 0, 0, 0]), bytes([0, 127, 0, 0, 0]),
                                                           bytes([0, 46, 0, 0, 0])])  # nothing lost to the byte limit
        self.assertEqual(stream.mouse_reports(2, 0, 0), [bytes([2, 0, 0, 0, 0])])      # a click is buttons only
        self.assertEqual(len(stream.MOUSE_DESC), 67)

    def test_pad_report(self):
        rest = stream.pad_report([0, 0, 0, 0], 0, 0, 0)
        self.assertEqual(rest, bytes([0, 0x80] * 4 + [0] * 4 + [0, 0, 0]))              # centred sticks, no buttons
        full = stream.pad_report([1, -1, 0, 0], 1, 0.5, 1 | 1 << 3 | 1 << 12 | 1 << 15)  # cross, triangle, up+right
        self.assertEqual(full[:4], bytes([0xFF, 0xFF, 0x01, 0x00]))                     # lx max, ly min (clamped to 1)
        self.assertEqual(full[8:12], bytes([0xFF, 0x7F, 0xFF, 0x3F]))
        self.assertEqual(full[12:], bytes([0x11, 0x00, 2]))
        self.assertEqual(stream.pad_report([0] * 4, 0, 0, 1 << 12 | 1 << 13)[14], 0)    # up + down cancel
        self.assertEqual(len(stream.PAD_DESC), 80)

    def test_key(self):
        self.assertEqual(stream.key(stream.ACTION_UP, 0x42, meta=0x41, repeat=5),
                         bytes([0, 1, 0, 0, 0, 0x42, 0, 0, 0, 5, 0, 0, 0, 0x41]))

    def test_text(self):
        self.assertEqual(stream.text("hello, world!"), b"\x01\x00\x00\x00\x0dhello, world!")

    def test_touch(self):
        got = stream.touch(stream.ACTION_DOWN, 0x1234567887654321, 100, 200, 1080, 1920, 1.0, 1, 1)
        self.assertEqual(got, bytes([2, 0, 0x12, 0x34, 0x56, 0x78, 0x87, 0x65, 0x43, 0x21, 0, 0, 0, 0x64, 0, 0, 0, 0xC8,
                                     0x04, 0x38, 0x07, 0x80, 0xFF, 0xFF, 0, 0, 0, 1, 0, 0, 0, 1]))

    def test_touch_negative_pointer_ids(self):  # the mouse is pointer id -1
        self.assertEqual(stream.touch(0, -1, 0, 0, 1, 1)[2:10], b"\xff" * 8)

    def test_scroll(self):
        got = stream.scroll(260, 1026, 1080, 1920, 16, -16, 1)
        self.assertEqual(got, bytes([3, 0, 0, 1, 4, 0, 0, 4, 2, 0x04, 0x38, 0x07, 0x80, 0x7F, 0xFF, 0x80, 0, 0, 0, 0, 1]))

    def test_set_clipboard(self):
        self.assertEqual(stream.set_clipboard(0x0102030405060708, "hello, world!"),
                         bytes([9, 1, 2, 3, 4, 5, 6, 7, 8, 1, 0, 0, 0, 0x0D]) + b"hello, world!")

    def test_small_messages(self):
        self.assertEqual(stream.display_power(True), bytes([10, 1]))
        self.assertEqual(stream.start_app("firefox"), bytes([16, 7]) + b"firefox")
        self.assertEqual(stream.reset_video(), bytes([17]))
        self.assertEqual(stream.resize_display(1920, 1080), bytes([21, 1920 >> 8, 1920 & 255, 1080 >> 8, 1080 & 255]))
        self.assertEqual(stream.expand_notifications(), bytes([5]))


class WebSocketFraming(unittest.TestCase):
    def test_server_frames(self):
        self.assertEqual(ws.frame(2, b"abc"), b"\x82\x03abc")
        self.assertEqual(ws.frame(2, b"x" * 300)[:4], b"\x82\x7e\x01\x2c")
        self.assertEqual(ws.frame(2, b"x" * 70000)[:2], b"\x82\x7f")

    def test_accept_key(self):  # RFC 6455 section 1.3
        self.assertEqual(ws.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    def test_unmask_matches_bytewise_xor(self):
        mask = b"\x9a\x01\xff\x37"
        for n in (0, 1, 3, 4, 5, 127, 1000):
            data = bytes(range(256))[:n] * 1 if n <= 256 else bytes(i % 251 for i in range(n))
            self.assertEqual(ws.unmask(data, mask), bytes(c ^ mask[i % 4] for i, c in enumerate(data)))

    def test_recv_masked_text_and_ping(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        b = socket.create_connection(srv.getsockname())  # a real TCP pair: WebSocket sets TCP_NODELAY
        a = srv.accept()[0]
        sock = ws.WebSocket(a, a.makefile("rb"))
        mask = b"\x01\x02\x03\x04"
        masked = lambda data: bytes(c ^ mask[i % 4] for i, c in enumerate(data))
        b.sendall(bytes([0x89, 0x80 | 2]) + mask + masked(b"hi"))           # ping -> must be answered, not returned
        b.sendall(bytes([0x81, 0x80 | 5]) + mask + masked(b"hello"))        # text
        self.assertEqual(sock.recv(), (1, b"hello"))
        self.assertEqual(b.recv(4), b"\x8a\x02hi")                          # the pong
        b.sendall(bytes([0x88, 0x80]) + mask)                                # close
        self.assertIsNone(sock.recv())


class FakePhone:
    """Speaks scrcpy v5.0.1's wire protocol to a Stream, in place of adb + the phone."""

    audio_codec = stream.OPUS  # 0 = the phone says it cannot capture audio
    refuses_tuning = False     # True = the encoder dies when launched with the low-latency codec options
    refuses = ()               # server versions this phone will not run (they quit at startup)

    def __init__(self, st):
        self.st, self.control, self.spawns = st, bytearray(), []
        st._spawn = self.spawn

    def spawn(self):
        self.spawns.append(stream.server_args(self.st.opts, self.st.scid))
        self.versions = getattr(self, "versions", []) + [self.st.version]
        self.st.proc = type("P", (), {"poll": lambda s: None, "terminate": lambda s: None})()
        self.st.log = []
        port = self.st.listener.getsockname()[1]
        self.video, self.audio, self.ctl = socket.create_connection(("127.0.0.1", port)), None, None
        self.video.sendall(b"Pixel 9".ljust(64, b"\0") + struct.pack(">I", stream.H264))
        if self.st.opts["audio"]:  # order on the wire: video, audio, control
            self.audio = socket.create_connection(("127.0.0.1", port))
            self.audio.sendall(struct.pack(">I", self.audio_codec))
        self.ctl = socket.create_connection(("127.0.0.1", port))
        threading.Thread(target=self._drain, daemon=True).start()
        if (self.refuses_tuning and any("operating-rate" in x for x in self.spawns[-1])) or self.st.version in self.refuses:
            self.video.close()  # like a real server whose encoder threw: the stream ends before any output
            return
        self.video.sendall(struct.pack(">QI", stream.CONFIG, 8) + b"\x00\x00\x00\x01\x67SPS")  # encoder started

    def _drain(self):
        try:
            while data := self.ctl.recv(4096):
                self.control += data
        except OSError:
            pass

    def session(self, w, h):
        self.video.sendall(struct.pack(">III", 1 << 31, w, h))

    def audio_packet(self, data, config=False):
        self.audio.sendall(struct.pack(">QI", stream.CONFIG if config else 0, len(data)) + data)

    def packet(self, data, pts_us, key=False, config=False):
        flags = stream.CONFIG if config else (pts_us | (stream.KEYFRAME if key else 0))
        self.video.sendall(struct.pack(">QI", flags, len(data)) + data)



class LosslessScaling(unittest.TestCase):
    """The XML below is SYNTHETIC: element names follow what is publicly known of Lossless Scaling 3.2, not a real file."""

    XML = ("\ufeff<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<Settings>\n  <Hotkey>S</Hotkey>\n  <GameProfiles>\n"
           "    <Profile>\n      <Title>Default</Title>\n      <LSFG3Mode1>FIXED</LSFG3Mode1>\n      <LSFG3Multiplier>2</LSFG3Multiplier>\n"
           "      <LSFGFlowScale>0.85</LSFGFlowScale>\n      <LSFGPerformance>false</LSFGPerformance>\n      <CaptureApi>DXGI</CaptureApi>\n      <ScalingType>Off</ScalingType>\n    </Profile>\n"
           "    <Profile>\n      <Title>Other</Title>\n      <LSFG3Mode1>FIXED</LSFG3Mode1>\n      <LSFG3Multiplier>3</LSFG3Multiplier>\n"
           "      <LSFGFlowScale>0.5</LSFGFlowScale>\n    </Profile>\n  </GameProfiles>\n</Settings>\n")

    def setUp(self):
        import lsfg, tempfile
        self.lsfg = lsfg
        self.dir = Path(tempfile.mkdtemp())
        self.f = self.dir / "Settings.xml"
        self.f.write_bytes(self.XML.encode("utf-8"))
        self._run, lsfg.is_running = lsfg.is_running, lambda: False

    def tearDown(self):
        self.lsfg.is_running = self._run

    def test_presets_are_valid_and_ordered_by_cost(self):
        for p in self.lsfg.PRESETS.values():
            self.lsfg.clean(p)
        P = self.lsfg.PRESETS
        self.assertGreater(P["jensen"]["multiplier"], P["quality"]["multiplier"])
        self.assertEqual(list(P), ["potato", "performance", "balanced", "quality", "jensen"])   # least to most demanding
        self.assertEqual([P[k]["flow"] for k in P], [25, 50, 75, 100, 100])
        cost = lambda p: (p["multiplier"], p["flow"], not p["perf"])
        self.assertEqual(list(P), sorted(P, key=lambda k: cost(P[k])))
        self.assertTrue(P["performance"]["perf"] and P["potato"]["perf"] and not P["jensen"]["perf"])

    def test_clean_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            self.lsfg.clean({"mode": "x"})
        with self.assertRaises(ValueError):
            self.lsfg.clean({"multiplier": 99})

    def test_apply_edits_only_the_chosen_profile_in_place(self):
        out = self.lsfg.apply(self.f, self.lsfg.clean(self.lsfg.PRESETS["jensen"]), 0)
        new = self.f.read_bytes().decode("utf-8")
        self.assertTrue(new.startswith("\ufeff"))  # BOM kept
        self.assertIn("<LSFG3Multiplier>4</LSFG3Multiplier>", new)
        self.assertIn("<LSFGFlowScale>1.0</LSFGFlowScale>", new)          # the file stores a fraction, so we do too
        self.assertIn("<CaptureApi>WGC</CaptureApi>", new)
        self.assertIn("<LSFG3Multiplier>3</LSFG3Multiplier>", new)        # the other profile is untouched
        self.assertEqual(new.count("<LSFGFlowScale>0.5</LSFGFlowScale>"), 1)
        self.assertTrue(any("LSFG3Multiplier: 2 → 4" in o for o in out))
        self.assertEqual(len(list(self.dir.glob("Settings.xml.monolith-*.bak"))), 1)
        self.assertEqual(self.lsfg.restore(self.f).startswith("Settings.xml.monolith-"), True)
        self.assertEqual(self.f.read_bytes().decode("utf-8"), self.XML)    # restored exactly

    def test_upscaler_written_and_suggested_per_gpu(self):
        v = self.lsfg.clean({**self.lsfg.PRESETS["balanced"], "scaling": "fsr"})
        self.lsfg.apply(self.f, v, 0)
        self.assertIn("<ScalingType>FSR</ScalingType>", self.f.read_text(encoding="utf-8-sig"))
        self.lsfg.apply(self.f, self.lsfg.clean(self.lsfg.PRESETS["balanced"]), 0)       # back to off, in the file's spelling
        self.assertIn("<ScalingType>Off</ScalingType>", self.f.read_text(encoding="utf-8-sig"))
        with self.assertRaises(ValueError):
            self.lsfg.clean({"scaling": "DLSS"})                                           # not something LS can do
        self.assertEqual(self.lsfg.suggested_scaler(["NVIDIA GeForce RTX 4070"]), "NIS")
        self.assertEqual(self.lsfg.suggested_scaler(["AMD Radeon RX 7800 XT"]), "FSR")
        self.assertEqual(self.lsfg.suggested_scaler(["Intel(R) UHD Graphics"]), "FSR")

    def test_saved_path_wins_and_no_steam_is_needed(self):
        exe = self.dir / "LosslessScaling.exe"
        exe.write_bytes(b"")
        self.assertEqual(self.lsfg.find_exe(str(exe)), exe)
        self.assertIsNone(self.lsfg.find_exe(str(self.dir / "other.exe")) if not (self.dir / "other.exe").exists() else None)

    def test_second_profile_and_missing_optional_fields(self):
        out = self.lsfg.apply(self.f, self.lsfg.clean(self.lsfg.PRESETS["potato"]), 1)
        self.assertIn("<LSFGFlowScale>0.25</LSFGFlowScale>", self.f.read_text(encoding="utf-8-sig"))
        self.assertIn("Not found in this version", out[-1])               # no capture / performance elements there

    def test_unknown_layout_changes_nothing_and_names_elements(self):
        self.f.write_text("<Settings><GameProfiles><Profile><Foo>1</Foo></Profile></GameProfiles></Settings>")
        before = self.f.read_bytes()
        with self.assertRaises(RuntimeError) as cm:
            self.lsfg.apply(self.f, self.lsfg.clean(self.lsfg.PRESETS["quality"]), 0)
        self.assertIn("Foo", str(cm.exception))
        self.assertEqual(self.f.read_bytes(), before)
        self.assertEqual(list(self.dir.glob("*.bak")), [])

    def test_refuses_while_running(self):
        self.lsfg.is_running = lambda: True
        with self.assertRaises(RuntimeError):
            self.lsfg.apply(self.f, self.lsfg.clean(self.lsfg.PRESETS["quality"]), 0)

    def test_profiles_listed_and_only_the_real_exe_is_accepted(self):
        self.assertEqual([p["title"] for p in self.lsfg.list_profiles(self.f)], ["Default", "Other"])
        (self.dir / "LosslessScaling.exe").write_bytes(b"")
        (self.dir / "evil.exe").write_bytes(b"")
        self.assertTrue(self.lsfg.valid_exe(self.dir / "LosslessScaling.exe"))
        self.assertFalse(self.lsfg.valid_exe(self.dir / "evil.exe"))



class SavedDevices(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._env = os.environ.get("APPDATA")
        os.environ["APPDATA"] = tempfile.mkdtemp()

    def tearDown(self):
        os.environ.pop("APPDATA") if self._env is None else os.environ.__setitem__("APPDATA", self._env)

    def test_save_load_delete(self):
        import monolith
        o = {"mode": "mirror", "res": "1280x720", "fps": "60", "bitrate": "auto", "audio": "0", "app": ""}
        out = monolith.devices_action({"action": "save", "serial": "R5", "name": "S25", "options": o, "preset": "jensen"})
        self.assertEqual(out["devices"]["R5"]["preset"], "jensen")
        self.assertEqual(monolith.load_devices()["R5"]["options"]["mode"], "mirror")
        monolith.devices_action({"action": "delete", "serial": "R5"})
        self.assertEqual(monolith.load_devices(), {})

    def test_rejects_bad_options_and_unknown_preset_is_dropped(self):
        import monolith
        with self.assertRaises(ValueError):
            monolith.devices_action({"action": "save", "serial": "R5", "options": {"mode": "nope"}})
        out = monolith.devices_action({"action": "save", "serial": "R5", "options": {"mode": "desktop"}, "preset": "bogus"})
        self.assertIsNone(out["devices"]["R5"]["preset"])



class Look(unittest.TestCase):
    """Themes, font and stylesheet: served by Monolith itself (the app works offline)."""

    def test_theme_and_font_are_served(self):
        import monolith
        from http.server import ThreadingHTTPServer
        from urllib.request import urlopen
        srv = ThreadingHTTPServer(("127.0.0.1", 0), monolith.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_port}"
            with urlopen(base + "/theme.css") as r:
                css = r.read().decode()
                self.assertTrue(r.headers["Content-Type"].startswith("text/css"))
            for theme in ("slate", "black", "glass"):
                self.assertIn(f'[data-theme="{theme}"]', css)
            with urlopen(base + "/fonts/InterVariable.woff2") as r:
                self.assertEqual(r.headers["Content-Type"], "font/woff2")
                self.assertEqual(r.read(4), b"wOF2")
            probe = monolith.ASSETS / "zz_probe.js"
            probe.write_text("export const ok = 1;")
            try:
                with urlopen(base + "/zz_probe.js") as r:
                    self.assertTrue(r.headers["Content-Type"].startswith("text/javascript"))
            finally:
                probe.unlink()
            for bad in ("/../monolith.py", "/monolith.py", "/missing.js"):
                with self.assertRaises(Exception):
                    urlopen(base + bad)
        finally:
            srv.shutdown()

    def test_every_window_applies_the_saved_theme_before_painting(self):
        import monolith
        for page in (monolith.PAGE, monolith.VIEW, monolith.CAPTURE):
            head = page.decode().split("<body", 1)[0]
            self.assertRegex(head, r'href="/?theme\.css"')   # capture.html is relative: it is also the website copy
            self.assertIn('localStorage.getItem("theme")', head)


class AppIcon(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._env = os.environ.get("APPDATA")
        os.environ["APPDATA"] = tempfile.mkdtemp()

    def tearDown(self):
        os.environ.pop("APPDATA") if self._env is None else os.environ.__setitem__("APPDATA", self._env)

    def test_ten_icons_each_with_png_and_ico(self):
        import monolith
        self.assertEqual(len(monolith.ICONS), 10)
        for key, _ in monolith.ICONS:
            self.assertTrue((monolith.ICONS_DIR / f"{key}.png").is_file() and (monolith.ICONS_DIR / f"{key}.ico").is_file(), key)

    def test_choose_icon_and_reject_unknown(self):
        import monolith
        self.assertEqual(monolith.current_icon(), "blue")
        self.assertEqual(monolith.app_action({"icon": "gold"})["icon"], "gold")
        self.assertEqual(monolith.current_icon(), "gold")
        with self.assertRaises(ValueError):
            monolith.app_action({"icon": "../../etc/passwd"})

    def test_desktop_shortcut_needs_the_windows_app(self):
        import monolith
        if not monolith.CAN_SHORTCUT:
            with self.assertRaises(ValueError):
                monolith.app_action({"desktop": True})


class StreamProtocol(unittest.TestCase):
    def setUp(self):
        self.out, self.closed = [], threading.Event()
        self._real = stream.adb_run
        stream.adb_run = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        opts = parse_opts({"serial": "R5", "mode": "desktop"})
        self.st = stream.Stream("adb", "server.jar", "R5", opts, self.out.append, self.closed.set)
        self.st.awake_s = 0  # no keep-awake pings: these tests compare exact bytes
        self.phone = FakePhone(self.st)
        self.st.start()

    def tearDown(self):
        self.st.stop()
        stream.adb_run = self._real

    def wait(self, cond, what="condition"):
        end = time.time() + 3
        while time.time() < end and not cond():
            time.sleep(0.01)
        self.assertTrue(cond(), what)

    def frames(self):
        return [m for m in self.out if isinstance(m, bytes) and m[0] == 2]

    def test_handshake_session_and_frames(self):
        self.assertEqual(json.loads(self.out[0]), {"k": "hello", "name": "Pixel 9"})
        self.phone.session(1080, 1920)
        self.phone.packet(b"\x00\x00\x00\x01\x67SPS", 0, config=True)
        self.phone.packet(b"KEY", 1000, key=True)
        self.phone.packet(b"d1", 2000)
        self.wait(lambda: len(self.frames()) == 2, "two frames")
        self.assertIn(b"\x01\x04\x38\x07\x80", self.out)                 # 1080x1920 session message
        key, delta = self.frames()
        self.assertEqual(key, b"\x02\x01" + b"\x00\x00\x00\x01\x67SPS" + b"KEY")  # config rides with the keyframe
        self.assertEqual(delta, b"\x02\x00d1")

    def test_input_is_encoded_against_the_current_picture_size(self):
        self.phone.session(1080, 1920)
        self.wait(lambda: self.st.size == (1080, 1920))
        self.st.handle({"t": "p", "a": 0, "i": -1, "x": 100, "y": 200, "p": 1, "ab": 1, "b": 1})
        self.st.handle({"t": "p", "a": "garbage"})                          # must be ignored, not crash
        self.wait(lambda: len(self.phone.control) >= 32, "touch bytes")
        self.assertEqual(bytes(self.phone.control[:32]), stream.touch(0, -1, 100, 200, 1080, 1920, 1.0, 1, 1))

    def test_lag_triggers_catch_up_then_resumes_at_keyframe(self):
        self.phone.session(1080, 1920)
        t0 = time.monotonic() - 1.0  # capture clock already 1 s old, so a late packet's pts stays positive
        pts = lambda: int((time.monotonic() - t0) * 1e6)
        self.phone.packet(b"K0", pts(), key=True)
        for _ in range(10):                                                    # healthy: arrival tracks capture time
            self.phone.packet(b"ok", pts())
            time.sleep(0.005)
        self.wait(lambda: len(self.frames()) == 11, "healthy frames")
        for _ in range(3):                                                    # a short stall is ignored...
            self.phone.packet(b"blip", pts() - 400_000)
        time.sleep(0.1)
        self.assertNotIn(stream.reset_video(), bytes(self.phone.control))
        self.phone.packet(b"ok", pts())
        for _ in range(9):                                                    # ...a stall that persists is not
            self.phone.packet(b"late", pts() - 400_000)
            time.sleep(0.1)
        self.wait(lambda: stream.reset_video() in bytes(self.phone.control), "RESET_VIDEO requested")
        shown = len(self.frames())
        self.phone.packet(b"stale", pts())                                    # still waiting for a keyframe: dropped
        self.phone.packet(b"K1", pts(), key=True)
        self.wait(lambda: len(self.frames()) > shown, "resumed at keyframe")
        self.assertEqual(self.frames()[-1][:2], b"\x02\x01")
        self.assertNotIn(b"stale", b"".join(self.frames()))

    def test_paste_sends_clipboard(self):
        self.phone.session(1080, 1920)
        self.wait(lambda: self.st.size == (1080, 1920))
        self.st.handle({"t": "paste", "s": "héllo"})
        want = stream.set_clipboard(1, "héllo")
        self.wait(lambda: bytes(self.phone.control).endswith(want), "clipboard bytes")

    def test_game_mouse_and_gamepad_create_devices_once_and_destroy_them(self):
        self.phone.session(1080, 1920)
        self.wait(lambda: self.st.size == (1080, 1920))
        self.st.handle({"t": "m", "x": 5, "y": -2, "b": 1})
        self.st.handle({"t": "m", "x": 1, "y": 1, "b": 0})
        self.st.handle({"t": "g", "a": [0, 0, 0, 0], "l": 0, "r": 1, "b": 1})
        mk = stream.uhid_create(stream.HID_MOUSE, stream.MOUSE_DESC, b"Monolith Mouse")
        pad = stream.uhid_create(stream.HID_PAD, stream.PAD_DESC, b"Microsoft X-Box 360 Pad", 0x045E, 0x028E)
        want = (mk + stream.uhid_input(2, bytes([1, 5, 254, 0, 0])) + stream.uhid_input(2, bytes([0, 1, 1, 0, 0]))
                + pad + stream.uhid_input(3, stream.pad_report([0] * 4, 0, 1, 1)))
        self.wait(lambda: bytes(self.phone.control) == want, "HID bytes")      # each device created exactly once
        self.st.stop()
        self.wait(lambda: bytes(self.phone.control).endswith(stream.uhid_destroy(2) + stream.uhid_destroy(3)), "destroy")

    def test_audio_is_relayed_with_config_flagged(self):
        self.phone.audio_packet(b"OpusHead....", config=True)
        self.phone.audio_packet(b"frame1")
        self.wait(lambda: b"\x03\x00frame1" in self.out, "audio frame")
        self.assertIn(b"\x03\x01OpusHead....", self.out)
        self.assertIn('{"k": "audio", "on": true}', self.out)

    def test_audio_off_when_phone_cannot_capture(self):
        # a second stream whose phone answers "codec 0": video must carry on, viewer is told why
        self.st.stop()
        out = []
        st = stream.Stream("adb", "j", "R5", parse_opts({"serial": "R5", "mode": "desktop"}), out.append, lambda: None)
        FakePhone.audio_codec = 0
        try:
            FakePhone(st)
            st.start()
            self.wait(lambda: any(isinstance(m, str) and '"audio"' in m and '"on": false' in m for m in out), "audio off notice")
            self.assertTrue(st.alive)  # the video session is still up
        finally:
            FakePhone.audio_codec = stream.OPUS
            st.stop()

    def test_encoder_refusing_tuning_restarts_without_it(self):
        self.st.stop()
        out = []
        st = stream.Stream("adb", "j", "R5", parse_opts({"serial": "R5", "mode": "desktop", "audio": "0"}), out.append, lambda: None)
        FakePhone.refuses_tuning = True
        try:
            phone = FakePhone(st)
            st.start()
            self.assertEqual(len(phone.spawns), 2)
            self.assertIn("video_codec_options=frame-rate=60,operating-rate=60,max-bframes=0", phone.spawns[0])
            self.assertIn("video_codec_options=frame-rate=60", phone.spawns[1])  # the safe key stays
            self.assertTrue(st.alive)
            phone.session(1080, 1920)
            phone.packet(b"KEY", 1000, key=True)
            self.wait(lambda: any(isinstance(m, bytes) and m[:2] == b"\x02\x01" for m in out), "keyframe after retry")
        finally:
            FakePhone.refuses_tuning = False
            st.stop()

    def test_monolith_server_first_scrcpy_server_as_fallback(self):
        self.st.stop()
        servers = [("monolith-server", stream.MONOLITH_VERSION), ("scrcpy-server", stream.SERVER_VERSION)]
        opts = parse_opts({"serial": "R7", "mode": "desktop", "audio": "0"})
        st = stream.Stream("adb", servers, "R7", opts, [].append, lambda: None)
        phone = FakePhone(st)
        st.start()  # a phone that runs it: Monolith Server, first try
        self.assertEqual(phone.versions, [stream.MONOLITH_VERSION])
        st.stop()
        FakePhone.refuses = (stream.MONOLITH_VERSION,)
        try:
            st = stream.Stream("adb", servers, "R8", opts, [].append, lambda: None)
            phone = FakePhone(st)
            st.start()  # it quits (tuned, then untuned): scrcpy's server takes over, with the low-latency options
            self.assertEqual(phone.versions, [stream.MONOLITH_VERSION] * 2 + [stream.SERVER_VERSION])
            self.assertIn("video_codec_options=frame-rate=60,operating-rate=60,max-bframes=0", phone.spawns[-1])
            self.assertTrue(st.alive)
            st.stop()
            st = stream.Stream("adb", servers, "R8", opts, [].append, lambda: None)
            phone = FakePhone(st)
            st.start()  # remembered: no time lost on the next start
            self.assertEqual(phone.versions, [stream.SERVER_VERSION])
            st.stop()
        finally:
            FakePhone.refuses = ()
            stream.MONOLITH_FAILED.discard("R8")

    def test_above_60_fps_pins_refresh_rate_and_restores_it(self):
        self.st.stop()
        calls = []
        stream.adb_run = lambda *a, **k: calls.append(a) or type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        st = stream.Stream("adb", "j", "R5", parse_opts({"serial": "R5", "mode": "desktop", "fps": "120", "audio": "0"}), [].append, lambda: None)
        FakePhone(st)
        st.start()
        self.assertIn(stream.refresh_pin(120), [c[-1] for c in calls])
        self.assertIn("min_refresh_rate 120.0", stream.refresh_pin(120))
        st.stop()
        self.assertEqual([c[-1] for c in calls].count(stream.REFRESH_RESTORE), 1)
        st.stop()  # a second stop must not restore again
        self.assertEqual([c[-1] for c in calls].count(stream.REFRESH_RESTORE), 1)
        calls.clear()                                                     # 60 fps leaves the phone's setting alone
        st = stream.Stream("adb", "j", "R5", parse_opts({"serial": "R5", "mode": "desktop", "audio": "0"}), [].append, lambda: None)
        FakePhone(st)
        st.start(); st.stop()
        self.assertFalse(any("refresh" in c[-1] for c in calls))

    def test_no_audio_socket_when_disabled(self):
        self.st.stop()
        st = stream.Stream("adb", "j", "R5", parse_opts({"serial": "R5", "mode": "desktop", "audio": "0"}), [].append, lambda: None)
        phone = FakePhone(st)
        st.start()
        try:
            self.assertIsNone(st.audio)
            self.assertIsNone(phone.audio)
        finally:
            st.stop()

    def test_stats_report(self):
        self.st.frames = 60
        self.wait(lambda: any(isinstance(m, str) and '"stats"' in m for m in self.out), "stats message")


class KeyboardOnly(unittest.TestCase):
    """Capture-card mode: no video or audio from the phone, just a control socket for keyboard + mouse."""

    def test_keyboard_report_and_descriptor(self):
        self.assertEqual(stream.kb_report(0x02, [4, 5]), bytes([2, 0, 4, 5, 0, 0, 0, 0]))       # Shift + A + B
        self.assertEqual(stream.kb_report(0, list(range(4, 14))), bytes([0, 0, 4, 5, 6, 7, 8, 9]))  # at most six keys
        self.assertEqual(stream.kb_report(0, [0, 999, 40]), bytes([0, 0, 40, 0, 0, 0, 0, 0]))   # junk dropped
        self.assertEqual(len(stream.KB_DESC), 63)  # the HID 1.11 boot keyboard
        self.assertEqual(stream.KB_DESC[:4], bytes.fromhex("05010906"))

    def test_server_args_ask_for_control_only(self):
        o = parse_opts({"serial": "R5", "mode": "keys"})
        self.assertFalse(o["audio"])
        a = stream.server_args(o, 1)
        for want in ("video=false", "audio=false", "control=true", "power_on=false"):  # never press POWER under DeX
            self.assertIn(want, a)
        self.assertFalse(any(x.startswith(("new_display", "max_size", "video_codec")) for x in a))

    def test_keys_stream_sends_hid_keyboard_and_mouse(self):
        real = stream.adb_run
        stream.adb_run = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        out, control = [], bytearray()
        st = stream.Stream("adb", "j", "R5", parse_opts({"serial": "R5", "mode": "keys"}), out.append, lambda: None)

        def spawn():  # the server with video=false audio=false: one socket, device name first
            st.proc = type("P", (), {"poll": lambda s: None, "terminate": lambda s: None})()
            st.log = []
            c = socket.create_connection(("127.0.0.1", st.listener.getsockname()[1]))
            c.sendall(b"Galaxy S25".ljust(64, b"\0"))
            def drain():
                try:
                    while d := c.recv(4096):
                        control.extend(d)
                except OSError:
                    pass
            threading.Thread(target=drain, daemon=True).start()
            st._c = c
        st._spawn = spawn
        try:
            st.start()
            self.assertEqual(json.loads(out[0]), {"k": "hello", "name": "Galaxy S25"})
            st.handle({"t": "kb", "m": 1, "k": [6]})                         # Ctrl+C, no picture size needed
            st.handle({"t": "m", "x": 3, "y": -1, "b": 0})
            st.handle({"t": "p", "a": 0, "i": -1, "x": 1, "y": 1})          # touch needs a picture: ignored
            want = (stream.uhid_create(stream.HID_KB, stream.KB_DESC, b"Monolith Keyboard")
                    + stream.uhid_input(stream.HID_KB, bytes([1, 0, 6, 0, 0, 0, 0, 0])))
            end = time.time() + 3
            while time.time() < end and stream.uhid_input(stream.HID_MOUSE, stream.mouse_reports(0, 3, -1)[0]) not in control:
                time.sleep(0.01)
            self.assertTrue(bytes(control).startswith(want))
            self.assertIn(stream.uhid_input(stream.HID_MOUSE, stream.mouse_reports(0, 3, -1)[0]), bytes(control))
        finally:
            st.stop()
            st._c.close()
            stream.adb_run = real

    def _writer(self, awake=0):
        """A Stream whose control socket is one end of a pair we drain only when we choose (a stalled Wi-Fi link)."""
        st = stream.Stream("adb", "j", "R5", parse_opts({"serial": "R5", "mode": "keys"}), [].append, lambda: None)
        a, b = socket.socketpair()
        a.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, stream.CTL_SNDBUF)
        b.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        st.ctl, st.alive, st.awake_s = a, True, awake
        threading.Thread(target=st._write, daemon=True).start()
        self.addCleanup(lambda: (setattr(st, "alive", False), a.close(), b.close()))
        return st, b

    @staticmethod
    def _reports(data):  # -> [(hid_id, report bytes)] for every UHID_INPUT
        out, i = [], 0
        while i < len(data):
            t, hid, n = struct.unpack(">BHH", data[i:i + 5])
            if t == 12:  # UHID_CREATE: skip its name and descriptor
                nl = data[i + 7]; dl = struct.unpack(">H", data[i + 8 + nl:i + 10 + nl])[0]
                i += 10 + nl + dl
                continue
            out.append((hid, data[i + 5:i + 5 + n])); i += 5 + n
        return out

    def _drain(self, b, settle=0.3):
        b.settimeout(settle)
        data = bytearray()
        try:
            while d := b.recv(65536):
                data += d
        except socket.timeout:
            pass
        return bytes(data)

    def test_slow_link_merges_moves_but_keeps_every_click_and_key(self):
        st, b = self._writer()
        for i in range(3000):  # the reader is stalled meanwhile: these pile up in the queue
            st.handle({"t": "m", "x": 3, "y": -2, "b": 0})
            if i == 1500:
                st.handle({"t": "m", "x": 0, "y": 0, "b": 1}); st.handle({"t": "m", "x": 0, "y": 0, "b": 0})
                st.handle({"t": "kb", "k": [4]}); st.handle({"t": "kb", "k": []})
        reps = self._reports(self._drain(b))
        mouse = [r for h, r in reps if h == stream.HID_MOUSE]
        self.assertEqual(sum(struct.unpack("<b", r[1:2])[0] for r in mouse), 9000)   # no motion lost
        self.assertEqual(sum(struct.unpack("<b", r[2:3])[0] for r in mouse), -6000)
        self.assertLess(len(mouse), 1000)                                            # ...but far fewer reports
        buttons = [r[0] for r in mouse]
        self.assertEqual([x for i, x in enumerate(buttons) if not i or x != buttons[i - 1]], [0, 1, 0])  # the click
        self.assertEqual([r[2] for h, r in reps if h == stream.HID_KB], [4, 0])     # the key tap: down, then up

    def test_keep_awake_pings_only_after_input_and_never_creates_a_keyboard(self):
        st, b = self._writer(awake=0.3)
        self.assertEqual(self._drain(b, 0.2), b"")                                   # idle: nothing sent
        st.handle({"t": "m", "x": 1, "y": 0, "b": 0})                                # mouse only
        reps = self._reports(self._drain(b, 0.6))
        self.assertGreater(len(reps), 3)                                             # pings followed the move...
        self.assertEqual({h for h, _ in reps}, {stream.HID_MOUSE})                   # ...on the mouse, no keyboard
        self.assertEqual(reps[-1][1], bytes(5))                                      # an unchanged, empty report
        self.assertEqual(self._drain(b, 0.2), b"")                                   # and they stop again

    def test_wifi_pairing_input_is_checked_before_adb_runs(self):
        real = monolith.find_tool
        monolith.find_tool = lambda name: "adb"
        try:
            for bad in ({"action": "pair", "addr": "192.168.1.2:3712", "code": "12345"},          # 5 digits
                        {"action": "pair", "addr": "1.2.3.4;rm -rf /:1", "code": "123456"},        # not an address
                        {"action": "connect", "addr": "192.168.1.2"},                              # no port
                        {"action": "shell", "addr": "192.168.1.2:5555"}):
                with self.assertRaises(ValueError):
                    monolith.adb_wifi(bad)
        finally:
            monolith.find_tool = real


class Logs(unittest.TestCase):
    def test_lines_reach_memory_and_file_without_blocking_the_caller(self):
        import applog, logging, tempfile
        d = Path(tempfile.mkdtemp())
        applog.setup(d)
        try:
            t = time.perf_counter()
            for i in range(200):
                logging.getLogger("monolith.test").info("line %d", i)
            self.assertLess(time.perf_counter() - t, 0.5)  # only queued here; written on the listener's thread
            end = time.time() + 3
            while time.time() < end and not any("line 199" in l for _, l in applog.since(0)):
                time.sleep(0.01)
            lines = applog.since(0)
            self.assertTrue(any("line 199" in l for _, l in lines))
            last = lines[-1][0]
            logging.getLogger("monolith.test").warning("newer")
            time.sleep(0.2)
            self.assertEqual([l.split()[-1] for _, l in applog.since(last)], ["newer"])  # incremental fetch
        finally:
            applog.stop()
            logging.getLogger("monolith").handlers.clear()
        self.assertIn("line 0", (d / "monolith.log").read_text(encoding="utf-8"))

    def test_page_errors_are_capped_per_minute(self):
        import applog, logging
        seen = []
        h = logging.Handler(); h.emit = seen.append
        lg = logging.getLogger("monolith.page"); lg.addHandler(h)
        applog._page_times.clear()
        try:
            for i in range(50):
                applog.from_page(f"boom {i}", 1000 + i * 0.1)   # 50 errors in 5 s: only 30 get through
            self.assertEqual(len(seen), 30)
            applog.from_page("later", 1100)                      # a minute on, it logs again
            self.assertEqual(len(seen), 31)
            applog.from_page("x" * 2000, 1200)
            self.assertEqual(len(seen[-1].getMessage()), 500)    # long text trimmed
        finally:
            lg.removeHandler(h)


class Unblock(unittest.TestCase):
    def test_removes_the_downloaded_mark_from_every_file_and_ignores_untagged_ones(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / "sub").mkdir()
        for f in ("Monolith.exe", "sub/adb.exe"):
            (d / f).write_text("x")
        tried, real = [], os.remove
        def fake_remove(p):
            tried.append(p)
            if "adb" in p:
                raise FileNotFoundError(p)  # this one was never tagged
        os.remove = fake_remove
        try:
            self.assertEqual(monolith.unblock_self(d), 2)  # Monolith.exe and the folder "sub" are tagged
        finally:
            os.remove = real
        self.assertIn(f"{d / 'Monolith.exe'}:Zone.Identifier", tried)
        self.assertIn(f"{d / 'sub' / 'adb.exe'}:Zone.Identifier", tried)


class Parsers(unittest.TestCase):
    def test_devices(self):
        d = parse_devices("R5CT  device usb:1-1 product:x model:Galaxy_S24_Ultra\nABC unauthorized usb:2\n")
        self.assertEqual(d["R5CT"], {"state": "device", "model": "Galaxy S24 Ultra"})
        self.assertEqual(d["ABC"]["state"], "unauthorized")

    def test_specs(self):
        rows = {k: v for g in parse_specs(SPECS) for k, v in g["rows"]}
        self.assertEqual(rows["Model"], "Samsung SM-S928B")
        self.assertEqual(rows["Android"], "14 (API 34)")
        self.assertEqual(rows["One UI"], "6.1")
        self.assertEqual(rows["Chipset"], "QTI SM8650")
        self.assertEqual(rows["RAM"], "11.0 GB")
        self.assertEqual(rows["Storage"], "133.2 GB free of 227.3 GB")
        self.assertEqual(rows["Resolution"], "1080 × 2340")
        self.assertEqual(rows["Level"], "83%")
        self.assertEqual(rows["Status"], "Charging")
        self.assertEqual(rows["Temperature"], "31.2 °C")
        self.assertEqual(rows["CPU cores"], "8")

    def test_specs_survive_garbage(self):
        self.assertTrue(all(g["rows"] == [] for g in parse_specs("error: device offline")))


class FindTool(unittest.TestCase):
    def test_bundled_exe_not_png(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d, "scrcpy-win64-v5.0.1")
            folder.mkdir()
            for f in ("scrcpy.png", "scrcpy-server", "scrcpy.exe", "AdbWinApi.dll", "adb.exe"):
                (folder / f).touch()
            with mock.patch.object(monolith, "HERE", Path(d)), mock.patch("shutil.which", return_value=None):
                self.assertEqual(Path(monolith.find_tool("scrcpy")).name, "scrcpy.exe")
                self.assertEqual(Path(monolith.find_tool("adb")).name, "adb.exe")


@unittest.skipUnless(__import__("shutil").which("node"), "needs node")
class NewerBuild(unittest.TestCase):
    def test_compare(self):
        self.assertEqual(monolith.newer_build("1.0.36", "build-37"), 37)
        self.assertIsNone(monolith.newer_build("1.0.36", "build-36"))
        self.assertIsNone(monolith.newer_build("1.0.36", "build-9"))   # numbers, not strings
        self.assertIsNone(monolith.newer_build("dev", "build-99"))     # running from source: never offer
        self.assertIsNone(monolith.newer_build("1.0.36", None))

    def test_simultaneous_checks_ask_github_once(self):
        def slow(*a, **k):
            time.sleep(.1)
            return io.BytesIO(b'{"tag_name": "build-1", "assets": []}')
        with mock.patch.dict(monolith.UPDATE, clear=True), mock.patch("urllib.request.urlopen", side_effect=slow) as ask:
            both = [threading.Thread(target=monolith.update_check) for _ in range(2)]
            [t.start() for t in both]
            [t.join() for t in both]
        self.assertEqual(ask.call_count, 1)


class SpringStep(unittest.TestCase):
    def test_negative_or_zero_dt_returns_instead_of_looping(self):
        import re, subprocess
        src = re.search(r"function spring\(.*?\n\}\n", Path(__file__).with_name("monolith.html").read_text(), re.S).group(0)
        js = src + "const s = spring(0, 1, .35); s.target = 10; s.step(-.02); s.step(0); console.log(s.step(1).toFixed(2));"
        # stdin, not -e: a multi-line -e argument is fragile on Windows; 30 s covers a cold node start on CI
        out = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, timeout=30).stdout.strip()
        self.assertEqual(out, "10.00")


DSHOW = """[dshow @ 0000020e] DirectShow video device options (from video devices)
[dshow @ 0000020e]  Pin "Capture" (alternative pin name "0")
[dshow @ 0000020e]   vcodec=mjpeg  min s=1920x1080 fps=5 max s=1920x1080 fps=60.0002
[dshow @ 0000020e]   vcodec=mjpeg  min s=1920x1080 fps=5 max s=1920x1080 fps=60.0002 (tv, bt470bg/bt709/unknown, center)
[dshow @ 0000020e]   pixel_format=yuyv422  min s=1920x1080 fps=5 max s=1920x1080 fps=5
[dshow @ 0000020e]   vcodec=mjpeg  min s=1280x720 fps=10 max s=1280x720 fps=59.9402
[dshow @ 0000020e]   pixel_format=nv12  min s=1280x720 fps=10 max s=1280x720 fps=59.9402
[dshow @ 0000020e]   pixel_format=bgr24  min s=640x480 fps=30 max s=640x480 fps=30
video=X: Immediate exit requested
"""


class CaptureModes(unittest.TestCase):
    def test_uncompressed_wins_same_mode(self):
        self.assertEqual(monolith.parse_modes(DSHOW), [
            {"w": 1920, "h": 1080, "fps": 60.0, "fmt": "MJPEG"},
            {"w": 1920, "h": 1080, "fps": 5.0, "fmt": "YUY2"},
            {"w": 1280, "h": 720, "fps": 59.94, "fmt": "NV12"},
        ])

    def test_nothing_without_windows_or_ffmpeg(self):
        self.assertEqual(monolith.parse_modes("no devices"), [])
        with mock.patch.object(monolith.sys, "platform", "linux"):
            self.assertEqual(monolith.capture_modes("USB3.0 Capture (534d:2109)"), [])


if __name__ == "__main__":
    unittest.main()
