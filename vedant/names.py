"""Puts back the names speech-to-text can't know: "canteen flow" is CanteenFlow, "Suda Sun" is Sudarsun.

Only words that sound nearly the same are changed. After "open", "run" and the like a name is expected, so there
it may be a bit further off.
"""
from __future__ import annotations

import re
from functools import lru_cache

from rapidfuzz import fuzz

ANYWHERE, SHORT, EXPECTED = 86, 91, 74  # short names are nearly the same as other words: Claude, Claudia
_SOUNDS = ((r"ph", "f"), (r"ck|q", "k"), (r"c(?=[eiy])", "s"), (r"c", "k"), (r"x", "ks"), (r"z", "s"), (r"w", "v"), (r"([tdgbk])h", r"\1"),
           (r"[aeiouy]+", "a"), (r"(.)\1+", r"\1"))
_ASKS = re.compile(r"^(?:(?:please|now|ok|okay|and|then|so|can you|could you|just) )*(?:open|run|start|launch|show me|go to|switch to|close|check|deploy)"
                   r"(?: up)?(?: (?:the|my|our))* ", re.I)
_THEN = {"website", "site", "app", "project", "game", "page", "folder", "and", "in", "on", "again", "for", "now", "please", "repo", "tab", "window"}


@lru_cache(4096)
def sound(text: str) -> str:
    s = re.sub(r"[^a-z]", "", text.lower())
    for a, b in _SOUNDS:
        s = re.sub(a, b, s)
    return s


def alike(a: str, b: str) -> float:
    letters = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
    return 0.5 * fuzz.ratio(letters(a), letters(b)) + 0.5 * fuzz.ratio(sound(a), sound(b))


class Names:
    def __init__(self, words, plain=()):
        """words: how each name is really written. plain: other things that can be opened, which are right as they are."""
        self.words = [w for w in dict.fromkeys(words) if len(re.sub(r"\W", "", w)) >= 6 and w[:1].isupper()]
        self.fine = {re.sub(r"\W", "", w.lower()) for w in [*words, *plain]}

    def fix(self, text: str) -> str:
        """The same text with sound-alikes of the known names written properly."""
        words = [(m.start(), m.end(), m.group()) for m in re.finditer(r"[A-Za-z0-9]+(?:['’][a-z]+)?", text)]
        slot = _ASKS.match(text)
        first = next((i for i, w in enumerate(words) if slot and w[0] >= slot.end()), None)
        best: list[tuple[float, int, int, str]] = []
        for i in range(len(words)):
            for n in range(1, 5):
                if i + n > len(words):
                    break
                said = text[words[i][0]:words[i + n - 1][1]]
                flat = re.sub(r"\W", "", said.lower())
                expected = i == first and (i + n == len(words) or words[i + n][2].lower() in _THEN)
                for name in self.words:
                    if abs(len(name.split()) - n) > 2 or abs(len(flat) - len(re.sub(r"\W", "", name))) > 4:
                        continue
                    if flat != re.sub(r"\W", "", name.lower()) and flat in self.fine:
                        continue
                    score = alike(said, name)
                    if score >= (EXPECTED if expected else ANYWHERE if len(name) > 7 else SHORT):
                        best.append((score + n * 0.1, i, n, name))
        used: set[int] = set()
        for _, i, n, name in sorted(best, reverse=True):
            if used & set(range(i, i + n)):
                continue
            used |= set(range(i, i + n))
            words[i] = (words[i][0], words[i + n - 1][1], name)
            for k in range(i + 1, i + n):
                words[k] = (0, 0, "")
        out, at = "", 0
        for a, b, w in words:
            if b:
                out, at = out + text[at:a] + w, b
        return out + text[at:]
