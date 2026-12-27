"""Daily briefing: one concise spoken update with date/time, weather (if online),
laptop battery, upcoming reminders, proactive upcoming events, and where you left off."""
from __future__ import annotations

import logging
import re
from datetime import datetime

from ..context import ctx
from ..memory_store import DEFAULT_STORE
from . import memory, reminders, weather

log = logging.getLogger("vedant.briefing")


def _detect_user_name() -> str:
    if ctx.settings and ctx.settings.get("user_name"):
        return str(ctx.settings["user_name"]).strip()
    for note in memory.load_notes():
        m = re.match(r"User's name is (.+)", note, re.I)
        if m:
            return m.group(1).strip()
    return ""


def _detect_city(city: str = "") -> str:
    if city.strip():
        return city.strip()
    if ctx.settings and ctx.settings.get("city"):
        return str(ctx.settings["city"]).strip()
    for note in memory.load_notes():
        m = re.match(r"Lives in (.+)", note, re.I)
        if m:
            return m.group(1).strip()
    return ""


def _greeting(hour: int, name: str) -> str:
    part = "Good morning" if hour < 12 else ("Good afternoon" if hour < 18 else "Good evening")
    return f"{part}, {name}" if name else part


def daily_briefing(city: str = "") -> str:
    """Give a concise daily briefing: greeting, date/time, weather (when online and city is
    known), laptop battery, pending reminders, upcoming events, and your latest topic.

    Args:
        city: Optional city for weather (defaults to config city or your remembered city).
    """
    now = datetime.now()
    name = _detect_user_name()
    parts: list[str] = [
        f"{_greeting(now.hour, name)}. It's {now:%A, %d %B} at {now:%I:%M %p}.".replace(" 0", " ")
    ]

    # Weather (best-effort, never blocks offline briefing)
    loc = _detect_city(city)
    if loc:
        try:
            report = weather.get_weather(loc, days=1)
            first = report.splitlines()[0]
            hit = re.search(r"^(.+?) now \(.+?\): (-?\d+)°C, feels like (-?\d+)°C, ([^,]+)", first)
            if hit:
                place, temp, _feels, sky = hit.groups()
                parts.append(f"In {place.split(',')[0]}, it's {temp} degrees and {sky}.")
        except Exception as e:
            log.debug("briefing weather skipped: %s", e)

    # Battery
    try:
        import psutil

        bat = psutil.sensors_battery()
        if bat is not None:
            state = "charging" if bat.power_plugged else "on battery"
            parts.append(f"Laptop battery is at {bat.percent:.0f}% and {state}.")
    except Exception:
        pass

    # Pending reminders
    try:
        items = reminders.STORE.pending()
        if items:
            shown = "; ".join(
                f"{r['message']} at {datetime.fromisoformat(r['due']):%a %H:%M}"
                for r in items[:3]
            )
            extra = f" (plus {len(items) - 3} more)" if len(items) > 3 else ""
            parts.append(f"Reminders: {shown}{extra}.")
        else:
            parts.append("No reminders set.")
    except Exception:
        pass

    # Upcoming auto-learned events (exams, meetings, flights, deadlines)
    try:
        events = DEFAULT_STORE.facts_by_category("event", limit=3)
        if events:
            parts.append("Upcoming on your radar: " + "; ".join(events) + ".")
    except Exception:
        pass

    return " ".join(parts)
