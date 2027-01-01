"""For every test: nothing may open or press anything on the real screen."""
import os
import subprocess
import webbrowser

import pytest


# PowerShell that changes what's on the user's screen. A test once minimised all their windows.
REAL = ("Shell.Application", "MinimizeAll", "WmiSetBrightness", "SendKeys", "Stop-Computer", "Restart-Computer",
        "SetSuspendState", "LockWorkStation", "shutdown")


@pytest.fixture(autouse=True)
def hands_off(monkeypatch):
    import pyautogui

    def blocked(*a, **k):
        raise AssertionError(f"a test tried to use the real screen: {a}")

    monkeypatch.setattr(os, "startfile", blocked, raising=False)
    monkeypatch.setattr(webbrowser, "open", blocked)
    for name in ("click", "hotkey", "press", "write", "moveTo", "scroll"):
        monkeypatch.setattr(pyautogui, name, blocked)
    # A yes that one test gave must not still count in the next: that once put "sleep" on a real timer.
    from vedant.context import ctx

    monkeypatch.setattr(ctx, "confirm", lambda *a, **k: False)
    monkeypatch.setattr(ctx, "confirm_master", lambda *a, **k: False)
    monkeypatch.setattr(ctx, "stage", None)
    monkeypatch.setattr(ctx, "request", "")  # what the last test asked for
    from vedant.tools import system

    monkeypatch.setattr(system, "_screen_off", blocked)
    real = subprocess.Popen

    class Popen(real):
        def __init__(self, cmd, *a, **k):
            first = str(cmd[0] if isinstance(cmd, (list, tuple)) else cmd).lower()
            whole = " ".join(map(str, cmd)) if isinstance(cmd, (list, tuple)) else str(cmd)
            if first.endswith(("explorer.exe", "explorer")) or any(w in whole for w in REAL):
                blocked(cmd)
            super().__init__(cmd, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", Popen)
