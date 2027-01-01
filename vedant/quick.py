"""Instant answers for simple, unambiguous commands, without asking Gemini.

They're faster (no network round trip) and save the free Gemini quota for the hard stuff.
Anything this doesn't clearly recognise goes to the brain as normal.
"""
from __future__ import annotations

import re
from datetime import datetime

from . import master
from .context import ctx
from .tools import apps, briefing, camera, files, memory, owner, page, projects, reminders, routines, screen, system, video, weather, web

_FILLER = re.compile(r"\b(please|pls|plz|can you|could you|would you|for me|vedant|hey|yo|bro|"
                     r"real quick|right now|now)\b", re.I)


# "Okay, open my GitHub.", "As I say, play something": what comes before the request.
_LEAD = re.compile(r"^(?:\W*(?:(?:okay|ok|alright|all right|yeah|yes|hey|yo|vedant|please|so|now|and|also|just|then|as i (?:say|said)|like i said|"
                   r"listen to me|i said|i told you to|it's ok(?:ay)?|isok|no need)\b|(?:well|listen|look|no|bro)(?=,))[\s,.!:;-]*)+", re.I)


def bare(text: str) -> str:
    """The request without its run-up."""
    rest = _LEAD.sub("", text).strip()
    return rest if len(rest) > 1 else text


def _clean(text: str) -> str:
    t = _FILLER.sub(" ", bare(text).lower())
    t = re.sub(r"[^\w\s%:+'-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_REST = re.compile(r"(?:you )?(?:can |should )?(?:go (?:to sleep|to bed|rest)|sleep|rest|"
                   r"(?:take|have) a (?:rest|break|nap)|stop listening)(?: you can)?")


# Some models use invisible or special spacing.
_SPACING = {0x202F: " ", 0xA0: " ", 0x2009: " ", 0x2011: "-", 0x200B: "", 0x2028: "\n", 0x2029: "\n", 0x85: "\n"}


# "Anything else you need?" says nothing, and the question mark made Vedant listen again each time.
_FILLER_END = re.compile(
    r"(?:(?<=[.!?…])|\n|\s*[—–]|,|\s-)\s*(?:(?:so |and |now )*what(?:'s|’s| is)? next\b[^.?!\n]*|what now|(?:is there |do you (?:need|want) |need |want )?anything else\b[^.?!\n]*|"
    r"(?:just )?let me know if you(?:'d like| need| want)\b[^.?!\n]*|what else can i (?:do|help)\b[^.?!\n]*|"
    r"anything specific you\b[^.?!\n]*)[.?!]*\s*$", re.I)
_BULLET = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+(.+?)\s*$", re.M)
_WANTS_LIST = re.compile(r"\b(list|all|every\w*|each|steps?|read|explain|details?|options?|ideas?|recipe)\b", re.I)


def brief(reply: str, request: str) -> str:
    """A bulleted list is hard to follow by ear: say the first three things as a sentence, unless
    they asked for a list."""
    items = _BULLET.findall(reply)
    if len(items) < 2 or _WANTS_LIST.search(request):
        return reply
    intro = re.sub(r"[*_#`]+", "", reply[:_BULLET.search(reply).start()]).strip()
    said = "; ".join(re.sub(r"[*_#`]+", "", i).rstrip(".;,") for i in items[:3])
    more = f", and {len(items) - 3} more" if len(items) > 3 else ""
    return f"{intro} {said}{more}.".strip()


# Asked what they were holding, a model answered "The user is currently holding..." out loud.
_THE_USER = re.compile(r"\b(the user)(['’]s)?( (?:is|was|has|wants|needs|seems|appears|looks|holds|wears))?\b(?! (?:interface|manual|name|account|id)\b)", re.I)


def _to_you(m: re.Match) -> str:
    verb = {"is": "are", "was": "were", "has": "have", "wants": "want", "needs": "need", "seems": "seem", "appears": "appear",
            "looks": "look", "holds": "hold", "wears": "wear"}.get((m[3] or "").strip().lower(), "")
    you = "your" if m[2] else "you"
    return (you.capitalize() if m[1][0] == "T" else you) + (f" {verb}" if verb else "")


_LONG = 75  # words: about half a minute of talking
_WANTS_MORE = re.compile(r"\b(explain|details?|everything|story|read|essay|long|full|step|list|all|teach|write|translate|summar\w+)\b", re.I)


def not_too_long(reply: str, request: str) -> str:
    """A long answer is hard to sit through by ear ("okay Vedant, stop"): say the start and offer the rest."""
    if len(reply.split()) <= _LONG or _WANTS_MORE.search(request):
        return reply
    said, n = [], 0
    for sentence in re.split(r"(?<=[.!?])\s+", reply):
        n += len(sentence.split())
        if said and n > _LONG - 20:
            break
        said.append(sentence)
    return " ".join(said) + " Want to hear more?" if len(" ".join(said)) < len(reply) - 20 else reply


def spoken(reply: str) -> str:
    """Tool results are written for the AI ("The user said no."). Never say those to the user."""
    reply = reply.translate(_SPACING)
    # Groq's models leave out the space after a tool ran: "Done.Anything else?"
    reply = re.sub(r"(?<=[a-z][.!?])(?=[A-Z][a-z]*(?:['’][a-z]+)?[ ,])", " ", reply)
    reply = re.sub(r"\bThe user said no\b[^.!?]*[.!?]?", "Okay, I won't.", reply).strip()
    reply = _THE_USER.sub(lambda m: _to_you(m), reply)
    return _FILLER_END.sub("", reply).strip() or reply


# "Open" heard as something close to it.
_LIKE_OPEN = {"or", "oh", "hope", "opened", "opening", "opens", "upon", "oven", "over", "up", "hoping", "often"}
_KNOWN_SITES = {"youtube", "gmail", "google", "facebook", "instagram", "netflix", "whatsapp", "spotify", "github",
                "chatgpt", "claude", "gemini", "trello", "reddit", "tiktok", "twitch", "discord", "x", "linkedin"}


def likely(text: str) -> str:
    """What they probably said, to check with them: "Or YouTube." -> "Open YouTube"."""
    words = text.strip(" .,!?…").split()
    if len(words) >= 2 and words[0].lower() in _LIKE_OPEN:
        rest = " ".join(words[1:])
        sites = {k.lower() for k in ((ctx.settings.get("my_sites") if ctx.settings else None) or {})}
        if rest.lower() in _KNOWN_SITES | sites or projects.named_project(rest) \
                or apps.match_app(rest, apps.INDEX.apps())[0]:
            return "Open " + rest
    return " ".join(words)


_NOT_LAPTOP = re.compile(r"(?:no\b ?)*(?:i (?:mean|meant|said) you|not (?:the |my )?(?:laptop|computer|pc))?")


def _rest(text: str) -> str | None:
    """'Go to sleep' is for Vedant. The laptop only sleeps when they say laptop/computer/PC.
    Takes the whole text, because people repeat themselves: "You go to sleep, not the laptop.
    Take a rest." The AI once answered that with "resting" and didn't do it."""
    parts = [_clean(p) for p in re.split(r"[.,!?;]+", text)]
    if any(_REST.fullmatch(p) for p in parts) and all(
            _REST.fullmatch(p) or _NOT_LAPTOP.fullmatch(p) for p in parts):
        return system.rest()
    return None


def _chrome(t: str) -> str | None:
    m = re.fullmatch(r"(?:open|launch|start) (?:google )?chrome (?:as|with|in|on|using) (?:the |my )?(.+?)"
                     r"(?: profile| account| one)?", t)
    hit = apps.find_chrome_profile(m.group(1)) if m else None
    return f"Opening Chrome with {hit[1]}." if hit and apps.open_chrome(m.group(1)) else None


def _folder(t: str) -> str | None:
    """"Open the screenshots", "open my downloads folder". It took three tries and 40 seconds once."""
    m = re.fullmatch(r"(?:open|show|go to)(?: me)?(?: up)?((?: the| my)* .+?)((?: section| folder| directory)*)", t)
    if not m:
        return None
    key = files.folder_key(m.group(1))
    if key not in files.KNOWN_FOLDERS or (key != "screenshots" and not m.group(2) and key not in ("downloads", "documents")):
        return None  # "open photos" is the app, "show my desktop" isn't a folder window
    result = files.open_path(key)
    return f"Opened your {key.capitalize()} folder." if result.startswith("Opened") else None


def _open(t: str) -> str | None:
    m = re.fullmatch(r"(?:open|launch|start|run|play)(?: up)?(?: the| my)? (.+?)(?: app| game)?", t)
    if not m or re.search(r"\b(and|then|search|website|site|on youtube|tab|file|folder)\b|\.", m.group(1)):
        return None
    app, _ = apps.match_app(m.group(1), apps.INDEX.apps())
    if app is None:  # one of the user's projects? Else maybe a website: let the brain decide
        project = projects.named_project(m.group(1))
        return projects.run_project(str(project)) if project else None
    if m.group(1) in _SITE_URLS and app.name.lower() != m.group(1):
        return None  # "open GitHub" is the website, not GitHub Copilot
    app.launch()
    return f"Opening {app.name}."


def _close(t: str) -> str | None:
    m = re.fullmatch(r"(?:close|quit|exit|kill)(?: the| my)? (.+?)(?: app| game| window)?", t)
    if not m or m.group(1) in ("laptop", "computer", "pc", "it", "this", "that", "everything", "all", "tabs", "all tabs"):
        return None
    result = apps.close_app(m.group(1))
    if result.startswith(("I tried", "Closed the video", "I can't see a tab")) or " tab" in result:
        return result
    return None if result.startswith("Nothing called") else "Closed it."


def _volume(t: str) -> str | None:
    if t in ("mute", "unmute", "mute the sound", "unmute the sound"):
        system.set_volume("mute")
        return "Done."
    m = re.fullmatch(r"(?:set |turn |put )?(?:the )?(?:volume|sound)(?: up| down)?(?: to| at)? (\d{1,3})(?: ?%| percent)?", t)
    if m:
        return system.set_volume(m.group(1))
    if re.fullmatch(r"(?:turn (?:it|the volume|the sound) |volume |sound )(up|down)|(louder|quieter)", t):
        system.set_volume("up" if ("up" in t or "louder" in t) else "down")
        return "Done."
    return None


def _brightness(t: str) -> str | None:
    step = re.fullmatch(r"(?:make |turn )?(?:the |my |it )?(?:screen |display |brightness )?(?:a (?:bit|little) )?"
                        r"(brighter|darker|dimmer|up|down)(?: a (?:bit|little))?", t)
    if step and (step[1] not in ("up", "down") or "brightness" in t):
        return system.change_brightness(20 if step[1] in ("brighter", "up") else -20)
    m = re.fullmatch(r"(?:set |turn )?(?:the )?(?:screen )?brightness(?: to| at)? (\d{1,3})(?: ?%| percent)?", t)
    return system.set_brightness(int(m.group(1))) if m else None


def _media(t: str) -> str | None:
    table = {"pause": "pause", "pause the music": "pause", "pause music": "pause", "resume": "play",
             "play music": "play", "resume the music": "play", "next song": "next", "skip": "next",
             "skip this song": "next", "skip song": "next", "next track": "next",
             "previous song": "previous", "last song": "previous", "previous track": "previous"}
    action = table.get(t)
    if not action:
        return None
    system.media_control(action)
    return "Done."


def _power(t: str) -> str | None:
    if re.fullmatch(r"(?:cancel|abort|stop)(?: the)? (?:shutdown|restart)", t):
        return system.power("cancel")
    if re.fullmatch(r"lock(?: the| my)?(?: laptop| computer| pc| screen)?", t):
        return system.power("lock")
    if re.fullmatch(r"(?:(?:put|send) (?:the |my )?(?:laptop|computer|pc) to sleep|"
                    r"sleep (?:the |my )?(?:laptop|computer|pc)|"
                    r"close (?:the |my )?(?:laptop|computer|pc))", t):
        return system.power("sleep")
    return None


def _reminders_list(t: str) -> str | None:
    if re.fullmatch(r"(?:list |show |check |what are )?(?:my |all )?reminders", t):
        return reminders.list_reminders()
    return None


def _my_site(t: str) -> str | None:
    m = re.fullmatch(r"(?:open|go to|show|pull up)(?: me)?(?: up)?(?: the| my)* (.+?)(?: website| site)?", t)
    if not m or not ctx.settings:
        return None
    own = re.search(r"\b(?:my|profile|account)\b", t)
    want = re.sub(r"[^a-z0-9]+", " ", m.group(1).lower()).strip()
    if own:  # "my profile in GitHub", "my GitHub page"
        want = re.sub(r"\s+", " ", re.sub(r"\b(?:profile|account|page|in|on|my)\b", " ", want)).strip()
    if not want or (want in _KNOWN_SITES and not own):
        return None
    for name, url in (ctx.settings.get("my_sites") or {}).items():
        clean_name = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
        if want == clean_name or (len(want) >= 4 and want in clean_name.split()):
            web.open_website(url)
            web.check_later(name, url)
            return f"Opening {'your ' if want in _KNOWN_SITES else ''}{name}."
    return None


_SITE_URLS = {"youtube": "youtube.com", "gmail": "mail.google.com", "google": "google.com", "facebook": "facebook.com",
              "instagram": "instagram.com", "netflix": "netflix.com", "whatsapp": "web.whatsapp.com", "github": "github.com",
              "chatgpt": "chatgpt.com", "claude": "claude.ai", "gemini": "gemini.google.com", "trello": "trello.com",
              "reddit": "reddit.com", "tiktok": "tiktok.com", "twitch": "twitch.tv", "x": "x.com", "linkedin": "linkedin.com"}
_SPELL = {"youtube": "YouTube", "github": "GitHub", "chatgpt": "ChatGPT", "tiktok": "TikTok", "linkedin": "LinkedIn", "whatsapp": "WhatsApp"}


def _known_site(t: str) -> str | None:
    m = re.fullmatch(r"(?:open|go to|pull up)(?: up)? (.+?)(?: website| site| \.?com)?", t)
    key = re.sub(r"\W", "", m[1]) if m else ""
    if key not in _SITE_URLS:
        return None
    web.open_website("https://" + _SITE_URLS[key])
    return f"Opening {_SPELL.get(key, key.capitalize())}."


# ----- things on a page, and tabs -----
_PLACE = r"(?P<site>(?:(?:my|the|this|that|our) )?(?:[\w.]+ ){0,3}?(?:portfolio|page|website|site|github|profile))(?: page| website| site)?"
_FIND = tuple((re.compile(p), go) for p, go in (
    (rf"(?:(?:try to |go and )?(?:find|look for|locate)|show me|scroll(?: it)?(?: down| up)? to|go(?: down| up)? to|take me to|where's|where is)"
     rf" (?P<what>.+?) (?:on|in|from) {_PLACE}", False),
    (rf"open(?: up)? (?P<what>.+?) (?:on|in|from) {_PLACE}", True),
    (r"scroll(?: it)?(?: down| up)? (?:to|until)(?: you (?:see|find))? (?P<what>.+)", False)))


def _find(t: str) -> str | None:
    if re.fullmatch(r"(?:scroll|go)(?: it)?(?: all the way)?(?: down| up)?(?: all the way)?(?: to)? (?:the )?(?:very )?(?:bottom|end|top|start|down|up)"
                    r"(?: of (?:the|this) (?:page|site|website))?", t) and re.search(r"\b(?:to|all the way)\b", t):
        result = page.scroll_to_end(not re.search(r"\b(?:top|start|up)\b", t))
        return None if result.startswith("I couldn't") else result
    m = re.fullmatch(r"(?:scroll|go)(?: it)? (down|up)(?: (?:a (?:bit|little)|more|again|a (?:bit|little) more|(?:the|this) page))?", t)
    if m:
        result = screen.scroll(m[1], 3 if "little" in t or "bit" in t else 6)
        return "Done." if result.startswith("Scrolled") else result
    for pattern, open_it in _FIND:
        m = pattern.fullmatch(t)
        if not m or len(m["what"].split()) > 8 or re.match(r"(?:how|what|why|when|if|all|every)\b", m["what"]) \
                or re.search(r"\b(?:tabs?|windows?|folder|files?)\b", m["what"]):
            continue
        site = m.groupdict().get("site") or ""
        ctx.status(f"Looking for {m['what']}…")
        result = page.find_on_page(m["what"], site, open_it)
        return None if result.startswith("There's no web page") else result
    return None


def _tabs(t: str) -> str | None:
    if re.fullmatch(r"(?:close|delete|remove)(?: down)? (?:all |every )?(?:of )?(?:the |my )?(?:other|rest of the) tabs?", t):
        return page.close_tabs(keep="this")
    m = re.fullmatch(r"(?:close|delete|remove) (?:all|every|everything)(?: (?:the |my )?tabs?)? (?:except|but|other than|apart from)(?: for)? (.+)", t)
    if m:
        return page.close_tabs(keep=m[1])
    m = re.fullmatch(r"(?:close|delete)(?: the| my)? (.+?) tabs?", t)
    if m and m[1] not in ("all", "every", "all the", "all my", "both"):
        return page.close_tabs(close=m[1])
    m = re.fullmatch(r"(?:go (?:back )?to|switch to|show(?: me)?)(?: the| my)? (.+?) tab", t)
    return page.show_tab(m[1]) or None if m else None


# ----- questions that need a look: no AI has to decide that -----
_CLOTHES = r"(?:t[- ]?shirt|shirt|pants|trousers|jeans|shorts|shoes|hair|eyes|outfit|clothes|jacket|hoodie|dress|hat|cap|glasses|watch|necklace|nails|face)"
_ME = re.compile(rf"\b(?:am i|i'?m|i am)\b.{{0,20}}\b(?:holding|wearing|showing you)\b|\b(?:in|on) my (?:left |right |other )?(?:hands?|palm)\b|\b(?:colou?r|brand|kind|type) (?:of|is|are) "
                 rf"my {_CLOTHES}\b|\bmy {_CLOTHES}\b.*\b(?:look|colou?r|match|go with)|\bhow do i look\b|\bwhat do i look like\b|\bbehind me\b|"
                 r"\blook (?:at me|through (?:the|my) camera)\b|\bcan you see me\b|\bin front of (?:me|the camera)\b", re.I)
_LOOKING = re.compile(r"^(?:what|whats|what's|which|how|who|is|are|am|do|does|can|could|check|look|tell|read|describe|guess|see)\b", re.I)
_OTHER_WORK = re.compile(r"\b(?:open|play|send|search|buy|order|remind|close|write|message|type|click|turn|post|find)\b", re.I)
_SCREEN = re.compile(r"(?:(?:tell me |check |see )?(?:what's|whats|what is|what do you see)|describe|read|explain|look at|check)(?: there)?(?: on| at)?(?: the| my| this)?"
                     r"(?: laptop| computer| laptop's| computer's)? screen(?: right| currently| here)?|what am i looking at")


def about_me(text: str) -> bool:
    """"What am I holding?", "what's the colour of my shirt?": only the camera knows, and only at that moment."""
    return bool(_LOOKING.match(bare(text)) and _ME.search(text) and not _OTHER_WORK.search(text) and len(text.split()) <= 30)


def _look(text: str) -> str | None:
    if about_me(text):
        ctx.status("Looking through the camera…")
        return camera.look_through_camera(bare(text))
    if _SCREEN.fullmatch(_clean(text)):
        ctx.status("Looking at the screen…")
        return screen.look_at_screen(bare(text))
    return None


def _time(t: str) -> str | None:
    now = datetime.now()
    if re.fullmatch(r"(?:what time is it|what's the time|whats the time|time|the time|"
                    r"tell me the time|what is the time)", t):
        return f"It's {now:%I:%M %p}.".replace(" 0", " ")
    if re.fullmatch(r"(?:what's the date|whats the date|what is the date|what day is it|"
                    r"what's today's date|today's date|what's today)", t):
        return f"It's {now:%A, %d %B}.".replace(" 0", " ")
    return None


def _battery(t: str) -> str | None:
    if not re.fullmatch(r"(?:(?:and |so )?(?:how much |how full is (?:my |the )?|what's (?:my |the )?|what is (?:my |the )?|whats (?:my |the )?))?(?:laptop(?:'s)? )?battery"
                        r"(?: level| percentage| left)?(?: (?:of|on|in) (?:my |the |this )?laptop)?(?: have i got| do i have| left)?(?: (?:right )?now)?", t):
        return None
    import psutil

    b = psutil.sensors_battery()
    if b is None:
        return "I can't read the battery on this computer."
    state = "and charging" if b.power_plugged else "on battery"
    return f"You're at {b.percent:.0f} percent, {state}."


_ONES = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_UNIT = r"(seconds?|secs?|minutes?|mins?|hours?|hrs?)"
_AMOUNT = r"(half an hour|(?:an|one) hour and a half|(?:[\w.]+(?:[ -](?:one|two|three|four|five|six|seven|eight|nine))?) ?" + _UNIT + ")"


def how_long(words: str) -> tuple[float, str] | None:
    """"twenty five minutes" -> (25, "minutes"). An AI once set a ten minute timer an hour late."""
    w = words.strip().lower().replace("-", " ")
    if w == "half an hour":
        return 30, "minutes"
    if w.endswith("hour and a half"):
        return 90, "minutes"
    m = re.fullmatch(r"([\w. ]+?) ?" + _UNIT, w)
    if not m:
        return None
    unit = {"s": "seconds", "m": "minutes", "h": "hours"}[m[2][0]]
    if re.fullmatch(r"\d+(?:\.\d+)?", m[1]):
        return float(m[1]), unit
    if m[1] in ("a", "an"):
        return 1, unit
    n = 0
    for part in m[1].split():
        if part not in _ONES and part not in _TENS:
            return None
        n += _ONES.get(part, 0) + _TENS.get(part, 0)
    return (n, unit) if n else None


def _timer(t: str) -> str | None:
    say, message = "", "Your timer is done"
    m = re.fullmatch(rf"(?:set |start )?(?:a |an )?(?:timer|alarm) (?:for |in )?{_AMOUNT}", t) \
        or re.fullmatch(rf"(?:set |start )?(?:a |an )?{_AMOUNT} timer", t)
    if not m:
        m = re.fullmatch(rf"remind me (?:in )?{_AMOUNT} (?:to|that|about) (?P<what>.+)", t) \
            or re.fullmatch(rf"remind me (?:to|that|about) (?P<what>.+?) in {_AMOUNT}", t)
        if not m:
            return None
        message = m["what"][:1].upper() + m["what"][1:]
    long = how_long(next(g for g in m.groups() if g and re.fullmatch(_AMOUNT, g)))
    if not long:
        return None
    n = f"{long[0]:g}"
    result = reminders.set_reminder(message, f"in {n} {long[1]}")
    if "set for" not in result:
        return None
    say = f"{n} {long[1] if long[0] != 1 else long[1][:-1]}"
    return f"Timer set for {say}." if message == "Your timer is done" else f"Okay, I'll remind you in {say}: {m['what']}."


def _windows(t: str) -> str | None:
    if not re.fullmatch(r"(?:what|which|show me (?:the |my )?|list (?:the |my )?)?(?: ?(?:windows|apps|programs))"
                        r"(?: (?:are|do i have|have i got|is))?(?: (?:open|running))(?: on my (?:laptop|pc|computer))?", t):
        return None
    names = []
    for title in apps.list_open_windows().removeprefix("Open windows: ").split("; "):
        name = re.sub(r"^\W+", "", title.rsplit(" - ", 1)[-1]).strip()
        if name and name not in names and not name.startswith("No windows"):
            names.append(name)
    if not names:
        return "Nothing is open."
    more = f", and {len(names) - 6} more" if len(names) > 6 else ""
    names = names[:6]
    return "You've got " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 and not more else ", ".join(names) + more) + " open."


_OWN = r"(?:your|vedant'?s|the vedant)(?: own)?(?: full| separated?| separate| big)? ?(?:screens?|windows?|page)"
_OWN_SCREEN = (
    ("hide", rf"(?:hide|close|minimi[sz]e|put away|leave|exit) {_OWN}|(?:go|get) back to my (?:laptop|desktop|own screen)|(?:take me )?back to my (?:laptop|desktop)|get out of the way"),
    ("laptop", r"(?:show|let me see|open) (?:me )?my (?:laptop|desktop|own screen)(?: (?:live|here|in here|inside|in your screen|on your screen))?"),
    ("home", r"(?:go |take me )?(?:back )?(?:to )?(?:your )?home(?: screen| page)?"),
    ("show", rf"(?:show|open|bring up|bring back|go to|come back to) (?:me )?{_OWN}|show yourself|come back|open yourself|full ?screen yourself|(?:so |and |but )?where(?: is|'s| are| did)? {_OWN}(?: go| gone| now)?|where are you|where did you go|i (?:can't|cannot|don't) see (?:{_OWN}|you)"),
)


_CAN = re.compile(r"(?:(?:so|and|okay|tell me|hey|now) )*(?:what (?:all )?(?:can|could) you(?: all)? do(?: for me| now)?|what are your (?:capabilities|abilities|features|skills)(?: what (?:all )?(?:can you|you can) do)?|"
                  r"what (?:do you|you can) do|what are you (?:able to do|capable of|good at)|what (?:else )?can i (?:ask|tell) you(?: to do)?|(?:show|tell) me (?:what you can do|your (?:capabilities|features|abilities))|help(?: me)?)")
WHAT_I_CAN = ("I open websites, YouTube and PDFs on my own screen, find and click things on a page, and fill in forms. I look at your screen or through "
              "the camera, show you how to do something step by step, open your apps and projects, tidy up files, set reminders, and look things up. "
              f"You can reach me from your phone, and I only listen to you, {master.MASTER}.")


def _what_i_can(text: str) -> str | None:
    """Takes the words as they were said: _clean() drops "can you"."""
    return WHAT_I_CAN if _CAN.fullmatch(" ".join(re.findall(r"[\w']+", bare(text).lower()))) else None


def _screen(t: str) -> str | None:
    own = next((a for a, words in _OWN_SCREEN if re.fullmatch(rf"(?:{words})(?: again| now| once more)?", t)), "")
    if own and ctx.stage is not None and (own != "home" or ctx.stage.front):
        return screen.vedant_screen(own)
    if re.fullmatch(r"(?:take|grab|get|save) (?:a |me a )?(?:screenshot|screen shot|picture of (?:the|my) screen)", t):
        return screen.take_screenshot()
    if re.fullmatch(r"(?:minimi[sz]e|hide) (?:everything|(?:all|all of|all the|all my)?(?: the| my)? ?windows|all)|"
                    r"(?:show|go to)(?: me)? the desktop", t):
        return system.show_desktop()
    if re.fullmatch(r"(?:bring|put|get) (?:everything|them(?: all)?|(?:all )?(?:the |my )?windows) back", t):
        return system.show_desktop(back=True)
    return None


def _youtube(t: str) -> str | None:
    """"Open Chrome, open YouTube and search MrBeast": it once searched Google for that, and said it was YouTube."""
    m = re.fullmatch(r"(?:open (?:google )?(?P<chrome>chrome)(?: and| then)? )?(?:(?:open|go to)(?: up)? )?(?:youtube|you tube)(?: and| then)* "
                     r"(?:search|look up|look for|find)(?: for| up)? (?P<what>.+)", t) \
        or re.fullmatch(r"(?:open (?:google )?(?P<chrome>chrome)(?: and| then)? )?(?:search|look up|look for|find)(?: for| up)? (?P<what>.+?) (?:on|in) (?:youtube|you tube|yt)(?: in (?P<too>chrome))?", t) \
        or re.fullmatch(r"(?:open (?:google )?(?P<chrome>chrome)(?: and| then)? )?(?:search|look on) (?:on )?(?:youtube|you tube|yt) for (?P<what>.+)", t)
    if not m or re.search(r"\b(?:and|then)\b.*\b(?:play|open|click|send|close|like)\b|\b(?:this|that|it)\b", m["what"]):
        return None
    did = web.open_website(web.youtube_results(m["what"]), "chrome" if m["chrome"] or m.groupdict().get("too") else "")
    return (f"Here's {m['what']}." if len(m["what"].split()) <= 3 else "Here you go.") if did.startswith("Opened") else did


def _my_projects(t: str) -> str | None:
    """"Open my project files": the folder they're in. The AI picked "Unreal Projects", the first name that looked like it."""
    folders = ctx.settings.get("project_folders", []) if ctx.settings else []
    if not folders or not re.fullmatch(r"(?:open|show(?: me)?|go to)(?: up)?(?: all)?(?: of)? my (?:coding |code )?projects?(?: files?| folders?| directory)?", t):
        return None
    return "Here are your projects." if files.open_path(folders[0]).startswith("Opened") else None


def _play(t: str) -> str | None:
    m = re.fullmatch(r"(?:play|put on|open and play)(?: me)?(?: some| a| the)? (.+?) (?:on|in|from) (?:youtube|you tube|yt)", t) \
        or re.fullmatch(r"(?:open |go to )?(?:youtube|you tube) and play(?: me)?(?: some| a)? (.+)", t)
    # "play the second video on YouTube" means the page that's open
    if not m or re.search(r"\b(?:this|that|it|first|second|third|fourth|fifth|last|next|previous|video|one)\b", m[1]):
        return None
    did = web.play_on_youtube(m[1])
    return "Playing it." if did.startswith("Playing") and len(did.split()) > 5 else did  # titles are long


def _weather(t: str) -> str | None:
    m = re.fullmatch(r"(?:what's |whats |what is |how's |hows )?(?:the )?weather (?:like )?(?:in|for|at) "
                     r"([a-z][a-z .'-]+?)(?: today)?", t)
    if not m:
        return None
    report = weather.get_weather(m.group(1))
    first = report.splitlines()[0]
    hit = re.search(r"^(.+?) now \(.+?\): (-?\d+)°C, feels like (-?\d+)°C, ([^,]+)", first)
    if not hit:
        return None
    place, temp, feels, sky = hit.groups()
    city = place.split(",")[0]
    extra = f", feels like {feels}" if abs(int(feels) - int(temp)) >= 3 else ""
    return f"In {city} it's {temp} degrees and {sky}{extra}."


def _memory_local(t: str) -> str | None:
    if re.fullmatch(r"(?:what do you (?:remember|know) about me|show my memory|list my memories)", t):
        notes = memory.load_notes()
        if not notes:
            return "I don't have any saved facts about you yet. Tell me things about yourself and I'll remember."
        shown = "; ".join(notes[:10])
        more = f" (and {len(notes) - 10} more)" if len(notes) > 10 else ""
        return f"Here's what I remember about you: {shown}{more}."
    return None


def _briefing(t: str) -> str | None:
    if re.fullmatch(r"(?:good morning|morning briefing|daily briefing|brief me|give me (?:a |my )?briefing|"
                    r"what's my day looking like|whats my day looking like)", t):
        return briefing.daily_briefing()
    return None


def _routine(t: str) -> str | None:
    m = re.fullmatch(r"(?:(?:start|run|activate|enable|turn on|switch to) )?(.+)", t)
    if not m:
        return None
    cand = m.group(1).strip()
    if cand in ("list routines", "my routines", "show routines"):
        return routines.list_routines()
    rname, _ = routines.match_routine(cand)
    if rname:
        return routines.run_routine(rname)
    return None


_VOICE = (
    ("learn", r"(?:learn|remember|recogni[sz]e|save|set up) (?:my voice(?: id)?|voice id|how i sound)|learn who i am|(?:learn )?my voice|learn my (?:wife|wives|boys|choice|words)|"
              r"(?:start |set up |turn on )?voice (?:id )?(?:learning|training|setup)"),
    ("on", r"(?:only|just) (?:listen|answer|respond|reply|talk) to (?:me|my voice)(?: only)?|turn (?:on voice id|voice id on)|"
           r"(?:don't|do not|stop) (?:listen(?:ing)?|answer(?:ing)?|respond(?:ing)?) to (?:other people|others|anyone else|strangers)"),
    ("off", r"(?:you can )?listen to (?:everyone|everybody|anyone|anybody)(?: again)?|turn (?:off voice id|voice id off)"),
    ("forget", r"(?:forget|delete|remove) (?:my voice(?: id)?|voice id)"),
    ("status", r"do you (?:know|recogni[sz]e) my voice"),
)


def _voice(t: str) -> str | None:
    for action, words in _VOICE:
        if re.fullmatch(words, t):
            return owner.voice_id(action)
    return None


def _keep_going(t: str) -> str | None:
    from .tools import desktop

    if desktop.paused() and re.fullmatch(r"(?:yes |ok |okay )?(?:keep going|carry on|continue|go on|finish it|resume)"
                                         r"(?: (?:with )?(?:it|that|the task|then|now))?", t):
        return desktop.keep_going()
    return None


HANDLERS = (_time, _battery, _voice, _keep_going, video.handle, _youtube, _my_projects, _my_site, _tabs, _find, _volume, _brightness, _play, _media, _power, _timer, _windows, _screen,
            _reminders_list, _memory_local, _briefing, _routine, _weather, _close, _folder, _chrome, _open, _known_site)


def handle(text: str) -> str | None:
    """A spoken reply if this was a simple command we've already done, else None."""
    resting = _rest(text)
    if resting:
        return resting
    named = master.answer(bare(text)) or master.answer(text)
    if named:
        return named
    if able := _what_i_can(text):
        return able
    try:
        seen = _look(text)
    except Exception:
        seen = None
    if seen and not seen.startswith("Error"):
        return spoken(seen)
    t = re.sub(r"^(?:(?:no|sorry|actually) )*i mean(?:t)? ", "", _clean(text))
    if not t or len(t.split()) > 18:
        return None
    for h in HANDLERS if len(t.split()) <= 9 else (_timer, _youtube, _play, _tabs, _find):  # only these can be long
        try:
            reply = h(t)
        except Exception:
            reply = None
        if reply:
            return spoken(reply)
    return None
