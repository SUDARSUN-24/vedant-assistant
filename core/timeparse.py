"""Small natural-language time parser for reminders. No dependencies.

Understands:  in 10 minutes | in an hour | in half an hour | at 5pm | at 5:30 p.m. | at 17:30
              at noon | tomorrow at 9am | at 9 tomorrow | tonight at 8 | tomorrow
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

_UNITS = {
    "second": 1, "seconds": 1, "sec": 1, "secs": 1,
    "minute": 60, "minutes": 60, "min": 60, "mins": 60,
    "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600,
    "day": 86400, "days": 86400,
}
_WORD_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
    "forty five": 45, "sixty": 60, "ninety": 90,
}
_NUMBER = r"(\d+(?:\.\d+)?|" + "|".join(sorted(_WORD_NUMBERS, key=len, reverse=True)) + r")"
_RELATIVE = re.compile(rf"in {_NUMBER} ({'|'.join(_UNITS)})(?: and {_NUMBER} ({'|'.join(_UNITS)}))?")
_CLOCK = re.compile(r"(?:at )?(\d{1,2})(?:[:.](\d{2}))? ?(am|pm)?")
_DAY = r"(today|tonight|tomorrow(?: (?:morning|afternoon|evening|night))?)"
_DAY_FIRST = re.compile(rf"{_DAY}(?: (.+))?")
_DAY_LAST = re.compile(rf"(.+?) {_DAY}")
_DAY_DEFAULT_HOUR = {"morning": 9, "afternoon": 15, "evening": 19, "night": 21}


def _normalize(text: str) -> str:
    text = text.lower().strip().strip(".!?,")
    text = re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", text)  # "5 p.m." -> "5 pm"
    text = text.replace("o'clock", "").replace("half an hour", "30 minutes")
    text = re.sub(r"\b(noon|midday)\b", "12pm", text)
    text = re.sub(r"\bmidnight\b", "12am", text)
    return re.sub(r"\s+", " ", text).strip()


def _amount(token: str) -> float:
    return float(_WORD_NUMBERS[token]) if token in _WORD_NUMBERS else float(token)


def _clock(text: str) -> tuple[int, int, str | None] | None:
    """'at 5:30 pm' -> (17, 30, 'pm'); the third item is None when am/pm was not given."""
    match = _CLOCK.fullmatch(text)
    if not match:
        return None
    hour, minute, half = int(match[1]), int(match[2] or 0), match[3]
    if minute > 59 or hour > 23 or (half and not 1 <= hour <= 12):
        return None
    if half == "pm" and hour < 12:
        hour += 12
    elif half == "am" and hour == 12:
        hour = 0
    return hour, minute, half


def parse_when(text: str, now: datetime | None = None) -> datetime | None:
    """Turn a time phrase into a future datetime, or None if it is not understood."""
    now = (now or datetime.now()).replace(microsecond=0)
    text = _normalize(text)
    if not text:
        return None

    match = _RELATIVE.fullmatch(text)
    if match:
        seconds = _amount(match[1]) * _UNITS[match[2]]
        if match[3]:
            seconds += _amount(match[3]) * _UNITS[match[4]]
        return now + timedelta(seconds=seconds) if seconds > 0 else None

    day, rest = None, text
    match = _DAY_FIRST.fullmatch(text)
    if match:  # "tomorrow at 9am", "tonight"
        day, rest = match[1], match[2] or ""
    else:
        match = _DAY_LAST.fullmatch(text)
        if match:  # "at 9am tomorrow"
            rest, day = match[1], match[2]

    if day:
        base = now + timedelta(days=1) if day.startswith("tomorrow") else now
        if not rest:
            part = day.split(" ")[1] if " " in day else ("night" if day == "tonight" else None)
            if day == "today":
                return None  # "today" alone says nothing about when
            hour = _DAY_DEFAULT_HOUR.get(part or "morning", 9)
            when = base.replace(hour=hour, minute=0, second=0)
            return when if when > now else None
        clock = _clock(rest)
        if not clock:
            return None
        hour, minute, half = clock
        evening = day == "tonight" or day.endswith(("afternoon", "evening", "night"))
        if half is None and evening and hour < 12:
            hour += 12
        when = base.replace(hour=hour, minute=minute, second=0)
        if when <= now and day == "today" and half is None and hour < 12:
            when += timedelta(hours=12)  # "today at 5" said in the afternoon means 17:00
        return when if when > now else None

    clock = _clock(rest)
    if not clock:
        return None
    hour, minute, half = clock
    when = now.replace(hour=hour, minute=minute, second=0)
    if when > now:
        return when
    if half is None and hour < 12:  # "at 5" said in the afternoon means 17:00
        later = when + timedelta(hours=12)
        if later > now:
            return later
    return when + timedelta(days=1)


def describe_when(when: datetime, now: datetime | None = None) -> str:
    """'today at 17:30', 'tomorrow at 09:00' or 'Mon 23 Nov at 09:00'."""
    now = now or datetime.now()
    clock = when.strftime("%H:%M")
    if when.date() == now.date():
        return f"today at {clock}"
    if when.date() == (now + timedelta(days=1)).date():
        return f"tomorrow at {clock}"
    return f"{when.strftime('%a %d %b')} at {clock}"
