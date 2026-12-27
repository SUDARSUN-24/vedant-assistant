"""Custom routines / macros: run multiple actions (apps, sites, volume, brightness,
media, timers) in a single voice or chat command — 100% local, instant, zero AI quota."""
from __future__ import annotations

import logging
import re

from ..context import ctx
from . import apps, reminders, system, web

log = logging.getLogger("vedant.routines")


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", (name or "").lower())).strip()


def get_routines() -> dict[str, dict]:
    if not ctx.settings:
        return {}
    return dict(ctx.settings.get("routines") or {})


def match_routine(name: str) -> tuple[str | None, dict | None]:
    want = _norm(name)
    if not want:
        return None, None
    routines = get_routines()
    for k, v in routines.items():
        ck = _norm(k)
        if want == ck or want == ck.removesuffix(" mode") or (want + " mode") == ck:
            return k, v
    return None, None


def run_routine(name: str) -> str:
    """Run a saved routine / macro (like "coding mode", "study mode", "gaming mode",
    "chill mode") to launch apps, open sites, adjust volume/brightness, or start a timer
    all at once.

    Args:
        name: The routine name, e.g. "coding mode", "study mode", "gaming mode".
    """
    rname, steps = match_routine(name)
    if not rname or not isinstance(steps, dict):
        avail = ", ".join(get_routines()) or "none saved yet"
        return f"I don't have a routine called {name!r}. Available routines: {avail}."

    done: list[str] = []
    # Volume
    if steps.get("volume") is not None:
        try:
            system.set_volume(str(steps["volume"]))
            done.append(f"volume {steps['volume']}%")
        except Exception as e:
            log.warning("routine volume failed: %s", e)
    # Brightness
    if steps.get("brightness") is not None:
        try:
            system.set_brightness(int(steps["brightness"]))
            done.append(f"brightness {steps['brightness']}%")
        except Exception as e:
            log.warning("routine brightness failed: %s", e)
    # Apps (launch any that are installed)
    app_index = None
    for app_name in steps.get("apps") or []:
        try:
            if app_index is None:
                app_index = apps.INDEX.apps()
            found, _ = apps.match_app(str(app_name), app_index)
            if found is not None:
                found.launch()
                done.append(f"opened {found.name}")
        except Exception as e:
            log.warning("routine app %s failed: %s", app_name, e)
    # Sites (URL or my_sites key)
    my_sites = (ctx.settings.get("my_sites") if ctx.settings else None) or {}
    my_sites_low = {k.lower(): v for k, v in my_sites.items()}
    for site in steps.get("sites") or []:
        try:
            s = str(site).strip()
            target = my_sites_low.get(s.lower(), s)
            web.open_website(target)
            done.append(f"opened {s}")
        except Exception as e:
            log.warning("routine site %s failed: %s", site, e)
    # Media control
    if steps.get("media"):
        try:
            system.media_control(str(steps["media"]))
            done.append(f"media {steps['media']}")
        except Exception as e:
            log.warning("routine media failed: %s", e)
    # Optional Pomodoro / focus timer
    if steps.get("timer"):
        try:
            t = str(steps["timer"]).strip()
            when = t if t.lower().startswith("in ") else f"in {t}"
            res = reminders.set_reminder(f"{rname} timer finished", when)
            if "set for" in res:
                done.append(f"timer {t}")
        except Exception as e:
            log.warning("routine timer failed: %s", e)

    if not done:
        return f"Ran {rname}, though none of its apps or settings needed changing."
    return f"Activated {rname}: " + ", ".join(done) + "."


def list_routines() -> str:
    """List all saved routines / macros and what each one does."""
    routines = get_routines()
    if not routines:
        return "No routines saved yet."
    lines = []
    for name, steps in routines.items():
        if not isinstance(steps, dict):
            continue
        parts = []
        if steps.get("apps"):
            parts.append("apps: " + ", ".join(map(str, steps["apps"])))
        if steps.get("sites"):
            parts.append("sites: " + ", ".join(map(str, steps["sites"])))
        if steps.get("volume") is not None:
            parts.append(f"vol {steps['volume']}%")
        if steps.get("brightness") is not None:
            parts.append(f"brightness {steps['brightness']}%")
        if steps.get("timer"):
            parts.append(f"timer {steps['timer']}")
        lines.append(f"{name}: " + (", ".join(parts) or "empty"))
    return "\n".join(lines)


def save_routine(name: str, apps_to_open: list[str] | None = None,
                 sites_to_open: list[str] | None = None, volume: int = -1,
                 brightness: int = -1, timer: str = "") -> str:
    """Create or update a custom routine / macro (saved in config.json).

    Args:
        name: Routine name, e.g. "study mode", "workout mode".
        apps_to_open: Optional list of app names to launch, e.g. ["VS Code", "Spotify"].
        sites_to_open: Optional list of URLs or my_sites names to open.
        volume: Optional volume 0-100 (-1 to leave unchanged).
        brightness: Optional brightness 0-100 (-1 to leave unchanged).
        timer: Optional focus timer length, e.g. "25 minutes" (empty for none).
    """
    clean = name.strip()
    if not clean:
        return "Give the routine a name."
    steps: dict = {}
    if apps_to_open:
        steps["apps"] = [str(a).strip() for a in apps_to_open if str(a).strip()]
    if sites_to_open:
        steps["sites"] = [str(s).strip() for s in sites_to_open if str(s).strip()]
    if 0 <= int(volume) <= 100:
        steps["volume"] = int(volume)
    if 0 <= int(brightness) <= 100:
        steps["brightness"] = int(brightness)
    if timer.strip():
        steps["timer"] = timer.strip()
    if not steps:
        return "Give at least one action (apps, sites, volume, brightness, or timer)."
    routines = get_routines()
    routines[clean] = steps
    if ctx.settings is not None:
        ctx.settings.save_user_value("routines", routines)
    return f"Saved routine {clean!r}. Just say '{clean}' anytime to run it."


def delete_routine(name: str) -> str:
    """Remove a saved routine / macro.

    Args:
        name: The routine name to delete.
    """
    rname, _ = match_routine(name)
    if not rname:
        return f"No routine called {name!r}."
    routines = get_routines()
    routines.pop(rname, None)
    if ctx.settings is not None:
        ctx.settings.save_user_value("routines", routines)
    return f"Removed the {rname!r} routine."
