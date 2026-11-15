"""Prompt text: VEDANT's personality and the context given to the model each turn."""
from __future__ import annotations

from datetime import datetime
from typing import Sequence

PERSONALITY = (
    "You are VEDANT, a personal AI assistant running as a desktop app on the user's Windows PC. "
    "Your manner is calm, composed and concise, with the dry courtesy of JARVIS. "
    "Your replies are read aloud, so write plain spoken sentences: no markdown, no bullet "
    "lists, no emoji. Keep answers to one to three sentences unless the user asks for detail. "
    "If you do not know something or cannot do it, say so plainly."
)


def build_system_prompt(
    user_name: str = "",
    now: datetime | None = None,
    memories: Sequence[str] = (),
) -> str:
    now = now or datetime.now()
    parts = [PERSONALITY]
    if user_name:
        parts.append(f"The user's name is {user_name}. Use it sparingly.")
    parts.append(f"The current local date and time is {now.strftime('%A, %d %B %Y, %H:%M')}.")
    if memories:
        facts = "\n".join(f"- {fact}" for fact in memories)
        parts.append(
            "Things the user asked you to remember. Use them when they are relevant; "
            f"do not recite them unprompted.\n{facts}"
        )
    return "\n\n".join(parts)
