"""Browsers and live web answers."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import time
import webbrowser

from ..context import ctx

log = logging.getLogger("vedant.web")

# Command names Windows registers under "App Paths", so `start <name> <url>` works.
BROWSERS = {
    "chrome": "chrome", "google chrome": "chrome",
    "edge": "msedge", "microsoft edge": "msedge",
    "firefox": "firefox", "brave": "brave", "opera": "opera",
}

_DOMAIN = re.compile(r"^(https?://)?([\w-]+\.)+[a-z]{2,}(:\d+)?(/\S*)?$", re.I)
_LOCAL = re.compile(r"^(https?://)?(localhost|127\.0\.0\.1|\[::1\]|\d{1,3}(\.\d{1,3}){3}|[\w-]+\.local)"
                    r"(:\d+)?(/\S*)?$", re.I)


def to_url(target: str) -> str:
    """A URL or domain becomes a URL; anything else becomes a Google search."""
    t = target.strip()
    if " " not in t and re.match(r"^https?://", t, re.I):
        return t  # already a full URL, whatever it is
    if " " not in t and _LOCAL.match(t):
        return "http://" + t  # local dev servers don't use https
    if " " not in t and _DOMAIN.match(t):
        return "https://" + t
    if tube := re.fullmatch(r"(?:https?://)?(?:www\.)?youtube(?:\.com)?/?\s+(?:search\s+(?:for\s+)?)?(.+)", t, re.I):
        return youtube_results(tube[1])  # "youtube.com MrBeast"
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(t)


def youtube_results(words: str) -> str:
    return "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": words})


def show_page(url: str) -> str:
    """Open an address on Vedant's own screen, so the user's browser stays as it is. Says where it went."""
    st = ctx.stage
    if st is not None and st.open(url):
        return "on my screen"
    webbrowser.open(url)
    return "in the default browser"


def step_aside() -> None:
    """Something opens on the laptop itself: get Vedant's full screen out of the way, or nobody would see it."""
    st = ctx.stage
    if st is not None and st.shown:
        st.hide()
        time.sleep(0.25)  # until the window behind it has come to the front


def open_website(target: str, browser: str = "", incognito: bool = False) -> str:
    """Open a website, a URL, or a Google search, on Vedant's own screen.

    Args:
        target: A URL or domain (youtube.com), or words to search for. For a YouTube
            search use https://www.youtube.com/results?search_query=<words>.
        browser: Only if they asked for their own browser by name ("in Chrome"): chrome, edge, firefox, brave or opera.
        incognito: Open a private window.
    """
    url = to_url(target)
    name = BROWSERS.get(browser.strip().lower(), "") if browser else ""
    if browser and not name:
        return f"I don't know a browser called {browser}. Use chrome, edge, firefox, brave or opera."
    if not name and not incognito:
        return f"Opened {url} {show_page(url)}."
    name = name or "msedge"
    exe = browser_exe(name)
    if not exe:
        return f"{browser or 'Edge'} doesn't seem to be installed."
    flag = {"msedge": "--inprivate", "firefox": "-private-window"}.get(name, "--incognito")
    step_aside()
    subprocess.Popen([exe] + ([flag] if incognito else []) + [url])
    return f"Opened {url} in {browser or 'Edge'}{' (private)' if incognito else ''}."


def broken(url: str, timeout: float = 3.0) -> int:
    """404 and the like if there's no page at that address, else 0. Slow or shy sites count as fine."""
    try:
        urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout).close()
    except urllib.error.HTTPError as e:
        return e.code if e.code in (404, 410) or e.code >= 500 else 0
    except Exception:
        return 0
    return 0


def check_later(name: str, url: str) -> None:
    """After opening one of the user's own sites: say so if there's nothing at the address I have."""
    import threading

    def look():
        code = broken(url, 6.0)
        if code:
            log.info("%s answers %d at %s", name, code, url)
            ctx.announce(f"The address I have for {name} shows an error {code}. It may have moved. Tell me the new one.")

    threading.Thread(target=look, daemon=True, name="site-check").start()


_VIDEO = re.compile(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', re.S)


def youtube_search(query: str, timeout: float = 5.0) -> list[tuple[str, str]]:
    """[(video id, title)] for a YouTube search, adverts left out. No key or account needed."""
    req = urllib.request.Request(
        "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": query}),
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept-Language": "en"})
    page = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")
    return [(m[1], json.loads(f'"{m[2]}"')) for m in _VIDEO.finditer(page)][:10]


def play_on_youtube(query: str, browser: str = "") -> str:
    """Play a song, music or a video on YouTube straight away: finds the best match and starts it.
    Use for "play ... on YouTube" and "put on some lofi". Not for a video that's already open.

    Args:
        query: What to play, e.g. "lofi hip hop", "Never Gonna Give You Up".
        browser: Only if they asked for their own browser by name ("in my Chrome"), e.g. "chrome".
    """
    go = (lambda url: open_website(url, browser)) if browser else show_page
    try:
        found = youtube_search(query)
    except Exception as e:
        log.info("YouTube search failed: %s", str(e)[:120])
        found = []
    if not found:
        go("https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": query}))
        return f"I couldn't pick one, so I opened the YouTube results for {query}."
    go(f"https://www.youtube.com/watch?v={found[0][0]}")
    title = re.sub(r"\s*[\[(【|/•].*$", "", found[0][1]).strip(" -–.") or query
    return f"Playing {title[:70]}."


def browser_exe(name: str) -> str | None:
    """Find a browser's .exe from the Windows 'App Paths' registry keys."""
    import winreg

    sub = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}.exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, sub) as key:
                path = winreg.QueryValue(key, None)
                if path:
                    return path.strip('"')
        except OSError:
            continue
    return None


def _gemini_search(query: str) -> str | None:
    """Google Search through Gemini. Only the search model gets free search on this tier,
    so if it's resting (quota used up) we return None and DuckDuckGo takes over."""
    from google.genai import types

    if ctx.gemini is None:
        return None
    search_model = ctx.settings.get("search_model", "gemini-2.5-flash")
    if ctx.gemini.is_resting(search_model):
        return None
    models = [search_model]
    cfg = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())])
    prompt = (
        "Search the web and answer with current, specific facts (numbers, dates, names). "
        "Say how recent the information is when it matters. Question: " + query
    )
    try:
        resp = ctx.gemini.generate(prompt, cfg, models)
    except Exception as e:
        log.warning("grounded search failed: %s", str(e)[:200])
        return None
    if resp is None or not resp.text:
        return None
    sources = []
    try:
        meta = resp.candidates[0].grounding_metadata
        for chunk in (meta.grounding_chunks or [])[:5]:
            if chunk.web and chunk.web.title:
                sources.append(chunk.web.title)
    except (AttributeError, IndexError, TypeError):
        pass
    text = resp.text.strip()
    if sources:
        text += "\nSources: " + ", ".join(dict.fromkeys(sources))
    return text


def _ddg_search(query: str) -> str:
    from ddgs import DDGS

    results = DDGS().text(query, max_results=6)
    if not results:
        return "No web results found."
    lines = [f"- {r.get('title')}: {r.get('body')} ({r.get('href')})" for r in results]
    return "Web results (DuckDuckGo):\n" + "\n".join(lines)


def search_web(query: str) -> str:
    """Look something up on the live web: news, scores, prices, release dates,
    anything recent or that you are not sure about. Returns facts with sources.

    Args:
        query: What to look up, as a clear search question.
    """
    try:
        answer = _gemini_search(query)
        if answer:
            return answer
    except Exception as e:
        log.warning("Gemini search failed, falling back to DuckDuckGo: %s", e)
    try:
        return _ddg_search(query)
    except Exception as e:
        return f"Web search failed: {e}"
