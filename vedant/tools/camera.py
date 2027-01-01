"""Looking through the laptop's camera: "what am I holding?", "how does this look?".

One photo, only when the user asks. The camera's own light shows when it's on (about a second), the photo is
never saved, and it goes to the AI that answers the question. "camera": false in config.json turns it off.
"""
from __future__ import annotations

import io
import logging
import re

from ..context import ctx

log = logging.getLogger("vedant.camera")

WARM_UP = 12  # the first pictures are dark: the camera is still setting its brightness
_VIRTUAL = re.compile(r"\b(virtual|obs|snap|droidcam|ndi|screen)\b", re.I)


def cameras() -> list[str]:
    """The names of the cameras, real ones first. Listing them doesn't turn them on."""
    import av
    import av.logging

    before = av.logging.get_level()
    av.logging.set_level(av.logging.INFO)
    try:
        with av.logging.Capture() as lines:
            try:
                av.open("dummy", format="dshow", options={"list_devices": "true"})
            except Exception:
                pass  # it always "fails" after printing the list
    finally:
        av.logging.set_level(before)
    return pick_cameras("".join(text for _, _, text in lines))


def pick_cameras(listing: str) -> list[str]:
    names = re.findall(r'^\s*"([^"\n]+)"\s*\((?:video|none)', listing, re.M)
    return sorted(dict.fromkeys(names), key=lambda n: bool(_VIRTUAL.search(n)))


_known: list[str] = []  # listing the cameras takes a moment, and they rarely change


def _frame(name: str):
    import av

    frame = None
    with av.open(f"video={name}", format="dshow", timeout=8) as cam:
        for n, frame in enumerate(cam.decode(video=0)):
            if n >= WARM_UP:
                break
    return frame


def take_photo(max_side: int = 1024) -> bytes:
    """One JPEG from the camera, kept in memory only."""
    known = bool(_known)
    _known[:] = _known or cameras()
    if not _known:
        raise RuntimeError("I can't find a camera on this laptop")
    try:
        try:
            frame = _frame(_known[0])
        except Exception:
            was, _known[:] = _known[0], cameras() if known else []
            if not _known or _known[0] == was:
                raise
            frame = _frame(_known[0])  # another camera was plugged in, or that one was taken out
    except Exception as e:
        _known.clear()
        log.info("camera failed: %s", e)
        raise RuntimeError("I couldn't use the camera. Another app may have it, or it's blocked in "
                           "Windows Settings, under Privacy and Camera") from e
    if frame is None:
        raise RuntimeError("The camera gave me no picture")
    img = frame.to_image()
    img.thumbnail((max_side, max_side))
    out = io.BytesIO()
    img.convert("RGB").save(out, format="JPEG", quality=85)
    return out.getvalue()


def look_through_camera(question: str = "What do you see?") -> str:
    """Take one photo with the laptop's camera and answer a question about it. Use when the user shows
    something to the camera or asks about themselves or the room: "what am I holding", "read this label",
    "does this shirt go with it". Not for the screen: that's look_at_screen.

    Args:
        question: What they want to know, in their words.
    """
    from .screen import _vision

    if ctx.settings is not None and not ctx.settings.get("camera", True):
        return "The camera is switched off in my settings."
    try:
        photo = take_photo()
    except RuntimeError as e:
        return f"{e}."
    return _vision(
        "This photo was just taken by the laptop camera of the person you're talking to, because they asked you to "
        "look. Say \"you\", never \"the user\". Answer the "
        "question in one or two short spoken sentences, straight to the point. Describe what they show you; "
        "if you can't see it clearly, say so. Don't guess who anyone is. No lists or markdown. Question: " + question, photo)
