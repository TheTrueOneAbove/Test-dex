import unittest
from dex import build_args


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


if __name__ == "__main__":
    unittest.main()
