#!/usr/bin/env python3
"""Minimal X11 input injection through libX11/libXtst (ctypes), no process spawn per event."""
import ctypes
import ctypes.util
import time

_KEYSYM_ALIASES = {
    "space": "space",
    "enter": "Return",
    "return": "Return",
    "tab": "Tab",
    "esc": "Escape",
    "escape": "Escape",
    "backspace": "BackSpace",
    "delete": "Delete",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "ctrl": "Control_L",
    "control": "Control_L",
    "shift": "Shift_L",
    "alt": "Alt_L",
    "super": "Super_L",
    "win": "Super_L",
    "meta": "Super_L",
}

_buttons = {"left": 1, "middle": 2, "right": 3}


class X11Unavailable(RuntimeError):
    pass


class X11Input:
    """Context for sending XTest events to a specific DISPLAY. Not thread-safe; use per worker."""

    def __init__(self, display_name=None):
        self.display_name = display_name
        x11_name = ctypes.util.find_library("X11")
        xtst_name = ctypes.util.find_library("Xtst")
        if not x11_name or not xtst_name:
            raise X11Unavailable("libX11 / libXtst tidak ditemukan")
        self.x11 = ctypes.CDLL(x11_name)
        self.xtst = ctypes.CDLL(xtst_name)

        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        self.x11.XStringToKeysym.restype = ctypes.c_ulong
        self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        self.xtst.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong
        ]
        self.xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong
        ]
        self.xtst.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong
        ]

        self.dpy = self.x11.XOpenDisplay(display_name.encode() if display_name else None)
        if not self.dpy:
            raise X11Unavailable(f"Gagal konek ke display {display_name or '(default)'}")

    def close(self):
        if self.dpy:
            self.x11.XCloseDisplay(self.dpy)
            self.dpy = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _keycode(self, name):
        name = name.strip()
        keysym_name = _KEYSYM_ALIASES.get(name.lower(), name)
        keysym = self.x11.XStringToKeysym(keysym_name.encode())
        if not keysym:
            return 0
        return self.x11.XKeysymToKeycode(self.dpy, keysym)

    def click(self, button="left", x=None, y=None):
        if isinstance(button, str):
            btn = _buttons.get(button.lower(), 1)
        else:
            btn = int(button)
        if x is not None and y is not None:
            self.xtst.XTestFakeMotionEvent(self.dpy, -1, int(x), int(y), 0)
        self.xtst.XTestFakeButtonEvent(self.dpy, btn, 1, 0)
        self.xtst.XTestFakeButtonEvent(self.dpy, btn, 0, 0)
        self.x11.XSync(self.dpy, 0)

    def double_click(self, button="left", x=None, y=None, delay_ms=50):
        self.click(button, x, y)
        time.sleep(max(0, delay_ms) / 1000.0)
        self.click(button)

    def move(self, x, y):
        self.xtst.XTestFakeMotionEvent(self.dpy, -1, int(x), int(y), 0)
        self.x11.XSync(self.dpy, 0)

    def key(self, chord):
        """Send a key or chord like 'space', 'Right', 'ctrl+c'."""
        parts = [p for p in chord.split("+") if p] or [chord]
        codes = [self._keycode(p) for p in parts]
        codes = [c for c in codes if c]
        if not codes:
            raise ValueError(f"Key tidak dikenali: {chord!r}")
        for code in codes:
            self.xtst.XTestFakeKeyEvent(self.dpy, code, 1, 0)
        for code in reversed(codes):
            self.xtst.XTestFakeKeyEvent(self.dpy, code, 0, 0)
        self.x11.XSync(self.dpy, 0)
