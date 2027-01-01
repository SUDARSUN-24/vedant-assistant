"""What Vedant draws on the screen: Pilot's own pointer (a small blue arrow with a name tag that glides to
what it's pressing) and a ring around the thing the user should press themselves (tools/teach.py).

The user's mouse stays theirs. Clicks go straight through these windows, they never take the keyboard, and
they hide by themselves. Runs on the HUD's thread (tkinter).
"""
from __future__ import annotations

import ctypes
import time
import tkinter as tk

CLEAR = "#010203"  # this exact colour is see-through
FILL, EDGE, TAG = "#22d3ee", "#05323c", "#0a0e14"
GLIDE = 0.28  # seconds to get there
STAY = 2.2  # seconds it stays after the last step
WIDTH, HEIGHT = 300, 70


def ghost(w: tk.Toplevel) -> None:
    """Clicks go through this window, it never gets the keyboard, and it isn't in Alt+Tab."""
    try:
        u = ctypes.windll.user32
        u.GetParent.restype = ctypes.c_void_p
        hwnd = ctypes.c_void_p(u.GetParent(ctypes.c_void_p(w.winfo_id())) or w.winfo_id())
        style = u.GetWindowLongW(hwnd, -20)
        u.SetWindowLongW(hwnd, -20, style | 0x20 | 0x80000 | 0x80 | 0x08000000)
    except Exception:
        pass


def clear_window(root: tk.Tk, title: str) -> tk.Toplevel:
    w = tk.Toplevel(root)
    w.withdraw()
    w.title(title)
    w.overrideredirect(True)
    w.attributes("-topmost", True)
    w.attributes("-transparentcolor", CLEAR)
    w.configure(bg=CLEAR)
    return w


class Ring:
    """A ring around a button, with a short line next to it: "Click Personalisation"."""
    MARGIN = 7

    def __init__(self, root: tk.Tk, scale: float = 1.0):
        self.root, self.k = root, scale
        self.win: tk.Toplevel | None = None
        self._turn = 0  # which ring this is, so an old timer can't hide a new one

    def show(self, box, label: str = "", stay: float = 90.0) -> None:
        if self.win is None:
            self.win = clear_window(self.root, "Vedant ring")
            self.canvas = tk.Canvas(self.win, bg=CLEAR, highlightthickness=0)
            self.canvas.pack(fill="both", expand=True)
            self.win.update_idletasks()
            ghost(self.win)
        k, m, c = self.k, int(self.MARGIN * self.k), self.canvas
        left, top, right, bottom = (int(v) for v in box)
        wide, high = right - left + 2 * m, bottom - top + 2 * m
        c.delete("all")
        text = c.create_text(0, 0, anchor="nw", fill="#e8f1f8", font=("Segoe UI", 11, "bold"), width=int(320 * k),
                             text=" ".join(label.split())[:120])
        x1, y1, x2, y2 = c.bbox(text) or (0, 0, 0, 0)
        pad = int(7 * k)
        tag_w, tag_h = (x2 - x1 + 2 * pad, y2 - y1 + pad) if label else (0, 0)
        gap = int(6 * k) if label else 0
        screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        above = bottom + m + gap + tag_h > screen_h  # no room under it
        width = max(wide, tag_w)
        x = max(0, min(left - m, screen_w - width))
        ring_x, ring_y = left - m - x, tag_h + gap if above else 0
        tag_x = max(0, min(ring_x, width - tag_w))
        tag_y = 0 if above else high + gap
        r = min(int(10 * k), high // 2)
        for edge, colour in ((int(6 * k), EDGE), (int(3 * k), FILL)):
            i = int(3 * k)
            self._round(ring_x + i, ring_y + i, ring_x + wide - i, ring_y + high - i, r, edge, colour)
        if label:
            c.create_rectangle(tag_x, tag_y, tag_x + tag_w - 1, tag_y + tag_h - 1, fill=TAG, outline=FILL)
            c.coords(text, tag_x + pad, tag_y + pad // 2)
            c.tag_raise(text)
        self.at = (x + ring_x + m, top - m - (tag_h + gap if above else 0))
        self.win.geometry(f"{max(1, width)}x{max(1, high + gap + tag_h)}+{x}+{top - m - (tag_h + gap if above else 0)}")
        self.win.deiconify()
        self.win.lift()
        self._turn += 1
        turn = self._turn
        self.root.after(int(stay * 1000), lambda: self.hide() if turn == self._turn else None)

    def _round(self, x1, y1, x2, y2, r, width, colour):
        points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
                  x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        self.canvas.create_polygon(points, smooth=True, fill="", outline=colour, width=max(1, width))

    def hide(self) -> None:
        self._turn += 1
        if self.win is not None:
            self.win.withdraw()


class Pointer:
    def __init__(self, root: tk.Tk, scale: float = 1.0):
        self.root, self.k = root, scale
        self.win: tk.Toplevel | None = None
        self.at = (0.0, 0.0)
        self._from = self._to = (0, 0)
        self._began = self._hide_at = 0.0
        self._moving = False

    def _build(self):
        k = self.k
        w = self.win = clear_window(self.root, "Vedant pointer")
        c = self.canvas = tk.Canvas(w, width=int(WIDTH * k), height=int(HEIGHT * k), bg=CLEAR, highlightthickness=0)
        c.pack()
        arrow = [(2, 2), (2, 25), (8, 20), (12, 29), (17, 27), (13, 18), (21, 18)]
        c.create_polygon([v * k for xy in arrow for v in xy], fill=FILL, outline=EDGE, width=max(1, int(1.5 * k)))
        self.box = c.create_rectangle(0, 0, 0, 0, fill=TAG, outline=FILL)
        self.text = c.create_text(28 * k, 40 * k, anchor="w", fill="#e8f1f8", font=("Segoe UI", 9), text="")
        w.update_idletasks()
        ghost(w)

    def go(self, x: int, y: int, label: str = "") -> None:
        """Glide to a spot on the screen (the tip of the arrow ends exactly there)."""
        if self.win is None:
            self._build()
            self.at = (x - 160.0, y + 120.0)
        label = " ".join(label.split())
        self.canvas.itemconfigure(self.text, text=label if len(label) <= 30 else label[:29] + "…")
        x1, y1, x2, y2 = self.canvas.bbox(self.text) or (0, 0, 0, 0)
        pad = 5 * self.k
        self.canvas.coords(self.box, *((x1 - pad, y1 - pad / 2, x2 + pad, y2 + pad / 2) if label else (0, 0, 0, 0)))
        self._from, self._to, self._began = self.at, (x, y), time.monotonic()
        self._hide_at = self._began + STAY
        self._place(*self.at)
        self.win.deiconify()
        self.win.lift()
        if not self._moving:
            self._moving = True
            self._step()

    def _place(self, x: float, y: float) -> None:
        self.at = (x, y)
        self.win.geometry(f"+{int(x - 2 * self.k)}+{int(y - 2 * self.k)}")

    def _step(self) -> None:
        now = time.monotonic()
        if now >= self._hide_at:
            self._moving = False
            self.win.withdraw()
            return
        t = min(1.0, (now - self._began) / GLIDE)
        ease = 1 - (1 - t) ** 3
        self._place(*(a + (b - a) * ease for a, b in zip(self._from, self._to)))
        self.root.after(15 if t < 1 else 80, self._step)
