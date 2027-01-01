"""Opening apps and games (Start menu, Steam, Epic), closing them, switching windows."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz, process

log = logging.getLogger("vedant.apps")

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class App:
    name: str
    kind: str  # "app" | "steam" | "epic" | "builtin"
    target: str  # AppID, steam id, epic URL, or a command

    def launch(self) -> None:
        from .web import step_aside

        step_aside()  # a real program opens on the laptop, behind Vedant's full screen
        if self.name.lower() == "google chrome" and open_chrome():
            return
        if self.kind == "app":
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{self.target}"])
        elif self.kind == "steam":
            os.startfile(f"steam://rungameid/{self.target}")
        elif self.kind == "epic":
            os.startfile(self.target)
        else:
            os.startfile(self.target)


BUILTINS = [
    App("Settings", "builtin", "ms-settings:"),
    App("File Explorer", "builtin", "explorer.exe"),
    App("Task Manager", "builtin", "taskmgr.exe"),
    App("Control Panel", "builtin", "control.exe"),
    App("Recycle Bin", "builtin", "shell:RecycleBinFolder"),
    App("Downloads folder", "builtin", str(Path.home() / "Downloads")),
    App("Command Prompt", "builtin", "cmd.exe"),
]
ALIASES = {
    "vscode": "visual studio code", "vs code": "visual studio code", "code": "visual studio code",
    "chrome": "google chrome", "explorer": "file explorer", "files": "file explorer",
    "my files": "file explorer", "terminal": "windows terminal", "wt": "windows terminal", "cmd": "command prompt",
    "store": "microsoft store", "calc": "calculator", "edge": "microsoft edge",
    "ppt": "powerpoint", "insta": "instagram", "yt music": "youtube music",
}
SKIP_NAMES = re.compile(r"uninstall|readme|help|release notes|documentation|website|redistributable"
                        r"|steamworks common", re.I)


# ---------- Chrome profiles ----------

def chrome_profiles() -> tuple[dict[str, str], str]:
    """({"Profile 5": "Sudarsun", ...}, the folder of the last profile used)."""
    f = Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/User Data/Local State"
    try:
        prof = json.loads(f.read_text(encoding="utf-8")).get("profile", {})
        names = {d: str(v.get("name") or d).split("@")[0] for d, v in prof.get("info_cache", {}).items()}
    except (OSError, ValueError, AttributeError):
        return {}, ""
    last = prof.get("last_used") or ""
    return names, last if last in names else ""


def find_chrome_profile(name: str = "") -> tuple[str, str] | None:
    """(folder, name) of the profile meant, or of the usual one when no name is given."""
    from ..context import ctx

    names, last = chrome_profiles()
    want = name.strip() or str((ctx.settings or {}).get("chrome_profile") or "").strip()
    if want:
        order = sorted(names, key=lambda d: d != last)  # two with one name: the one used last
        best = max(order, key=lambda d: fuzz.ratio(want.lower(), names[d].lower()), default=None)
        if best and fuzz.ratio(want.lower(), names[best].lower()) >= 70:
            return best, names[best]
        if name.strip():
            return None
    return (last, names[last]) if last else None


def open_chrome(profile: str = "") -> bool:
    """Open Chrome straight in a profile. Without one, Chrome can stop at "Who's using Chrome?"."""
    from .web import browser_exe

    exe, hit = browser_exe("chrome"), find_chrome_profile(profile)
    if not exe or not hit:
        return False
    subprocess.Popen([exe, f"--profile-directory={hit[0]}"])
    return True


# ---------- index ----------

def _start_apps() -> list[App]:
    cmd = "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
    data = json.loads(r.stdout or "[]")
    if isinstance(data, dict):
        data = [data]
    return [App(d["Name"], "app", d["AppID"]) for d in data
            if d.get("Name") and d.get("AppID") and not SKIP_NAMES.search(d["Name"])]


def steam_libraries() -> list[Path]:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except OSError:
        return []
    libs = [steam]
    vdf = steam / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        for m in re.finditer(r'"path"\s+"(.+?)"', vdf.read_text(encoding="utf-8", errors="ignore")):
            libs.append(Path(m.group(1).replace("\\\\", "\\")))
    return list(dict.fromkeys(libs))


def parse_acf(text: str) -> tuple[str, str] | None:
    appid = re.search(r'"appid"\s+"(\d+)"', text)
    name = re.search(r'"name"\s+"(.+?)"', text)
    return (appid.group(1), name.group(1)) if appid and name else None


def _steam_games() -> list[App]:
    games = []
    for lib in steam_libraries():
        for acf in (lib / "steamapps").glob("appmanifest_*.acf"):
            parsed = parse_acf(acf.read_text(encoding="utf-8", errors="ignore"))
            if parsed and not SKIP_NAMES.search(parsed[1]) and parsed[0] != "228980":
                games.append(App(parsed[1], "steam", parsed[0]))
    return games


def _epic_games() -> list[App]:
    folder = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests"
    games = []
    for item in folder.glob("*.item"):
        try:
            d = json.loads(item.read_text(encoding="utf-8", errors="ignore"))
        except ValueError:
            continue
        if d.get("DisplayName") and d.get("AppName"):
            url = (f"com.epicgames.launcher://apps/{d.get('CatalogNamespace', '')}%3A"
                   f"{d.get('CatalogItemId', '')}%3A{d['AppName']}?action=launch&silent=true")
            games.append(App(d["DisplayName"], "epic", url))
    return games


def _desktop_shortcuts() -> list[App]:
    """Shortcuts on your Desktop (including a OneDrive Desktop) and the Public Desktop."""
    from .files import known_folder

    folders = {known_folder("desktop"), Path.home() / "Desktop",
               Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"}
    apps = []
    for folder in filter(None, folders):
        if folder.exists():
            for f in folder.iterdir():
                if f.suffix.lower() in (".lnk", ".url", ".exe") and not SKIP_NAMES.search(f.stem):
                    apps.append(App(f.stem, "builtin", str(f)))
    return apps


def _custom_apps() -> list[App]:
    """Apps you add yourself in config.json: "custom_apps": {"Godot": "C:/path/Godot.exe"}."""
    from ..context import ctx

    custom = (ctx.settings or {}).get("custom_apps", {}) or {}
    return [App(name, "builtin", path) for name, path in custom.items()]


class AppIndex:
    def __init__(self):
        self._apps: list[App] = []
        self._built = 0.0
        self._lock = threading.Lock()

    def build(self) -> list[App]:
        apps: list[App] = []
        for source in (_custom_apps, _steam_games, _epic_games, _start_apps, _desktop_shortcuts):
            try:
                apps += source()
            except Exception as e:
                log.warning("app source %s failed: %s", source.__name__, e)
        apps += BUILTINS
        seen, unique = set(), []
        for a in apps:  # games first, so a Steam game wins over its Start-menu shortcut
            if a.name.lower() not in seen:
                seen.add(a.name.lower())
                unique.append(a)
        with self._lock:
            self._apps, self._built = unique, time.time()
        log.info("indexed %d apps and games", len(unique))
        return unique

    def apps(self) -> list[App]:
        if not self._apps or time.time() - self._built > 600:
            self.build()
        return self._apps

    def set(self, apps: list[App]) -> None:  # for tests
        self._apps, self._built = apps, time.time()


INDEX = AppIndex()


def match_app(query: str, apps: list[App]) -> tuple[App | None, list[str]]:
    """Best match for a spoken app name, plus close alternatives when unsure."""
    q = query.lower().strip()
    for word in ("the app", "app", "the game", "game", "please"):
        q = re.sub(rf"\b{word}\b", "", q).strip()
    q = ALIASES.get(q, q)
    by_name = {a.name.lower(): a for a in apps}
    if q in by_name:
        return by_name[q], []
    # Whole-name similarity (catches typos: "discrod") or all words present ("visual studio").
    # Not partial matching: that turned "photoshop" into "Photos".
    hits = process.extract(q, list(by_name), scorer=_app_score, limit=4)
    if not hits or hits[0][1] < 85:
        return None, [h[0] for h in hits if h[1] >= 60]
    return by_name[hits[0][0]], []


def _app_score(a: str, b: str, **kwargs) -> float:
    return max(fuzz.ratio(a, b), fuzz.token_set_ratio(a, b))


# ---------- tools ----------

def open_app(name: str, profile: str = "") -> str:
    """Open an installed app or game (Steam and Epic games included), or a Windows tool
    like Settings, File Explorer, Task Manager or the Recycle Bin.

    Args:
        name: The app or game name as the user said it, e.g. "spotify", "vs code", "valorant".
        profile: Only for Chrome: which profile to open, e.g. "Work". Empty = the usual one. Also
            use this when the user picks a name on the "Who's using Chrome?" screen.
    """
    if profile and ALIASES.get(name.lower().strip(), name.lower().strip()) == "google chrome":
        hit = find_chrome_profile(profile)
        if hit is None:
            return f"No Chrome profile is called {profile}. Profiles: {', '.join(chrome_profiles()[0].values())}."
        return f"Opened Chrome with the {hit[1]} profile." if open_chrome(profile) else "Chrome isn't installed."
    app, maybe = match_app(name, INDEX.apps())
    if app is None:
        hint = f" Close matches: {', '.join(maybe)}." if maybe else ""
        return f"I couldn't find an app or game called {name}.{hint}"
    app.launch()
    if app.name.lower() == "google chrome" and (hit := find_chrome_profile()):
        return f"Opened Chrome with the {hit[1]} profile. Nothing left to choose."
    label = {"steam": " (Steam)", "epic": " (Epic Games)"}.get(app.kind, "")
    return f"Launched {app.name}{label}."


def list_apps(contains: str = "", games_only: bool = False) -> str:
    """List installed apps and games, to recommend something or find the exact name.

    Args:
        contains: Optional words the name must contain.
        games_only: Only Steam and Epic games.
    """
    apps = INDEX.apps()
    if games_only:
        apps = [a for a in apps if a.kind in ("steam", "epic")]
    if contains:
        apps = [a for a in apps if contains.lower() in a.name.lower()]
    if not apps:
        return "Nothing matched."
    names = sorted(f"{a.name}{' [game]' if a.kind in ('steam', 'epic') else ''}" for a in apps)
    return f"{len(names)} found: " + "; ".join(names[:150])


PROTECTED_PROCS = {"explorer.exe", "csrss.exe", "winlogon.exe", "svchost.exe", "dwm.exe",
                   "lsass.exe", "system", "python.exe", "pythonw.exe", "services.exe", "smss.exe"}


def _windows():
    import pygetwindow as gw

    skip = {"Program Manager", "Vedant HUD", "Vedant", "Windows Input Experience", "Windows Widgets"}
    return [w for w in gw.getAllWindows() if w.title.strip() and w.title not in skip and w.visible]


_BROWSER_NAMES = {"browser", "chrome", "google chrome", "edge", "microsoft edge", "firefox", "mozilla firefox",
                  "brave", "opera", "vivaldi"}


def _pages(q: str, wins: list) -> list:
    """Browser windows showing this page ("youtube"), unless they asked for the browser itself."""
    from . import pilot

    if q in _BROWSER_NAMES or len(q) < 3:
        return []
    return [w for w in wins if pilot.browser_of(w.title)
            and fuzz.partial_ratio(q, pilot.page_of(w.title).lower()) >= 85]


def _close_tabs(q: str, wins: list) -> str:
    """Close just the tab that's showing. Closing the window took every other tab with it."""
    import pyautogui

    from . import pilot

    closed = 0
    for w in wins:
        hwnd = w._hWnd
        if not pilot.bring_to_front(hwnd):
            time.sleep(0.3)
        before = pilot.title_of(hwnd)
        if pilot.front_window() != hwnd or fuzz.partial_ratio(q, pilot.page_of(before).lower()) < 85:
            continue  # not in front, or another page by now: Ctrl+W would close the wrong thing
        pyautogui.hotkey("ctrl", "w")
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            now = pilot.title_of(hwnd)  # "" once the window is gone (it was the last tab)
            if not now or pilot.page_of(now) != pilot.page_of(before):
                closed += 1
                break
            time.sleep(0.1)
    if not closed:
        return f"I tried to close the {q} tab, but it's still open. The page may be asking something."
    return f"Closed {'the ' + q + ' tab' if closed == 1 else f'{closed} {q} tabs'}. Any other tabs are still open."


_A_VIDEO = re.compile(r"(?:(?:the|this|that|my|youtube|playing) )*(?:video|movie|clip|show|song|music video)")


def _close_video(wins: list) -> str:
    """"Close the video": its tab, never the browser. Once that took every other tab with it."""
    from . import pilot, video

    hit = video._player()
    if hit is None:
        return "Nothing called video is open."
    w = next((w for w in wins if w._hWnd == hit[0]), None)
    if w is None or not pilot.browser_of(w.title):  # VLC and the like
        if w is not None:
            w.close()
        return "Closed the video." if w is not None else "Nothing called video is open."
    done = _close_tabs(hit[1], [w])
    return "Closed the video. Your other tabs are still open." if done.startswith("Closed") else done


def _whole_browser(q: str, wins: list) -> str:
    """Closing a browser closes every tab in it, so check first, unless they said its name themselves.
    "" = go ahead."""
    from ..context import ctx
    from . import page, pilot

    if q not in _BROWSER_NAMES or re.search(r"\b(?:browsers?|chrome|edge|firefox|brave|opera|vivaldi)\b", ctx.request, re.I):
        return ""
    mine = [w for w in wins if pilot.browser_of(w.title) and (q == "browser" or fuzz.partial_ratio(q, w.title.lower()) >= 85)]
    n = page.tab_count([w._hWnd for w in mine]) if mine else 0
    if n > 1 and not ctx.confirm(f"Close the whole browser, with all {n} tabs?", ""):
        return "The user said no, so the browser stays open. To close one tab, use close_tabs."
    return ""


def _close_own(q: str) -> str:
    """The tab with that name on Vedant's own screen. "" if it isn't about one of those."""
    from ..context import ctx

    st = ctx.stage
    if st is None or not st.ready or not st.tabs or q in _BROWSER_NAMES:
        return ""
    if _A_VIDEO.fullmatch(q):
        tid = st.video_tab()
        gone = [t for t in st.tabs if t["id"] == tid]
    else:
        host = lambda t: (re.sub(r"^https?://(?:www\.)?|/.*$", "", t["url"])).lower()
        gone = [t for t in st.tabs if len(q) >= 3 and (fuzz.partial_ratio(q, t["title"].lower()) >= 88 or q.replace(" ", "") in host(t))]
    if not gone:
        return ""
    if not st.ask("close", ids=[t["id"] for t in gone]):
        return f"I couldn't close {q}."
    return "Closed the video." if _A_VIDEO.fullmatch(q) else f"Closed {q if len(gone) == 1 else f'{len(gone)} {q} tabs'}."


def close_app(name: str) -> str:
    """Close an app or window politely (it can still ask to save unsaved work). For a website or a video
    open in a browser, only its tab is closed. For several tabs, or all but some, use close_tabs. If nothing has
    that name, tell the user; never close something else instead.

    Args:
        name: The app name, the website, or part of the window title, e.g. "chrome", "notepad", "youtube".
    """
    import psutil

    q_raw = name.strip().lower()
    if not q_raw:
        return "Give the name of the app to close."
    mine = _close_own(q_raw)
    if mine:
        return mine
    wins = _windows()
    if _A_VIDEO.fullmatch(q_raw):
        return _close_video(wins)
    if re.fullmatch(r"(?:(?:the|this|current|browser) )*(?:tab|page|website|web page)", q_raw):
        from .page import close_tabs

        return close_tabs(close="this")
    whole = _whole_browser(q_raw, wins)
    if whole:
        return whole
    pages = _pages(q_raw, wins)
    if pages:
        ids = {id(w) for w in pages}
        apart = [w for w in wins if id(w) not in ids and len(q_raw) >= 3 and fuzz.partial_ratio(q_raw, w.title.lower()) >= 85]
        if not apart:  # else there's a real app with that name: close that one, not the page
            return _close_tabs(q_raw, pages)
        wins = apart
    titles_low = [w.title.lower() for w in wins]
    if len(q_raw) >= 3:
        hit = process.extractOne(q_raw, titles_low, scorer=fuzz.partial_ratio) if titles_low else None
        if hit and hit[1] >= 85:
            closed = [w for w in wins if fuzz.partial_ratio(q_raw, w.title.lower()) >= 85]
            for w in closed:
                try:
                    w.close()
                except Exception:
                    pass
            return f"Closed {len(closed)} window(s): " + "; ".join(w.title for w in closed[:5])
    else:
        closed = [w for w in wins if q_raw in re.findall(r"[a-z0-9]+", w.title.lower())]
        if closed:
            for w in closed:
                try:
                    w.close()
                except Exception:
                    pass
            return f"Closed {len(closed)} window(s): " + "; ".join(w.title for w in closed[:5])
    q = q_raw.replace(" ", "")
    exes = set()
    for p in psutil.process_iter(["name"]):
        exe = p.info["name"]
        if not exe or exe.lower() in PROTECTED_PROCS:
            continue
        stem = exe.lower().removesuffix(".exe").replace(" ", "")
        if q == stem or (len(q) >= 4 and q in stem):
            exes.add(exe)
    if not exes:
        return f"Nothing called {name} is open."
    for exe in exes:
        subprocess.run(["taskkill", "/IM", exe], capture_output=True, creationflags=NO_WINDOW)
    return f"Asked {', '.join(exes)} to close."


def list_open_windows() -> str:
    """List the windows that are open right now."""
    titles = [w.title for w in _windows()]
    return "Open windows: " + "; ".join(titles) if titles else "No windows are open."


def switch_to_window(name: str) -> str:
    """Bring an open window to the front.

    Args:
        name: Part of the window title or the app name.
    """
    wins = _windows()
    hit = process.extractOne(name, [w.title for w in wins], scorer=fuzz.partial_ratio) if wins else None
    if not hit or hit[1] < 85:
        from .page import show_tab

        shown = show_tab(name)  # it may be a tab behind the one that shows
        if shown:
            return shown
    if not hit or hit[1] < 70:
        return f"No open window matches {name}."
    from .web import step_aside

    win = wins[hit[2]]
    step_aside()
    try:
        if win.isMinimized:
            win.restore()
        win.minimize()  # Windows blocks a background app from just stealing focus;
        win.restore()   # minimize + restore gets around that.
        win.activate()
    except Exception:
        pass
    return f"Switched to {win.title}."
