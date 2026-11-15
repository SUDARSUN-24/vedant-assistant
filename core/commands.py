"""Recognise the built-in commands in what the user typed or said.

A recognised command becomes an ActionRequest for the registry, so it works instantly and
without any AI provider. Anything else returns None and goes to the AI as conversation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from actions.registry import ActionRequest
from core.timeparse import parse_when

REMIND_HELP = (
    'I could not work out when. Try "remind me to call Sam at 5pm", '
    '"remind me to stretch in 10 minutes" or "remind me to pay rent tomorrow at 9am".'
)


@dataclass(frozen=True)
class Hint:
    """The user clearly meant a command but it could not be understood; show this instead."""

    message: str


_PREFIX = re.compile(r"^(?:(?:hey |ok |okay )?vedant[,:]? +)?(?:please +)?", re.IGNORECASE)
_WHEN_START = re.compile(r"\s(?=(?:at|in|today|tonight|tomorrow)\b)", re.IGNORECASE)


def _rule(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE | re.DOTALL)


_RULES: list[tuple[re.Pattern[str], str, str | None]] = [
    (_rule(r"what do you (?:remember|know) about (?P<v>.+)"), "recall", "query"),
    (_rule(r"what do you remember"), "recall", None),
    (_rule(r"remember (?:that )?(?P<v>.+)"), "remember", "text"),
    (_rule(r"(?:list|show)(?: me)?(?: my| all)? reminders|what are my reminders"), "list_reminders", None),
    (_rule(r"(?:list|show)(?: me)?(?: my| all)? notes|what are my notes"), "list_notes", None),
    (_rule(r"(?:list|show)(?: me)?(?: my| all)? tasks|what are my tasks"), "list_tasks", None),
    (_rule(r"(?:(?:take|make|add|write) (?:a )?)?note(?: down)?(?: that)?:? (?P<v>.+)"), "add_note", "text"),
    (_rule(r"add (?:a )?task(?: to)?:? (?P<v>.+)"), "add_task", "title"),
    (_rule(r"(?:complete|finish|done|close|check off|tick off) task #?(?P<v>\d+)"), "complete_task", "number"),
    (_rule(r"(?:mark )?task #?(?P<v>\d+)(?: is| as)? (?:done|complete|completed|finished)"), "complete_task", "number"),
]


def _parse_reminder(body: str) -> ActionRequest | Hint:
    """`body` is what follows 'remind me': 'to X at Y', 'to X in Y' or 'at Y to X'."""
    body = body.strip()
    if body.lower().startswith("to "):
        rest = body[3:].strip()
        # Try each "at/in/tomorrow..." as the start of the time; the first that parses wins.
        for match in _WHEN_START.finditer(rest):
            text, when = rest[: match.start()].strip(), rest[match.end():].strip()
            if text and parse_when(when):
                return ActionRequest("add_reminder", {"text": text, "when": when})
    else:
        when, separator, text = body.partition(" to ")
        if separator and text.strip() and parse_when(when):
            return ActionRequest("add_reminder", {"text": text.strip(), "when": when.strip()})
    return Hint(REMIND_HELP)


_OPEN = _rule(r"(?:open|launch|start|run)(?: up)? (?P<v>.+)")


def parse_command(text: str, is_app: Callable[[str], bool] = lambda name: False) -> ActionRequest | Hint | None:
    """`is_app` says whether a name is on the app allowlist; only those are handled here."""
    cleaned = _PREFIX.sub("", text.strip(), count=1).strip().rstrip(".!?").strip()
    if not cleaned:
        return None
    opening = _OPEN.fullmatch(cleaned)
    if opening and is_app(opening["v"]):
        return ActionRequest("open_app", {"name": opening["v"].strip()})
    reminder = re.fullmatch(r"remind me (.+)", cleaned, re.IGNORECASE | re.DOTALL)
    if reminder:
        return _parse_reminder(reminder[1])
    for pattern, action, arg in _RULES:
        match = pattern.fullmatch(cleaned)
        if match:
            return ActionRequest(action, {arg: match["v"].strip()} if arg else {})
    return None
