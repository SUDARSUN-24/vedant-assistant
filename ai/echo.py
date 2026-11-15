"""Stub provider: echoes the user. Lets the app run with no AI backend at all."""
from __future__ import annotations

import time
from typing import Sequence

from ai.base import USER, AIProvider, Message


class EchoProvider(AIProvider):
    name = "echo"

    def __init__(self, delay: float = 0.6) -> None:
        self._delay = delay

    def chat(self, messages: Sequence[Message]) -> str:
        time.sleep(self._delay)  # long enough to see the "thinking" state
        last = next((m.content for m in reversed(messages) if m.role == USER), "")
        return f"You said: {last}"

    def describe(self) -> str:
        return "echo · stub"
