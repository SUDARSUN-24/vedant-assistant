"""Every tool Vedant can use. Gemini reads each function's signature and docstring.

To add a tool: write a function with type hints and a docstring in one of these
modules, then add it to ALL_TOOLS below.
"""
from __future__ import annotations

import inspect
import logging
import traceback

from . import (
    apps,
    briefing,
    browser,
    camera,
    desktop,
    files,
    memory,
    owner,
    page,
    projects,
    reminders,
    routines,
    screen,
    system,
    teach,
    video,
    weather,
    web,
)

log = logging.getLogger("vedant.tools")

ALL_TOOLS = [
    # web
    web.open_website, web.play_on_youtube, web.search_web, weather.get_weather, projects.run_project,
    # doing things for the user: websites, other AIs, messages, desktop apps
    browser.browser_task, browser.ask_ai, browser.send_message, browser.open_vedant_browser,
    desktop.desktop_task, teach.show_me,
    # the page and the tabs that are open
    page.find_on_page, page.open_links, page.close_tabs,
    # apps, games, windows
    apps.open_app, apps.list_apps, apps.close_app, apps.list_open_windows, apps.switch_to_window,
    # files
    files.find_files, files.list_folder, files.open_path, files.delete_files,
    files.move_files, files.create_folder,
    # screen & input
    screen.look_at_screen, screen.take_screenshot, screen.click_on, screen.type_text, screen.press_keys, screen.scroll,
    screen.vedant_screen, screen.watch_screen, screen.stop_watching, video.video_control, camera.look_through_camera,
    # system
    system.connect_phone, system.power, system.rest, system.quit_vedant, system.set_volume, system.media_control,
    system.set_brightness, system.system_status, system.run_command, system.read_clipboard,
    # reminders, routines, briefings & memory
    reminders.set_reminder, reminders.list_reminders, reminders.cancel_reminder,
    briefing.daily_briefing,
    routines.run_routine, routines.list_routines, routines.save_routine, routines.delete_routine,
    memory.remember, memory.forget, memory.recall_conversation, owner.voice_id,
]

TOOLS_BY_NAME = {f.__name__: f for f in ALL_TOOLS}


def _fit(fn, args: dict) -> dict:
    """Small slips in a call: look_at_screen(queries=[...]) has the right thing under the wrong name."""
    params = inspect.signature(fn).parameters
    strange = [k for k in args if k not in params]
    free = [p for p in params if p not in args]
    required = [p for p in free if params[p].default is inspect.Parameter.empty]
    for k in strange:
        if not isinstance(args[k], (str, list)):
            continue  # not a slip in the name: let it fail
        value = args.pop(k)
        goes = required.pop(0) if required else free[0] if len(strange) == 1 and not args and free else None
        if goes is not None and "str" not in str(params[goes].annotation):
            goes = None
        if goes is not None:
            args[goes] = value
            free.remove(goes)
    for k, v in args.items():
        if k in params and isinstance(v, list) and "list" not in str(params[k].annotation):
            args[k] = ", ".join(map(str, v))
    return args


def run_tool(name: str, args: dict | None) -> str:
    fn = TOOLS_BY_NAME.get(name)
    if fn is None:
        return f"Error: there is no tool called {name}."
    try:
        result = fn(**_fit(fn, dict(args or {})))
    except TypeError as e:
        return f"Error: bad arguments for {name}: {e}"
    except Exception as e:  # a tool failing must never crash Vedant
        log.error("tool %s failed:\n%s", name, traceback.format_exc())
        return f"Error: {name} failed: {e}"
    return result if isinstance(result, str) else str(result)
