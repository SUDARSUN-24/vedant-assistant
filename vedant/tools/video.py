"""Controls for the video on screen (YouTube, Netflix, Twitch, VLC) with their own keyboard keys.
"Make this fullscreen" took 29 seconds as a click on a screenshot; the F key takes a moment."""
from __future__ import annotations

import re
import time

from ..context import ctx
from . import pilot

_PLAYERS = [(re.compile(p, re.I), name) for p, name in (
    (r"\byoutube\b", "youtube"), (r"\bnetflix\b", "netflix"), (r"\btwitch\b", "twitch"),
    (r"\bvlc media player\b", "vlc"))]
_KEYS = {
    "fullscreen": {"*": "f"},
    "exit_fullscreen": {"*": "f"},
    "play": {"youtube": "k", "*": "space"},
    "pause": {"youtube": "k", "*": "space"},
    "mute": {"*": "m"},
    "unmute": {"*": "m"},
    "captions": {"youtube": "c", "vlc": "v"},
    "forward": {"youtube": "l", "netflix": "right", "twitch": "right", "vlc": "alt+right"},
    "back": {"youtube": "j", "netflix": "left", "twitch": "left", "vlc": "alt+left"},
    "next": {"youtube": "shift+n", "vlc": "n"},
}
# The button's own name, for when the keyboard is in the search box, and to see what's on now.
_BUTTON = {"fullscreen": "Full screen", "exit_fullscreen": "Exit full screen", "play": "Play", "pause": "Pause",
           "mute": "Mute", "unmute": "Unmute", "next": "Next"}
_DONE = {"fullscreen": "It's full screen now.", "exit_fullscreen": "Back to normal size.", "play": "Playing.",
         "pause": "Paused.", "mute": "Muted the video.", "unmute": "The video's sound is back.",
         "captions": "Switched the captions.", "forward": "Skipped ahead.", "back": "Went back a bit.",
         "next": "Next video."}
_OPPOSITE = {"play": "pause", "pause": "play", "mute": "unmute", "unmute": "mute"}


def _player() -> tuple[int, str] | None:
    """The video window: the one in front, else another open one."""
    from .apps import _windows

    front = pilot.front_window()
    for hwnd in [front] + [w._hWnd for w in _windows() if w._hWnd != front]:
        title = pilot.title_of(hwnd) if hwnd else ""
        for pattern, name in _PLAYERS:
            if pattern.search(title):
                return hwnd, name
    return None


def _shows(hwnd: int, button: str) -> bool | None:
    """Is there a button with this name? None if the window can't be read."""
    try:
        names = {pilot._key(c.name) for c in pilot.controls(hwnd, hidden_too=True)}
    except Exception:
        return None
    return pilot._key(button) in names if names else None


_LIKE = re.compile(r"(?:i )?likes? this (?:video|short)\b|like$", re.I)


def like_button(target: str) -> str:
    """For click_on("the Like button"): the answer from like(), or "" if they mean something else."""
    if not re.search(r"\b(?:like|thumbs? up)\b", target, re.I) or re.search(
            r"\b(?:dislike|comment|looks? like|song|post|picture|photo|reply|something like)\b", target, re.I):
        return ""
    hit = _player()
    return like() if hit and hit[1] == "youtube" and hit[0] == pilot.front_window() else ""


def like(on: bool = True) -> str:
    """Like the YouTube video (or take the like back), and look at the button to see that it worked. It once said
    "liked" twice when nothing had happened: in full screen the button is under the video."""
    hit = _player()
    if hit is None or hit[1] != "youtube":
        return "I can't find a YouTube video that's open."

    def button():
        hits = [c for c in pilot.everything(hit[0]) if c.kind in ("button", "checkbox") and _LIKE.match(c.name)]
        return next((c for c in hits if "this" in c.name.lower()), hits[0] if hits else None)

    pressed = lambda c: bool(re.search(r"\b(?:on|ticked|selected)\b", c.state)) and "not ticked" not in c.state
    try:
        end = time.monotonic() + 2.5  # a browser only lists the page a moment after it's first asked
        while (now := button()) is None and time.monotonic() < end:
            time.sleep(0.3)
        if now is None:
            return "I can't find the Like button on that page."
        if pressed(now) == on:
            return "You've already liked it." if on else "It isn't liked."
        pilot.use(now)
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            time.sleep(0.25)
            now = button()
            if now is not None and pressed(now) == on:
                return "Liked it." if on else "Took the like back."
    except Exception as e:
        return f"I couldn't get to the Like button: {str(e)[:80]}."
    return ("I pressed Like, but it didn't turn on, so the video isn't liked. YouTube may want you to sign in first."
            if on else "I pressed it, but the like is still there.")


def _on_own_screen(st, tid: int, act: str) -> str:
    if act in ("fullscreen", "exit_fullscreen"):
        st.show()
        if st.active != tid:
            st.ask("tab", id=tid)
    got = st.player(act, tid)
    if got == "already":
        return {"play": "It's already playing.", "pause": "It's already paused.", "mute": "It's already muted.", "unmute": "The sound is already on.",
                "fullscreen": "It's already full screen.", "exit_fullscreen": "It isn't full screen."}.get(act, "It already is.")
    return _DONE[act] if got == "ok" else "That page doesn't let me do that."


def video_control(action: str) -> str:
    """Control the video that's playing on YouTube, Netflix, Twitch or VLC. Use this instead of click_on.

    Args:
        action: fullscreen, exit_fullscreen, play, pause, mute, unmute, captions, forward, back, next, like or unlike.
    """
    import pyautogui

    act = re.sub(r"[\s-]+", "_", action.strip().lower())
    if act in ("like", "unlike", "remove_like"):
        return like(act == "like")
    act = {"full_screen": "fullscreen", "exit_full_screen": "exit_fullscreen", "subtitles": "captions",
           "resume": "play", "skip": "next", "rewind": "back"}.get(act, act)
    if act not in _KEYS:
        return "Action must be one of: " + ", ".join([*_KEYS, "like", "unlike"]) + "."
    st = ctx.stage
    tid = st.video_tab() if st is not None and st.ready else 0
    if tid:
        return _on_own_screen(st, tid, act)
    hit = _player()
    if hit is None:
        return "I can't find a YouTube, Netflix, Twitch or VLC window with a video."
    hwnd, player = hit
    key = _KEYS[act].get(player, _KEYS[act].get("*"))
    if key is None:
        return f"I don't know a key for {act} on {player}."
    big = act in ("fullscreen", "exit_fullscreen")
    if big and pilot.is_fullscreen(hwnd) == (act == "fullscreen"):  # F switches, so don't undo it
        return "It's already full screen." if act == "fullscreen" else "It isn't full screen."
    # The same key plays and pauses. YouTube's button is named after what it would do.
    if player == "youtube" and act in _OPPOSITE and _shows(hwnd, _BUTTON[act]) is False \
            and _shows(hwnd, _BUTTON[_OPPOSITE[act]]):
        return {"play": "It's already playing.", "pause": "It's already paused.", "mute": "It's already muted.",
                "unmute": "The sound is already on."}[act]
    if not pilot.bring_to_front(hwnd):
        time.sleep(0.3)
    if pilot.front_window() != hwnd:
        return "I couldn't get to the video window, so I didn't press anything."
    if pilot.typing_in_box():  # the key would only type a letter there
        spot = pilot.find(_BUTTON[act]) if act in _BUTTON else None
        if not spot:
            return "The keyboard is in a text box, so I didn't press anything. Click the video once and ask again."
        pyautogui.click(spot["x"], spot["y"])
    else:
        pyautogui.hotkey(*key.split("+"))
    if big:
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            if pilot.is_fullscreen(hwnd) == (act == "fullscreen"):
                return _DONE[act]
            time.sleep(0.1)
        return f"I pressed {key.upper()}, but the video didn't change size."
    return _DONE[act]


_VIDEO = r"(?:(?:this|the|that|my) )?(?:video|movie|show|clip|youtube)"
_ON = r"(?: (?:in|on) (?:youtube|netflix|twitch|vlc|chrome))?"
PHRASES = [(re.compile(p), act) for p, act in (
    (rf"(?:exit|leave|close|stop|end|get out of|turn off|no)(?: the)? full ?screen(?: mode)?{_ON}", "exit_fullscreen"),
    (rf"(?:(?:make|put|turn|set|go|play|watch|open|show|get|do) )?(?:{_VIDEO} |it |this |that )?(?:to |in |into |on )?"
     rf"(?:a |the )?full ?screen(?: mode)?(?: {_VIDEO}| it| this)?{_ON}", "fullscreen"),
    (rf"(?:also )?(?:like|thumbs up|give a (?:like|thumbs up) to|give) (?:{_VIDEO}|it)(?: a (?:like|thumbs up))?{_ON}", "like"),
    (rf"(?:unlike|take back the like (?:on|from)) (?:{_VIDEO}|it){_ON}", "unlike"),
    (rf"(?:pause|stop) {_VIDEO}{_ON}", "pause"),
    (rf"(?:play|resume|continue|unpause) (?:(?:this|the|that) )?(?:video|movie|clip){_ON}", "play"),
    (rf"mute {_VIDEO}{_ON}", "mute"),
    (rf"unmute {_VIDEO}{_ON}", "unmute"),
    (r"(?:turn (?:on|off) |show |hide )(?:the )?(?:captions|subtitles|cc)", "captions"),
    (r"(?:skip|go|jump) (?:forward|ahead)(?: a bit| (?:10|ten) seconds)?", "forward"),
    (r"(?:(?:skip|go|jump) back(?:ward)?(?: a bit| (?:10|ten) seconds)|rewind)", "back"),
    (r"(?:play |go to |skip to )?(?:the )?next video", "next"),
)]


# "Full screen" as it was heard: "Make this video flu screen."
_HEARD_FULL = re.compile(r"\b(?:flu|fool|foo|fall|fill|pull|pool|whole|full)[ -]?(?:screen|scream|skin|green)\b")


def handle(t: str) -> str | None:
    """An instant answer for "make this video fullscreen" and the like. None if it isn't one of
    those or no video is open."""
    t = _HEARD_FULL.sub("full screen", t)
    for pattern, act in PHRASES:
        if pattern.fullmatch(t):
            result = video_control(act)
            return None if result.startswith("I can't find") else result
    return None
