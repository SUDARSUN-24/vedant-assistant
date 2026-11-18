"""Opening desktop apps, restricted to the allowlist in config/apps.json.

The allowlist maps a spoken name to an executable. A request names the *app*; it can never
supply a path, arguments or a shell command. The executable is started directly, with no
shell in between.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from actions.registry import ActionError, ActionRegistry, ActionSpec, Param
from core.settings import read_config_text

DEFAULT_APPS: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "paint": "mspaint.exe",
}


def _launch(executable: str) -> None:
    subprocess.Popen([executable], shell=False, close_fds=True)  # noqa: S603 - allowlisted, no shell


def _normalize(name: str) -> str:
    """Lowercase, punctuation to spaces, single spaces: 'Notepad.' -> 'notepad'."""
    return " ".join(re.sub(r"[^a-z0-9+ ]+", " ", name.lower()).split())


def _trim(name: str) -> str:
    """Drop filler words people say around an app name: 'the notepad app' -> 'notepad'."""
    return re.sub(r"^(?:the|my) | (?:app|application|program)$", "", name).strip()


def load_allowlist(path: Path) -> tuple[dict[str, str], list[str]]:
    """Read config/apps.json. Returns (allowlist, warnings). A missing file is created with defaults."""
    if not path.exists():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(DEFAULT_APPS, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            return dict(DEFAULT_APPS), [f"Could not write the default app allowlist to {path}: {exc}"]
        return dict(DEFAULT_APPS), []
    try:
        raw = json.loads(read_config_text(path))
        if not isinstance(raw, dict):
            raise ValueError("top level must be a JSON object of name: executable")
    except (OSError, ValueError) as exc:
        return {}, [f"config/apps.json is invalid ({exc}). No apps can be opened until it is fixed."]
    allowlist, warnings = {}, []
    for name, executable in raw.items():
        key = _normalize(str(name))
        if key and isinstance(executable, str) and executable.strip():
            allowlist[key] = executable.strip()
        else:
            warnings.append(f'config/apps.json: ignored entry "{name}" (it must map a name to an executable).')
    return allowlist, warnings


class AppLauncher:
    def __init__(self, allowlist: dict[str, str], launch: Callable[[str], None] = _launch) -> None:
        self._apps = {_normalize(name): exe for name, exe in allowlist.items()}
        self._launch = launch

    def names(self) -> list[str]:
        return sorted(self._apps)

    def _key(self, name: str) -> str | None:
        """The allowlist entry a spoken name refers to, if any."""
        exact = _normalize(name)
        for candidate in (exact, _trim(exact)):
            if candidate in self._apps:
                return candidate
        return None

    def is_allowed(self, name: str) -> bool:
        return self._key(name) is not None

    def _resolve(self, executable: str) -> str | None:
        """Full path of an allowlisted executable, or None if it is not on this PC."""
        expanded = os.path.expandvars(executable)
        if any(sep in expanded for sep in ("/", "\\")):
            return expanded if Path(expanded).is_file() else None
        return shutil.which(expanded)

    def open_app(self, name: str) -> str:
        key = self._key(name)
        if key is None:
            allowed = ", ".join(self.names()) or "nothing yet"
            raise ActionError(
                f'"{name}" is not on my list of approved apps. I can open: {allowed}. '
                "Add more in config/apps.json."
            )
        executable = self._apps[key]
        path = self._resolve(executable)
        if path is None:
            raise ActionError(f'I could not find "{executable}" on this PC. Check its entry in config/apps.json.')
        try:
            self._launch(path)
        except OSError as exc:
            raise ActionError(f"Windows refused to start {key}: {exc}") from exc
        return f"Opening {key}."


def register_apps(registry: ActionRegistry, launcher: AppLauncher) -> None:
    allowed = ", ".join(launcher.names()) or "none configured"
    registry.register(
        ActionSpec(
            "open_app",
            f"Open an approved desktop application. Approved names: {allowed}.",
            launcher.open_app,
            (Param("name", description="one of the approved names"),),
            confirm=False,  # opening an allowlisted app is the one action that needs no confirmation
        )
    )
