"""Every tool Vedant can use. Gemini reads each function's signature and docstring.

To add a tool: write a function with type hints and a docstring in one of these
modules, then add it to ALL_TOOLS below.
"""
from __future__ import annotations

import logging
import traceback

from . import (
    apps,
    briefing,
    browser,
    desktop,
    files,
    memory,
    projects,
    reminders,
    routines,
    screen,
    system,
    weather,
    web,
)

log = logging.getLogger("vedant.tools")

ALL_TOOLS = [
    # web
    web.open_website, web.search_web, weather.get_weather, projects.run_project,
    # doing things for the user: websites, other AIs, messages, desktop apps
    browser.browser_task, browser.ask_ai, browser.send_message, browser.open_vedant_browser,
    desktop.desktop_task,
    # apps, games, windows
    apps.open_app, apps.list_apps, apps.close_app, apps.list_open_windows, apps.switch_to_window,
    # files
    files.find_files, files.list_folder, files.open_path, files.delete_files,
    files.move_files, files.create_folder,
    # screen & input
    screen.look_at_screen, screen.click_on, screen.type_text, screen.press_keys, screen.scroll,
    screen.watch_screen, screen.stop_watching,
    # system
    system.connect_phone, system.power, system.quit_vedant, system.set_volume, system.media_control,
    system.set_brightness, system.system_status, system.run_command, system.read_clipboard,
    # reminders, routines, briefings & memory
    reminders.set_reminder, reminders.list_reminders, reminders.cancel_reminder,
    briefing.daily_briefing,
    routines.run_routine, routines.list_routines, routines.save_routine, routines.delete_routine,
    memory.remember, memory.forget, memory.recall_conversation,
]

TOOLS_BY_NAME = {f.__name__: f for f in ALL_TOOLS}


def run_tool(name: str, args: dict | None) -> str:
    fn = TOOLS_BY_NAME.get(name)
    if fn is None:
        return f"Error: there is no tool called {name}."
    try:
        result = fn(**(args or {}))
    except TypeError as e:
        return f"Error: bad arguments for {name}: {e}"
    except Exception as e:  # a tool failing must never crash Vedant
        log.error("tool %s failed:\n%s", name, traceback.format_exc())
        return f"Error: {name} failed: {e}"
    return result if isinstance(result, str) else str(result)
