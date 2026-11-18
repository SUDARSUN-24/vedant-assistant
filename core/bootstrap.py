"""Make `python main.py` work whichever Python it is started with.

The dependencies live in the project's virtual environment. Started with another Python
(the venv was not activated, or main.py was double-clicked) the first import would die with
"ModuleNotFoundError: No module named 'PySide6'". Instead the app restarts itself under
.venv, or says exactly how to create it. Standard library only: this runs before anything
else is imported.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Sequence

RELAUNCH_GUARD = "VEDANT_RELAUNCHED"  # set on the restarted process, so it can never loop


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def venv_python(root: Path) -> Path:
    return root / ".venv" / "Scripts" / "python.exe"


def _has_ui_toolkit() -> bool:
    return importlib.util.find_spec("PySide6") is not None


def setup_help(root: Path, venv_exists: bool) -> str:
    install = r".\.venv\Scripts\python.exe -m pip install -r requirements.txt"
    steps = [install] if venv_exists else ["python -m venv .venv", install]
    reason = (
        "its virtual environment (.venv) is missing the required packages"
        if venv_exists
        else "it has no virtual environment (.venv) yet"
    )
    lines = [f"VEDANT cannot start: {reason}.", "Run this in PowerShell, then start it again:", ""]
    lines += [f"    cd {root}"] + [f"    {step}" for step in steps] + ["    python main.py", ""]
    return "\n".join(lines)


def ensure_dependencies(
    root: Path | None = None,
    argv: Sequence[str] | None = None,
    available: Callable[[], bool] = _has_ui_toolkit,
    run: Callable[..., int] = subprocess.call,
) -> None:
    """Return if this Python can run the app. Otherwise restart under .venv, or explain and exit."""
    if getattr(sys, "frozen", False) or available():
        return
    root = root or project_root()
    argv = list(sys.argv[1:] if argv is None else argv)
    python = venv_python(root)
    if python.is_file() and not os.environ.get(RELAUNCH_GUARD):
        environment = dict(os.environ, **{RELAUNCH_GUARD: "1"})
        raise SystemExit(run([str(python), str(root / "main.py"), *argv], env=environment))
    try:
        print(setup_help(root, python.is_file()), file=sys.stderr)
    except Exception:  # noqa: BLE001 - pythonw has no stderr
        pass
    raise SystemExit(1)
