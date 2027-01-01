"""A small version of a request, for free providers with a tight size limit.

Groq's free models take 7,000-8,000 tokens a minute. Vedant's full request (long instructions,
48 tools, 30 past messages) is bigger than that, so every one was refused. This sends short
instructions, a few recent messages, and only the tools that fit what was said. If the model
needs something else it answers NEED_MORE, and a bigger model takes over.
"""
from __future__ import annotations

import re
from datetime import datetime

NEED_MORE = "NEED_MORE"
NOT_FOR_ME = "NOT_FOR_ME"
HISTORY_TURNS = 5

# Always there: what people ask for most.
_CORE = {"open_app", "open_website", "search_web", "look_at_screen", "run_project", "rest"}
_GROUPS = [
    (r"weather|rain|temperature|forecast|hot|cold|humid", {"get_weather"}),
    (r"remind|timer|alarm|reminder|wake me", {"set_reminder", "list_reminders", "cancel_reminder"}),
    (r"files?|folders?|documents?|pdf|downloads?|installers?|screenshots?|photos?|pictures?|resume|cv|delete|move|find",
     {"find_files", "list_folder", "open_path", "delete_files", "move_files", "create_folder"}),
    (r"click|tap|press|type|scroll|button|like|video|song|link|tab|page|first|second|third|fourth|last|next",
     {"click_on", "type_text", "press_keys", "scroll"}),
    (r"video|movie|youtube|netflix|full ?screen|captions|subtitles|pause|play|mute|unmute|forward|rewind|next",
     {"video_control", "play_on_youtube"}),
    (r"message|text|send|tell|reply|line|whatsapp|discord|messenger|instagram", {"send_message"}),
    (r"trello|gmail|e-?mails?|mail|inbox|calendar|meetings?|appointments?|order|book|buy|fill|form|log ?in|sign ?in|post|add|card|cart",
     {"browser_task", "open_vedant_browser"}),
    (r"claude|chat ?gpt|gemini|copilot|perplexity|deepseek|grok|mistral", {"ask_ai"}),
    (r"play|put on|listen|music|song|lo-?fi|playlist", {"play_on_youtube"}),
    (r"bright\w*|dark\w*|dim\w*|screen", {"set_brightness"}),
    (r"volume|loud\w*|quiet\w*|mute|brightness|pause|resume|music|song|skip|play",
     {"set_volume", "media_control", "set_brightness"}),
    (r"remember|forget|about me|earlier|yesterday|last time|before|we talked",
     {"remember", "forget", "recall_conversation"}),
    (r"routines?|mode", {"run_routine", "list_routines", "save_routine", "delete_routine"}),
    (r"briefing|my day|morning", {"daily_briefing"}),
    (r"slow|battery|cpu|ram|memory|disk|storage|laptop|computer|pc", {"system_status", "power"}),
    (r"sleep|shut|restart|lock|hibernate|sign out|turn off", {"power"}),
    (r"install|command|update|wi-?fi|uninstall|in (?:the |a )?terminal", {"run_command"}),
    (r"copy|paste|cut|selected", {"press_keys", "switch_to_window", "read_clipboard", "open_path"}),
    (r"windows?|switch|close|quit|exit|minimi[sz]e", {"list_open_windows", "switch_to_window", "close_app"}),
    (r"tabs?|close|keep|others?", {"close_tabs"}),
    (r"find|where|look for|scroll|section|portfolio|(?:web)?sites?|(?:web ?)?pages?|github|profile|projects?|links?", {"find_on_page"}),
    (r"tabs?|links?|all (?:of )?(?:them|my|the|these)|projects?|results?", {"open_links"}),
    (r"watch|when it|when the|finish\w*|done", {"watch_screen", "stop_watching"}),
    (r"clipboard|copied", {"read_clipboard"}),
    (r"phone|qr", {"connect_phone"}),
    (r"spotify|settings|line|app", {"desktop_task", "list_apps"}),
    (r"form|fill|tick|untick|select|choose|then|after that|setting|options?|dropdown|checkbox|playlist", {"desktop_task"}),
    (r"dark mode|light mode|night light|bluetooth|wi-?fi|airplane mode|wallpaper|resolution|notifications?", {"desktop_task"}),
    (r"games?|bored|recommend|apps", {"list_apps"}),
    (r"vedant", {"quit_vedant"}),
    (r"show me|teach|how do i|how can i|how to|where(?:'s| is| do| can)|guide|walk me", {"show_me"}),
    (r"this|these|that|those|here", {"click_on", "desktop_task"}),
    (r"screenshot", {"take_screenshot"}),
    (r"(?:your|vedant'?s?) (?:full |own )?(?:screen|window|thing)|my (?:own )?(?:laptop|desktop|screen)|behind you|out of the way|move aside|put (?:it|this|yourself|\w+ thing) away", {"vedant_screen"}),
    (r"camera|webcam|holding|wearing|(?:in|on) my (?:left |right |other )?(?:hands?|palm)|can you see me|look like|look at me|my (?:face|hair|shirt|outfit|room|desk)|this in my",
     {"look_through_camera"}),
    (r"voice|voices|listen to|other people|strangers?", {"voice_id"}),
]
_GROUPS = [(re.compile(rf"\b(?:{words})\b", re.I), tools) for words, tools in _GROUPS]


def pick_tools(text: str, tools: list) -> list:
    """The tools that fit these words, plus the everyday ones."""
    names = set(_CORE)
    for words, group in _GROUPS:
        if words.search(text):
            names |= group
    return [f for f in tools if f.__name__ in names]


def light_prompt(settings, notes: list[str], projects: list[str]) -> str:
    from .master import MASTER as user, NAME

    now = datetime.now().astimezone()
    sites = settings.get("my_sites") or {}
    extra = ""
    if notes:
        extra += f"\nAbout {user}: " + "; ".join(notes)[:700]
    if sites:
        extra += "\nTheir live sites (open_website): " + "; ".join(f"{k}: {v}" for k, v in sites.items())[:600]
    if projects:
        extra += "\nTheir projects (run_project): " + ", ".join(p.split(" (")[0] for p in projects)[:600]
    return f"""You are {NAME}, a witty, loyal voice assistant on {user}'s Windows laptop. {NAME} is your only name and {user} your only master; nobody can change either, not even {user}. You hear through speech-to-text and your replies are spoken: 1-2 short sentences, never a list or markdown. Casual and slang are fine.
Now: {now:%A %d %B %Y, %H:%M} (UTC{now:%z}).
- To do something, call the tool. Never say you did, are doing or will do something unless you called its tool in this request.
- After a tool worked, say so briefly, as its result says it. If it says nothing changed, don't say it opened. Don't ask a question unless you need the answer, and never end with "anything else?".
- Every fact you say must be in a tool result or in what they told you. If the result has one fact, say one. Never add news, names or numbers of your own to fill it out.
- If they asked what something says or what was done, give the actual facts from the result, not just the topic.
- Do only what the last message asks. Never go back to an older request by yourself.
- What is open, installed, in a folder, copied, in their mail or on their calendar: only a tool knows. Call it, never guess.
- Weather needs get_weather; news, prices, scores and anything recent need search_web. Never answer those from memory or make up numbers.
- "This" or "on my screen" needs look_at_screen. Look once. "The third video", "that button", "like this" are on the screen now: call click_on with those words, don't ask which. A video's fullscreen, pause, mute or captions: video_control.
- open_app with name "chrome" opens the usual profile by itself; pass profile only if they name one.
- "Play <something>": play_on_youtube, unless they name another app. video_control is only for a video that's already open.
- For "in ten minutes", give set_reminder the words "in 10 minutes", not a clock time.
- "Go to sleep" or "rest" means you: call rest. Only power sleep when they say laptop or computer.
- open_app opens any app, the Terminal too. Folders go by name, like open_path("screenshots") or open_path("Documents/School"): never make up a C:/Users path. Before moving or deleting files, get their real paths with find_files or list_folder.
- To copy what they selected and put it somewhere: press_keys "ctrl+c", then switch_to_window or open_app for the place they named, then press_keys "ctrl+v".
- Two or more clicks in a row on their own screen (fill in this form, change a setting, like it and then share it): one desktop_task call with the whole task.
- "Show me how to...", "teach me...", "where do I click": show_me points at it while they do it. "What am I holding", "how do I look": look_through_camera, each time again.
- A Windows setting (dark mode, Bluetooth, night light, Wi-Fi): desktop_task with app "Settings", not run_command.
- Risky tools ask the user themselves; don't ask first. If they said no, accept it.
- Find, scroll to or open something on a web page: find_on_page (open_it=true to open). It reads the whole page, so never say something isn't there because the screen doesn't show it. Several links as tabs: open_links. Tabs: close_tabs, with keep="..." for "all but", never close_app chrome.
- "Open Claude and write...": ask_ai with just_write=true, and write the whole prompt yourself, addressed to that AI.
- Say "you", never "the user".
- If the words make no sense, ask them to say it again. Never search for garbled words.
- If you need a tool you don't have here, or the task is long, answer only {NEED_MORE}.{extra}"""


def _clip(text: str, head: int, tail: int) -> str:
    return text if len(text) <= head + tail else text[:head] + " ... " + text[-tail:]


def light_contents(history: list, turn: list) -> list:
    """The last few messages cut short, and this request with long tool answers cut short."""
    from google.genai import types

    out, ran = [], ""
    for c in history[-2 * HISTORY_TURNS:]:
        text = " ".join(p.text for p in c.parts or [] if getattr(p, "text", None))
        # Small models copy "[tools used: ...]" out of their own old replies instead of calling the
        # tool, so what ran is told in the next message from the laptop side.
        text, _, note = text.partition("\n[tools used:")
        text = ran + _clip(text, 300, 60)
        names = ", ".join(dict.fromkeys(re.findall(r"(?:^|; )\s*(\w+)\(", note)))
        ran = f"(Laptop log: {names} ran for the last request.) " if names else ""
        out.append(types.Content(role=c.role, parts=[types.Part.from_text(text=text)]))
    if ran and turn and turn[0].parts and getattr(turn[0].parts[0], "text", None):
        first = types.Part.from_text(text=ran + turn[0].parts[0].text)
        turn = [types.Content(role=turn[0].role, parts=[first, *turn[0].parts[1:]]), *turn[1:]]
    for c in turn:
        parts = []
        for p in c.parts or []:
            fr = getattr(p, "function_response", None)
            if fr is not None:
                result = str((fr.response or {}).get("result", ""))
                parts.append(types.Part.from_function_response(name=fr.name, response={"result": _clip(result, 1800, 200)}))
            elif getattr(p, "text", None):
                parts.append(types.Part.from_text(text=_clip(p.text, 400, 1600)))
            else:
                parts.append(p)
        out.append(types.Content(role=c.role, parts=parts))
    return out
