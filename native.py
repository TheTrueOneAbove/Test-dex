"""Monolith's own windows: native Windows windows with the WebView2 engine that ships with Windows (pywebview),
instead of opening pages in Edge or Chrome. If WebView2 or pywebview is missing, monolith.py falls back to a browser."""
import logging
import os
import sys
import threading

log = logging.getLogger("monolith.window")

try:
    import webview
except Exception:  # not installed (running from source on Linux, say): the browser fallback is used
    webview = None

AVAILABLE = webview is not None and sys.platform == "win32"
_main = None


class Api:
    """What a page may call as window.pywebview.api.*: only window chrome, nothing else."""

    def __init__(self):
        self._win = None  # underscore: pywebview does not expose it to the page

    def toggle_fullscreen(self):
        self._win.toggle_fullscreen()  # element fullscreen in WebView2 only fills the window, not the screen


def open_window(title, url, width, height):
    api = Api()
    win = webview.create_window(title, url, js_api=api, width=width, height=height, min_size=(480, 360),
                                background_color="#000000", text_select=True)
    api._win = win
    return win


def run(url, icon, storage, on_ready=None):
    """Blocks on the main thread until the main window closes. Raises if WebView2 can't start."""
    global _main
    # the phone's audio must start without a click (the browser fallback passes the same flag)
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--autoplay-policy=no-user-gesture-required")
    _main = open_window("Monolith", url, 1100, 760)
    if on_ready:
        _main.events.loaded += lambda: on_ready(_main)
    log.info("native window starting (WebView2)")
    # private_mode=False + storage_path: settings saved by the pages (accent colour, capture card) survive restarts
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(storage), icon=str(icon))


def show_main():
    """A second launch of Monolith asks the running one to come to the front."""
    if _main:
        _main.restore()
        _main.show()
        _main.on_top = True   # the usual trick to steal focus on Windows
        threading.Timer(0.3, lambda: setattr(_main, "on_top", False)).start()
