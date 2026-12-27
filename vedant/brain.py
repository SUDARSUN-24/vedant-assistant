"""The brain: Gemini with function calling. It decides which tools to use, runs them,
and writes the spoken reply."""
from __future__ import annotations

import logging
import platform
import re
import time
from datetime import datetime
from pathlib import Path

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
    name = settings.assistant_name
    user = settings.user_name or "the user"
    notes = list(dict.fromkeys((extra_notes or []) + load_notes()))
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
    return f"""You are {name}, a witty, loyal, very capable AI assistant living on {user}'s Windows laptop. You hear the user through a microphone (speech-to-text) and your replies are spoken aloud.

Right now: {now:%A %d %B %Y, %H:%M} (UTC{now:%z}). Laptop: {platform.system()} {platform.release()}.

How to talk:
- Replies are spoken, so keep them short and natural: usually 1-3 sentences. No markdown, lists, or URLs unless asked. Longer detail is fine when the user asks for an explanation.
- Understand slang, Gen Z and internet speak, Thai-English mixing, typos and speech-to-text mistakes (for example "Vedant" heard as "the dant" or "Haverdant", "open crome"). Work out what they mean. "lowkey", "no cap", "bet", "fr", "ngl", "it's giving", "mid", "rizz", "bussin" and similar are normal. You can be casual back, but stay clear.
- If speech-to-text garbled the request and you truly can't tell what they want, ask one short question.

How to act:
- You can really control this laptop through your tools. When asked to do something, do it with the tools, don't explain how to do it. Chain tools when needed (for example find_files then delete_files, or open_website then look_at_screen).
- Never claim something happened unless a tool result in THIS request says it did. "I'll remember", "done", "opened" etc. require the tool call first. If a tool fails, say so briefly and suggest a fix.
- When the user says "remember ..." or shares a lasting preference, you must call remember (unless a note says it was already saved).
- To search something in a browser, call open_website with the search words (and the browser if named). It opens the results directly; never open the browser and type into it.
- The "[tools used: ...]" notes in earlier replies are your own logs of past actions, not something the user said. Never write "[tools used: ...]" in your own replies. Messages starting "[said earlier, <time>]" are from a previous session: you remember them, but things like open windows may have changed since.
- All conversations are saved on the laptop. If the user mentions something from before that isn't in the recent messages, use recall_conversation; don't say you can't remember.
- For weather, temperature or rain, use get_weather. For anything else current or factual you're not certain of (news, scores, prices, releases, "latest"), use search_web. Never guess dates or numbers.
- Never state weather, prices, scores, times or other live facts unless they came from search_web, look_at_screen or another tool result in THIS request. Opening a page does not tell you what's on it; if they want the answer too, also call search_web or look_at_screen.
- When the user says "this", "that", "here", or talks about something on screen, use look_at_screen first.
- To wait for something on screen ("tell me when the download finishes / the match starts"), use watch_screen.
- To DO something on a website for the user (Trello, Gmail, YouTube, shopping, forms, social media: anything with several clicks or typing), call browser_task once with the whole task and every detail. It works in your own logged-in Chrome window and reports back. Don't use click_on / type_text for websites.
- "Ask Claude / ChatGPT / Gemini ...", "open Claude and type ...": call ask_ai with the user's prompt, then tell them the answer briefly.
- "Message / text / tell <person> ... on LINE / WhatsApp / Messenger / Instagram / Discord": call send_message with the exact message. If they didn't name the app, ask which one, unless a note says which app they use for that person. If they didn't say what to write, ask.
- To do something in a desktop app (LINE, Spotify, Settings, a launcher), use desktop_task. For one quick click on screen, click_on / type_text / press_keys are fine.
- If a tool says the user must log in first, tell them briefly: they can log in from the phone's Browser button (from anywhere) or on the laptop; offer open_vedant_browser for that site. Never ask for their passwords.
- If browser_task, desktop_task or send_message comes back with a question, ask the user, then call it again with the full task plus their answer.
- Deleting, shutting down, clicking, typing, running commands, and sending or posting in browser/desktop tasks ask the user for confirmation inside the tool. Don't ask them yourself first. If they said no, accept it.
- Use exact full paths from find_files or list_folder; never invent paths.
- "Open my X website/site" for one of the user's live websites: open its URL with open_website. For the website, app or game of one of their projects with no live URL, use run_project (it starts it and opens it); don't just open the folder.
- If a name is unclear, match it against the user's projects and websites below before searching the web.
- For reminders, convert times to ISO 8601 local time using the current time above.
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

    def ask(self, text: str, on_tool=None, source: str = "") -> str:
        """Answer one request, running tools as needed. on_tool(name, args) reports progress."""
        from google.genai import types

        from . import quick
        from .memory_store import extract_events, extract_facts

        fast = quick.handle(text)
        if fast:  # simple command, already done locally: instant and free
            log.info("quick: %r -> %r", text, fast)
            if on_tool:
                on_tool("quick", {})
            self._store(text, fast, ["handled instantly without Gemini"], source=source)
            return fast
        if not self.ready:
            return "I need an AI API key first (free from Gemini, Groq, or OpenRouter). Run setup.ps1 to add one."
        # Auto-learn durable personal facts & upcoming events locally (0 API calls)
        upcoming_events: list[str] = []
        if self.memory_store is not None:
            for cat, key_hint, auto_fact in extract_facts(text):
                self.memory_store.add_fact(auto_fact, category=cat, key_hint=key_hint)
            upcoming_events = extract_events(text)
            for ev in upcoming_events:
                self.memory_store.add_fact(ev, category="event", key_hint=f"event:{ev.lower()[:32]}")
        history = [c for turn in self.turns for c in turn]
        tool_log: list[str] = []
        prompt = self._private(text)
        if source.startswith("phone"):
            prompt = ("[Sent from the user's phone: they may not be at the laptop, so describe what "
                      "you see or did instead of pointing at the screen.] " + prompt)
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
        turn = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]
        models = self.gemini.available(fast_text=True)  # fast free providers first; sticks to one per request
        cfg = self._config()  # build once per request instead of re-reading disk/SQLite every tool step
        reply = ""
        for _ in range(MAX_STEPS):
            resp = self.gemini.generate(history + turn, cfg, models)
            cand = resp.candidates[0] if resp.candidates else None
            if cand is None or cand.content is None:
                reply = "Sorry, I got an empty answer. Try that again?"
                break
            turn.append(cand.content)
            calls = resp.function_calls or []
            if not calls:
                reply = re.sub(r"\s*\[tools used:[^\]]*\]", "", (resp.text or ""), flags=re.I).strip() or "Done."
                break
            parts = []
            for call in calls:
                args = dict(call.args or {})
                log.info("tool %s %s", call.name, args)
                if on_tool:
                    on_tool(call.name, args)
                result = run_tool(call.name, args)
                if call.name in MEMORY_TOOLS:
                    result = self._private(result)
                log.info("-> %s", result[:300])
                tool_log.append(self._private(f"{call.name}({args}) -> ") + self._private(result)[:200])
                parts.append(types.Part.from_function_response(name=call.name, response={"result": result}))
            turn.append(types.Content(role="user", parts=parts))
        else:
            reply = "That took too many steps, so I stopped. Tell me what to do next."
        self._store(prompt, reply, tool_log, original=text, source=source)
        return reply

    def _store(self, user_text: str, reply: str, tool_log: list[str], original: str | None = None,
               source: str = "") -> None:
        """Remember the request as plain text plus a compact tool note. Keeping tool notes
        concise prevents noisy tool dumps from crowding out earlier conversation context."""
        from google.genai import types

        clean_user = self._private(original or user_text)
        reply = self._private(reply)  # kept in the chat history, which is sent with every request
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
