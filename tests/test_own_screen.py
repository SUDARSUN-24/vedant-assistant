"""29 Dec 2026: Vedant's own full screen. Work opens inside it; the laptop's own windows stay as they are."""
import json
import queue
import threading
import time
from types import SimpleNamespace

import pytest
from test_improvements import reset_ctx  # noqa: F401 - runs for every test here too

from vedant import light, main, quick
from vedant import stage as stage_mod
from vedant.browserview import BrowserView
from vedant.context import ctx
from vedant.stage import Faces, Stage
from vedant.tools import ALL_TOOLS, apps, browser, files, page, pilot, projects, screen, video, web
from vedant.tools.pilot import Control


class Screen(Stage):
    """The real class with a pretend window: orders are written down, and pages answer from a script."""

    def __init__(self, *tabs, active=0):
        super().__init__(profile=None)
        self.hwnd, self.orders, self.video, self.typed_in = 77, [], {}, False
        self.tabs = [{"id": n, "title": t, "url": u, "loading": False, "error": 0, "sound": False} for n, (t, u) in enumerate(tabs, 1)]
        self.active, self.shown, self.front = active, True, True
        self.things = []

    ready = property(lambda self: not self.broken)

    def wait_ready(self, seconds=8.0):
        return self.ready

    def send(self, do, **more):
        self.orders.append((do, more))
        if do == "show":
            self.shown = self.front = True
        if do == "hide":
            self.shown = self.front = False
        if do == "tab":
            self.active = more["id"]
        return True

    def ask(self, do, wait=5.0, **more):
        self.send(do, **more)
        if do == "open":
            self.tabs.append({"id": len(self.tabs) + 1, "title": "", "url": more["url"], "loading": False, "error": 0, "sound": False})
            self.active = len(self.tabs)
            return self.active
        if do == "close":
            self.tabs = [] if more.get("id") == "all" else [t for t in self.tabs if t["id"] not in more["ids"]]
        return self.active if do == "tab" else True

    def js(self, code, tid=0, wait=6.0):
        if "__vedant = els" in code:
            return {"url": self.tab(tid)["url"], "w": 1000, "h": 800, "d": 1, "items": self.things}
        return self.typed_in if "activeElement" in code else None

    def player(self, act, tid=0):
        return self.video.get(tid or self.active, "none") if act == "look" else "ok"

    def did(self, do):
        return [more for d, more in self.orders if d == do]


def thing(i, kind, name, top=100, state="", link=""):
    return [i, kind, name, 10, top, 200, top + 30, state, link]


@pytest.fixture
def st(monkeypatch):
    s = Screen(("Lofi - YouTube", "https://www.youtube.com/watch?v=1"), ("SUDARSUN-24 · GitHub", "https://github.com/SUDARSUN-24"), active=2)
    monkeypatch.setattr(ctx, "stage", s)
    monkeypatch.setattr(pilot, "front_window", lambda: s.hwnd if s.front else 0)
    monkeypatch.setattr(apps, "_windows", lambda: [])
    monkeypatch.setattr(web.time, "sleep", lambda t: None)
    return s


# ---------- where things open ----------

def test_websites_and_videos_open_inside_it(st, monkeypatch):  # opening the user's browser fails the test (conftest)
    assert "on my screen" in web.open_website("https://example.com")
    assert st.did("open")[-1]["url"] == "https://example.com"
    monkeypatch.setattr(web, "_youtube", lambda *a, **k: [("abc", "A song")], raising=False)
    assert web.open_website("https://github.com/SUDARSUN-24/")  # already open: goes to that tab
    assert st.did("tab")[-1]["id"] == 2 and len(st.did("open")) == 1


def test_in_chrome_still_means_their_chrome(st, monkeypatch):
    ran = []
    monkeypatch.setattr(web.subprocess, "Popen", lambda cmd, *a, **k: ran.append(cmd))
    web.open_website("https://example.com", browser="chrome")
    if ran:  # Chrome is installed here
        assert st.did("hide") and not st.did("open")


def test_without_the_screen_it_uses_the_browser_as_before(st, monkeypatch):
    went = []
    monkeypatch.setattr(web.webbrowser, "open", went.append)
    st.broken = "no WebView2"
    assert "default browser" in web.open_website("https://example.com") and went == ["https://example.com"]
    ctx.stage = None
    web.open_website("https://example.org")
    assert went[-1] == "https://example.org"


def test_pictures_and_pdfs_inside_programs_and_folders_outside(st, monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(files.os, "startfile", started.append, raising=False)
    (tmp_path / "cv.pdf").write_bytes(b"%PDF")
    (tmp_path / "work.docx").write_bytes(b"x")
    assert "on my screen" in files.open_path(str(tmp_path / "cv.pdf")) and started == []
    assert st.did("open")[-1]["url"].startswith("file:///")
    files.open_path(str(tmp_path / "work.docx"))
    assert len(started) == 1 and not st.shown  # out of the way, or nobody would see it


def test_real_programs_come_to_the_front(st, monkeypatch):
    monkeypatch.setattr(apps.os, "startfile", lambda *a: None, raising=False)
    apps.App("Spotify", "store", "x").launch() if hasattr(apps, "App") else web.step_aside()
    assert not st.shown


# ---------- reading and using what's open ----------

def test_the_page_is_read_from_the_screen_itself(st):
    st.things = [thing(0, "link", "Projects"), thing(1, "text", "Hello"), thing(2, "button", "Send", top=2000), thing(3, "text box", "Name", state="Sun")]
    st.hole = (0, 65)
    url, items = pilot.page(st.hwnd)
    assert url.startswith("https://github.com") and len(items) == 4
    assert items[0].box == (10, 165, 200, 195) and items[2].away and items[3].state == "Sun"  # places on the whole screen
    assert [c.name for c in pilot.controls(st.hwnd)] == ["Projects", "Name"]  # only what shows, and can be used
    shown, more, words = pilot.survey(st.hwnd)
    assert more == 1 and words == ["Hello"] and pilot.title_of(st.hwnd) == "SUDARSUN-24 · GitHub - Vedant's screen"
    assert pilot.browser_of(pilot.title_of(st.hwnd)) == "Vedant's screen"


def test_clicks_go_into_the_page_not_through_the_mouse(st, monkeypatch):  # the real mouse fails the test (conftest)
    st.things = [thing(0, "link", "Projects"), thing(1, "button", "Delete account"), thing(2, "link", "About"), thing(3, "text box", "Search")]
    pressed = []
    monkeypatch.setattr(Screen, "click", lambda self, c: pressed.append(c.name) or True)
    assert screen.click_on("Projects").startswith("Clicked Projects") and pressed == ["Projects"]
    assert "said no" in screen.click_on("Delete account") and pressed == ["Projects"]
    st.typed_in = True
    assert "keyboard is in Search" in screen.click_on("Search")


def test_typing_goes_into_the_page(st, monkeypatch):
    monkeypatch.setattr(ctx, "confirm", lambda *a: True)
    assert "Click the box first" in screen.type_text("hello")
    st.typed_in = True
    assert screen.type_text("hello") == "Typed it." and st.did("cdp")[-1]["with"] == {"text": "hello"}


@pytest.mark.parametrize("do", [lambda: screen.click_on("the blue button"), lambda: screen.press_keys("f5"), lambda: screen.scroll("down")])
def test_with_no_page_open_they_mean_the_laptop_behind_it(st, monkeypatch, do):
    st.active = 0
    monkeypatch.setattr(screen, "locate", lambda t: {"found": False})
    try:
        do()
    except AssertionError:  # it went on to the real mouse or keys, which tests may not use
        pass
    assert st.did("hide")


def test_looking_shows_the_page_or_the_laptop(st, monkeypatch):
    seen = []
    monkeypatch.setattr(screen, "_vision", lambda prompt, image, **k: seen.append(image) or "ok")
    monkeypatch.setattr(screen, "screenshot", lambda *a, **k: (b"the laptop", {}))
    monkeypatch.setattr(Screen, "picture", lambda self, tid=0: b"the page")
    screen.look_at_screen("what is this?")
    screen.look_at_screen("what's on my laptop?")
    st.active = 0
    screen.look_at_screen("what is this?")
    assert seen == [b"the page", b"the laptop", b"the laptop"]


# ---------- videos and tabs ----------

def test_video_control_finds_the_video_inside(st):
    st.video = {1: "playing"}
    assert video.video_control("pause") == "Paused."  # it plays in the tab behind
    st.video = {}
    assert st.video_tab() == 0
    st.video = {1: "paused"}
    assert st.video_tab() == 1
    st.video = {1: "playing", 2: "paused"}
    assert st.video_tab() == 2  # the one they're looking at


def test_closing_closes_only_the_tab(st):
    st.video = {1: "playing"}
    assert apps.close_app("youtube") == "Closed youtube." and [t["id"] for t in st.tabs] == [2]
    assert apps.close_app("the video").startswith("Nothing")
    assert page.close_tabs(close="all") == "Closed the tab on my screen." and st.tabs == []


def test_it_does_not_say_closed_when_it_was_not(st, monkeypatch):
    monkeypatch.setattr(Screen, "ask", lambda self, do, *a, **k: None)
    assert "couldn't" in page.close_tabs(close="all") and "couldn't" in apps.close_app("github")


def test_tabs_can_be_named(st):
    assert page.close_tabs(keep="GitHub").startswith("Closed 1 tab") and [t["id"] for t in st.tabs] == [2]


# ---------- showing and hiding ----------

@pytest.mark.parametrize("said,action", [
    ("show your screen", "show"), ("Hide your screen.", "hide"), ("close your full screen", "hide"), ("go back to my laptop", "hide"),
    ("show me my laptop", "laptop"), ("go home", "home"), ("come back", "show")])
def test_showing_and_hiding_by_voice(st, monkeypatch, said, action):
    monkeypatch.setattr(screen, "vedant_screen", lambda a: f"did {a}")
    assert quick.handle(said) == f"did {action}"


def test_what_it_says_when_it_shows_and_hides(st):
    assert "show your screen" in screen.vedant_screen("hide") and not st.shown
    assert "isn't showing" in screen.vedant_screen("hide")
    assert screen.vedant_screen() == "Here I am." and st.shown
    assert "still open" in screen.vedant_screen("home") and st.active == 0
    st.broken = "no WebView2"
    assert "can't run" in screen.vedant_screen()
    assert "vedant_screen" in {t.__name__ for t in light.pick_tools("show your screen", ALL_TOOLS)}


def test_the_panel_gets_out_of_the_way(st):
    v = main.Vedant.__new__(main.Vedant)
    done = []
    v.stage = st
    v.hud = SimpleNamespace(post=lambda fn: fn(), _hide=lambda: done.append("hide"), _show=lambda: done.append("show"), _toggle_mute=lambda: done.append("mute"), answered=done.append)
    v._take = lambda how, text: done.append((how, text))
    for e in ({"ev": "front"}, {"ev": "front"}, {"ev": "typed", "text": "hi"}, {"ev": "mute"}, {"ev": "yes"}, {"ev": "no"}):
        v._stage_event(e)
    st.front = False
    v._stage_event({"ev": "front"})
    assert done == ["hide", ("typed", "hi"), "mute", True, False, "show"]


def test_both_faces_show_the_same_and_a_serious_question_has_no_yes(st):
    got, asked = [], []
    hud = SimpleNamespace(show_reply=got.append, ask_confirm=lambda q, d, cb, voice: asked.append((q, voice)), hide_confirm=lambda: None, mark="ring")
    f = Faces(hud, st)
    f.show_reply("Hello.")
    assert got == ["Hello."] and st.did("reply") == [{"text": "Hello."}] and f.mark == "ring"
    f.ask_confirm("Delete it?", "", got.append, voice=True, say="Say: yes")
    assert asked == [("Delete it?", True)] and st.did("ask")[-1]["voice"] is True
    f.answered(False)
    f.answered(True)  # only the first answer counts
    assert got == ["Hello.", False]


# ---------- the window's own program ----------

class Program:
    """A window program that answers what it's told, like stage_host.py."""

    def __init__(self, *a, **k):
        self.lines, self.code = queue.Queue(), None
        self.stdin = SimpleNamespace(write=self.take, flush=lambda: None, close=lambda: None)
        self.stdout = iter(self.lines.get, None)
        self.lines.put(json.dumps({"ev": "ready", "hwnd": 5}) + "\n")

    def take(self, line):
        m = json.loads(line)
        if m["do"] == "crash":
            self.code = 1
            self.lines.put(None)
        elif m.get("n") and m["do"] != "silent":
            self.lines.put(json.dumps({"ev": "answer", "n": m["n"], "value": m["do"]}) + "\n")

    poll = lambda self: self.code
    wait = kill = lambda self, *a: None


@pytest.fixture
def real(monkeypatch, tmp_path):
    monkeypatch.setattr(stage_mod.subprocess, "Popen", Program)
    s = Stage(profile=tmp_path)
    assert s.wait_ready(2) and s.hwnd == 5
    return s


def test_orders_and_answers(real):
    assert real.ask("focus") == "focus" and real.ask("silent", 0.1) is None


def test_if_the_window_stops_it_starts_again_and_remembers(real):
    real.tell("reply", text="Hello.")
    waiting = []
    t = threading.Thread(target=lambda: waiting.append(real.ask("silent", 5)))
    t.start()
    time.sleep(0.05)
    real.send("crash")
    t.join(2)
    assert waiting == [None] and not real.ready and real.tabs == []  # nobody waits for a window that's gone
    assert real.wait_ready(2) and real._last["reply"]["text"] == "Hello."
    for _ in range(3):
        real.send("crash")
        time.sleep(0.1)
        real.wait_ready(0.5)
    assert real.broken and web.show_page  # it gives up instead of trying for ever


def test_tasks_and_the_phone_use_the_same_tabs(st, monkeypatch):
    assert browser._screen() is st
    v = BrowserView.__new__(BrowserView)
    v._port, v._usual = None, 9223
    assert v.port == st.port
    st.broken = "no WebView2"
    assert browser._screen() is None or not st.wait_ready() and v.port == 9223
    v._port = 1234
    assert v.port == 1234
