"""Run the user's own projects: web apps start their dev server and open in the browser,
static sites open directly, Godot games launch."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from ..context import ctx

_NOISE = re.compile(r"\b(my|the|website|web site|site|web app|app|project|game|local(ly)?|server)\b", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", " ", s).strip().lower()


def project_dirs() -> list[Path]:
    out = []
    for folder in ctx.settings.get("project_folders", []) if ctx.settings else []:
        try:
            out += [d for d in Path(folder).iterdir() if d.is_dir() and not d.name.startswith(".")]
        except OSError:
            pass
    return out


def find_project(name: str) -> Path | None:
    """Best matching project folder for a (possibly misheard) name, or None."""
    from rapidfuzz import fuzz

    p = Path(name)
    if p.is_absolute() and p.is_dir():
        return p
    want = _norm(_NOISE.sub(" ", name))
    if not want:
        return None
    best, score = None, 0.0
    for d in project_dirs():
        have = _norm(d.name)
        s = max(fuzz.ratio(want, have), fuzz.token_set_ratio(want, have),
                fuzz.ratio(want.replace(" ", ""), have.replace(" ", "")))
        if s > score:
            best, score = d, s
    return best if score >= 70 else None


# Seconds to wait for a dev server while the user waits; after that it's watched in the background.
WAIT_HERE = 8
CONSOLE = {"conhost.exe", "openconsole.exe", "windowsterminal.exe"}
SERVERS = {"node.exe", "python.exe", "pythonw.exe", "bun.exe", "deno.exe", "workerd.exe", "php.exe", "ruby.exe"}


def named_project(name: str) -> Path | None:
    """The project they clearly named ("ember sanctum"), not just something close to it."""
    from rapidfuzz import fuzz

    want = _norm(_NOISE.sub(" ", name)).replace(" ", "")
    if len(want) < 4:
        return None
    dirs = {d: _norm(_NOISE.sub(" ", _norm(d.name))).replace(" ", "") for d in project_dirs()}
    best = max(dirs, key=lambda d: fuzz.ratio(want, dirs[d]), default=None)
    return best if best is not None and fuzz.ratio(want, dirs[best]) >= 88 else None


def _ports_of(pids: set[int]) -> dict[int, str]:
    """{port: address to reach it on} for every port these processes are serving."""
    import psutil

    out: dict[int, str] = {}
    for c in psutil.net_connections(kind="tcp"):
        if c.status == psutil.CONN_LISTEN and c.pid in pids:
            host = "[::1]" if ":" in c.laddr.ip else "127.0.0.1"
            if out.get(c.laddr.port) != "127.0.0.1":
                out[c.laddr.port] = host
    return out


def _family(pid: int) -> tuple[set[int], bool]:
    """(the process and everything it started, whether any of it is more than a console window)."""
    import psutil

    try:
        kids = psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return {pid}, False
    working = False
    for k in kids:
        try:
            working = working or k.name().lower() not in CONSOLE
        except psutil.Error:
            pass
    return {pid} | {k.pid for k in kids}, working


def _serves_page(port: int, host: str = "127.0.0.1") -> bool:
    """True when a web page answers there (not an inspector or an API port)."""
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://{host}:{port}/", timeout=3) as r:
            return "html" in r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:  # e.g. a 404 page: still a website
        return "html" in e.headers.get("Content-Type", "")
    except (OSError, ValueError):
        return False


def _page_port(ports: dict[int, str], expected: int) -> int | None:
    """The port with the project's page on it: the expected one first, else whichever has one."""
    for port in sorted(ports, key=lambda n: (n != expected, n)):
        if _serves_page(port, ports[port]):
            return port
    return None


def running_port(folder: Path, expected: int = 0) -> int | None:
    """The port this project is already running on, if its server is up."""
    import psutil

    pids, root = set(), folder.resolve()
    for proc in psutil.process_iter(["pid", "name"]):
        if (proc.info["name"] or "").lower() not in SERVERS or proc.info["pid"] == os.getpid():
            continue
        try:
            cwd = Path(proc.cwd()).resolve()
        except (psutil.Error, OSError):
            continue
        if cwd == root or root in cwd.parents:
            pids.add(proc.info["pid"])
    return _page_port(_ports_of(pids), expected) if pids else None


def _wait_ready(pid: int, expected: int, seconds: float) -> int | str | None:
    """The port once the page is up, "stopped" if the server quit, or None if time ran out."""
    deadline, empty = time.monotonic() + seconds, 0
    while time.monotonic() < deadline:
        pids, working = _family(pid)
        port = _page_port(_ports_of(pids), expected)
        if port:
            return port
        empty = 0 if working else empty + 1
        if empty >= 5:  # only the console window is left: the command ended
            return "stopped"
        time.sleep(1)
    return None


def plan(folder: Path) -> dict:
    """Work out how to start a project: {"kind": web|static|godot|none, ...}."""
    if (folder / "project.godot").exists():
        return {"kind": "godot"}
    readme = ""
    for r in ("README.md", "readme.md", "README.txt"):
        if (folder / r).exists():
            readme = (folder / r).read_text(encoding="utf-8", errors="ignore")
            break
    pkg = folder / "package.json"
    scripts = {}
    if pkg.exists():
        try:
            scripts = json.loads(pkg.read_text(encoding="utf-8")).get("scripts", {}) or {}
        except ValueError:
            scripts = {}
    for name in ("dev", "start", "serve"):
        if name in scripts:
            script = scripts[name]
            m = (re.search(r"(?:-l|--port|-p)\s+(\d{2,5})", script)
                 or re.search(r"localhost:(\d{2,5})", readme))
            port = int(m.group(1)) if m else (5173 if "vite" in script
                                              else 8787 if "wrangler" in script else 3000)
            cmd = ("npm install; " if not (folder / "node_modules").exists() else "")
            cmd += "npm start" if name == "start" else f"npm run {name}"
            return {"kind": "web", "command": cmd, "port": port, "script": script}
    for page in ("index.html", "site/index.html", "public/index.html", "dist/index.html"):
        if (folder / page).exists():
            return {"kind": "static", "page": folder / page}
    if (folder / "manage.py").exists():
        return {"kind": "web", "command": "python manage.py runserver", "port": 8000, "script": ""}
    return {"kind": "none"}


def _godot_exe() -> str | None:
    custom = (ctx.settings or {}).get("custom_apps", {}) or {}
    for k, v in custom.items():
        if "godot" in k.lower() and Path(v).exists():
            return v
    return None


def _open_game(folder: Path) -> int | None:
    """The window of this Godot game if it's already open (not the editor, not a hidden test run)."""
    import psutil

    from . import pilot

    want = str(folder.resolve()).lower().rstrip("\\/")
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        args = [str(a) for a in p.info["cmdline"] or []]
        if not (p.info["name"] or "").lower().startswith("godot") or {"-e", "--editor", "--headless"} & set(args):
            continue
        try:
            there = str(Path(args[args.index("--path") + 1]).resolve()).lower().rstrip("\\/")
        except (ValueError, IndexError, OSError):
            continue
        windows = pilot.windows_of(p.info["pid"]) if there == want else []
        if windows:
            return windows[0]
    return None


def run_project(name: str) -> str:
    """Run one of the user's own projects (from their project folders): launch a Godot game,
    start a web app and open it in the browser, or open a static site. Use
    this when the user asks to open, run, start or see the website/app/game of one of their
    projects that has no live URL. Names may be misheard ("say I'm library" = siam-library).

    Args:
        name: The project's folder name or what the user called it.
    """
    folder = find_project(name)
    if folder is None:
        names = ", ".join(d.name for d in project_dirs()) or "none found"
        return f"No project matches {name!r}. Projects: {names}."
    how = plan(folder)
    kind = how["kind"]
    if kind == "godot":
        exe = _godot_exe()
        if not exe:
            return f"{folder.name} is a Godot project, but I don't know where Godot is (custom_apps)."
        game = re.sub(r"[-_]+", " ", folder.name).title()
        window = _open_game(folder)
        if window:
            from . import pilot, web

            web.step_aside()
            pilot.bring_to_front(window)
            return f"The game {game} was already open, so I brought it to the front."
        from .web import step_aside

        step_aside()
        subprocess.Popen([exe, "--path", str(folder)])
        return f"Started the game {game}. It opens in its own window."
    if kind == "static":
        from .web import show_page

        show_page(Path(how["page"]).resolve().as_uri())
        return f"Opened {folder.name} ({how['page'].relative_to(folder)}) in the browser."
    if kind == "none":
        return f"I couldn't tell how to start {folder.name}: no package.json, index.html or Godot project."
    from .web import open_website

    label = re.sub(r"[-_]+", " ", folder.name).title()
    port = running_port(folder, how["port"])
    if port:
        open_website(f"http://localhost:{port}")
        return f"{label} was already running, so I opened it (port {port})."
    if not ctx.ask_permission("projects", f"Start {folder.name} locally?",
                              f"{how['command']}   (in {folder})"):
        return "The user said no, so I didn't start it."
    # Vedant opens the page itself, so ask the server not to open a second tab.
    env = dict(os.environ, BROWSER="none", NO_OPEN="1")
    proc = subprocess.Popen(["powershell", "-NoExit", "-NoProfile", "-Command", how["command"]],
                            cwd=str(folder), env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)

    def finish(got: int | str | None) -> str:
        if isinstance(got, int):
            open_website(f"http://localhost:{got}")
            return f"{label} is running, and I opened it (port {got})."
        if got == "stopped":
            return f"{label} didn't start: its window shows the error."
        return f"{label} still has no page up. Check its window for an error."

    got = _wait_ready(proc.pid, how["port"], WAIT_HERE)
    if got is not None:
        return finish(got)
    longer = 240 if how["command"].startswith("npm install") else 60
    threading.Thread(target=lambda: ctx.announce(finish(_wait_ready(proc.pid, how["port"], longer))),
                     daemon=True, name="project-start").start()
    return f"{label} is still starting. It will open by itself, and I'll tell you when it's ready."
