"""Seeing the screen (via Gemini vision) and using the mouse and keyboard."""
from __future__ import annotations

import io
import json
import logging
import re
import time
from contextlib import contextmanager

from ..context import ctx
from . import pilot
from .browser import FINAL_WORDS

log = logging.getLogger("vedant.screen")

MAX_SIDE = 1600
# Clicks that change, send, spend, install or allow something still ask first. An ordinary click
# the user just asked for (a profile, a tab, a video) doesn't: that made them say it twice.
RISKY_CLICK = re.compile(
    r"\b(install|uninstall|run|allow|accept|agree|ok|okay|yes|continue|apply|format|erase|empty|reset|"
    r"clear|shut ?down|restart|sign ?out|log ?out|save|discard|overwrite|replace|call|donate|bid|"
    r"trade|sell|withdraw|connect|grant|enable|disable|turn off|end task|quit|exit)\b", re.I)
_last: dict = {}  # the last screenshot's monitor geometry


@contextmanager
def _panel_hidden():
    """Leaves Vedant's own windows out of the picture (they stay on the screen): it read its own panel and told
    the user about a reminder that didn't exist. Only while the picture is taken, so a screen recording shows them."""
    import ctypes
    from ctypes import wintypes

    user32, mine, stage = ctypes.windll.user32, [], None
    try:
        st = ctx.stage
        if st is not None and not (st.front and st.active) and st.unseen(True):  # nothing open there: they mean the laptop behind it
            stage = st
        for hwnd in pilot.own_windows():
            if user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), 0x11):  # not in screenshots
                mine.append(hwnd)
        if mine or stage:
            time.sleep(0.03)
        yield
    finally:
        if stage:
            stage.unseen(False)
        for hwnd in mine:
            user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), 0)


def screenshot(max_side: int = MAX_SIDE, quality: int = 85) -> tuple[bytes, dict]:
    """JPEG bytes of the primary screen, and its geometry in physical pixels."""
    import mss
    from PIL import Image

    with getattr(mss, "MSS", mss.mss)() as sct, _panel_hidden():
        mon = sct.monitors[1]
        raw = sct.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    geo = {"left": mon["left"], "top": mon["top"], "width": mon["width"], "height": mon["height"]}
    _last.update(geo)
    return buf.getvalue(), geo


CLICK_LOOK = 10  # seconds a model gets to find something to click, then the next one tries


# Measured 28 Dec 2026 on a drawn page: these pointed at the right thing, quickest first. Groq's Qwen
# pointed at the wrong place each time, so only Gemini ever decides where to click.
POINTERS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-3.1-flash-lite")


def _pointers() -> list[str] | None:
    order = getattr(ctx.gemini, "available", None)
    if order is None:
        return None
    known = [m for m in POINTERS if m in ctx.gemini.models]
    return [m for m in order(prefer=known, vision=True) if m.startswith("gemini")]


# Measured 29 Dec 2026 on a drawn editor window: 1.0 to 1.5 s, and as right as gemini-3-flash-preview (2.8 to 4.3 s).
LOOKERS = ("gemini-flash-lite-latest", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite")
_THINK = re.compile(r"\b(?:compare|better|best|worth|recommend|advice|should i|explain|why|summari[sz]e|solve|fix|wrong with|translate|review|improve)\b", re.I)


def _lookers(question: str) -> list[str] | None:
    """Quick models first to say what's there; the usual order when it takes some thought."""
    order = getattr(ctx.gemini, "available", None)
    if order is None or _THINK.search(question):
        return None
    return order(prefer=[m for m in LOOKERS if m in ctx.gemini.models], vision=True)


def _vision(prompt: str, image: bytes, json_mode: bool = False, models: list[str] | None = None) -> str:
    from google.genai import types

    if ctx.gemini is None:
        raise RuntimeError("Gemini isn't set up (no API key), so I can't see the screen.")
    cfg = types.GenerateContentConfig(response_mime_type="application/json", http_options=types.HttpOptions(
        timeout=CLICK_LOOK * 1000)) if json_mode else None
    parts = [types.Part.from_bytes(data=image, mime_type="image/jpeg"), prompt]
    resp = ctx.gemini.generate(parts, cfg, models) if models else ctx.gemini.generate(parts, cfg)
    return (resp.text or "").strip()


def take_screenshot() -> str:
    """Save a picture of the whole screen in the Screenshots folder. Only for "take a screenshot"; to see
    what's on the screen use look_at_screen."""
    from datetime import datetime

    from .files import known_folder

    folder = known_folder("screenshots") or known_folder("pictures")
    if folder is None:
        return "I couldn't find your Pictures folder."
    folder.mkdir(parents=True, exist_ok=True)
    import mss
    import mss.tools

    with getattr(mss, "MSS", mss.mss)() as sct:
        shot = sct.grab(sct.monitors[1])
        mss.tools.to_png(shot.rgb, shot.size, output=str(folder / f"Screenshot {datetime.now():%Y-%m-%d %H%M%S}.png"))
    return "Got it. It's in your Screenshots folder."


_LAPTOP = re.compile(r"\b(?:laptop|desktop|computer|taskbar|behind)\b", re.I)


def look_at_screen(question: str = "Describe what's on the screen.") -> str:
    """Take a screenshot and look at it. Use whenever the user mentions the screen, "this",
    "that", an error, a page or a game they're looking at, or wants advice on what's open.

    Args:
        question: What to find out, e.g. "what error is shown?", "summarise this article",
            "which of these laptops is the best deal?".
    """
    st = ctx.stage
    name, image = _asked_window(f"{question} {getattr(ctx, 'request', '') or ''}")
    if not image:
        image = st.picture() if st is not None and st.ready and st.front and st.active and not _LAPTOP.search(question) else b""
    if not image:
        image, _ = screenshot()
    prompt = (
        "This is a screenshot of " + (f"the {name} window on " if name else "") + "the laptop of the person you're talking to. Say \"you\", never \"the user\". "
        "If what they ask about isn't in the picture, say so; never fill it in. Your answer is read aloud: plain spoken English (or the language "
        "they ask you to translate to), one to three short sentences (more only if "
        "they ask you to explain or read something out), the most useful facts first, "
        "with exact names and numbers. No lists, headings or markdown. Question: " + question
    )
    return _vision(prompt, image, models=_lookers(question))


_PLAIN = {"home", "window", "windows", "screen", "laptop", "newtab", "untitled", "page", "file", "video", "search", "document", "vedant"}


def _asked_window(words: str) -> tuple[str, bytes]:
    """("Antigravity", a picture of it) when they ask about a program by name that isn't in front of them: behind others,
    minimised, or behind Vedant's screen. It stays where it is. ("", b"") = just look at the screen."""
    from rapidfuzz import fuzz

    from .. import winshot
    from .apps import _windows

    said = re.findall(r"[a-z0-9]+", words.lower().replace("-", ""))
    said = {"".join(said[i:i + n]) for n in (1, 2, 3) for i in range(len(said) - n + 1)}
    front = pilot.front_window()
    for w in _windows():
        parts = [p.strip() for p in re.split(r" [-–—|] ", w.title)]
        for part in dict.fromkeys(parts[::-1]):
            key = re.sub(r"[^a-z0-9]", "", part.lower())
            if not 4 <= len(key) <= 24 or key in _PLAIN or key not in said and not (len(key) >= 7 and any(len(s) >= 6 and fuzz.ratio(key, s) >= 88 for s in said)):
                continue
            if w._hWnd == front:
                return "", b""
            img = winshot.picture(w._hWnd)
            if img is None:
                pilot.bring_to_front(w._hWnd)  # it can't be seen from behind
                time.sleep(0.5)
                return part, screenshot()[0]
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            log.info("looked at the %s window without moving it", part)
            return part, buf.getvalue()
    return "", b""


def locate(target: str) -> dict:
    """Ask Gemini where an element is. Returns {found, x, y, label} in screen pixels."""
    models = _pointers()
    if models == []:
        return {"found": False, "label": "nothing right now, because the AI models that can see are resting"}
    image, geo = screenshot()
    prompt = (
        f'Find this on the screenshot: "{target}". Reply with JSON only: '
        '{"found": true, "point": [y, x], "label": "short name of the element"} where y and x '
        "are the centre of the element, normalised 0-1000 to the image height and width. "
        'If it is not visible reply {"found": false, "label": "what you see instead"}.'
    )
    data = parse_point(_vision(prompt, image, json_mode=True, models=models))
    if data.get("found"):
        y, x = data["point"]
        data["x"] = geo["left"] + round(x / 1000 * geo["width"])
        data["y"] = geo["top"] + round(y / 1000 * geo["height"])
    return data


def parse_point(text: str) -> dict:
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        data = json.loads(text)
    except ValueError:
        return {"found": False, "label": "couldn't read the vision answer"}
    if isinstance(data, list) and data:
        data = data[0]
    if not isinstance(data, dict):
        return {"found": False, "label": "couldn't read the vision answer"}
    pt = data.get("point")
    if data.get("found") and not (isinstance(pt, list) and len(pt) == 2):
        return {"found": False, "label": data.get("label", "no point given")}
    return data


def _aim() -> None:
    """Vedant's own screen is showing with no page open: they mean the laptop behind it, so step aside first."""
    st = ctx.stage
    if st is not None and st.ready and st.front and not st.active:
        from .web import step_aside

        step_aside()


def _click_in_page(st, target: str, double: bool) -> str:
    """Click something on a page in Vedant's own screen, without moving the user's mouse. "" = can't tell which."""
    found, hit = pilot._look(target, st.hwnd)
    if hit is None and len(found) >= 3 and ctx.gemini is not None:
        hit = pilot._ask_which(target, st.title(), found)
    if hit is None:
        return ""
    if any(p.search(t) for p in (FINAL_WORDS, RISKY_CLICK) for t in (target, hit.name)) and not ctx.ask_permission("input", f"Click {hit.name[:80]}?", ""):
        return "The user said no, so I didn't click."
    before = pilot.snapshot()
    ok = st.click(hit) and (not double or st.click(hit))
    if ok and hit.kind == "text box" and st.typing():
        return f"The keyboard is in {hit.name[:80]} now."
    return f"Clicked {hit.name[:80]}. {pilot.what_changed(before)}" if ok else ""


def click_on(target: str, button: str = "left", double_click: bool = False) -> str:
    """Click something on the screen by describing it. Finds it by itself, and says what it
    clicked and what changed, so there's no need to look at the screen before or after.
    For a video's fullscreen, pause, mute or captions use video_control instead.

    Args:
        target: What to click, e.g. "the blue Sign in button", "the search box",
            "the second YouTube video", "the X that closes the popup".
        button: left or right.
        double_click: Double-click (e.g. to open a desktop icon).
    """
    import pyautogui

    from . import video

    _aim()
    liked = video.like_button(target)  # a click can miss it under a full-screen video; this checks that it worked
    if liked:
        return liked
    st = ctx.stage
    if st is not None and st.ready and st.front and st.active and button == "left":
        done = _click_in_page(st, target, double_click)
        if done:
            return done
    spot = pilot.find(target) or locate(target)  # by name first: a screenshot takes much longer
    if not spot.get("found"):
        return f"I couldn't find {target} on the screen. I see: {spot.get('label', 'nothing like it')}."
    x, y = spot["x"], spot["y"]
    pyautogui.moveTo(x, y, duration=0.25)  # show the user where it will click
    label = spot.get("label") or target
    risky = any(p.search(t) for p in (FINAL_WORDS, RISKY_CLICK) for t in (target, label))
    if risky and not ctx.ask_permission("input", f"Click {label}?", f"Mouse is on it at ({x}, {y})."):
        return "The user said no, so I didn't click."
    before = pilot.snapshot()
    pyautogui.click(x, y, clicks=2 if double_click else 1, button=button)
    return f"Clicked {label}. {pilot.what_changed(before)}"


def type_text(text: str, press_enter: bool = False) -> str:
    """Type text into whatever has focus right now (click the box first if needed).

    Args:
        text: Exactly what to type. Any language and emoji work.
        press_enter: Press Enter afterwards (e.g. to send or search).
    """
    import pyautogui

    _aim()
    preview = text if len(text) <= 80 else text[:77] + "..."
    if not ctx.ask_permission("input", f"Type: {preview}?" + (" Then press Enter." if press_enter else ""), text):
        return "The user said no, so I didn't type anything."
    st = ctx.stage
    if st is not None and st.ready and st.front and st.active:
        if not st.typing():
            return "The keyboard isn't in a box on this page. Click the box first."
        st.insert(text)
    else:
        enter_text(text)
    if press_enter:
        pilot.bring_to_front(pilot.front_window())
        pyautogui.press("enter")
    return "Typed it" + (" and pressed Enter." if press_enter else ".")


def enter_text(text: str) -> None:
    """Put text where the keyboard is. Pasting handles every language, and what was copied before goes
    back afterwards. Copied pictures or files can't be put back, so then it types instead."""
    import pyautogui
    import pyperclip

    try:
        old = pyperclip.paste()
    except Exception:
        old = ""
    if not old and "\n" not in text and _something_copied():
        type_keys(text)
        return
    pyperclip.copy(text)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.3)
    if old:
        try:
            pyperclip.copy(old)
        except Exception:
            pass


def _something_copied() -> bool:
    import ctypes

    return ctypes.windll.user32.CountClipboardFormats() > 0


def key_events(text: str) -> list[tuple[int, int]]:
    """(character code, flags) for Windows, down and up for each. Emoji take two codes."""
    raw = text.encode("utf-16-le")
    codes = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
    return [(c, flags) for c in codes for flags in (0x0004, 0x0004 | 0x0002)]  # "this is a character", + key up


def type_keys(text: str) -> None:
    import ctypes
    from ctypes import wintypes

    class Key(ctypes.Structure):
        _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class Input(ctypes.Structure):
        # a mouse event is the biggest thing this can hold, and Windows checks the size
        _fields_ = [("type", wintypes.DWORD), ("key", Key), ("pad", ctypes.c_ubyte * 8)]

    for code, flags in key_events(text):
        event = Input(1, Key(0, code, flags, 0, 0))
        ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event))
        time.sleep(0.004)


KEY_NAMES = {"control": "ctrl", "windows": "win", "window": "win", "escape": "esc",
             "return": "enter", "del": "delete", "page down": "pagedown", "page up": "pageup",
             "spacebar": "space", "cmd": "win", "super": "win", "option": "alt"}


def normalise_keys(keys: str) -> list[str]:
    parts = [p.strip().lower() for p in keys.replace(" + ", "+").split("+") if p.strip()]
    return [KEY_NAMES.get(p, p) for p in parts]


def press_keys(keys: str, times: int = 1) -> str:
    """Press a key or a shortcut, e.g. "enter", "ctrl+t", "alt+tab", "win+d", "f5", "space". It goes
    to the window in front. To copy what's selected and paste it somewhere else: "ctrl+c", then
    switch_to_window (or open_app), then "ctrl+v".

    Args:
        keys: The key or keys joined with +.
        times: How many times to press it.
    """
    import pyautogui

    _aim()
    combo = normalise_keys(keys)
    bad = [k for k in combo if k not in pyautogui.KEYBOARD_KEYS]
    if bad:
        return f"Unknown key(s): {', '.join(bad)}."
    # Say where: a paste once nearly went to Google Drive instead of Claude.
    hwnd = pilot.front_window()
    where = "" if "win" in combo or combo == ["alt", "tab"] else pilot.place(hwnd) if hwnd else ""
    if not ctx.ask_permission("input", f"Press {'+'.join(combo)}" + (f" {times} times" if times > 1 else "")
                              + (f" in {where}?" if where else "?")):
        return "The user said no."
    if where and pilot.front_window() != hwnd:
        return (f"Another window came to the front while I asked, so I didn't press anything. It was meant for {where}: "
                "switch_to_window first, then try again.")
    if where and not pilot.bring_to_front(hwnd):  # Vedant's own panel had the keyboard
        time.sleep(0.3)
    copying = combo in (["ctrl", "c"], ["ctrl", "x"])
    before = _clipboard_count() if copying else 0
    for _ in range(max(1, min(times, 50))):
        pyautogui.hotkey(*combo)
        time.sleep(0.05)
    if copying:
        end = time.monotonic() + 1.0
        while _clipboard_count() == before:
            if time.monotonic() >= end:
                return (f"Pressed {'+'.join(combo)}, but nothing was copied. Maybe nothing is selected"
                        + (f" in {where}." if where else "."))
            time.sleep(0.05)
        return f"Copied it with {'+'.join(combo)}" + (f" from {where}." if where else ".")
    return f"Pressed {'+'.join(combo)}" + (f" {times} times" if times > 1 else "") + (f" in {where}." if where else ".")


def _clipboard_count() -> int:
    """Windows counts every change to the clipboard. It doesn't tell what was copied."""
    import ctypes

    return ctypes.windll.user32.GetClipboardSequenceNumber()


_watch = {"stop": None, "goal": ""}


def watch_screen(goal: str, check_every_seconds: int = 20, max_minutes: int = 15) -> str:
    """Keep an eye on the screen in the background and speak up when something happens,
    e.g. "the download finishes", "the match starts", "a new message arrives in Discord",
    "the render reaches 100%". Only one watch runs at a time.

    Args:
        goal: What to wait for, in plain words.
        check_every_seconds: How often to look, 10-120.
        max_minutes: Give up after this long, 1-60.
    """
    import threading

    if ctx.gemini is None:
        return "I need the Gemini key to watch the screen."
    if _watch["stop"] is not None:
        _watch["stop"].set()
    stop = threading.Event()
    _watch.update(stop=stop, goal=goal)
    every = max(10, min(int(check_every_seconds), 120))
    deadline = time.time() + max(1, min(int(max_minutes), 60)) * 60
    prompt = (f'Look at this screenshot. Has this happened yet: "{goal}"? Reply with JSON only: '
              '{"happened": true or false, "note": "one short sentence about what you see"}')

    def loop():
        while not stop.wait(every):
            if time.time() > deadline:
                ctx.announce(f"I stopped watching for {goal}; it didn't happen in time.")
                break
            try:
                image, _ = screenshot()
                data = json.loads(_vision(prompt, image, json_mode=True).strip("` \njson"))
            except Exception as e:
                log.warning("screen watch check failed: %s", e)
                continue
            if isinstance(data, dict) and data.get("happened"):
                ctx.announce(f"Heads up: {goal}. {data.get('note', '')}".strip())
                break
        if _watch["stop"] is stop:
            _watch.update(stop=None, goal="")

    threading.Thread(target=loop, daemon=True, name="screen-watch").start()
    return f"Watching the screen for: {goal} (every {every}s, up to {max_minutes} min)."


def stop_watching() -> str:
    """Stop watching the screen."""
    if _watch["stop"] is None:
        return "I wasn't watching anything."
    _watch["stop"].set()
    goal = _watch["goal"]
    _watch.update(stop=None, goal="")
    return f"Stopped watching for {goal}."


def scroll(direction: str = "down", amount: int = 5) -> str:
    """Scroll the window under the mouse. To get to something by name ("scroll to the contact part", "down to the
    calendar") use find_on_page instead: this doesn't look where it's going.

    Args:
        direction: up, down, left or right.
        amount: How far, 1-30 (5 is about half a page).
    """
    import pyautogui

    st = ctx.stage
    if st is not None and st.ready and st.front and st.active and direction.lower() in ("up", "down"):
        moved = st.scroll(direction.lower() == "down", max(0.2, min(int(amount), 30) * 0.12))
        return f"Scrolled {direction.lower()}." if moved else f"Nothing moved, so that's probably as far {direction.lower()} as it goes."
    _aim()
    before = pilot.snapshot()
    amount = max(1, min(int(amount), 30)) * 120  # Windows counts 120 per wheel notch
    d = direction.lower()
    if d in ("up", "down"):
        pyautogui.scroll(amount if d == "up" else -amount)
    elif d in ("left", "right"):
        from ..remote import _wheel

        _wheel(-amount if d == "left" else amount, horizontal=True)
    else:
        return "Direction must be up, down, left or right."
    end = time.monotonic() + 1.0
    while before[1]:  # no names to compare: can't tell
        time.sleep(0.15)
        if pilot.snapshot() != before:
            break
        if time.monotonic() >= end:
            return f"Nothing moved, so that's probably as far {d} as it goes."
    return f"Scrolled {d}."


def vedant_screen(action: str = "show") -> str:
    """Vedant's own full screen, where websites and videos open. The laptop's own windows stay as they are behind it.

    Args:
        action: "show", "hide" (go back to the laptop's own screen), "home" (put the page away, keep it open),
            or "laptop" (show live, inside Vedant's screen, what's on the laptop behind it).
    """
    st, a = ctx.stage, action.lower().strip()
    if st is None or st.broken or not st.wait_ready():
        return "My own screen can't run on this laptop, so I use your browser instead."
    if a == "hide":
        if not st.shown:
            return "It isn't showing."
        st.mirror(False)
        st.hide()
        return "Okay. Say \"show your screen\" when you want it back."
    if not st.show():
        return "I couldn't bring my screen up."
    if a == "laptop":
        st.mirror(True)
        return "This is your laptop, live."
    if a == "home":
        st.mirror(False)
        st.ask("tab", id=0)
        return "Your pages are still open."
    return "Here I am."
