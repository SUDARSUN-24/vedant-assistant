"""In-session conversation history. Plain Python, no Qt, so it is easy to test."""
from __future__ import annotations

from ai.base import ASSISTANT, SYSTEM, USER, Message


class Conversation:
    """Keeps the last `max_turns` exchanges and builds the message list for a provider."""

    def __init__(self, max_turns: int = 12) -> None:
        self.max_turns = max(1, int(max_turns))
        self._turns: list[tuple[str, str]] = []  # (user text, assistant reply)

    def __len__(self) -> int:
        return len(self._turns)

    def build(self, system_prompt: str, user_text: str) -> list[Message]:
        """System prompt, then remembered turns oldest first, then the new user message."""
        messages = [Message(SYSTEM, system_prompt)] if system_prompt else []
        for asked, answered in self._turns:
            messages.append(Message(USER, asked))
            messages.append(Message(ASSISTANT, answered))
        messages.append(Message(USER, user_text))
        return messages

    def record(self, user_text: str, reply: str) -> None:
        """Store a completed exchange. Whole turns are dropped, so history always starts with the user."""
        self._turns.append((user_text, reply))
        del self._turns[: -self.max_turns]

    def clear(self) -> None:
        self._turns.clear()
