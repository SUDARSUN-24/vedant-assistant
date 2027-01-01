"""Finding, opening, moving and (safely) deleting files."""
from __future__ import annotations

import ctypes
import fnmatch
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

from ..context import ctx

KNOWN_FOLDERS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "screenshots": "B7BEDE81-DF94-4682-A7D8-57A52620B86F",
}
# How people say them.
FOLDER_NAMES = {"screenshot": "screenshots", "screen shots": "screenshots", "screen shot": "screenshots",
                "picture": "pictures", "photos": "pictures", "download": "downloads", "document": "documents",
                "docs": "documents", "video": "videos"}
_FOLDER_WORDS = re.compile(r"\b(?:my|the|section|folder|folders|directory)\b")
FILE_TYPES = {
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".svg"},
    "video": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv"},
    "audio": {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"},
    "document": {".pdf", ".doc", ".docx", ".txt", ".md", ".ppt", ".pptx", ".xls", ".xlsx", ".csv"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "installer": {".exe", ".msi"},
    "code": {".py", ".js", ".ts", ".html", ".css", ".java", ".c", ".cpp", ".json"},
}
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", "appdata", "$recycle.bin",
             "site-packages", ".cache", ".next", "dist", "build", ".godot"}
SEARCH_SECONDS = 8.0


class _GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_ulong), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort),
                ("d4", ctypes.c_ubyte * 8)]


def known_folder(name: str) -> Path | None:
    """The real Desktop/Downloads/... path, even when OneDrive has moved it."""
    guid = KNOWN_FOLDERS.get(name.lower().strip())
    if not guid:
        return None
    u = uuid.UUID(guid)
    g = _GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
    out = ctypes.c_wchar_p()
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            path = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return Path(path)
    except (AttributeError, OSError):
        pass
    fallback = Path.home() / name.capitalize()
    return fallback if fallback.exists() else None


def _my_home(path: str) -> str:
    """AI models invent the user name: "C:/Users/yourname/Pictures/x" -> "Pictures/x"."""
    m = re.match(r"[a-z]:[\\/]+users[\\/]+([^\\/]+)[\\/]+(.+)$", path, re.I)
    if m and m[1].lower() not in ("public", Path.home().name.lower()) and not Path(path[:m.start(2)]).exists():
        return m[2]
    return path


def resolve_folder(folder: str) -> Path:
    """'downloads', 'my desktop', 'Pictures/Screenshots', '~/x' or a full path -> a real Path."""
    f = _my_home(folder.strip().strip('"'))
    known = known_folder(folder_key(f))
    if known:
        return known
    first, *rest = re.split(r"[\\/]+", f) or [f]
    if rest and (known := known_folder(folder_key(first))):  # "Pictures\\Screenshots"
        return known.joinpath(*[r for r in rest if r])
    return Path(os.path.expandvars(os.path.expanduser(f)))


def folder_key(said: str) -> str:
    """'My screenshot section' -> 'screenshots'."""
    key = " ".join(_FOLDER_WORDS.sub(" ", said.lower()).split())
    return FOLDER_NAMES.get(key, key)


def existing(path: str) -> Path:
    """Like resolve_folder, for something that should be there already. The AI makes up the user
    part ("C:/Users/Default/Pictures/Screenshots"), and OneDrive moves Pictures and Desktop."""
    p = resolve_folder(path)
    if p.exists():
        return p
    m = re.match(r"^(?:[a-z]:)?[\\/]+users[\\/]+[^\\/]+[\\/]+(.+)$", str(p), re.I)
    if m:
        for other in (resolve_folder(m.group(1)), Path.home() / m.group(1)):
            if other.is_absolute() and other.exists():
                return other
    return p


def search_roots() -> list[Path]:
    roots = []
    for entry in ctx.settings.get("search_folders", []) if ctx.settings else []:
        name = entry.replace("~/", "").replace("~\\", "")
        p = known_folder(name) if entry.startswith("~") else None
        p = p or resolve_folder(entry)
        if p.exists() and p not in roots:
            roots.append(p)
    return roots or [Path.home()]


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _describe(p: Path) -> str:
    try:
        st = p.stat()
    except OSError:
        return str(p)
    when = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
    size = "folder" if p.is_dir() else _human(st.st_size)
    return f"{p} | {size} | {when}"


def _matches(name: str, query: str) -> bool:
    n = name.lower()
    q = query.lower().strip()
    if not q:
        return True
    if any(c in q for c in "*?"):
        return fnmatch.fnmatch(n, q)
    return all(word in n for word in q.split())


def _walk(root: Path, deadline: float):
    stack = [root]
    while stack and time.time() < deadline:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        if e.name.lower() not in SKIP_DIRS and not e.name.startswith("."):
                            stack.append(Path(e.path))
                        yield e, True
                    else:
                        yield e, False
        except (PermissionError, OSError):
            continue


def find_files(query: str = "", folder: str = "", file_type: str = "", sort: str = "newest",
               include_folders: bool = False) -> str:
    """Search the user's files and folders by name. Use before opening, moving or deleting files.

    Args:
        query: Words that must all be in the name, or a pattern like "*.pdf". Can be empty
            if file_type or folder narrows it down.
        folder: Where to look: downloads, desktop, documents, pictures, videos, music,
            screenshots, or a full path. Empty = all the usual user folders.
        file_type: image, video, audio, document, archive, installer, code, an extension
            like ".pdf", or "folder" for folders only.
        sort: newest, oldest, largest or name.
        include_folders: Also return folders whose names match.
    """
    roots = [existing(folder)] if folder else search_roots()
    only_folders = file_type.lower().strip(" .") in ("folder", "folders", "directory", "dir")
    if only_folders:
        file_type, include_folders = "", True
    for r in roots:
        if not r.exists():
            return f"The folder {r} doesn't exist."
    exts = FILE_TYPES.get(file_type.lower().rstrip("s"), None) if file_type else None
    if file_type and exts is None:
        exts = {file_type.lower() if file_type.startswith(".") else "." + file_type.lower()}
    deadline = time.time() + SEARCH_SECONDS
    plain = " ".join(_FOLDER_WORDS.sub(" ", query.lower()).split())  # "screenshot section" -> "screenshot"
    close: list[tuple[Path, os.stat_result]] = []  # only the plain words fit
    found: list[tuple[Path, os.stat_result]] = []
    if include_folders and not folder and (known := known_folder(folder_key(query))):
        return f"1 match(es), path | size | modified:\n{_describe(known)}"
    for root in roots:
        for entry, is_dir in _walk(root, deadline):
            if (is_dir and not include_folders) or (only_folders and not is_dir):
                continue
            if exts and (is_dir or Path(entry.name).suffix.lower() not in exts):
                continue
            fits = _matches(entry.name, query)
            if fits or (plain and _matches(entry.name, plain)):
                try:
                    (found if fits else close).append((Path(entry.path), entry.stat()))
                except OSError:
                    pass
            if len(found) >= 2000:
                break
    found = found or close
    if not found:
        what = "folders" if only_folders else "files"
        return f"No {what} matched in {', '.join(map(str, roots))}."
    key = {"largest": lambda f: -f[1].st_size, "oldest": lambda f: f[1].st_mtime,
           "name": lambda f: f[0].name.lower()}.get(sort, lambda f: -f[1].st_mtime)
    found.sort(key=key)
    timed_out = time.time() >= deadline
    lines = [_describe(p) for p, _ in found[:40]]
    head = f"{len(found)} match(es){' (search stopped early, there may be more)' if timed_out else ''}"
    return head + ", path | size | modified:\n" + "\n".join(lines)


def list_folder(folder: str, sort: str = "newest") -> str:
    """List what's inside a folder.

    Args:
        folder: downloads, desktop, documents, pictures, videos, music, screenshots, or a full path.
        sort: newest, largest or name.
    """
    p = existing(folder)
    if not p.is_dir():
        return f"{p} isn't a folder."
    items = []
    for child in p.iterdir():
        try:
            items.append((child, child.stat()))
        except OSError:
            pass
    key = {"largest": lambda f: -f[1].st_size, "name": lambda f: f[0].name.lower()}.get(
        sort, lambda f: -f[1].st_mtime)
    items.sort(key=key)
    lines = [_describe(c) for c, _ in items[:60]]
    return f"{p} has {len(items)} item(s):\n" + "\n".join(lines)


# What a browser can show by itself.
SHOWS = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".txt", ".md", ".mp4", ".webm", ".mp3", ".wav", ".ogg", ".m4a", ".html", ".htm"}


def open_path(path: str) -> str:
    """Open a file (pictures, PDFs, text, videos and sound open on Vedant's own screen), or a folder in File Explorer.

    Args:
        path: Full path to a file or folder, or a folder's name like downloads, screenshots or
            Pictures/Trip.
    """
    p = existing(path)
    if not p.exists():
        return f"{p} doesn't exist. Use find_files to get the exact path."
    from .web import step_aside

    st = ctx.stage
    if p.is_file() and p.suffix.lower() in SHOWS and st is not None and st.open(p.resolve().as_uri()):
        return f"Opened {p} on my screen."
    step_aside()
    os.startfile(str(p))
    return f"Opened {p}."


def _protected(p: Path) -> str | None:
    """Why a path must never be deleted, or None if it's fine."""
    from ..settings import ROOT

    rp = p.resolve()
    home = Path.home().resolve()
    sysroot = Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve()
    blocked = [sysroot, Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
               Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
               Path(os.environ.get("ProgramData", r"C:\ProgramData")), home / "AppData"]
    if rp == Path(rp.anchor) or rp == home:
        return "it's a whole drive or your user folder"
    temp = Path(tempfile.gettempdir()).resolve()
    if rp == temp:
        return "it's the Windows Temp folder itself"
    if temp in rp.parents and not (rp == ROOT or ROOT in rp.parents):
        return None  # temp files are fine to clear out
    for b in blocked:
        b = b.resolve()
        if rp == b or b in rp.parents:
            return f"it's inside {b}, which Windows or your apps need"
    for name in KNOWN_FOLDERS:
        k = known_folder(name)
        if k and rp == k.resolve():
            return f"it's your whole {name.capitalize()} folder"
    if rp == ROOT or ROOT in rp.parents:
        return "it's part of Vedant itself"
    return None


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    total = 0
    for root, _, fs in os.walk(p):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def delete_files(paths: list[str], reason: str = "") -> str:
    """Move files or folders to the Recycle Bin (never permanent). The user is asked to
    confirm first. Always use exact full paths from find_files or list_folder.

    Args:
        paths: Full paths of the files or folders to delete.
        reason: Short reason, e.g. "old installers in Downloads".
    """
    import send2trash

    if not paths:
        return "No paths given."
    ok, problems = [], []
    for raw in paths:
        p = Path(raw.strip().strip('"'))
        if not p.is_absolute():
            problems.append(f"{raw}: not a full path")
        elif not p.exists():
            problems.append(f"{raw}: doesn't exist")
        elif why := _protected(p):
            problems.append(f"{raw}: refused, {why}")
        else:
            ok.append(p)
    if not ok:
        return "Nothing deleted. " + "; ".join(problems)
    total = sum(_size(p) for p in ok)
    names = [p.name for p in ok]
    spoken = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    question = f"Delete {len(ok)} item{'s' if len(ok) != 1 else ''}, {_human(total)}: {spoken}?"
    detail = "To the Recycle Bin:\n" + "\n".join(str(p) for p in ok)
    if total > 5 * 1024 ** 3:
        detail += "\nWarning: this is very large and may be too big for the Recycle Bin."
    if not ctx.ask_permission("delete", question, detail):
        return "The user said no, so nothing was deleted."
    done = []
    for p in ok:
        try:
            send2trash.send2trash(str(p))
            done.append(p.name)
        except Exception as e:
            problems.append(f"{p}: {e}")
    msg = f"Moved {len(done)} item(s) to the Recycle Bin ({_human(total)})."
    return msg + (" Problems: " + "; ".join(problems) if problems else "")


def move_files(paths: list[str], destination_folder: str) -> str:
    """Move files or folders into another folder (created if needed). Never overwrites.

    Args:
        paths: Full paths to move.
        destination_folder: Target folder: a full path or downloads, desktop, documents...
    """
    dest = resolve_folder(destination_folder)
    if not dest.is_absolute():
        return "Give a full path for the folder to move them to."
    if why := _protected(dest / "x"):
        return f"I won't move things into {dest}: {why}."
    paths = [str(resolve_folder(raw)) if _my_home(raw.strip().strip('"')) != raw.strip().strip('"') else raw for raw in paths]
    if any(Path(raw.strip().strip('"')).exists() for raw in paths):  # no empty folder for made-up paths
        dest.mkdir(parents=True, exist_ok=True)
    moved, problems = [], []
    for raw in paths:
        p = Path(raw.strip().strip('"'))
        target = dest / p.name
        if not p.is_absolute():
            problems.append(f"{raw}: not a full path")
        elif not p.exists():
            problems.append(f"{raw}: doesn't exist")
        elif _protected(p):
            problems.append(f"{raw}: protected")
        elif target.exists():
            problems.append(f"{p.name}: already exists in {dest}")
        else:
            shutil.move(str(p), str(target))
            moved.append(p.name)
    if not moved and any(p.endswith(("doesn't exist", "not a full path")) for p in problems):
        return ("Nothing was moved. Get the real paths with find_files or list_folder, then call this again. "
                "Problems: " + "; ".join(problems))
    msg = f"Moved {len(moved)} item(s) to {dest}."
    return msg + (" Problems: " + "; ".join(problems) if problems else "")


def create_folder(path: str) -> str:
    """Create a new folder (and any missing parent folders).

    Args:
        path: Full path, e.g. C:/Users/me/Documents/School/Week 5.
    """
    p = resolve_folder(path)
    if not p.is_absolute():
        return "Give a full path for the new folder."
    if why := _protected(p):
        return f"I won't create {p}: {why}."
    p.mkdir(parents=True, exist_ok=True)
    return f"Created {p}."
