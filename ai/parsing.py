"""Split a model reply into speech and, if present, a structured action request.

The model is told to answer an action with a bare JSON object. Small models wrap it in a
code fence or add a sentence around it, so the parser looks for the first JSON object that
has an "action" key anywhere in the reply. What it finds is only a *request*: the action
registry still validates it, and the user may still have to confirm it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from actions.registry import ActionRequest

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_DECODER = json.JSONDecoder()


@dataclass(frozen=True)
class ParsedReply:
    text: str                     # what to show and speak when there is no action
    action: ActionRequest | None  # what the model asked the app to do, unvalidated


def _find_action(text: str) -> tuple[dict, int, int] | None:
    """First JSON object in `text` with a string "action" key, with its start and end offsets."""
    start = text.find("{")
    while start != -1:
        try:
            value, end = _DECODER.raw_decode(text, start)
        except ValueError:
            pass
        else:
            if isinstance(value, dict) and isinstance(value.get("action"), str) and value["action"].strip():
                return value, start, end
        start = text.find("{", start + 1)
    return None


def parse_reply(reply: str) -> ParsedReply:
    text = _FENCE.sub(lambda m: m.group(1), reply).strip()
    found = _find_action(text)
    if found is None:
        return ParsedReply(text or reply.strip(), None)
    value, start, end = found
    args = value.get("args", {})
    request = ActionRequest(value["action"].strip(), args if args is not None else {})
    remainder = (text[:start] + " " + text[end:]).strip()
    return ParsedReply(remainder, request)
