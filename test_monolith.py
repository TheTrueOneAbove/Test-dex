import tempfile
import unittest
from pathlib import Path
from unittest import mock

import monolith
from monolith import build_args, parse_devices, parse_specs, SEP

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


class BuildArgs(unittest.TestCase):
    base = {"serial": "R5CT", "res": "1920x1080", "fps": "60", "codec": "h265"}

    def test_desktop(self):
        a = build_args({**self.base, "mode": "desktop", "app": "com.sec.android.app.launcher"})
        self.assertIn("--new-display=1920x1080/160", a)
        self.assertIn("-x", a)
        self.assertIn("--start-app=com.sec.android.app.launcher", a)

    def test_desktop_dpi_scales(self):
        self.assertIn("--new-display=2560x1440/213", build_args({**self.base, "mode": "desktop", "res": "2560x1440"}))

    def test_mirror(self):
        a = build_args({**self.base, "mode": "mirror"})
        self.assertIn("--max-size=1920", a)
        self.assertNotIn("-x", a)

    def test_rejects_bad_input(self):
        for bad in ({"mode": "x"}, {"mode": "desktop", "res": "9x9"}, {"mode": "desktop", "fps": "1"},
                    {"mode": "desktop", "codec": "av1"}, {"mode": "desktop", "app": "--record=x"},
                    {"mode": "desktop", "app": "a; rm -rf /"}):
            with self.assertRaises(ValueError):
                build_args({**self.base, **bad})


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


if __name__ == "__main__":
    unittest.main()
