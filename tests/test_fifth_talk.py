"""Fifth talk with Vedant (28 Dec 2026): closing one tab, folders, "no" means stop, Claude or cloud."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from vedant import brain, light, quick
from vedant.context import ctx
from vedant.gemini import Gemini
from vedant.settings import DEFAULTS, Settings
from vedant.tools import apps, files, pilot, screen, system, video
from vedant.tools.pilot import Control


@pytest.fixture(autouse=True)
def reset_ctx(monkeypatch):
    monkeypatch.setattr(ctx, "settings", Settings(dict(DEFAULTS, project_folders=[])))
    monkeypatch.setattr(ctx, "gemini", None)
    monkeypatch.setattr(ctx, "confirm", lambda q, d="": False)
    apps.INDEX.set([apps.App("Terminal", "app", "t"), apps.App("Command Prompt", "app", "c"),
                    apps.App("Photos", "app", "p"), apps.App("Claude", "app", "cl")])


# ---------- close only the tab ----------

@pytest.mark.parametrize("title,browser,page", [
    ("(631) 10 vs 25 - YouTube - Google Chrome", "Google Chrome", "(631) 10 vs 25 - YouTube"),
    ("Mail and 3 more pages - Personal - Microsoft\u200b Edge", "Microsoft Edge", "Mail and 3 more pages - Personal"),
    ("Pictures — Mozilla Firefox", "Mozilla Firefox", "Pictures"),
    ("Google Chrome", "", "Google Chrome"), ("Untitled - Notepad", "", "Untitled - Notepad"),
])
def test_knows_a_page_from_an_app(title, browser, page):
    assert (pilot.browser_of(title), pilot.page_of(title)) == (browser, page)


class Win:
    def __init__(self, hwnd, title):
        self._hWnd, self.title, self.visible, self.closed = hwnd, title, True, False

    def close(self):
        self.closed = True


@pytest.fixture
def desk(monkeypatch):
    """A pretend desktop: windows with titles, and Ctrl+W shows the next tab."""
    import pyautogui

    d = SimpleNamespace(wins=[], pressed=[], after="Gmail - Google Chrome", front=0)

    def bring(hwnd):
        d.front = hwnd
        return True

    def press(*keys):
        d.pressed.append(keys)
        if keys == ("ctrl", "w") and d.after is not None:
            next(w for w in d.wins if w._hWnd == d.front).title = d.after

    monkeypatch.setattr(apps, "_windows", lambda: d.wins)
    monkeypatch.setattr(pilot, "title_of", lambda h: next((w.title for w in d.wins if w._hWnd == h), ""))
    monkeypatch.setattr(pilot, "bring_to_front", bring)
    monkeypatch.setattr(pilot, "front_window", lambda: d.front)
    monkeypatch.setattr(pyautogui, "hotkey", press)
    monkeypatch.setattr(apps.subprocess, "run", lambda *a, **k: pytest.fail("nothing may be killed"))
    return d


def test_close_youtube_keeps_the_other_tabs(desk):
    desk.wins = [Win(1, "(631) Badminton - YouTube - Google Chrome"), Win(2, "Notes - Notepad")]
    out = apps.close_app("YouTube")
    assert out == "Closed the youtube tab. Any other tabs are still open."
    assert desk.pressed == [("ctrl", "w")] and not any(w.closed for w in desk.wins)


def test_close_chrome_still_closes_chrome(desk):
    desk.wins = [Win(1, "Badminton - YouTube - Google Chrome")]
    assert apps.close_app("chrome").startswith("Closed 1 window(s)")
    assert desk.wins[0].closed and not desk.pressed


def test_a_real_app_comes_before_a_page_with_its_name(desk):
    desk.wins = [Win(1, "Claude - Google Chrome"), Win(2, "Claude")]
    assert apps.close_app("claude") == "Closed 1 window(s): Claude"
    assert [w.closed for w in desk.wins] == [False, True] and not desk.pressed


def test_never_closes_a_different_tab(desk, monkeypatch):
    desk.wins = [Win(1, "Badminton - YouTube - Google Chrome")]
    monkeypatch.setattr(pilot, "title_of", lambda h: "My bank - Google Chrome")  # changed meanwhile
    assert "still open" in apps.close_app("youtube") and not desk.pressed
    monkeypatch.setattr(pilot, "title_of", lambda h: "Badminton - YouTube - Google Chrome")
    monkeypatch.setattr(pilot, "front_window", lambda: 99)  # couldn't get it to the front
    assert "still open" in apps.close_app("youtube") and not desk.pressed


def test_a_tab_that_asks_first_is_not_called_closed(desk):
    desk.wins, desk.after = [Win(1, "Form - YouTube - Google Chrome")], None
    assert "still open" in quick.handle("close youtube")


# ---------- folders ----------

@pytest.fixture
def home(tmp_path, monkeypatch):
    real = tmp_path / "OneDrive - Uni"
    for n in ("Pictures/Screenshots", "Pictures/Trip to Japan", "Documents/School", "Downloads", "Desktop"):
        (real / n).mkdir(parents=True)
    (real / "Pictures/Screenshots/Screenshot 1.png").write_text("x")
    known = {"pictures": real / "Pictures", "screenshots": real / "Pictures/Screenshots", "documents": real / "Documents",
             "downloads": real / "Downloads", "desktop": real / "Desktop"}
    monkeypatch.setattr(files, "known_folder", lambda n: known.get(n.lower().strip()))
    opened = []
    monkeypatch.setattr(files.os, "startfile", opened.append, raising=False)
    return SimpleNamespace(root=real, opened=opened)


@pytest.mark.parametrize("said", ["screenshots", "Screenshot section folder", "my screenshots folder", "Pictures\\Screenshots",
                                  "pictures/screenshots", "C:/Users/Default/Pictures/Screenshots",
                                  "C:\\Users\\YourName\\Pictures\\Screenshots", "/Users/me/Pictures/Screenshots"])
def test_the_screenshots_folder_opens_however_it_is_named(home, said):
    want = home.root / "Pictures/Screenshots"
    assert files.open_path(said).startswith("Opened ")
    assert [Path(o) for o in home.opened] == [want]  # Windows doesn't mind upper or lower case


def test_searching_for_folders(home):
    for kind in ("folder", "Folders", "directory"):
        out = files.find_files("Screenshots", "Pictures", kind)
        assert str(home.root / "Pictures/Screenshots") in out and "Screenshot 1.png" not in out
    assert "Screenshots" in files.find_files("screenshot section", "pictures", include_folders=True)
    assert "Trip to Japan" in files.find_files("japan folder", "pictures", "folder")
    assert "No folders matched" in files.find_files("nothing here", "pictures", "folder")


def test_a_wrong_path_is_not_swapped_for_something_else(home):
    assert "doesn't exist" in files.open_path("C:/Users/Default/Pictures/Holiday 1999")
    assert "doesn't exist" in files.open_path("C:/Windows/Nope/Screenshots") and not home.opened


def test_new_folders_and_moves_never_go_somewhere_odd(home, tmp_path, monkeypatch):
    monkeypatch.setattr(files, "_protected", lambda p: None)
    assert files.create_folder("Documents/School/Week 5") == f"Created {home.root / 'Documents/School/Week 5'}."
    monkeypatch.chdir(tmp_path)
    assert "full path" in files.move_files([str(home.root / "Pictures/Screenshots/Screenshot 1.png")], "some place")
    assert not (tmp_path / "some place").exists()


@pytest.mark.parametrize("said,opens", [
    ("Open the screenshots for me.", "Pictures/Screenshots"), ("I mean, open the screenshots for me.", "Pictures/Screenshots"),
    ("Open screenshot section folder for me.", "Pictures/Screenshots"), ("Show me my downloads", "Downloads"),
    ("Open my pictures folder", "Pictures"), ("open the desktop folder", "Desktop")])
def test_folders_open_at_once(home, said, opens):
    assert "folder" in quick.handle(said) and home.opened == [str(home.root / opens)]


def test_not_every_open_is_a_folder(home, monkeypatch):
    ran = []
    monkeypatch.setattr(apps.App, "launch", lambda self: ran.append(self.name))
    assert quick.handle("open photos") == "Opening Photos." and ran == ["Photos"]
    assert quick.handle("show my desktop") is None and not home.opened


# ---------- a no is a no ----------

def ask(monkeypatch, steps, text, tools=None, source="voice"):
    """Run a request with a pretend AI. steps: tool calls as (name, args), or a final answer."""
    from google.genai import types

    ran, left = [], list(steps)
    results = tools or {}

    def run_tool(name, args):
        ran.append(name)
        return results.get(name, "Opened it.")

    def generate(contents, cfg=None, models=None, light=None):
        step = left.pop(0)
        parts = [types.Part.from_text(text=step)] if isinstance(step, str) else [
            types.Part.from_function_call(name=n, args=a) for n, a in (step if isinstance(step, list) else [step])]
        calls = [p.function_call for p in parts if p.function_call]
        return SimpleNamespace(text=step if isinstance(step, str) else None, function_calls=calls,
                               candidates=[SimpleNamespace(content=types.Content(role="model", parts=parts))])

    monkeypatch.setattr(brain, "run_tool", run_tool)
    fake = SimpleNamespace(generate=generate, available=lambda *a, **k: ["m"], models=["m"])
    b = brain.Brain(ctx.settings, gemini=fake)
    return b, b.ask(text, source=source), ran, left


def test_no_to_a_paste_ends_it(monkeypatch):
    steps = [("press_keys", {"keys": "ctrl+c"}), ("open_website", {"target": "https://drive.google.com"}),
             ("press_keys", {"keys": "ctrl+v"}), ("look_at_screen", {"question": "Where can I paste?"}), "Done."]
    answers = iter(["Copied it with ctrl+c from File Explorer.", "Opened https://drive.google.com.", "The user said no."])

    class Results(dict):
        def get(self, name, default=None):
            return next(answers)

    b, said, ran, left = ask(monkeypatch, steps, "Copy those two pictures and put them in Google Drive", Results(x=1))
    assert ran == ["press_keys", "open_website", "press_keys"] and len(left) == 2  # it never looked for another way
    assert said == "Okay, I didn't press ctrl+v. Before that I pressed ctrl+c and opened the page."


def test_no_to_the_second_part_says_what_was_done(monkeypatch):
    steps = [[("close_app", {"name": "YouTube"}), ("run_command", {"command": "x", "purpose": "y"}), ("open_app", {"name": "z"})], "Sure!"]
    b, said, ran, left = ask(monkeypatch, steps, "Close YouTube, and set up my project", {
        "close_app": "Closed the youtube tab.", "run_command": "The user said no, so I didn't run it."})
    assert ran == ["close_app", "run_command"]  # nothing after the no
    assert said == "Okay, I didn't run that command. Before that I closed YouTube."


def test_no_inside_a_browser_task_ends_it_too(monkeypatch):
    b, said, ran, left = ask(monkeypatch, [("browser_task", {"task": "post it"}), ("browser_task", {"task": "again"}), "x"],
                             "Post that on my page", {"browser_task": "Okay, I didn't do it (Post this). Last step: typed"})
    assert ran == ["browser_task"] and said == "Okay, I didn't do it."


# ---------- keys: say where, and check ----------

@pytest.fixture
def keys(monkeypatch):
    import pyautogui

    k = SimpleNamespace(asked=[], pressed=[], front=[7], count=[1], copies=True, yes=True)

    def press(*combo):
        k.pressed.append(combo)
        k.count[0] += k.copies

    def confirm(q, d=""):
        k.asked.append(q)
        return k.yes

    monkeypatch.setattr(ctx, "confirm", confirm)
    monkeypatch.setattr(pyautogui, "hotkey", press)
    monkeypatch.setattr(pilot, "front_window", lambda: k.front[0])
    monkeypatch.setattr(pilot, "bring_to_front", lambda h: True)
    monkeypatch.setattr(pilot, "title_of", lambda h: {7: "Screenshots - File Explorer", 8: "My Drive - Google Drive - Google Chrome",
                                                     9: "◐ Fixing Vedant"}.get(h, ""))
    monkeypatch.setattr(screen, "_clipboard_count", lambda: k.count[0])
    return k


def test_the_question_says_where_the_keys_go(keys):
    assert screen.press_keys("ctrl+c") == "Copied it with ctrl+c from File Explorer."
    keys.front[0] = 8
    assert screen.press_keys("ctrl+v") == "Pressed ctrl+v in Google Drive."
    keys.front[0] = 9
    screen.press_keys("enter", 2)
    screen.press_keys("win+d")
    assert keys.asked == ["Press ctrl+c in File Explorer?", "Press ctrl+v in Google Drive?",
                          "Press enter 2 times in Fixing Vedant?", "Press win+d?"]


def test_a_copy_that_copied_nothing_says_so(keys):
    keys.copies = False
    assert "nothing was copied" in screen.press_keys("ctrl+c")


def test_no_keys_when_another_window_came_to_the_front(keys, monkeypatch):
    def confirm(q, d=""):
        keys.front[0] = 8
        return True

    monkeypatch.setattr(ctx, "confirm", confirm)
    assert "didn't press anything" in screen.press_keys("ctrl+v") and not keys.pressed


# ---------- Claude, not the cloud ----------

@pytest.mark.parametrize("said,means,check", [
    ("Copy that pic and paste it into the cloud.", "Copy that pic and paste it into Claude.", True),
    ("Send this to cloud", "Send this to Claude", True), ("Ask cloud what this means", "Ask Claude what this means", False),
    ("Open cloud", "Open Claude", False), ("Open cloud code", "Open Claude code", False),
])
def test_cloud_is_usually_claude(said, means, check):
    assert brain.claude_or_cloud(said) == (means, check)


@pytest.mark.parametrize("said", ["Upload this to the cloud", "Put it in Google Cloud", "Put it in the cloud storage", "Open iCloud",
                                  "Is there a cloud in the sky", "Copy it to my OneDrive cloud", "What is the cloud?",
                                  "Paste it into Claude", "Is it cloudy today"])
def test_the_real_cloud_is_left_alone(said):
    assert brain.claude_or_cloud(said) == (said, False)


@pytest.mark.parametrize("answer,asks_for", [
    ("Yes.", "Paste it into Claude"), ("cloud", "Paste it into Claude"), ("Yes, Claude", "Paste it into Claude"),
    ("No, Google Drive.", "Paste it into Google Drive"), ("No, the cloud", "Paste it into cloud storage"),
])
def test_it_checks_before_pasting_into_the_cloud(monkeypatch, answer, asks_for):
    b, said, ran, left = ask(monkeypatch, ["Okay, tell me more."], "Paste it into the cloud")
    assert said == "Did you mean Claude, the AI?" and not ran and len(left) == 1
    seen = []
    monkeypatch.setattr(quick, "handle", lambda t: seen.append(t) or None)
    b.ask(answer, source="voice")
    assert seen == [asks_for]


def test_just_no_asks_what_they_want(monkeypatch):
    b, said, ran, left = ask(monkeypatch, ["x"], "Paste it into the cloud")
    assert b.ask("No.", source="voice") == "Okay. What did you want?" and len(left) == 1


def test_typed_cloud_is_taken_as_typed(monkeypatch):
    b, said, ran, left = ask(monkeypatch, ["Which cloud?"], "Paste it into the cloud", source="phone")
    assert said == "Which cloud?"


# ---------- Pilot waits for the page ----------

TOOLBAR = [Control("button", n, (i * 40, 0, i * 40 + 30, 30)) for i, n in enumerate(
    ["Minimize", "Maximize", "Close", "Reload", "View site information", "Install YouTube", "Bookmark this tab", "Chrome",
     "Tab search", "New Tab", "Extensions"])]
VIDEOS = [Control("link", f"{n} 12 minutes, 3 seconds", (0, 100 * i, 300, 100 * i + 80))
          for i, n in enumerate(["Badminton basics", "Rain sounds", "10 vs 25 year old match"], 1)]


def test_pilot_waits_until_chrome_lists_the_page(monkeypatch):
    looks = []

    def controls(hwnd=0, hidden_too=False):
        looks.append(1)
        return TOOLBAR + (VIDEOS if len(looks) > 2 else [])

    monkeypatch.setattr(pilot, "controls", controls)
    monkeypatch.setattr(pilot, "front_window", lambda: 5)
    monkeypatch.setattr(pilot, "title_of", lambda h: "YouTube - Google Chrome")
    monkeypatch.setattr(pilot, "_reachable", lambda c, h: True)
    assert pilot.find("the third video")["label"].startswith("10 vs 25 year old match")
    looks.clear()
    assert pilot.find("the Reload button")["label"] == "Reload" and len(looks) == 1  # already there: no wait


def test_pilot_does_not_wait_long_or_in_other_programs(monkeypatch):
    monkeypatch.setattr(pilot, "controls", lambda hwnd=0, hidden_too=False: TOOLBAR)
    monkeypatch.setattr(pilot, "front_window", lambda: 5)
    monkeypatch.setattr(pilot, "PAGE_WAIT", 0.5)
    for title, limit in (("Empty - Google Chrome", 1.5), ("Some program", 0.15)):
        monkeypatch.setattr(pilot, "title_of", lambda h, t=title: t)
        began = time.monotonic()
        assert pilot.find("the third video") is None and time.monotonic() - began < limit


# ---------- who decides where to click ----------

def test_only_models_that_point_well_choose_the_spot(monkeypatch):
    s = Settings(dict(DEFAULTS, groq_models=["groq:qwen/qwen3.8-27b"]))
    monkeypatch.setenv("GROQ_API_KEY", "x")
    g = Gemini(s, object(), None)
    monkeypatch.setattr(ctx, "gemini", g)
    order = screen._pointers()
    assert order[0] == "gemini-3.5-flash-lite" and all(m.startswith("gemini") for m in order)
    for m in [m for m in g.models if m.startswith("gemini")]:
        g.rest(m, 60)
    monkeypatch.setattr(screen, "screenshot", lambda *a, **k: (b"", {}))
    used = []
    monkeypatch.setattr(g, "_call_one", lambda spec, c, cfg: used.append(spec) or SimpleNamespace(text='{"found": false}'))
    screen.locate("the third video")
    assert not any(m.startswith("groq") for m in used)


def test_a_model_that_timed_out_goes_to_the_back():
    g = Gemini(Settings(dict(DEFAULTS)), object(), None)
    first = g.available()[0]
    g._strike(first)
    g._rest.clear()  # its minute of rest is over
    assert g.available()[-1] == first


# ---------- smaller things ----------

@pytest.mark.parametrize("command,purpose,opens", [
    ("start cmd", "Open Terminal", "Terminal"), ("Start-Process 'cmd.exe'", "open command prompt", "Command Prompt"),
    ("start wt", "open terminal", "Terminal")])
def test_opening_an_app_needs_no_command(monkeypatch, command, purpose, opens):
    ran = []
    monkeypatch.setattr(apps.App, "launch", lambda self: ran.append(self.name))
    monkeypatch.setattr(ctx, "confirm", lambda *a: pytest.fail("opening an app doesn't ask"))
    assert system.run_command(command, purpose).startswith("Launched") and ran == [opens]


@pytest.mark.parametrize("command", ["start cmd; del x", "start cmd /c del x", "start powershell -Command x", "start http://x.com",
                                     "winget install vlc", "start unknownthing", "start C:\\x\\cmd.exe"])
def test_real_commands_still_ask(monkeypatch, command):
    monkeypatch.setattr(system, "_ps", lambda *a, **k: pytest.fail("they said no"))
    monkeypatch.setattr(apps.App, "launch", lambda self: pytest.fail("not just opening an app"))
    assert "said no" in system.run_command(command, "open terminal")


@pytest.mark.parametrize("raw,want", [
    ("YouTube is open, what's next?", "YouTube is open"), ("YouTube's up—what's next?", "YouTube's up"),
    ("Done. What's next, boss?", "Done."), ("Your next class is maths.", "Your next class is maths."),
    ("I don't know what's next to the door.", "I don't know what's next to the door.")])
def test_whats_next_is_left_out(raw, want):
    assert quick.spoken(raw) == want


@pytest.mark.parametrize("said", ["Make This Video Flu Screen.", "make it fool screen", "whole screen", "exit flu screen"])
def test_misheard_full_screen(monkeypatch, said):
    did = []
    monkeypatch.setattr(video, "video_control", lambda a: did.append(a) or "ok")
    assert quick.handle(said) and did == ["exit_fullscreen" if "exit" in said else "fullscreen"]


def test_the_small_request_can_copy_and_open_apps():
    names = {f.__name__ for f in light.pick_tools("Copy that pic and paste it into Claude", brain.ALL_TOOLS)}
    assert {"press_keys", "switch_to_window", "open_app"} <= names
    names = {f.__name__ for f in light.pick_tools("Close YouTube, and open Terminal for me.", brain.ALL_TOOLS)}
    assert {"close_app", "open_app"} <= names and "run_command" not in names
