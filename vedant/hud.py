"""Non-intrusive floating Dynamic Island pill HUD + system-tray icon.

Stays as a tiny, semi-transparent ambient pill at the top-center of the screen (never stealing
keyboard focus via WS_EX_NOACTIVATE / WS_EX_TOOLWINDOW), expands smoothly into a sleek dark
card only when you interact or need to confirm something, and auto-collapses back to the pill
a few seconds after Vedant finishes replying.

Tkinter must run on the main thread; other threads call the public methods, which queue work
for the UI thread.
"""
from __future__ import annotations

import ctypes
import logging
import math
import queue
import time
import tkinter as tk

# Modern obsidian / glass-dark palette
BG = "#0a0e14"
SURFACE = "#101620"
INPUT_BG = "#0c1118"
BORDER_IDLE = "#1e293b"
CYAN = "#22d3ee"
CYAN_SOFT = "#0e4f63"
TEXT = "#e8f1f8"
MUTED = "#7c8fa3"
AMBER = "#f59e0b"
RED = "#ef4444"
GREEN = "#10b981"
FONT = "Segoe UI"

STATE_LOOK = {  # state -> (accent color, pill label, card subtitle)
    "loading": (MUTED, "Starting…", "Starting up"),
    "idle": (CYAN, "Vedant", "Ready · say “Hey Vedant”"),
    "open": (CYAN, "Just talk", "Just talk, I’m still listening"),
    "listening": (CYAN, "Listening", "Listening…"),
    "transcribing": (CYAN, "Hearing…", "Understanding…"),
    "thinking": (AMBER, "Thinking", "Thinking…"),
    "working": (AMBER, "Working", "Working…"),
    "speaking": (CYAN, "Speaking", "Speaking…"),
    "confirm": (AMBER, "Confirm", "Waiting for your OK"),
    "muted": (MUTED, "Muted", "Mic muted"),
    "resting": (MUTED, "Resting", "Resting · say “Hey Vedant”"),
    "error": (RED, "Error", "Problem"),
}

ORB_SIZE = 24
PILL_W = 148
CARD_W = 352
COLLAPSE_AFTER = 5.5  # seconds of idle before shrinking back to the tiny pill

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


class HUD:
    def __init__(self, settings, on_text, on_listen, on_stop, on_quit, get_level, on_mute,
                 on_phone=None, on_voice_mode=None, on_state=None, on_quit_ask=None, on_screen=None):
        self.on_screen = on_screen or (lambda: None)  # bring up the full screen
        self.on_quit_ask = on_quit_ask or (lambda: self.post(self.quit))
        self.s = settings
        self.on_phone = on_phone or (lambda: None)
        self.on_state = on_state or (lambda state: None)  # told about every state change
        self.on_voice_mode = on_voice_mode or (lambda offline: None)
        self.on_text, self.on_listen, self.on_stop = on_text, on_listen, on_stop
        self.on_quit, self.get_level, self.on_mute = on_quit, get_level, on_mute
        self.state = "loading"
        self.muted = False
        self.compact_mode = bool(settings.get("hud_compact", True))
        self.quiet_mode = bool(settings.get("hud_quiet", False))
        self.prefer_offline = bool(settings.get("prefer_offline_voice", True))
        self.expanded = not self.compact_mode
        self._hover = False
        self._typing = False
        self._collapse_at = 0.0
        self._q: queue.Queue = queue.Queue()
        self._confirm_cb = None
        self._t0 = time.time()
        self._dragged = False
        self._last_w = 0
        self._last_h = 0
        self._pointer = None  # Pilot's own pointer, made when it's first needed
        self._ring = None
        self._build()
        self._tray = None

    # ---------- thread-safe API ----------
    def post(self, fn, *args):
        self._q.put((fn, args))

    def set_state(self, state: str):
        self.on_state(state)
        self.post(self._set_state, state)

    def show_user(self, text: str):
        self.post(self._set_user, text)

    def show_reply(self, text: str):
        self.post(self._set_reply, text)

    def set_status(self, text: str):
        self.post(self._set_status, text)

    def ask_confirm(self, question: str, detail: str, callback, voice: bool = False):
        """voice: only the master's spoken yes counts, so there's no Yes button."""
        self.post(self._show_confirm, question, detail, callback, voice)

    def hide_confirm(self):
        self.post(self._hide_confirm)

    def point(self, x: int, y: int, label: str = ""):
        """Show Pilot's own pointer gliding to that spot."""
        self.post(self._point, x, y, label)

    def mark(self, box=None, label: str = "", stay: float = 90.0):
        """Draw a ring around a box on the screen (None = take it away)."""
        self.post(self._mark, box, label, stay)

    def _mark(self, box, label, stay):
        if self._ring is None:
            if box is None:
                return
            from .pointer import Ring

            self._ring = Ring(self.root, self.k)
        self._ring.show(box, label, stay) if box is not None else self._ring.hide()

    def _point(self, x, y, label):
        if self._pointer is None:
            from .pointer import Pointer

            self._pointer = Pointer(self.root, self.k)
        self._pointer.go(x, y, label)

    def notify(self, title: str, message: str):
        try:
            from winotify import Notification, audio

            n = Notification(app_id=self.s.assistant_name, title=title, msg=message, duration="long")
            n.set_audio(audio.Reminder, loop=False)
            n.show()
        except Exception:
            pass

    # ---------- building ----------
    def _build(self):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        r = self.root = tk.Tk()
        r.title("Vedant HUD")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.attributes("-alpha", 0.72)
        r.configure(bg=BORDER_IDLE)

        scale = r.winfo_fpixels("1i") / 96
        self.k = scale
        px = self._px = lambda v: max(1, int(v * scale))  # noqa: E731
        self.pill_w = px(PILL_W)
        self.card_w = px(CARD_W)

        self.shell = tk.Frame(r, bg=SURFACE)
        self.shell.pack(padx=1, pady=1, fill="both", expand=True)

        # ---- Top bar (ALWAYS visible: forms the tiny pill when collapsed, header when expanded) ----
        self.bar = tk.Frame(self.shell, bg=SURFACE, padx=px(10), pady=px(6))
        self.bar.pack(fill="x")

        orb = px(ORB_SIZE)
        self.canvas = tk.Canvas(self.bar, width=orb, height=orb, bg=SURFACE, highlightthickness=0, cursor="hand2")
        self.canvas.pack(side="left")

        self.pill_lbl = tk.Label(self.bar, text="Vedant", fg=TEXT, bg=SURFACE,
                                 font=(FONT, 9, "bold"), anchor="w", cursor="hand2")
        self.pill_lbl.pack(side="left", padx=(px(8), px(6)), fill="x", expand=True)

        self.btn_toggle = tk.Label(self.bar, text="▾", fg=MUTED, bg=SURFACE,
                                   font=(FONT, 9), cursor="hand2", padx=px(4))
        self.btn_toggle.pack(side="right")
        self.btn_toggle.bind("<Button-1>", lambda e: self._toggle_expand())

        self.btn_hide = tk.Label(self.bar, text="✕", fg=MUTED, bg=SURFACE,
                                 font=(FONT, 8), cursor="hand2", padx=px(4))
        self.btn_hide.bind("<Button-1>", lambda e: self._hide())

        # ---- Expandable body (hidden in pill mode so it never disturbs work) ----
        self.body = tk.Frame(self.shell, bg=SURFACE, padx=px(12), pady=px(4))
        wrap = self.card_w - px(28)

        self.heard = tk.Label(self.body, text="", fg=MUTED, bg=SURFACE, font=(FONT, 8, "italic"),
                              anchor="w", justify="left", wraplength=wrap)
        self.reply = tk.Label(self.body, text="", fg=TEXT, bg=SURFACE, font=(FONT, 9),
                              anchor="w", justify="left", wraplength=wrap)
        self.status = tk.Label(self.body, text="", fg=MUTED, bg=SURFACE, font=(FONT, 8),
                               anchor="w", justify="left", wraplength=wrap)

        # Confirmation panel
        self.confirm = tk.Frame(self.body, bg="#191308", padx=px(8), pady=px(6),
                                highlightbackground=AMBER, highlightthickness=1)
        self.c_q = tk.Label(self.confirm, text="", fg=AMBER, bg="#191308", font=(FONT, 9, "bold"),
                            anchor="w", justify="left", wraplength=wrap - px(18))
        self.c_q.pack(fill="x")
        self.c_d = tk.Label(self.confirm, text="", fg=TEXT, bg="#191308", font=("Consolas", 8),
                            anchor="w", justify="left", wraplength=wrap - px(18))
        self.c_btns = tk.Frame(self.confirm, bg="#191308")
        self.c_btns.pack(fill="x", pady=(px(4), 0))
        for label, val, color in (("Yes", True, GREEN), ("No", False, RED)):
            b = tk.Label(self.c_btns, text=f"  {label}  ", fg="#04100b" if val else "#ffffff",
                         bg=color, font=(FONT, 8, "bold"), cursor="hand2", pady=px(2))
            b.pack(side="left", padx=(0, px(8)))
            b.bind("<Button-1>", lambda e, v=val: self._answer(v))
            if val:
                self.c_yes = b
            else:
                self.c_no = b
        self.c_or = tk.Label(self.c_btns, text="or say yes / no", fg=MUTED, bg="#191308", font=(FONT, 8))
        self.c_or.pack(side="left")

        # Subtle command input (only shown when expanded)
        self.input_row = tk.Frame(self.body, bg=INPUT_BG, highlightbackground=BORDER_IDLE,
                                  highlightcolor=CYAN, highlightthickness=1)
        self.input_row.pack(fill="x", pady=(px(6), px(6)))
        self.entry_var = tk.StringVar()
        self.entry = tk.Entry(self.input_row, textvariable=self.entry_var, bg=INPUT_BG, fg=TEXT,
                              insertbackground=CYAN, relief="flat", font=(FONT, 9), bd=0)
        self.entry.pack(side="left", fill="x", expand=True, padx=px(8), ipady=px(4))
        self.mic_btn = tk.Label(self.input_row, text="🎙", fg=CYAN, bg=INPUT_BG,
                                font=(FONT, 9), cursor="hand2", padx=px(6))
        self.mic_btn.pack(side="right")
        self.mic_btn.bind("<Button-1>", lambda e: self.on_listen())

        self._placeholder(True)
        self.entry.bind("<FocusIn>", self._on_entry_focus_in)
        self.entry.bind("<FocusOut>", self._on_entry_focus_out)
        self.entry.bind("<Return>", self._submit)
        self.entry.bind("<Button-1>", self._focus_entry)
        self.entry.bind("<Escape>", self._on_escape)

        # Drag + click + hover + right-click bindings
        r.bind("<Enter>", self._on_enter)
        r.bind("<Leave>", self._on_leave)
        for w in (self.shell, self.bar, self.canvas, self.pill_lbl):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag)
            w.bind("<ButtonRelease-1>", self._drag_end)
            w.bind("<Button-3>", self._menu)
        self.canvas.bind("<Double-Button-1>", lambda e: self.on_listen())
        for w in (self.body, self.heard, self.reply, self.status):
            w.bind("<Button-3>", self._menu)

        self._build_menu()
        self._apply_expanded(self.expanded, reposition=False)
        r.update_idletasks()
        self._place_initial()
        self._apply_win32_style(no_activate=True)
        self._round_corners()
        self._set_state("loading")

    def _build_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0, bg=SURFACE, fg=TEXT, activebackground=CYAN_SOFT,
                            activeforeground=TEXT, bd=0)
        self.menu.add_command(label="Open Vedant's full screen", command=lambda: self.on_screen())
        self.menu.add_command(label="Expand / collapse pill", command=self._toggle_expand)
        self.menu.add_command(label="Listen now", command=self.on_listen)
        self.menu.add_command(label="Stop talking", command=self.on_stop)
        self.menu.add_command(label="Mute / unmute mic", command=self._toggle_mute)
        self.menu.add_separator()
        self._quiet_var = tk.BooleanVar(value=self.quiet_mode)
        self._compact_var = tk.BooleanVar(value=self.compact_mode)
        self._offline_var = tk.BooleanVar(value=self.prefer_offline)
        self.menu.add_checkbutton(label="Quiet mode (no pop-up on replies)", variable=self._quiet_var,
                                  command=self._toggle_quiet)
        self.menu.add_checkbutton(label="Auto-collapse to tiny pill", variable=self._compact_var,
                                  command=self._toggle_compact)
        self.menu.add_checkbutton(label="Fast local voice (Piper)", variable=self._offline_var,
                                  command=self._toggle_voice_mode)
        self.menu.add_separator()
        self.menu.add_command(label="Snap: Top-center (Dynamic Island)", command=lambda: self._snap("top-center"))
        self.menu.add_command(label="Snap: Bottom-right", command=lambda: self._snap("bottom-right"))
        self.menu.add_command(label="Snap: Top-right", command=lambda: self._snap("top-right"))
        self.menu.add_separator()
        self.menu.add_command(label="Connect phone…", command=self._phone)
        self.menu.add_command(label="Hide to tray", command=self._hide)
        self.menu.add_command(label="Quit Vedant", command=lambda: self.on_quit_ask())

    # ---------- Win32 polish: rounded corners + never steal focus ----------
    def _hwnd(self):
        try:
            parent = ctypes.windll.user32.GetParent(self.root.winfo_id())
            return parent or self.root.winfo_id()
        except Exception:
            return 0

    def _apply_win32_style(self, no_activate: bool = True):
        try:
            hwnd = self._hwnd()
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            style |= WS_EX_TOOLWINDOW
            if no_activate:
                style |= WS_EX_NOACTIVATE
            else:
                style &= ~WS_EX_NOACTIVATE
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        except Exception:
            pass

    def _round_corners(self):
        try:
            hwnd = self._hwnd()
            if not hwnd:
                return
            pref = ctypes.c_int(2)  # DWMWCP_ROUND, Windows 11
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:
            pass

    # ---------- positioning & morphing ----------
    def _anchor_xy(self, anchor: str, w: int, h: int) -> tuple[int, int]:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        pad = self._px(10)
        if anchor == "bottom-right":
            return sw - w - self._px(18), sh - h - self._px(62)
        if anchor == "top-right":
            return sw - w - self._px(18), self._px(14)
        # Default: top-center (Dynamic Island — sits in titlebar dead space)
        return (sw - w) // 2, pad

    def _place_initial(self):
        w = self.card_w if self.expanded else self.pill_w
        h = self.root.winfo_reqheight()
        pos = self.s.get("hud_position")
        if pos and list(pos) != [0, 0]:  # ignore accidental [0,0] corner saves
            x, y = int(pos[0]), int(pos[1])
        else:
            x, y = self._anchor_xy(self.s.get("hud_anchor", "top-center"), w, h)
        self._set_geometry(w, h, x, y)

    def _set_geometry(self, w: int, h: int, x: int | None = None, y: int | None = None):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if x is None or y is None:
            # Keep horizontally centered around current center when morphing pill <-> card
            cx = self.root.winfo_x() + (self._last_w or w) // 2
            x = cx - w // 2
            y = self.root.winfo_y()
        x = max(4, min(int(x), sw - w - 4))
        y = max(4, min(int(y), sh - h - 4))
        self._last_w, self._last_h = w, h
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _snap(self, anchor: str):
        self.s.save_user_value("hud_anchor", anchor)
        self.s.save_user_value("hud_position", None)
        w = self.card_w if self.expanded else self.pill_w
        self.root.update_idletasks()
        h = self.root.winfo_reqheight()
        x, y = self._anchor_xy(anchor, w, h)
        self._set_geometry(w, h, x, y)

    def _apply_expanded(self, expand: bool, reposition: bool = True):
        self.expanded = expand
        if expand:
            self.btn_toggle.configure(text="▴")
            self.btn_hide.pack(side="right", before=self.btn_toggle)
            self.body.pack(fill="both", expand=True)
        else:
            self.btn_toggle.configure(text="▾")
            self.btn_hide.pack_forget()
            self.body.pack_forget()
            self._typing = False
            self._apply_win32_style(no_activate=True)
        self._refresh_label()
        self._update_opacity()
        if reposition:
            self.root.update_idletasks()
            w = self.card_w if self.expanded else self.pill_w
            h = self.root.winfo_reqheight()
            self._set_geometry(w, h)

    def _refresh_label(self):
        color, pill_text, card_text = STATE_LOOK.get(self.state, (CYAN, self.state.title(), self.state))
        if self.muted and self.state == "idle":
            color, pill_text, card_text = STATE_LOOK["muted"]
        self.pill_lbl.configure(
            text=card_text if self.expanded else pill_text,
            fg=color if self.state in ("error", "confirm") else TEXT,
        )

    def _toggle_expand(self):
        self._apply_expanded(not self.expanded)
        if self.expanded:
            self._collapse_at = 0.0  # manual open stays open until user closes or next idle

    def _schedule_collapse(self, seconds: float = COLLAPSE_AFTER):
        if self.compact_mode and self.expanded and self._confirm_cb is None:
            self._collapse_at = time.monotonic() + seconds

    def _update_opacity(self):
        if self._confirm_cb is not None or self._hover or self._typing or self.expanded:
            alpha = 0.94
        elif self.state in ("listening", "thinking", "working", "speaking", "transcribing"):
            alpha = 0.88
        else:
            alpha = 0.68  # subtle translucent pill while you work
        try:
            self.root.attributes("-alpha", alpha)
        except Exception:
            pass

    # ---------- input & hover ----------
    def _placeholder(self, show: bool):
        if show and not self.entry_var.get():
            self.entry.configure(fg=MUTED)
            self.entry_var.set("Ask Vedant…")
            self._ph = True
        elif not show and getattr(self, "_ph", False):
            self.entry_var.set("")
            self.entry.configure(fg=TEXT)
            self._ph = False

    def _focus_entry(self, _e=None):
        self._apply_win32_style(no_activate=False)
        self.root.focus_force()
        self.entry.focus_set()

    def _on_entry_focus_in(self, _e=None):
        self._typing = True
        self._collapse_at = 0.0
        self._placeholder(False)
        self._update_opacity()

    def _on_entry_focus_out(self, _e=None):
        self._typing = False
        self._placeholder(not self.entry_var.get())
        self._apply_win32_style(no_activate=True)
        self._update_opacity()
        if self.state in ("idle", "open", "muted", "resting"):
            self._schedule_collapse(4.0)

    def _on_escape(self, _e=None):
        self.on_stop()
        if self.compact_mode and self.expanded and self._confirm_cb is None:
            self._apply_expanded(False)

    def _on_enter(self, _e=None):
        self._hover = True
        self._update_opacity()

    def _on_leave(self, _e=None):
        self._hover = False
        self._update_opacity()
        if self.state in ("idle", "open", "muted", "resting") and not self._typing:
            self._schedule_collapse(3.5)

    # ---------- UI-thread handlers ----------
    def _set_state(self, state):
        self.state = state
        color, _, _ = STATE_LOOK.get(state, (CYAN, state.title(), state))
        if self.muted and state == "idle":
            color, _, _ = STATE_LOOK["muted"]
        self._refresh_label()
        border = color if state in ("listening", "thinking", "working", "confirm", "error") else BORDER_IDLE
        self.root.configure(bg=border)
        if state in ("listening", "thinking", "working", "speaking", "transcribing"):
            self._collapse_at = 0.0
        elif state in ("idle", "open", "muted", "resting"):
            self._schedule_collapse()
        self._update_opacity()

    def _repack_body(self):
        for w in (self.heard, self.reply, self.status):
            w.pack_forget()
        if self.heard.cget("text"):
            self.heard.pack(fill="x", pady=(0, self._px(2)), before=self.input_row)
        if self.reply.cget("text"):
            self.reply.pack(fill="x", pady=(self._px(2), self._px(2)), before=self.input_row)
        if self.status.cget("text"):
            self.status.pack(fill="x", pady=(self._px(2), self._px(2)), before=self.input_row)
        if self._confirm_cb is not None:
            self.confirm.pack(fill="x", pady=(self._px(4), self._px(2)), before=self.input_row)

    def _set_user(self, text: str):
        shown = f"“{text[:180]}{'…' if len(text) > 180 else ''}”" if text else ""
        self.heard.configure(text=shown)
        self._repack_body()
        if text and not self.quiet_mode and not self.expanded:
            self._apply_expanded(True)

    def _set_reply(self, text: str):
        if len(text) > 500:
            text = text[:497] + "…"
        self.reply.configure(text=text)
        self._repack_body()
        if text and not self.quiet_mode:
            if not self.expanded:
                self._apply_expanded(True)
            self._schedule_collapse(6.0)

    def _set_status(self, text: str):
        self.status.configure(text=text[:140] if text else "")
        self._repack_body()

    def _show_confirm(self, question, detail, cb, voice=False):
        self._confirm_cb = cb
        self.c_yes.pack_forget()
        if not voice:
            self.c_yes.pack(side="left", padx=(0, self._px(8)), before=self.c_no)
        self.c_or.configure(text="only your voice can say yes" if voice else "or say yes / no")
        self._collapse_at = 0.0
        lines = detail.splitlines()
        if len(lines) > 6:
            lines = lines[:6] + [f"… and {len(lines) - 6} more"]
        self.c_q.configure(text=question)
        self.c_d.configure(text="\n".join(lines))
        if detail:
            self.c_d.pack(fill="x", pady=(self._px(2), self._px(4)), before=self.c_btns)
        else:
            self.c_d.pack_forget()
        self._show()
        if not self.expanded:
            self._apply_expanded(True)
        self._repack_body()
        self._set_state("confirm")

    def _hide_confirm(self):
        self._confirm_cb = None
        self.confirm.pack_forget()
        self._schedule_collapse(4.0)

    def _answer(self, value: bool):
        cb, self._confirm_cb = self._confirm_cb, None
        self.confirm.pack_forget()
        if cb:
            cb(value)

    def _submit(self, _event=None):
        text = self.entry_var.get().strip()
        if text and not getattr(self, "_ph", False):
            self.entry_var.set("")
            self.on_text(text)

    def _phone(self):
        import threading

        threading.Thread(target=self.on_phone, daemon=True).start()

    def _toggle_mute(self):
        self.muted = not self.muted
        self.on_mute(self.muted)
        self._set_state(self.state)

    def _toggle_quiet(self):
        self.quiet_mode = bool(self._quiet_var.get())
        self.s.save_user_value("hud_quiet", self.quiet_mode)
        if self.quiet_mode and self.expanded and self._confirm_cb is None:
            self._apply_expanded(False)

    def _toggle_compact(self):
        self.compact_mode = bool(self._compact_var.get())
        self.s.save_user_value("hud_compact", self.compact_mode)
        if not self.compact_mode and not self.expanded:
            self._apply_expanded(True)
        elif self.compact_mode and self.state in ("idle", "open", "muted", "resting"):
            self._schedule_collapse(1.5)

    def _toggle_voice_mode(self):
        self.prefer_offline = bool(self._offline_var.get())
        self.s.save_user_value("prefer_offline_voice", self.prefer_offline)
        self.on_voice_mode(self.prefer_offline)

    def _menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()
        self._sx, self._sy = e.x_root, e.y_root
        self._dragged = False

    def _drag(self, e):
        if abs(e.x_root - self._sx) > 4 or abs(e.y_root - self._sy) > 4:
            self._dragged = True
        if self._dragged:
            w = self.card_w if self.expanded else self.pill_w
            h = self._last_h or self.root.winfo_reqheight()
            self._set_geometry(w, h, e.x_root - self._dx, e.y_root - self._dy)

    def _drag_end(self, _e):
        if self._dragged:
            self._dragged = False
            try:
                self.s.save_user_value("hud_position", [self.root.winfo_x(), self.root.winfo_y()])
            except Exception:
                pass
            return
        # Clean single click on the pill toggles expand/collapse
        self._toggle_expand()

    def _hide(self):
        self.root.withdraw()

    def _show(self):
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self._apply_win32_style(no_activate=True)

    def toggle(self):
        self.post(lambda: self._hide() if self.root.state() == "normal" else self._show())

    # ---------- sleek ambient orb ----------
    def _draw(self):
        c, k = self.canvas, self.k
        c.delete("all")
        size = self._px(ORB_SIZE)
        cx = cy = size / 2
        t = time.time() - self._t0
        color, _, _ = STATE_LOOK.get(self.state, (CYAN, "", ""))
        if self.muted and self.state == "idle":
            color = MUTED
        R = size * 0.44
        # Outer thin halo ring
        c.create_oval(cx - R, cy - R, cx + R, cy + R, outline=BORDER_IDLE, width=max(1, k))
        if self.state in ("thinking", "working", "listening", "speaking", "transcribing"):
            speed = 260 if self.state in ("thinking", "working") else 120
            spin = (t * speed) % 360
            c.create_arc(cx - R, cy - R, cx + R, cy + R, start=spin, extent=110, style="arc",
                         outline=color, width=max(2, 2 * k))
            c.create_arc(cx - R, cy - R, cx + R, cy + R, start=spin + 180, extent=80, style="arc",
                         outline=color, width=max(1.5, 1.5 * k))
        if self.state == "listening":
            pulse = 0.45 + 0.55 * min(1.0, self.get_level() * 3)
        elif self.state == "speaking":
            pulse = 0.55 + 0.35 * abs(math.sin(t * 9))
        elif self.state in ("thinking", "working", "transcribing"):
            pulse = 0.50 + 0.18 * math.sin(t * 6)
        else:
            pulse = 0.42 + 0.08 * math.sin(t * 2)
        r_core = R * 0.62 * pulse
        c.create_oval(cx - r_core, cy - r_core, cx + r_core, cy + r_core, fill=color, outline="")

    def _tick(self):
        try:
            while True:
                fn, args = self._q.get_nowait()
                try:
                    fn(*args)
                except Exception:  # one bad update must not freeze the panel for good
                    if fn == self.quit:
                        return
                    logging.getLogger("vedant.hud").exception("a HUD update failed")
        except queue.Empty:
            pass
        try:
            self.root.winfo_exists()
        except tk.TclError:
            return  # closed just now
        if self.root.state() == "withdrawn":
            self.root.after(150, self._tick)
            return
        # Auto-collapse back to sleek pill after idle timeout
        if (self.compact_mode and self.expanded and self._collapse_at > 0
                and not self._hover and not self._typing and self._confirm_cb is None
                and time.monotonic() >= self._collapse_at):
            self._collapse_at = 0.0
            self._apply_expanded(False)
        w = self.card_w if self.expanded else self.pill_w
        h = self.root.winfo_reqheight()
        if w != self._last_w or h != self._last_h:
            self._set_geometry(w, h)
        self._draw()
        delay = 120 if self.state in ("idle", "open", "muted", "resting", "loading") else 33
        self.root.after(delay, self._tick)

    # ---------- tray ----------
    def _start_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
        except ImportError:
            return
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), outline=(34, 211, 238, 255), width=6)
        d.ellipse((22, 22, 42, 42), fill=(232, 241, 248, 255))
        menu = pystray.Menu(
            pystray.MenuItem("Open Vedant's full screen", lambda: self.on_screen(), default=True),
            pystray.MenuItem("Show / hide pill", lambda: self.toggle()),
            pystray.MenuItem("Expand / collapse", lambda: self.post(self._toggle_expand)),
            pystray.MenuItem("Listen now", lambda: self.on_listen()),
            pystray.MenuItem("Mute / unmute mic", lambda: self.post(self._toggle_mute)),
            pystray.MenuItem("Connect phone…", lambda: self._phone()),
            pystray.MenuItem("Quit Vedant", lambda: self.on_quit_ask()),
        )
        self._tray = pystray.Icon("vedant", img, "Vedant", menu)
        self._tray.run_detached()

    def quit(self):
        try:
            if self._tray:
                self._tray.stop()
        except Exception:
            pass
        try:
            self.on_quit()
        finally:
            logging.shutdown()
            self.root.destroy()

    def run(self):
        self._start_tray()
        self.root.after(33, self._tick)
        self.root.mainloop()
