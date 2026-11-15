"""The provider interface every AI backend implements."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Sequence

SYSTEM = "system"
USER = "user"
ASSISTANT = "assistant"


@dataclass(frozen=True)
class Message:
    role: str  # SYSTEM, USER or ASSISTANT
    content: str


class ProviderError(Exception):
    """A provider failure with a message that is safe and useful to show in the chat."""


class AIProvider(ABC):
    """A chat backend. `chat` blocks, so callers must run it off the UI thread."""

    name: str = "base"

    @abstractmethod
    def chat(self, messages: Sequence[Message]) -> str:
        """Return the assistant's reply to the conversation. Raise ProviderError on failure."""

    def describe(self) -> str:
        """Short label for the UI, e.g. 'ollama · llama3.2'."""
        return self.name

    def health(self) -> str | None:
        """Cheap readiness check. Return None when ready, else what the user should fix. May block."""
        return None
