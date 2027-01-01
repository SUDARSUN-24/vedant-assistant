"""A picture of one window, also when it's behind others or minimised, without bringing it to the front."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

_u, _g = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32", use_last_error=True)
for _f in (_u.GetDC, _g.CreateCompatibleDC, _g.CreateCompatibleBitmap, _g.SelectObject):
    _f.restype = wintypes.HANDLE
_u.GetDC.argtypes = [wintypes.HWND]
_u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HANDLE]
_u.PrintWindow.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.UINT]
_g.CreateCompatibleDC.argtypes = _g.DeleteDC.argtypes = _g.DeleteObject.argtypes = [wintypes.HANDLE]
_g.CreateCompatibleBitmap.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_int]
_g.SelectObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_g.GetDIBits.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]


class _Placement(ctypes.Structure):
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT), ("min", wintypes.POINT),
                ("max", wintypes.POINT), ("normal", wintypes.RECT)]


class _Header(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("w", wintypes.LONG), ("h", wintypes.LONG), ("planes", wintypes.WORD), ("bits", wintypes.WORD),
                ("rest", wintypes.DWORD * 6)]


def minimised(hwnd) -> bool:
    return bool(_u.IsIconic(wintypes.HWND(hwnd)))


def _paint(h):
    from PIL import Image

    r = wintypes.RECT()
    if not _u.GetWindowRect(h, ctypes.byref(r)):
        return None
    w, t = r.right - r.left, r.bottom - r.top
    if w < 80 or t < 60:
        return None
    screen = _u.GetDC(None)
    dc = _g.CreateCompatibleDC(screen)
    bmp = _g.CreateCompatibleBitmap(screen, w, t)
    old = _g.SelectObject(dc, bmp)
    try:
        if not _u.PrintWindow(h, dc, 2):  # 2 = also what browsers and Electron apps draw with the graphics card
            return None
        _g.SelectObject(dc, old)
        head, buf = _Header(40, w, -t, 1, 32), ctypes.create_string_buffer(w * t * 4)
        if _g.GetDIBits(dc, bmp, 0, t, buf, ctypes.byref(head), 0) != t:
            return None
        return Image.frombuffer("RGB", (w, t), buf, "raw", "BGRX", 0, 1).copy()
    finally:
        _g.DeleteObject(bmp)
        _g.DeleteDC(dc)
        _u.ReleaseDC(None, screen)


def _blank(img) -> bool:
    """All one colour: the program hadn't drawn anything."""
    inner = img.crop((img.width // 12, img.height // 8, img.width * 11 // 12, img.height * 11 // 12)).convert("L")
    low, high = inner.getextrema()
    return high - low < 12


def picture(hwnd, wait: float = 1.6):
    """The window as it looks now, or None if it can't be seen this way. A minimised one is opened for a moment
    without taking the keyboard, and then put back exactly as it was."""
    h = wintypes.HWND(hwnd)
    was = _Placement(length=ctypes.sizeof(_Placement))
    small = minimised(hwnd) and bool(_u.GetWindowPlacement(h, ctypes.byref(was)))
    if small:
        _u.ShowWindow(h, 4)  # show it, but don't switch to it
    try:
        end = time.monotonic() + (wait if small else 0.3)
        while True:
            time.sleep(0.25 if small else 0.02)
            img = _paint(h)
            if img is not None and not _blank(img):
                return img
            if time.monotonic() > end:
                return None
    finally:
        if small:
            was.showCmd = 7  # minimised, and nothing else is brought to the front
            _u.SetWindowPlacement(h, ctypes.byref(was))
