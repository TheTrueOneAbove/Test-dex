"""Monolith's own windows: native Windows windows with the WebView2 engine that ships with Windows (pywebview),
instead of opening pages in Edge or Chrome. If WebView2 or pywebview is missing, monolith.py falls back to a browser."""
import logging
import os
import queue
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

    def grab(self, on):
        """The page holds the mouse (pointer lock): keep Esc away from WebView2, which would let go of it."""
        EscHook.set(self._win if on else None)


class EscHook:
    """While a Monolith window holds the mouse and is in front, Esc goes to the page (window.monolithEsc(down)) and
    never to WebView2: Chromium releases pointer lock on Esc and no page can stop it. The page sends Esc to the phone
    and lets go itself after Esc is held 5 s. A Windows low-level keyboard hook, installed only while grabbing."""

    _win = _tid = None
    _down = False

    @classmethod
    def set(cls, win):
        cls._win = win
        if win and cls._tid is None:
            cls._tid = 0  # starting
            threading.Thread(target=cls._run, daemon=True).start()
        elif not win and cls._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(cls._tid, 0x0012, 0, 0)  # WM_QUIT: unhook

    @classmethod
    def _run(cls):
        import ctypes
        from ctypes import wintypes as w
        u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        LRESULT = ctypes.c_ssize_t
        PROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)
        u32.CallNextHookEx.argtypes = (w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM)
        u32.CallNextHookEx.restype = LRESULT
        u32.SetWindowsHookExW.argtypes = (ctypes.c_int, PROC, w.HINSTANCE, w.DWORD)
        u32.SetWindowsHookExW.restype = w.HHOOK
        k32.GetModuleHandleW.restype = w.HMODULE
        pid, me = w.DWORD(), os.getpid()
        calls = queue.Queue()  # one thread calls the page, so a press and its release can't arrive swapped
        threading.Thread(target=lambda: [f() for f in iter(calls.get, None)], daemon=True).start()

        def proc(code, wp, lp):
            vk = ctypes.cast(lp, ctypes.POINTER(w.DWORD))[0]  # KBDLLHOOKSTRUCT.vkCode
            if code == 0 and vk == 0x1B and cls._win:
                u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), ctypes.byref(pid))
                if pid.value == me:
                    down = wp in (0x100, 0x104)  # WM_KEYDOWN, WM_SYSKEYDOWN
                    if down != cls._down:  # transitions only: the page ignores the auto-repeat anyway
                        cls._down, win = down, cls._win
                        # never call into the page from here: Windows drops a hook that is slow to return
                        calls.put(lambda: win.evaluate_js(f"window.monolithEsc&&monolithEsc({'true' if down else 'false'})"))
                    return 1  # swallowed
            return u32.CallNextHookEx(None, code, wp, lp)

        cb = PROC(proc)  # kept referenced for the hook's lifetime
        hook = u32.SetWindowsHookExW(13, cb, k32.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
        if not hook:
            log.warning("could not install the Esc hook (error %d): Esc will let go of the mouse", k32.GetLastError())
            cls._tid = None
            calls.put(None)
            return
        cls._tid = k32.GetCurrentThreadId()
        log.info("Esc hook on")
        msg = w.MSG()
        try:
            while cls._win and u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:  # until grab(False) posts WM_QUIT
                pass
        finally:
            u32.UnhookWindowsHookEx(hook)
            cls._tid, cls._down = None, False
            calls.put(None)
            log.info("Esc hook off")
            if cls._win:  # grabbed again while this one was stopping
                cls.set(cls._win)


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
