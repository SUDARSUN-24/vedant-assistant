"""The master's voice: "learn my voice", "do you know my voice". Listening to other people can't be switched on."""
from __future__ import annotations

from ..context import ctx
from ..master import MASTER


def voice_id(action: str = "status") -> str:
    """Learn the master's voice again, or say whether it's known. Vedant only ever listens to that one voice.

    Args:
        action: "learn" (they repeat a few short lines) or "status".
    """
    v, a = ctx.voiceid, action.strip().lower()
    if v is None or ctx.settings is None:
        return "Voice ID only works while Vedant is running with the microphone."
    if a == "learn" or (a == "on" and not v.knows_owner):
        return ctx.learn_voice() if ctx.learn_voice is not None else "I need the microphone to learn a voice."
    if a in ("off", "forget"):
        return f"I only listen to you, {MASTER}. That never changes."
    if not v.knows_owner:
        return f"I haven't learned your voice yet, {MASTER}. Say \"learn my voice\"."
    return f"I know your voice, {MASTER}, and I only listen to you."
