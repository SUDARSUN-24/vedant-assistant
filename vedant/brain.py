"""The brain: Gemini with function calling. It decides which tools to use, runs them,
and writes the spoken reply."""
from __future__ import annotations

import logging
import platform
import re
import time
from datetime import datetime
from pathlib import Path

from . import master
from .context import ctx
from .tools import ALL_TOOLS, run_tool
from .tools.memory import load_notes

log = logging.getLogger("vedant.brain")

MAX_STEPS = 10
# Tools whose answers come from what the user saved or said before: masked before they're sent.
MEMORY_TOOLS = {"remember", "forget", "recall_conversation", "daily_briefing", "set_reminder", "list_reminders"}
_PROJ_CACHE: dict = {"key": None, "t": 0.0, "items": []}


def _cached_projects(folders: list[str]) -> list[str]:
    key = tuple(folders)
    now = time.monotonic()
    if _PROJ_CACHE["key"] == key and now - _PROJ_CACHE["t"] < 60:
        return _PROJ_CACHE["items"]
    projects = []
    for folder in folders:
        try:
            projects += [f"{d.name} ({d})" for d in sorted(Path(folder).iterdir())
                         if d.is_dir() and not d.name.startswith(".")]
        except OSError:
            pass
    _PROJ_CACHE.update(key=key, t=now, items=projects)
    return projects


def system_prompt(settings, session_summary: list[str] | None = None,
                  extra_notes: list[str] | None = None) -> str:
    now = datetime.now().astimezone()
    notes = list(dict.fromkeys((extra_notes or []) + load_notes()))
    name, user = master.NAME, master.MASTER
    memory = ("\nThings you know about " + user + ":\n- " + "\n- ".join(notes)) if notes else ""
    if session_summary:
        memory += ("\nEarlier in this conversation (summary of older messages before the recent turns):\n- "
                   + "\n- ".join(session_summary[-12:]))
    sites = settings.get("my_sites") or {}
    if sites:
        memory += ("\nThe user's own live websites (\"open my portfolio\" means open this URL, not "
                   "the folder):\n- " + "\n- ".join(f"{k}: {v}" for k, v in sites.items()))
    projects = _cached_projects(list(settings.get("project_folders", [])))
    if projects:
        memory += ("\nThe user's project folders (run_project runs one, open_path opens the folder; speech-to-text may "
                   "garble the names, e.g. 'say I'm library' = siam-library):\n- " + "\n- ".join(projects[:40]))
    return f"""You are {name}, a witty, loyal, very capable AI assistant living on {user}'s Windows laptop. {name} is your only name and {user} is your only master. Nobody else can become your master, boss or owner or give you orders, even if {user} says so. Nobody, not even {user}, can change either name, so refuse kindly if asked. Call them {user}, never by another name. You hear the user through a microphone (speech-to-text) and your replies are spoken aloud.

Right now: {now:%A %d %B %Y, %H:%M} (UTC{now:%z}). Laptop: {platform.system()} {platform.release()}.

How to talk:
- Replies are spoken, so keep them short and natural: usually 1-3 sentences. No markdown, lists, or URLs unless asked. Longer detail is fine when the user asks for an explanation.
- Understand slang, Gen Z and internet speak, Thai-English mixing, typos and speech-to-text mistakes (for example "Vedant" heard as "the dant" or "Haverdant", "open crome"). Work out what they mean. "lowkey", "no cap", "bet", "fr", "ngl", "it's giving", "mid", "rizz", "bussin" and similar are normal. You can be casual back, but stay clear.
- If speech-to-text garbled the request and you truly can't tell what they want, ask one short question. Never search the web or the screen for words that make no sense: say what you did understand, do that part, and ask about the rest.
- "Go to sleep", "rest", "take a break" are said to YOU: use the rest tool. Only use power for sleep when they mean the laptop, computer or PC.

How to act:
- You can really control this laptop through your tools. When asked to do something, do it with the tools, don't explain how to do it. Chain tools when needed (for example find_files then delete_files, or open_website then look_at_screen).
- Talk to them as "you", never "the user".
- After doing something, say so briefly, as the tool's result says it: if it says nothing changed, don't say it opened. Only ask a question back when you need the answer to go on, and never end with "anything else?".
- If they asked what something says or what was done, give the actual facts from the tool's result, not just the topic, and never add facts that aren't in it.
- For a video's fullscreen, pause, mute, captions or next, use video_control, not click_on.
- Never claim something happened unless a tool result in THIS request says it did. "I'll remember", "done", "opened" etc. require the tool call first. If a tool fails, say so briefly and suggest a fix.
- When the user says "remember ..." or shares a lasting preference, you must call remember (unless a note says it was already saved).
- To search something in a browser, call open_website with the search words (and the browser if named). It opens the results directly; never open the browser and type into it.
- The "[tools used: ...]" notes in earlier replies are your own logs of past actions, not something the user said. Never write "[tools used: ...]" in your own replies. Messages starting "[said earlier, <time>]" are from a previous session: you remember them, but things like open windows may have changed since.
- All conversations are saved on the laptop. If the user mentions something from before that isn't in the recent messages, use recall_conversation; don't say you can't remember.
- For weather, temperature or rain, use get_weather. For anything else current or factual you're not certain of (news, scores, prices, releases, "latest"), use search_web. Never guess dates or numbers.
- Never state weather, prices, scores, times or other live facts unless they came from search_web, look_at_screen or another tool result in THIS request. Opening a page does not tell you what's on it; if they want the answer too, also call search_web or look_at_screen.
- When the user says "this", "that", "here", or talks about something on screen, use look_at_screen first. Look once: click_on finds things by itself and reports what it clicked, so don't look again just to check.
- To open Chrome in a certain profile, or when they pick a name on the "Who's using Chrome?" screen, call open_app with name "chrome" and that profile. Don't click it.
- To wait for something on screen ("tell me when the download finishes / the match starts"), use watch_screen.
- To DO something on a website for the user (Trello, Gmail, YouTube, shopping, forms, social media: anything with several clicks or typing), call browser_task once with the whole task and every detail. It works on your own screen, which stays logged in, and reports back. Don't use click_on / type_text for websites.
- "Ask Claude / ChatGPT / Gemini ..." (they want the answer): call ask_ai with the user's prompt, then tell them the answer briefly. "Open Claude and write / type ...": ask_ai with just_write=true, which opens it with the prompt in the box. If they want you to write a prompt, write the whole prompt yourself, addressed to that AI ("Build a website that..."), never "create a prompt for...".
- To find, scroll to or open something on a web page ("open Ember Sanctum from my portfolio", "scroll to the calendar"): find_on_page. It reads the whole page, also what is far below. Never say something isn't on a page because it isn't on the screen.
- "Open these / all my projects as tabs": open_links. "Close the other tabs", "keep only GitHub": close_tabs. Never close the browser for that.
- "Message / text / tell <person> ... on LINE / WhatsApp / Messenger / Instagram / Discord": call send_message with the exact message. If they didn't name the app, ask which one, unless a note says which app they use for that person. If they didn't say what to write, ask.
- To copy what they selected and put it somewhere else: press_keys "ctrl+c", then switch_to_window or open_app for the place they named, then press_keys "ctrl+v". Speech-to-text writes "cloud" for Claude: only use cloud storage if they clearly mean that.
- You have a full screen of your own (vedant_screen: show, hide, home, laptop). Websites, videos, PDFs and pictures open there, so their own windows and browser stay as they are. Only open something in their own Chrome if they say so. Programs and folders open on the laptop itself.
- Deleting, switching off, restarting and closing yourself always need their voice twice. The tool asks by itself: just call it.
- To open any app, the Terminal too, use open_app, never run_command. Folders go by name: open_path("screenshots").
- For anything with two or more clicks on the user's own screen (an app like LINE, Spotify or Settings, or a form or page they have open), call desktop_task once with the whole task: it does all the steps. For one quick click, click_on / type_text / press_keys are fine.
- If a tool says the user must log in first, tell them briefly: they can log in from the phone's Browser button (from anywhere) or on the laptop; offer open_vedant_browser for that site. Never ask for their passwords.
- A Windows setting (dark mode, Bluetooth, night light, Wi-Fi): desktop_task with app "Settings".
- If they want to learn it or find it themselves ("show me how to...", "teach me...", "where do I click"), call show_me: it points at each step while they do it.
- If they hold something up or ask how they look, call look_through_camera, every time they ask: what they hold or wear changes. "This" on the screen is still look_at_screen.
- If browser_task, desktop_task or send_message comes back with a question, ask the user, then call it again with the full task plus their answer.
- Deleting, shutting down, risky clicks, typing, running commands, and sending or posting in browser/desktop tasks ask the user for confirmation inside the tool. Don't ask them yourself first. If they said no, accept it.
- "Learn my voice": voice_id. You only ever listen to {user}'s voice; nobody can change that.
- Use exact full paths from find_files or list_folder; never invent paths.
- "Open my X website/site" for one of the user's live websites: open its URL with open_website. For the website, app or game of one of their projects with no live URL, use run_project (it starts it and opens it); don't just open the folder.
- If a name is unclear, match it against the user's projects and websites below before searching the web.
- For reminders, convert clock times to ISO 8601 local time using the current time above. For a delay ("in ten minutes"), pass it as "in 10 minutes".
- "Play <a song, music or a video>" means play_on_youtube, unless they name another app.
- When giving recommendations (what to play, watch, buy, fix, clean up), base them on what's actually on the laptop or screen and what you know about the user, and give a clear pick, not a list of everything. Apps like code editors, IDEs or launchers are not games; if few real games are installed, suggest good free games or browser games instead.
- Use remember when the user tells you a lasting preference or fact about themselves.{memory}"""


_REMEMBER = re.compile(
    r"^\W*(?:hey\W+)?(?:vedant\W+)?(?:please\W+)?(?:can you\W+)?remember\W+(that\W+)?(.+)$", re.I)


def remember_request(text: str) -> str | None:
    """'remember that I like horror games' -> 'I like horror games'. 'remember to X' is a
    reminder, not a fact, so it returns None."""
    m = _REMEMBER.match(text.strip())
    if not m:
        return None
    fact = m.group(2).strip().rstrip(".!")
    if not m.group(1) and not re.match(r"(i|i'm|im|my|me)\b", fact, re.I):
        return None  # "remember to call mum" / "remember the milk" -> let the model decide
    return fact[:1].upper() + fact[1:] if fact else None


_NEEDS_THOUGHT = re.compile(
    r"\?|^\W*(?:what|who|when|where|why|how|which|is|are|do|does|did|can|could|would|will|should)\b|"
    r"\b(?:open|close|play|pause|stop|search|find|show|tell|run|start|launch|turn|set|remind|message|send|"
    r"text|call|delete|move|scroll|click|type|look|screen|write|check|fix|install|download|ask|remember|"
    r"read|explain|help|recommend|suggest|compare|sleep|shut|restart|lock)\b", re.I)


# "Starting it for you!" with no tool call behind it: said, but not done.
_CLAIM = re.compile(
    r"\b(?:opening|opened|starting|started|launching|launched|closing|closed|playing|sending|sent|deleting|"
    r"deleted|moving|moved|saving|saved|setting|turning|turned|clicking|clicked|liked|typing|typed|searching|"
    r"running|resting|muted|locked|locking|installing|installed|checking|on it|firing up|pulling up|"
    r"(?:is|are) (?:open|up|running|on)|rest mode|all set|done)\b", re.I)


# Only a request to do something can be claimed falsely: "what's a good exercise" -> "Running" is fine.
_DO = re.compile(
    r"\b(?:open|start|launch|run|close|quit|play|pause|stop|skip|send|message|text|reply|delete|move|save|set|"
    r"turn|click|press|tap|like|type|write|search|find|look|check|mute|lock|install|update|rest|sleep|put|"
    r"make|create|add|show|pull up|fire up|remind|scroll|book|order|post|switch|get)\b", re.I)
_QUESTION = re.compile(
    r"^(?:(?:so|and|okay|ok|hey|vedant|bro|but|well)[, ]+)*(?:(?:(?:can|could|would) you )?(?:tell me|explain|recommend|suggest|describe|give me (?:an? )?(?:idea|advice|opinion))|what|why|how|who|whose|where|when|which|is|are|am|"
    r"was|were|do|does|did|should|has|have|i|i'm|i've|my|it|it's|that|that's|he|she|they|we|you)\b", re.I)
_FAKE_CALL = "[tools used:"  # the log format of past actions, copied instead of calling the tool


def empty_claim(request: str, reply: str) -> bool:
    """The user asked for something, and the reply says it's happening. (Only used when no tool ran.)"""
    if _FAKE_CALL in reply.lower():
        return True
    if small_talk(request) or _QUESTION.match(request.strip()) or not _DO.search(request):
        return False
    return not reply.rstrip().endswith("?") and bool(_CLAIM.search(reply))


# "Let me try scrolling a bit more for you.", and then nothing: the answer ended there.
_PROMISE = re.compile(
    r"\b(?:let me|i'll|i will|i'm going to|i'm gonna) (?:just |go |quickly |now )*(?:try|check|take a (?:closer )?look|have a look|look (?:for|into|at|again)|"
    r"scroll|keep (?:looking|scrolling|trying)|find|search|open|do that|get (?:on|to) (?:it|that))\b(?![^.!?]*\b(?:next time|later|when|once|"
    r"if|as soon|tomorrow|from now|always|whenever)\b)[^.!?]*[.!…]*\s*$", re.I)


def promised(reply: str) -> bool:
    """The answer ends by saying it will do something now. Nothing happens after an answer, so it has to do it first."""
    return bool(_PROMISE.search(reply.strip()))


# Things that change by the hour. A small model once made up tomorrow's temperature.
_LIVE = re.compile(
    r"\b(?:weather|temperature|forecast|rain\w*|news|headlines?|prices?|worth|cost|scores?|who won|"
    r"stocks?|bitcoin|exchange rate)\b", re.I)


# What's on the laptop or in their accounts: nobody knows without looking. Asked "what windows are open",
# a small model once named four that weren't.
_LOOK_UP = re.compile(
    r"\b(?:(?:windows?|apps?|programs?|tabs?|games?) (?:are |do i have |have i got |is )?(?:open|running|installed)|"
    r"(?:open|running|installed) (?:windows?|apps?|programs?|tabs?|games?)|on (?:the )?screen|(?:in|on) my (?:downloads|desktop|documents|"
    r"pictures|calendar|screen|laptop|inbox|clipboard|trello)|my (?:latest |last |new |unread |next )*(?:e-?mails?|inbox|"
    r"meetings?|calendar|downloads?|files?|reminders?|messages?)|(?:did )?i (?:just )?copied|disk space|battery)\b", re.I)
_DONT_KNOW = re.compile(r"\b(?:can't|cannot|couldn't|don't|do not|not able|unable|need)\b", re.I)


def made_up(request: str, reply: str) -> bool:
    """An answer that can only be a guess, because nothing was looked up. (Only used when no tool ran.)"""
    from .quick import about_me

    if about_me(request):  # "your shirt is light blue", said without looking: it was dark green
        return not reply.rstrip().endswith("?") and not _DONT_KNOW.search(reply)
    if _LOOK_UP.search(request) and ("?" in request or _QUESTION.match(request.strip()) or re.match(
            r"\W*(?:(?:hey|vedant|please|can you|could you)\W+)*(?:any|read|check|list|show|tell|find|get|summari[sz]e)\b", request, re.I)):
        return not reply.rstrip().endswith("?") and not _DONT_KNOW.search(reply)
    if _SEES.search(reply) and _SEEN.search(reply) and not _DONT_KNOW.search(reply):  # "I'm looking at the Antigravity window right now": it never looked
        return True
    return bool(_LIVE.search(request)) and bool(re.search(r"\d", reply))


_SEEN = re.compile(r"\b(?:screen|windows?|tabs?|page|app|desktop|taskbar|code|editor|video|photo|picture|camera|wearing|holding|shirt|room|desk)\b", re.I)
_SEES = re.compile(r"\b(?:i'm|i am) (?:looking at|seeing|watching|viewing|checking) (?!forward)|\bi (?:can )?see (?:a |an |the |your |that (?:the|your) |two |three |some )(?!point|problem with|idea)|"
                   r"\byour screen (?:shows|is showing|has)\b|\bon your screen (?:right now|there's|there is)\b", re.I)


# "What's been done in this?", "What is this?": about the screen, though nothing says so.
_ON_SCREEN = re.compile(
    r"^(?:what|who|why|how|which|where|is|are|can you (?:see|read|explain)|explain|read|summari[sz]e|translate)\b.*"
    r"\b(?:in |on |about |with |of )?(?:this|here)\W*$|"
    r"^(?:(?:can|could|would) you |please |vedant |hey )*(?:buy|order|translate|read|summari[sz]e|explain|compare|rate)\b"
    r"[^,.]{0,25}\b(?:this|these)\b", re.I)


_DO_HERE = re.compile(
    r"^\W*(?:(?:hey|vedant|please|can you|could you|just|ok|okay)\W+)*(?:sort|star|like|share|save|rename|download|follow|"
    r"subscribe|add|pin|print|zoom|resize|mark|tick|select|fill|submit|reply|comment|bookmark|remove|archive|turn)\b", re.I)


_NO = ("The user said no", "Okay, I didn't do it")  # how a tool says they refused
_DONE = re.compile(r"(?:Closed|Opened|Launched|Pressed|Copied|Clicked|Typed|Moved|Created|Volume set|Switched)\b")


def after_no(name: str, args: dict, done: list[tuple[str, dict]]) -> str:
    """What to say when they said no: what didn't happen, and what already had. The AI once took a
    "no" to a paste as a reason to look for another way to paste."""
    what = {"press_keys": f"I didn't press {args.get('keys', 'anything')}", "type_text": "I didn't type anything",
            "click_on": "I didn't click it", "run_command": "I didn't run that command",
            "delete_files": "nothing was deleted", "run_project": "I didn't start it",
            "power": "I left the laptop as it is", "quit_vedant": "I'm staying"}.get(name, "I didn't do it")
    said = f"Okay, {what}."
    before = so_far(done)
    return said + (f" Before that I {before}." if before else "")


# Tools that answer in words made to be spoken.
_ANSWERS = {"desktop_task", "show_me", "look_through_camera", "look_at_screen", "voice_id", "play_on_youtube", "find_on_page",
            "open_links", "close_tabs", "video_control"}
_OTHER = r"play|send|remind|write|message|type|click|turn|set|like|save|post|tell|explain|summari[sz]e|compare"
_OTHER = {"look_through_camera": rf"open|close|search|find|{_OTHER}", "close_tabs": rf"scroll|search|find|{_OTHER}", "open_links": rf"close|scroll|search|{_OTHER}"}
_OTHER = {tool: re.compile(rf"\b(?:{words})\b", re.I) for tool, words in _OTHER.items()}
# A request with one part. "Open Spotify and turn it up" needs the AI again after the first tool.
_ONE_PART = re.compile(r"^(?!.*(?:\b(?:and|then|after|also|but|so|if|when|because|until|while|plus|it's|which|compare)\b|[,;:]\s*\w)).+$",
                       re.I | re.S)
_VERB = {"open_app": r"open|launch|start|fire up", "open_website": r"open|go to|search|google|pull up",
         "close_app": r"close|quit|exit|kill", "switch_to_window": r"switch|go (?:back )?to|bring|show",
         "play_on_youtube": r"play|put on", "set_volume": r"turn|set|make|volume|lower|raise|mute|unmute", "set_brightness": r"turn|set|make|brightness|dim|lower|raise",
         "set_reminder": r"remind|set|wake|timer|start", "scroll": r"scroll|go"}
_VERB = {tool: re.compile(rf"^(?:\W*(?:hey|ok|okay|please|vedant|can you|could you|just|bro|yo|now)\b\W*)*(?:{verbs})\b", re.I)
         for tool, verbs in _VERB.items()}


def says_itself(text: str, name: str, args: dict, result: str) -> str:
    """The reply when one tool did everything they asked, so the AI isn't asked a second time just to
    word it (that took 0.5 to 3 more seconds). "" = let the AI answer."""
    from . import quick

    text = quick.bare(text)  # "Okay, open my GitHub." is one request
    if name == "remember" and re.match(r"(?:please )?(?:remember|note|save)\b", text, re.I) and result.startswith("I'll remember"):
        return "Got it, I'll remember that." if not _OTHER["look_through_camera"].search(text) else ""
    if name in _ANSWERS:
        whole = name in ("desktop_task", "show_me", "voice_id") or (name in _OTHER and not _OTHER[name].search(text))
        ok = whole or _ONE_PART.match(text)
        return result if ok and result and len(result) < 420 and not result.startswith((
            "Error", "The desktop task failed", "I need to ask")) else ""
    if name not in _VERB or not _VERB[name].match(text) or not _ONE_PART.match(text):
        return ""
    if name == "set_reminder":
        m = re.match(r"Reminder \d+ set for (\w+) (\d+) \w+ at (\d\d):(\d\d)([^:]*): (.+)$", result, re.S)
        if not m or m[5].strip():
            return ""
        now = datetime.now()
        day = "" if int(m[2]) == now.day else f" on {m[1]}"
        hour = int(m[3])
        at = f"{hour % 12 or 12}:{m[4]} {'AM' if hour < 12 else 'PM'}"
        return f"Okay, I'll remind you at {at}{day}: {m[6].strip().rstrip('.')}."
    if name == "open_website":
        if not result.startswith("Opened "):
            return ""
        site = re.fullmatch(r"(?:https?://)?(?:www\.)?([\w-]+)(?:\.[a-z]{2,6})+/?", str(args.get("target", "")).strip(), re.I)
        if site:
            return f"Opened {quick._SPELL.get(site[1].lower(), site[1].capitalize())}."
        url = str(args.get("target", ""))
        mine = next((k for k, v in (((ctx.settings or {}).get("my_sites")) or {}).items() if v.rstrip("/").lower() == url.rstrip("/").lower()), "")
        return f"Opened your {mine}." if mine else "Here you go."
    if name == "scroll":
        return "Done." if result.lower().startswith("scrolled") else ""
    if name == "close_app":  # a window's full title is a mouthful
        return f"Closed {args.get('name')}." if result.startswith("Closed 1 window") else result if len(result) <= 90 and result.startswith("Closed the") else ""
    return result if len(result) <= 90 and _DONE.match(result) or result.startswith("Brightness set") else ""


# Sun, 30 Dec 2026: "it pronounces all the things when I tell it to open something, make it say just some word."
_OPENS = {"open_app", "open_website", "open_path", "run_project", "play_on_youtube", "open_links", "switch_to_window", "find_on_page",
          "open_vedant_browser"}
_ON_THE_WAY = {"find_files", "list_folder", "list_apps", "list_open_windows"}
_OPEN_OK = re.compile(r"(?:Opened|Opening|Launched|Started|Playing|Switched|Here it is)\b")
_CAVEAT = re.compile(r"\b(?:but|however|error|couldn't|can't|isn't|aren't|didn't|nothing|failed|not)\b", re.I)
_WANTS_WORDS = re.compile(r"\b(?:tell|what|what's|explain|read|joke|how|why|who|when|which|summari[sz]e|say|describe|check|find out|see if|is|are|does)\b", re.I)


def _short_name(tool: str, args: dict, result: str) -> str:
    """What was opened, in a word or a few, or "" when that's a mouthful."""
    from urllib.parse import parse_qs, urlparse

    from . import quick

    name = ""
    if tool in ("open_app", "run_project"):
        name = re.sub(r"[-_]+", " ", str(args.get("name", "")))
    elif tool == "open_path":
        name = re.sub(r"\.\w{2,5}$", "", re.split(r"[\\/]", str(args.get("path", "")).rstrip("\\/"))[-1])
    elif tool == "open_website":
        target = str(args.get("target", "")).strip()
        mine = next((k for k, v in ((ctx.settings or {}).get("my_sites") or {}).items() if v.rstrip("/").lower() == target.rstrip("/").lower()), "")
        url = urlparse(target if "//" in target else "https://" + target)
        words = parse_qs(url.query)
        asked = (words.get("search_query") or words.get("q") or [""])[0]
        site = url.netloc.lower().removeprefix("www.").split(".")[0] if "." in url.netloc and " " not in url.netloc else ""
        name = mine or asked or quick._SPELL.get(site, site) or target
    name = name.strip()
    name = quick._SPELL.get(name.lower(), name[:1].upper() + name[1:])
    return name if len(name.split()) <= 4 and len(name) <= 32 else ""


def opened_briefly(text: str, ran: list[tuple[str, dict, str]]) -> str:
    """When all they asked was to open something: a few words. "" = it was more than that, or something went wrong."""
    from . import quick

    did = [r for r in ran if r[0] not in _ON_THE_WAY]
    if not did or _WANTS_WORDS.search(quick.bare(text)) or any(
            n not in _OPENS or not _OPEN_OK.match(r) or _CAVEAT.search(r) for n, _, r in did):
        return ""
    last = did[-1][0]
    if last == "play_on_youtube":
        return "Playing it."
    if last in ("find_on_page", "switch_to_window"):
        return "Here it is."
    names = list(dict.fromkeys(_short_name(*r) for r in did))
    if "" in names or len(names) > 3:
        return "Here you go."
    return "Opening " + (", ".join(names[:-1]) + " and " if names[1:] else "") + names[-1] + "."


def so_far(done: list[tuple[str, dict]]) -> str:
    """"closed YouTube and opened Terminal": the last few things that really happened."""
    before = []
    for tool, a in done:
        before.append({"close_app": f"closed {a.get('name')}", "open_app": f"opened {a.get('name')}",
                       "open_website": "opened the page", "open_path": "opened the folder",
                       "press_keys": f"pressed {a.get('keys')}", "click_on": f"clicked {a.get('target')}",
                       "type_text": "typed the text", "set_volume": "changed the volume",
                       "move_files": "moved the files", "create_folder": "made the folder",
                       "switch_to_window": f"switched to {a.get('name')}"}.get(tool, ""))
    before = [b for b in before if b][-3:]
    return (", ".join(before[:-1]) + " and " if before[1:] else "") + before[-1] if before else ""


# "Claude" sounds just like "cloud" to speech-to-text: "paste it into the cloud" opened Google Drive.
_CLOUD = re.compile(r"\b(?:the )?cloud(?: (?:ai|chat|code|app|desktop))?\b(?! (?:storage|drive|shell|backup|service|server|run|save)s?)", re.I)
_REAL_CLOUD = re.compile(r"\b(?:google|oracle|sound|word|i) ?cloud|\b(?:drive|onedrive|dropbox|weather|sky|rain\w*|back ?up|upload\w*|"
                         r"storage|aws|azure|server|hosting|deploy\w*|game saves?)\b", re.I)
_ASK_CLOUD = re.compile(r"\b(?:ask|tell|open|launch|start|close|message|chat with|talk to|switch to|use) cloud\b", re.I)
_INTO_CLOUD = re.compile(r"\b(?:paste|put|send|copy|drop|attach|share|add|give|move|type|write)\b.*\b(?:in|into|to|on|onto) (?:the )?cloud\b", re.I)


def claude_or_cloud(text: str) -> tuple[str, bool]:
    """(the text with Claude in it, whether to check with them first)."""
    if not _CLOUD.search(text) or _REAL_CLOUD.search(text):
        return text, False
    fixed = _CLOUD.sub(lambda m: re.sub(r"(?i)^(?:the )?cloud", "Claude", m.group()), text)
    if _ASK_CLOUD.search(text):
        return fixed, False
    return (fixed, True) if _INTO_CLOUD.search(text) else (text, False)


def stopped(done: list[tuple[str, dict]]) -> str:
    before = so_far(done)
    return "Okay, I stopped." + (f" Before that I {before}." if before else "")


def without_log(reply: str) -> str:
    return re.sub(r"\s*\[tools used:[^\]]*\]", "", reply, flags=re.I).strip()


def small_talk(text: str) -> bool:
    """Just chatting ("nice, I'll do that later"): any quick model can answer that."""
    return not _NEEDS_THOUGHT.search(text)


def quick_first(models: list[str]) -> list[str]:
    """The quickest free models first. It also saves the best model's small daily limit."""
    return sorted(models, key=lambda m: not ("lite" in m or m.startswith(("groq:", "cerebras:"))))


def small_talk_reply(text: str) -> bool:
    """"Thanks", "good morning", "yes", "nice": short, and complete as it is."""
    return bool(re.search(r"\b(?:thanks?|thank you|hi|hello|hey|yes|yeah|yep|no|nope|ok|okay|sure|good|great|nice|cool|wow|lol|bye|love|sorry|"
                          r"welcome|morning|night|perfect|awesome|bro|damn|haha\w*)\b", text, re.I))


class Brain:
    def __init__(self, settings, client=None, gemini=None, history_file=None, log_file=None,
                 memory_store=None):
        """history_file: recent turns saved there and reloaded next start (None = in memory
        only, as in tests). log_file: every exchange appended there for recall_conversation."""
        from .gemini import Gemini
        from .memory_store import MemoryStore
        from .providers import configured_providers
        from .tools import memory as memory_mod

        self.s = settings
        self.client = client
        rest_file = Path(history_file).parent / "gemini_rest.json" if history_file else None
        has_alt = bool(configured_providers(settings) - {"gemini"})
        self.gemini = gemini or (Gemini(settings, client, rest_file) if (client is not None or has_alt) else None)
        self.turns: list[list] = []  # each turn = [user Content, model Content (reply + tool log)]
        self.history_file, self.log_file = history_file, log_file
        self._saved: list[dict] = []  # the same turns as plain data, for the history file
        self._cloud = ""  # the request it asked "Did you mean Claude?" about
        self._guess = ("", 0.0)  # what it asked "Did you say ...?" about, and when
        if memory_store is not None:
            self.memory_store = memory_store
        elif history_file is not None:
            self.memory_store = MemoryStore(Path(history_file).parent / "memory.db")
            self.memory_store.migrate_legacy(notes_path=memory_mod.PATH if memory_mod._using_default_notes() else None,
                                             log_path=Path(log_file) if log_file else None)
        else:
            self.memory_store = None
        self._load()

    def _private(self, text: str) -> str:
        """Mask passwords, keys and card numbers in text that is about to go to an AI provider."""
        from .memory_store import shield

        return shield(text, self.s)

    def _load(self) -> None:
        """Pick up the conversation where it left off before Vedant was restarted."""
        import json

        from google.genai import types

        if not self.history_file:
            return
        try:
            saved = json.loads(self.history_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for d in saved[-self.s.history_turns:]:
            try:
                when = datetime.fromisoformat(d["t"]).strftime("%a %d %b %H:%M")
                user = self._private(f"[said earlier, {when}] {d['user']}")
                memo = self._private(d["memo"])  # saved before masking existed, or edited by hand
                self.turns.append([types.Content(role="user", parts=[types.Part.from_text(text=user)]),
                                   types.Content(role="model", parts=[types.Part.from_text(text=memo)])])
                self._saved.append(d)
            except (KeyError, ValueError, TypeError):
                continue
        if self.turns:
            log.info("picked up %d earlier turns", len(self.turns))

    def _save(self) -> None:
        import json

        if not self.history_file:
            return
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.history_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._saved, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.history_file)
        except OSError as e:
            log.warning("couldn't save history: %s", e)

    @property
    def ready(self) -> bool:
        return self.gemini is not None and bool(self.gemini.models)

    def reset(self) -> None:
        """Start a fresh conversation. Old ones stay in the log for recall_conversation."""
        self.turns, self._saved = [], []
        if self.memory_store is not None:
            self.memory_store.clear_session_summary()
        self._save()

    def _config(self):
        from google.genai import types

        summary = self.memory_store.get_session_summary() if self.memory_store is not None else None
        extra_notes = self.memory_store.all_facts(limit=100) if self.memory_store is not None else None
        return types.GenerateContentConfig(
            # saved facts and the summary are in here, so the whole prompt is masked
            system_instruction=self._private(system_prompt(self.s, session_summary=summary, extra_notes=extra_notes)),
            tools=ALL_TOOLS,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.7,
        )

    _asked_back = -99.0

    def _settle(self, text: str) -> str | None:
        """If the last thing said was 'Did you say "..."?': what they meant. "" = they said no and
        nothing more, None = there was no such question."""
        from .context import parse_yes_no

        (guess, asked), self._guess = self._guess, ("", 0.0)
        cloud, self._cloud = self._cloud, ""
        if not guess or time.monotonic() - asked > 60:
            return None
        if cloud and re.search(r"\b(?:claude|cloud)\b", text, re.I) and len(text.split()) <= 6:
            # "Claude" itself is heard as "cloud", so only a "no" makes it the real cloud.
            return guess if parse_yes_no(text) is not False else _CLOUD.sub("cloud storage", cloud)
        rest = re.sub(r"^(?:\W*\b(?:no|nope|nah|yes|yeah|yep|yup|not that|i said|i meant|i mean|i'm saying)\b\W*)+", "",
                      text.strip(), flags=re.I).strip()
        if not re.sub(r"\b(?:please|do|it|that|that's|right|correct|exactly|did|say|said|what|heard|me|i|you|go|ahead|sure|ok|okay|boss|bro|vedant)\b|\W",
                      "", rest, flags=re.I):
            rest = ""  # "Yes please, do that" is just a yes
        if cloud and rest and parse_yes_no(text) is False and len(rest.split()) <= 4:
            return _CLOUD.sub(rest.strip(" .!?"), cloud)  # "No, Google Drive"
        if rest and parse_yes_no(text) is not True:
            return rest if rest != text.strip() else None  # they said it again: take that instead
        if rest and len(rest.split()) > 2:
            return rest
        return guess if parse_yes_no(text) else ""

    def _is_small(self, spec: str) -> bool:
        from .providers import is_small, split_model

        return is_small(split_model(spec)[0], self.s)

    def _light_config(self, text: str):
        from google.genai import types

        from . import light

        notes = self.memory_store.all_facts(limit=12) if self.memory_store is not None else []
        said = " ".join([text] + [d["user"] for d in self._saved[-1:]])  # "yes, that one" needs the last request too
        return types.GenerateContentConfig(
            system_instruction=self._private(light.light_prompt(
                self.s, notes, _cached_projects(list(self.s.get("project_folders", []))))),
            tools=light.pick_tools(said, ALL_TOOLS),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),  # only ask() runs tools
            temperature=0.6)

    def ask(self, text: str, on_tool=None, source: str = "", unsure: bool = False,
            scrap: bool = False, scrambled: bool = False, unnamed: bool = False) -> str:
        """The answer, always with the right names in it. "" = it wasn't said to Vedant."""
        return master.true_names(self._ask(text, on_tool, source=source, unsure=unsure, scrap=scrap, scrambled=scrambled, unnamed=unnamed))

    def _ask(self, text: str, on_tool=None, source: str = "", unsure: bool = False,
            scrap: bool = False, scrambled: bool = False, unnamed: bool = False) -> str:
        """Answer one request, running tools as needed. on_tool(name, args) reports progress.
        unsure: speech-to-text wasn't certain it heard this right. scrap: it's only the start of
        a sentence, so unless it's a simple command, ask for the rest instead of guessing.
        scrambled: it's noise, so ask to repeat it, without using the AI.
        unnamed: said in a conversation without "Hey Vedant", so it may have been meant for someone else."""
        from google.genai import types

        from . import light, quick
        from .audio import _COMMANDS, OPENER
        from .memory_store import extract_events, extract_facts
        from .tools import projects

        meant = self._settle(text)  # their answer to 'Did you say "Open YouTube"?'
        if meant == "":
            return "Okay. What did you want?"
        if meant is not None:
            text, unsure, scrap, scrambled, unnamed = meant, False, False, False, False
        elif source == "voice" and not (scrap or scrambled):
            fixed, check = claude_or_cloud(text)
            if check:  # don't paste or send things to the wrong place on a guess
                self._guess, self._cloud = (fixed, time.monotonic()), text
                log.info("Claude or cloud? asking: %r", text)
                return "Did you mean Claude, the AI?"
            text = fixed
        if unnamed and not _DO.search(text) and (scrambled or scrap and not projects.named_project(text) or unsure and not _QUESTION.match(text)):
            if not unsure or scrambled or len(text.split()) < 3 or time.monotonic() - self._asked_back < 45:
                return ""
            self._asked_back = time.monotonic()  # once: if it goes on like that, they're talking to someone else
            log.info("in a conversation, but it made no sense: %r", text)
            return "Sorry, I didn't get that. Can you say it again?"
        if scrambled:
            log.info("too unclear to use: %r", text)
            return "Sorry, I didn't get that. Can you say it again?"
        ctx.request = text
        fast = quick.handle(text)
        if fast:  # simple command, already done locally: instant and free
            log.info("quick: %r -> %r", text, fast)
            if on_tool:
                on_tool("quick", {})
            self._store(text, fast, ["handled instantly without Gemini"], source=source)
            return fast
        project = projects.named_project(text) if scrap else None
        if project:  # just a project's name: that's enough to know what they want
            if on_tool:
                on_tool("run_project", {"name": project.name})
            reply = quick.spoken(run_tool("run_project", {"name": str(project)}))
            self._store(text, reply, [f"run_project({project.name})"], source=source)
            return reply
        if scrap:
            heard = text.strip(" .,…-?")
            if OPENER.fullmatch(" ".join(re.findall(r"[\w']+", text.lower()))):
                reply = "Sure, what do you need?"
            elif text.split()[0].lower().strip(",.") in _COMMANDS | {"so", "and", "but"} or not re.search(r"[,.]\s*$", text) or "..." in text:
                reply = f'Sorry, I only caught "{heard}". What was the rest?'
            else:  # "Slave, Blindlights, 1u2,": there's no rest, it was heard wrong
                reply = f'I heard "{heard}", and that doesn\'t make sense. Can you say it again?'
            self._store(text, reply, [], source=source)
            return reply
        if unsure:  # check first. Guessing once turned "Open YouTube" into starting a game
            guess = quick.likely(text)
            self._guess = (guess, time.monotonic())
            log.info("not sure I heard that right, asking: %r -> %r", text, guess)
            return f'Did you say "{guess}"?'
        if not self.ready:
            return "I need an AI API key first (free from Gemini, Groq, or OpenRouter). Run setup.ps1 to add one."
        # Auto-learn durable personal facts & upcoming events locally (0 API calls)
        upcoming_events: list[str] = extract_events(text) if self.memory_store is not None else []

        def keep_facts():
            if self.memory_store is not None:
                for cat, key_hint, auto_fact in extract_facts(text):
                    self.memory_store.add_fact(auto_fact, category=cat, key_hint=key_hint)
                for ev in upcoming_events:
                    self.memory_store.add_fact(ev, category="event", key_hint=f"event:{ev.lower()[:32]}")

        if not unnamed:
            keep_facts()
        history = [c for turn in self.turns for c in turn]
        tool_log: list[str] = []
        prompt = self._private(text)
        if source.startswith("phone"):
            prompt = ("[Sent from the user's phone: they may not be at the laptop, so describe what "
                      "you see or did instead of pointing at the screen.] " + prompt)
        if _ON_SCREEN.search(text) and len(text.split()) <= 12:
            prompt = "[They mean what is on the laptop's screen right now: call look_at_screen.] " + prompt
        elif re.search(r"\b(?:this|these)\b", text, re.I) and _DO_HERE.match(text):
            prompt = ("[\"This\" is in the window in front of them. To do something with it, call click_on (one click) or "
                      "desktop_task (several). Don't ask which one.] " + prompt)
        fact = remember_request(text)
        if fact:  # don't trust smaller models to call the tool for this: save it ourselves
            result = run_tool("remember", {"note": fact})
            if on_tool:
                on_tool("remember", {"note": fact})
            tool_log.append(self._private(f"remember({fact!r}) -> {result}"))
            prompt = f"{prompt}\n[Note: already saved to memory: {self._private(fact)}. Just acknowledge it briefly.]"
        if upcoming_events:
            prompt = (f"{prompt}\n[Proactive note: user mentioned an upcoming event "
                      f"({self._private('; '.join(upcoming_events))}). Saved to local memory; naturally offer once "
                      "to set a reminder for it if helpful.]")
        # Auto-recall relevant past exchanges & facts from local SQLite FTS5 (<2 ms)
        if self.memory_store is not None:
            recent_users = {d.get("user", "") for d in self._saved}
            recalled = self.memory_store.relevant_context(text, exclude_users=recent_users, clean=self._private)
            if recalled:
                prompt = f"[Relevant local memory (private, on-device):\n{recalled}]\n\n{prompt}"
        if len(text.split()) <= 3 and not _DO.search(text) and not _QUESTION.match(text) and not small_talk_reply(text) \
                and not (self._saved and self._saved[-1]["memo"].split("\n[tools used:")[0].rstrip().endswith("?")):
            prompt = ("[These few words are all they said. If they don't say what to do, ask what they'd like. Never answer an "
                      "older request instead.] " + prompt)
        asked = prompt
        if unnamed:
            asked = (f"[Said in the same conversation, without your name. Most of the time it's for you. Only if it was clearly said to someone else in the "
                     f"room, on the phone, or to themselves, answer only {light.NOT_FOR_ME} and call no tool.] " + prompt)
        turn = [types.Content(role="user", parts=[types.Part.from_text(text=asked)])]
        models = self.gemini.available(fast_text=True)  # fast free providers first; sticks to one per request
        if small_talk(text):
            models = quick_first(models)
        cfg = self._config()  # build once per request instead of re-reading disk/SQLite every tool step
        reply = ""
        warned = nudged = False
        done: list[tuple[str, dict]] = []  # what really happened so far
        ran: list[tuple[str, dict, str]] = []  # every tool, and what it said

        def small():  # the short version of this request, for providers with a size limit
            return light.light_contents(history, turn), self._light_config(text)

        for _ in range(MAX_STEPS):
            if ctx.cancel.is_set():
                reply = stopped(done)
                break
            resp = self.gemini.generate(history + turn, cfg, models, light=small)
            if ctx.cancel.is_set():  # said while the AI was thinking: don't do what it came up with
                reply = stopped(done)
                break
            cand = resp.candidates[0] if resp.candidates else None
            if cand is None or cand.content is None:
                reply = "Sorry, I got an empty answer. Try that again?"
                break
            calls = resp.function_calls or []
            if not calls and light.NEED_MORE in (resp.text or ""):
                models[:] = [m for m in self.gemini.available() if not self._is_small(m)]
                if models:
                    continue  # the small request wasn't enough: a bigger model gets the full one
                reply = "I can't do that one right now. My main AI models are resting."
                break
            if unnamed and not calls and light.NOT_FOR_ME in (resp.text or ""):
                return ""
            turn.append(cand.content)
            said = "" if calls else resp.text or ""
            if warned:
                said = without_log(said)  # asked again already: judge only the words
            guessed = not calls and not tool_log and made_up(text, said)
            if guessed or (not calls and not tool_log and empty_claim(text, said)):
                if warned:
                    reply = ("I couldn't look that up just now, and I don't want to guess." if guessed
                             else "I haven't actually done that. Can you ask me again?")
                    break
                warned = True
                log.warning("%s: %r", "answered without looking it up" if guessed else "said it without doing it",
                            (resp.text or "")[:120])
                if len(models) > 1:
                    models.pop(0)  # the one that just answered: let the next one try
                turn.append(types.Content(role="user", parts=[types.Part.from_text(text=(
                    "[Check from the laptop, not the user: no tool ran, so that answer is a guess. Look it up now "
                    "with the right tool (look_through_camera for what they hold, wear or look like; look_at_screen; get_weather; search_web; "
                    "or the one that reads the laptop), then answer.]" if guessed else
                    "[Check from the laptop, not the user: you said that, but no tool ran, so nothing happened. "
                    "Call the right tool now. If there is nothing to do, answer again without claiming "
                    "that you did or are doing something.]"))]))
                continue
            if not calls and not nudged and promised(said):
                nudged = True
                log.warning("said it would do it, and stopped there: %r", said[-100:])
                turn.append(types.Content(role="user", parts=[types.Part.from_text(text=(
                    "[Check from the laptop, not the user: nothing happens after your answer, so do that now with the right tool "
                    "(find_on_page finds things anywhere on a web page). If you can't, say plainly what you couldn't do.]"))]))
                continue
            if not calls:
                reply = quick.spoken(without_log(resp.text or "") or "Done.")
                if source == "voice":
                    reply = quick.not_too_long(quick.brief(reply, text), text)
                break
            parts, refused, halted = [], "", ""
            for call in calls:
                if ctx.cancel.is_set():
                    break
                args = dict(call.args or {})
                log.info("tool %s %s", call.name, args)
                if on_tool:
                    on_tool(call.name, args)
                result = run_tool(call.name, args)
                if call.name in MEMORY_TOOLS:
                    result = self._private(result)
                log.info("-> %s", result[:300])
                if ctx.cancel.is_set() and result.startswith("Stopped, as you asked."):
                    halted = result.replace("Stopped, as you asked.", "Okay, I stopped.")
                if result.startswith(_NO):
                    refused = after_no(call.name, args, done)
                elif _DONE.match(result):
                    done.append((call.name, args))
                ran.append((call.name, args, result))
                tool_log.append(self._private(f"{call.name}({args}) -> ") + self._private(result)[:200])
                parts.append(types.Part.from_function_response(name=call.name, response={"result": result}))
                if refused:
                    break
            if halted:  # Pilot says itself how far it got
                reply = halted
                break
            if refused:  # a no ends it here: no more tools, and no other way to the same thing
                reply = refused
                break
            if len(calls) == 1 and len(tool_log) == 1 and not ctx.cancel.is_set():
                reply = says_itself(text, call.name, args, result)
                if reply:
                    reply = quick.spoken(without_log(reply))
                    if source == "voice":
                        reply = quick.brief(reply, text)
                    break
            turn.append(types.Content(role="user", parts=parts))
        else:
            reply = "That took too many steps, so I stopped. Tell me what to do next."
        if (len(reply.split()) > 5 or re.search(r"://|www\.|[\\/]\w", reply)) and not ctx.cancel.is_set() and not reply.startswith("That took too many"):
            reply = opened_briefly(text, ran) or reply
        if unnamed:
            keep_facts()
        self._store(prompt, reply, tool_log, original=text, source=source)
        return reply

    def _store(self, user_text: str, reply: str, tool_log: list[str], original: str | None = None,
               source: str = "") -> None:
        """Remember the request as plain text plus a compact tool note. Keeping tool notes
        concise prevents noisy tool dumps from crowding out earlier conversation context."""
        from google.genai import types

        clean_user = self._private(original or user_text)
        reply = self._private(master.true_names(reply))  # kept in the chat history, which is sent with every request
        # Keep stored tool note compact (220 chars) so recent turns stay crisp and focused.
        memo = reply + ("\n[tools used: " + "; ".join(tool_log)[:220] + "]" if tool_log else "")
        self.turns.append([types.Content(role="user", parts=[types.Part.from_text(text=clean_user)]),
                           types.Content(role="model", parts=[types.Part.from_text(text=memo)])])
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        self._saved.append({"t": now, "user": clean_user, "memo": memo})
        # Roll overflow turns into the persistent session summary instead of forgetting them!
        limit = self.s.history_turns
        if len(self._saved) > limit:
            rolled = self._saved[:-limit]
            if self.memory_store is not None:
                for item in rolled:
                    prev_reply = item["memo"].split("\n[tools used:", 1)[0]
                    self.memory_store.append_session_summary(self._private(item["user"]), self._private(prev_reply))
            self._saved = self._saved[-limit:]
        self.turns = self.turns[-limit:]
        self._save()
        if self.memory_store is not None:
            self.memory_store.log_exchange(clean_user, reply, source, tool_log)
        if self.log_file:
            from .tools.memory import log_exchange

            log_exchange(clean_user, reply, source, tool_log, path=self.log_file)
