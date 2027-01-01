"""Power, volume, media, brightness, laptop status, PowerShell commands, clipboard."""
from __future__ import annotations

import ctypes
import re
import subprocess
import threading
import time

from ..context import ctx

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ps(command: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True,
                          text=True, timeout=timeout, creationflags=NO_WINDOW)


def _later(seconds: float, fn) -> None:
    """Run fn after Vedant has finished saying its reply."""
    threading.Timer(seconds, fn).start()


def _sleeps_like_a_phone() -> bool:
    """Newer laptops only have "modern standby": they ignore the old order to sleep, and sleep when the screen goes off."""
    can = (ctypes.c_ubyte * 128)()
    try:
        if ctypes.WinDLL("powrprof").CallNtPowerInformation(4, None, 0, can, 128):
            return False
    except OSError:
        return False
    return bool(can[20]) and not can[5]  # AoAc, and no S3


def _screen_off() -> None:
    ctx.sleep_now.set()  # on the charger Vedant normally keeps the laptop awake
    time.sleep(0.5)
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x0112, 0xF170, 2, 2, 2000, None)  # everyone: turn the screen off


def power_now(action: str) -> str:
    """Internal helper for sleep and hibernate, once the master has said yes."""
    a = action.lower().replace(" ", "_").replace("-", "_")
    if a in ("sleep", "hibernate"):
        if _sleeps_like_a_phone():
            _later(4, _screen_off)
            return "Putting the laptop to sleep in 4 seconds." + (" It can't hibernate." if a == "hibernate" else "")
        state = "Hibernate" if a == "hibernate" else "Suspend"
        cmd = ("Add-Type -AssemblyName System.Windows.Forms; "
               f"[System.Windows.Forms.Application]::SetSuspendState('{state}', $false, $false)")
        _later(4, lambda: (ctx.sleep_now.set(), _ps(cmd)))
        return f"Putting the laptop to {a} in 4 seconds."
    return power(action)


def power(action: str) -> str:
    """Lock, sleep ("close my laptop", "put the laptop to sleep"), shut down, restart or sign out.
    Only for the laptop: "go to sleep" said to Vedant is the rest tool. Sleep, hibernate,
    shut down, restart and sign out ask for confirmation first. Shut down and restart wait
    30 seconds so they can be cancelled with action="cancel".

    Args:
        action: lock, sleep, hibernate, shutdown, restart, sign_out or cancel.
    """
    a = action.lower().replace(" ", "_").replace("-", "_")
    a = {"shut_down": "shutdown", "reboot": "restart", "logout": "sign_out", "log_out": "sign_out",
         "signout": "sign_out", "suspend": "sleep", "close": "sleep"}.get(a, a)
    if a == "lock":
        _later(2, lambda: subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"]))
        return "Locking the laptop."
    if a in ("sleep", "hibernate"):
        label = "Hibernate" if a == "hibernate" else "Put"
        q = f"{label} the laptop{' to sleep' if a == 'sleep' else ''}?"
        if not ctx.ask_permission("power", q):
            return "The user said no."
        return power_now(a)
    if a == "cancel":
        r = subprocess.run(["shutdown", "/a"], capture_output=True, text=True, creationflags=NO_WINDOW)
        return "Cancelled the shutdown." if r.returncode == 0 else "There was no shutdown to cancel."
    flags = {"shutdown": ["/s", "/t", "30"], "restart": ["/r", "/t", "30"], "sign_out": ["/l"]}
    if a not in flags:
        return "Action must be lock, sleep, hibernate, shutdown, restart, sign_out or cancel."
    words = {"shutdown": "Shut down", "restart": "Restart", "sign_out": "Sign out"}[a]
    if not ctx.ask_permission("power", f"{words} the laptop? Unsaved work could be lost."):
        return "The user said no."
    subprocess.run(["shutdown", *flags[a]], creationflags=NO_WINDOW)
    return f"{words} in 30 seconds. Say 'cancel shutdown' to stop it." if a != "sign_out" else "Signing out."


def set_volume(level: str) -> str:
    """Change the speaker volume.

    Args:
        level: A number 0-100, or up, down, mute or unmute.
    """
    import pyautogui

    lv = str(level).lower().strip().rstrip("%")
    if lv in ("mute", "unmute"):
        pyautogui.press("volumemute")
        return "Toggled mute."
    if lv in ("up", "louder"):
        pyautogui.press("volumeup", presses=5)
        return "Volume up."
    if lv in ("down", "quieter", "lower"):
        pyautogui.press("volumedown", presses=5)
        return "Volume down."
    try:
        n = max(0, min(100, int(float(lv))))
    except ValueError:
        return "Give a number 0-100, or up, down, mute."
    pyautogui.press("volumedown", presses=50)  # each key press is 2%
    if n > 0:
        pyautogui.press("volumeup", presses=max(1, round(n / 2)))
    return f"Volume set to {n}%."


def media_control(action: str) -> str:
    """Control music or video playing in any app (Spotify, YouTube...).

    Args:
        action: play_pause, next or previous.
    """
    import pyautogui

    key = {"play_pause": "playpause", "play": "playpause", "pause": "playpause",
           "next": "nexttrack", "skip": "nexttrack", "previous": "prevtrack", "back": "prevtrack"}
    k = key.get(action.lower().replace(" ", "_"))
    if not k:
        return "Action must be play_pause, next or previous."
    pyautogui.press(k)
    return f"Sent {action}."


def set_brightness(level: int) -> str:
    """Set the laptop screen brightness.

    Args:
        level: 0-100.
    """
    n = max(0, min(100, int(level)))
    r = _ps(f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
            f" | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={n}}}")
    if r.returncode != 0:
        return "This screen doesn't let me change brightness."
    return f"Brightness set to {n}%."


def show_desktop(back: bool = False) -> str:
    """Minimise every window, or bring them back."""
    r = _ps(f"(New-Object -ComObject Shell.Application).{'UndoMinimizeAll' if back else 'MinimizeAll'}()")
    if r.returncode != 0:
        return "I couldn't do that."
    return "They're back." if back else "Everything's minimised."


def change_brightness(by: int) -> str:
    """A step brighter or darker than now."""
    r = _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness")
    now = (r.stdout or "").strip()
    if not now.isdigit():
        return "This screen doesn't let me change brightness."
    return set_brightness(max(5, min(100, int(now) + by)))


def system_status() -> str:
    """Battery, CPU, memory, disk space, uptime and the heaviest apps. Use for "why is my
    laptop slow", battery questions, or cleaning-up advice."""
    import psutil

    lines = []
    bat = psutil.sensors_battery()
    if bat:
        plug = "charging" if bat.power_plugged else "on battery"
        left = ""
        if not bat.power_plugged and bat.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
            left = f", about {bat.secsleft // 3600}h {bat.secsleft % 3600 // 60}m left"
        lines.append(f"Battery {bat.percent:.0f}% ({plug}{left})")
    lines.append(f"CPU {psutil.cpu_percent(interval=0.5):.0f}%")
    vm = psutil.virtual_memory()
    lines.append(f"Memory {vm.percent:.0f}% used ({vm.used / 1e9:.1f} of {vm.total / 1e9:.1f} GB)")
    du = psutil.disk_usage("C:\\")
    lines.append(f"Disk C: {du.free / 1e9:.0f} GB free of {du.total / 1e9:.0f} GB")
    up = time.time() - psutil.boot_time()
    lines.append(f"Up for {int(up // 86400)}d {int(up % 86400 // 3600)}h")
    procs = []
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            procs.append((p.info["memory_info"].rss, p.info["name"]))
        except (TypeError, AttributeError, psutil.Error):
            pass
    totals: dict[str, int] = {}
    for rss, name in procs:
        totals[name] = totals.get(name, 0) + rss
    top = sorted(totals.items(), key=lambda kv: -kv[1])[:6]
    lines.append("Heaviest apps: " + ", ".join(f"{n} {r / 1e9:.1f} GB" for n, r in top))
    return "\n".join(lines)


_JUST_OPENS = re.compile(r"^\s*(?:start|start-process)\s+(['\"]?)(\w+)(?:\.exe)?\1\s*$", re.I)


def run_command(command: str, purpose: str, keep_running: bool = False) -> str:
    """Run a PowerShell command, for setting things up: installing apps with winget, changing
    settings, checking Wi-Fi, git, starting a project, and anything no other tool covers. The
    user sees the command and must say yes. To open an app, the Terminal too, use open_app.

    Args:
        command: The PowerShell command. Must not need typing input while it runs.
        purpose: Plain-English summary for the user, e.g. "install VLC with winget".
        keep_running: True for things that never finish on their own, like a dev server
            ("npm run dev", "python manage.py runserver"): it opens in its own window and
            keeps running. Then open the local URL with open_website.
    """
    m = _JUST_OPENS.match(command)
    if m and not keep_running:  # "start cmd" to open the terminal: that's just opening an app
        from . import apps

        name = m.group(2).lower()
        if name in ("cmd", "powershell", "pwsh") and "terminal" in purpose.lower():
            name = "terminal"
        if apps.match_app(name, apps.INDEX.apps())[0]:
            return apps.open_app(name)
    if not ctx.ask_permission("commands", f"Run a command to {purpose}?", command):
        return "The user said no, so I didn't run it."
    if keep_running:
        subprocess.Popen(["powershell", "-NoExit", "-NoProfile", "-Command", command],
                         creationflags=subprocess.CREATE_NEW_CONSOLE)
        return ("Started in its own window and left running. Dev servers usually need 5-10 "
                "seconds before the page loads.")
    try:
        r = _ps(command, timeout=300)
    except subprocess.TimeoutExpired:
        return "The command took over 5 minutes, so I stopped waiting for it."
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    text = f"Exit code {r.returncode}.\n{out[-3000:]}"
    if err:
        text += f"\nErrors:\n{err[-1500:]}"
    return text


def read_clipboard() -> str:
    """Read the text the user has copied."""
    import pyperclip

    text = pyperclip.paste()
    return text[:6000] if text else "The clipboard is empty (or holds an image)."


# "I'm a little bit tired today" isn't an order, but a small model once went to sleep over it.
_ABOUT_ME = re.compile(r"\b(?:i|i'm|i've|i'll|i'd|we|we're|my)\b", re.I)
_TO_VEDANT = re.compile(r"\b(?:you|your|yourself|vedant)\b|(?:^|[.,!?;]\s*)(?:(?:so|and|now|please|just|okay|ok) )*(?:go (?:to sleep|to bed|rest)|sleep|rest|take a|stop listening|be quiet)\b", re.I)


def rest() -> str:
    """Vedant itself rests: it goes quiet and stops reacting until the user says "Hey Vedant".
    Use for "go to sleep", "take a rest", "stop listening", "you can sleep now" said to Vedant.
    It does nothing to the laptop (that's power with action="sleep"), and doesn't put Vedant's screen away (vedant_screen)."""
    said = (ctx.request or "").replace("’", "'")
    if _ABOUT_ME.search(said) and not _TO_VEDANT.search(said):
        return "NOT DONE: they said that about themselves, not to you. Stay awake and just answer them."
    fn = getattr(ctx, "rest", None)
    if fn is not None:
        fn()
    return "Resting. Say Hey Vedant when you need me."


def quit_vedant() -> str:
    """Close and exit the Vedant assistant itself (not the laptop). Only the master's own voice can allow it."""
    fn = getattr(ctx, "quit", None)
    if fn is None:
        return "Vedant isn't running in background HUD mode right now."
    if not ctx.ask_permission("quit", "Quit Vedant?"):
        return "The user said no, staying online."
    _later(2, fn)
    return "Shutting myself down in 2 seconds. See you later."


def connect_phone() -> str:
    """Show the QR code that connects the user's phone to Vedant, so they can chat with
    Vedant and control the laptop from the phone's browser, at home on the same Wi-Fi or from
    anywhere through Tailscale."""
    fn = getattr(ctx, "open_phone_pairing", None)
    return fn() if fn else "The phone link only works while Vedant is running normally."
