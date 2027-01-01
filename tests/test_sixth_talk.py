"""What went wrong in the sixth live talk (28 Dec 2026, 22:38 to 23:01), each with the words that were really said."""
import re
import time
from types import SimpleNamespace

import pytest

from vedant import audio, brain, light, quick
from vedant.context import ctx
from vedant.memory_store import MemoryStore
from vedant.settings import Settings
from vedant.tools import _fit, apps, browser, camera, page, pilot, run_tool, screen, teach, video, web
from vedant.tools.pilot import Control


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(ctx, "settings", Settings(my_sites={"portfolio": "https://sudasun.example", "GitHub": "https://github.com/someone",
                                                            "Sample Cafe": "https://cafe.example"}, camera=True))
    monkeypatch.setattr(ctx, "request", "")
    monkeypatch.setattr(ctx, "gemini", None)
    monkeypatch.setattr(web, "check_later", lambda *a: None)
    ctx.cancel.clear()


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(web, "open_website", lambda target, *a, **k: urls.append(target) or f"Opened {target} in the default browser.")
    return urls


# ---------- hearing ----------
@pytest.mark.parametrize("heard,meant", [
    ("Was on the screen.", "What's on the screen."), ("Was The Color Of My Shirt", "What's The Color Of My Shirt"),
    ("Was the weather good yesterday?", "Was the weather good yesterday?"), ("Was it raining?", "Was it raining?"),
    ("Was that right?", "Was that right?"), ("Hey Vedant, lay Blinding Lights on YouTube.", "Play Blinding Lights on YouTube."),
    ("Playbending Lights On V2", "Play bending Lights On YouTube"), ("Have it done, close the V2.", "Close the video."),
    ("Playlists on YouTube", "Playlists on YouTube"), ("Lay it on the table", "Lay it on the table"), ("Was", "Was"), ("What's the time?", "What's the time?"),
])
def test_whats_heard_as_was(heard, meant):
    assert audio.strip_wake(heard) == meant


def test_have_it_done_is_hey_vedant():
    assert audio.strip_wake("Have it done, close the video.") == "Close the video."
    assert audio.strip_wake("Have it done by tomorrow") == "Have it done by tomorrow"


def test_whisper_is_told_the_name_only_after_the_wake_word(monkeypatch):
    import numpy as np

    asked = []

    class Model:
        shortest = 8.0

        def transcribe(self, sound, **k):
            asked.append(k)
            return [SimpleNamespace(text=" Hey Vedant, open Chrome.", no_speech_prob=0.0, avg_logprob=-0.2)], None

    t = audio.Transcriber(hotwords="Vedant, Ember Sanctum")
    t._model = Model()
    t.transcribe(np.ones(16000, np.float32), named=True)
    t.transcribe(np.ones(16000, np.float32))
    assert asked[0]["prefix"] == "Hey Vedant," and "Ember Sanctum" in asked[0]["initial_prompt"] and "hotwords" not in asked[0]
    assert asked[1]["hotwords"] and "prefix" not in asked[1]


def test_the_hint_list_fits_and_starts_with_the_users_own_words(tmp_path):
    for i in range(60):
        (tmp_path / f"some-long-project-name-{i}").mkdir()
    (tmp_path / "boro-backups").mkdir()
    words = audio.build_hotwords(Settings(project_folders=[str(tmp_path)], extra_hotwords=["Siam University"], my_sites={"Tailor Trial (Atelier)": "x"}))
    assert len(words) <= audio.MOST_HINTS and "Siam University" in words and "Tailor Trial" in words and "Backups" not in words


@pytest.mark.parametrize("text", ["Can You?", "Okay, can you please", "I want you to"])
def test_can_you_waits_for_the_rest(text):
    assert audio.unfinished(text) and audio.fragment(text)
    assert not audio.unfinished("Can you help me?")


# ---------- the camera and the screen, without guessing ----------
@pytest.mark.parametrize("text", [
    "What Am I Holding Right Now?", "What's The Color Of My Shirt", "What am I holding it now?", "What am I holding right now? Check.",
    "What's On The Screen That I'm Currently Holding", "What's the color of my shirt and what's the color of my pants and what am I wearing right now?",
])
def test_the_camera_looks_every_time(monkeypatch, text):
    looks = []
    monkeypatch.setattr(camera, "look_through_camera", lambda q: looks.append(q) or "A dark green t-shirt.")
    assert quick.handle(text) == "A dark green t-shirt." and quick.handle(text) and len(looks) == 2


def test_other_questions_dont_turn_the_camera_on(monkeypatch):
    monkeypatch.setattr(camera, "look_through_camera", lambda q: pytest.fail("camera"))
    for text in ("Play the song I'm holding on to", "What should I wear?", "Find a shirt like my shirt to buy", "What are my reminders about?"):
        assert not quick.about_me(text)


def test_whats_on_the_screen_looks(monkeypatch):
    monkeypatch.setattr(screen, "look_at_screen", lambda q: "The user is looking at a website, and the user's battery is low.")
    assert quick.handle("What's on the screen.") == "You are looking at a website, and your battery is low."


def test_an_answer_about_their_clothes_without_looking_is_a_guess():
    assert brain.made_up("What's the color of my shirt?", "Your shirt is light blue.")
    assert not brain.made_up("What's the color of my shirt?", "I can't see you right now.")


def test_the_panel_is_left_out_only_while_the_picture_is_taken(monkeypatch):
    calls = []
    monkeypatch.setattr(pilot, "own_windows", lambda: [11, 12])
    import ctypes
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(
        SetWindowDisplayAffinity=lambda h, how: calls.append((h.value, how)) or 1)))
    with screen._panel_hidden():
        assert calls == [(11, 0x11), (12, 0x11)]
    assert calls[2:] == [(11, 0), (12, 0)]


def test_the_camera_isnt_listed_again(monkeypatch):
    listed, frames = [], []
    frame = SimpleNamespace(to_image=lambda: __import__("PIL.Image", fromlist=["x"]).new("RGB", (40, 30)))
    monkeypatch.setattr(camera, "_known", [])
    monkeypatch.setattr(camera, "cameras", lambda: listed.append(1) or (["Old"] if len(listed) == 1 else ["New"]))
    monkeypatch.setattr(camera, "_frame", lambda name: frames.append(name) or frame)
    camera.take_photo(), camera.take_photo()
    assert len(listed) == 1 and frames == ["Old", "Old"]

    def gone(name):
        if name == "Old":
            raise OSError("no such device")
        return frame
    monkeypatch.setattr(camera, "_frame", gone)
    assert camera.take_photo() and len(listed) == 2


# ---------- liking a video ----------
class YouTube:
    def __init__(self, monkeypatch, works=True, on=False):
        self.on, self.works, self.presses = on, works, 0
        monkeypatch.setattr(video, "_player", lambda: (7, "youtube"))
        monkeypatch.setattr(pilot, "front_window", lambda: 7)
        monkeypatch.setattr(pilot, "everything", self.look)
        monkeypatch.setattr(pilot, "use", self.use)

    def look(self, hwnd):
        return [Control("button", "Like this comment along with 12 other people", (0, 0, 9, 9)),
                Control("button", "like this video along with 920,606 other people", (0, 0, 9, 9), "on" if self.on else ""),
                Control("button", "Dislike this video", (0, 0, 9, 9))]

    def use(self, c):
        assert "this video" in c.name and "Dis" not in c.name
        self.presses += 1
        self.on = not self.on if self.works else self.on
        return True


def test_like_is_only_said_when_the_button_is_on(monkeypatch):
    yt = YouTube(monkeypatch)
    assert video.video_control("like") == "Liked it." and yt.presses == 1
    assert video.like() == "You've already liked it." and yt.presses == 1  # pressing again would take it back
    monkeypatch.setattr(video.time, "sleep", lambda s: None)
    yt = YouTube(monkeypatch, works=False)
    clock = iter(range(100))
    monkeypatch.setattr(video.time, "monotonic", lambda: next(clock))
    assert "isn't liked" in video.like()


def test_clicking_the_like_button_goes_the_checked_way(monkeypatch):
    YouTube(monkeypatch)
    assert screen.click_on("the Like button under the YouTube video") == "Liked it."
    assert video.like_button("the like button on the first comment") == "" and video.like_button("something like a hat") == ""
    assert quick.handle("Like this video for me.") == "You've already liked it."


# ---------- closing things ----------
def window(title, hwnd=1):
    w = SimpleNamespace(title=title, _hWnd=hwnd, isMinimized=False, closed=False, visible=True)
    w.close = lambda: setattr(w, "closed", True)
    return w


def test_close_the_video_closes_its_tab_only(monkeypatch):
    chrome = window("I Recreated Video Games - YouTube - Google Chrome", 7)
    monkeypatch.setattr(apps, "_windows", lambda: [chrome])
    monkeypatch.setattr(video, "_player", lambda: (7, "youtube"))
    tabs = []
    monkeypatch.setattr(apps, "_close_tabs", lambda q, wins: tabs.append(q) or "Closed the youtube tab. Any other tabs are still open.")
    assert quick.handle("Close the video.") == "Closed the video. Your other tabs are still open."
    assert tabs == ["youtube"] and not chrome.closed


def test_a_browser_with_tabs_isnt_closed_on_a_guess(monkeypatch):
    chrome = window("Home - Google Chrome", 7)
    monkeypatch.setattr(apps, "_windows", lambda: [chrome])
    monkeypatch.setattr(page, "_tabs_in", lambda h: [Control("tab", str(i), (0, 0, 9, 9)) for i in range(5)])
    asked = []
    monkeypatch.setattr(ctx, "confirm", lambda q, d="": asked.append(q) or False)
    monkeypatch.setattr(ctx, "request", "Close the V2.")
    assert apps.close_app("chrome").startswith("The user said no") and not chrome.closed and "all 5 tabs" in asked[0]
    monkeypatch.setattr(ctx, "request", "Close Chrome")  # they said it themselves
    assert apps.close_app("chrome").startswith("Closed 1") and chrome.closed and len(asked) == 1


class Tabs:
    def __init__(self, monkeypatch, *names, showing=0, stuck=()):
        self.tabs = [Control("tab", n, (i, 0, i + 9, 9), "selected" if i == showing else "") for i, n in enumerate(names)]
        monkeypatch.setattr(page, "_browser_windows", lambda: [7])
        monkeypatch.setattr(pilot, "tabs", lambda h: [Control(t.kind, t.name, t.box, t.state, t) for t in self.tabs])
        monkeypatch.setattr(pilot, "close_tab", self.close)
        monkeypatch.setattr(page, "_title_of_site", lambda url: {"https://sudasun.example": "Sudasun · Developer"}.get(url, ""))
        self.stuck = stuck

    def close(self, c):
        if c.name not in self.stuck:
            self.tabs = [t for t in self.tabs if t is not c.ref]
        return True

    @property
    def names(self):
        return [t.name for t in self.tabs]


def test_keep_two_tabs_and_close_the_others(monkeypatch):
    t = Tabs(monkeypatch, "404: NOT_FOUND - Memory usage - 62.9 MB", "Resonance", "someone (Sun) · GitHub", "Sudasun · Developer", "Hotel")
    assert run_tool("close_tabs", {"keep": "GitHub profile and my portfolio"}) == "Closed 3 tabs and kept GitHub and my portfolio."
    assert t.names == ["someone (Sun) · GitHub", "Sudasun · Developer"]


def test_a_tab_that_isnt_there_closes_nothing(monkeypatch):
    t = Tabs(monkeypatch, "Resonance", "Hotel")
    out = page.close_tabs(keep="GitHub")
    assert "didn't close anything" in out and "Resonance and Hotel" in out and len(t.names) == 2


def test_other_ways_to_say_it(monkeypatch):
    t = Tabs(monkeypatch, "One", "Two", "Netflix", "Four", showing=1)
    assert quick.handle("Close the Netflix tab") == "Closed the Netflix tab."
    assert quick.handle("Okay, close all the other tabs.") == "Closed 2 tabs and kept this one." and t.names == ["Two"]
    t = Tabs(monkeypatch, "Drive", "Two", stuck=("Drive",), showing=1)
    monkeypatch.setattr(page.time, "sleep", lambda s: None)
    clock = iter(range(100))
    monkeypatch.setattr(page.time, "monotonic", lambda: next(clock))
    assert "1 stayed open" in page.close_tabs(close="Drive")


# ---------- finding things on a page ----------
HERE = "https://sudasun.example/"
PORTFOLIO = [Control(k, n, (x, y, x + 200, y + 30), "", None, link, True) for k, n, x, y, link in (
    ("link", "11 3D BROWSER ACTION GAME Ember Sanctum ↗", 600, 2100, HERE + "#ember-sanctum"),
    ("text", "The Last Frequency", 700, 8700, ""),
    ("text", "Ember Sanctum", 670, 9600, ""),
    ("link", "CASE STUDY : EMBER SANCTUM", 670, 9750, HERE + "work/ember-sanctum"),
    ("link", "PLAY : EMBER SANCTUM", 820, 9750, "https://ember.example/"),
    ("text", "Sample Cafe", 465, 12100, ""),
    ("link", "VISIT SITE : SAMPLE CAFE", 465, 12260, "https://cafe.example/"),
    ("link", "CODE : SAMPLE CAFE ON GITHUB", 618, 12260, "https://github.com/someone/sample-cafe"),
    ("text", "Say hello", 465, 14000, ""),
    ("link", "Email me", 465, 14100, "mailto:x@example.com"))]


@pytest.fixture
def portfolio(monkeypatch, opened):
    did = SimpleNamespace(shown=[], pressed=[], opened=opened, title="Portfolio - Google Chrome")
    monkeypatch.setattr(page, "_window", lambda: 7)
    monkeypatch.setattr(pilot, "front_window", lambda: 7)
    monkeypatch.setattr(pilot, "page", lambda h: (HERE, PORTFOLIO))
    monkeypatch.setattr(pilot, "bring", lambda c: did.shown.append(c.name) or c.box)
    monkeypatch.setattr(pilot, "title_of", lambda h: did.title)
    monkeypatch.setattr(pilot, "tabs", lambda h: [])

    def use(c):
        did.pressed.append(c.name)
        did.title = c.name + " - Google Chrome"
        return True
    monkeypatch.setattr(pilot, "use", use)
    return did


def test_finds_a_game_far_below_and_misheard(portfolio):
    assert page.find_on_page("Ember Sectrum", "portfolio") == "Here it is: Ember Sanctum."
    assert portfolio.shown == ["Ember Sanctum"] and not portfolio.pressed and not portfolio.opened  # the heading, not the menu


def test_opens_the_game_not_its_code_or_case_study(portfolio):
    assert quick.handle("Open Ember Sanctum from my portfolio") == "Opened Ember Sanctum."
    assert portfolio.opened == ["https://ember.example/"] and not portfolio.pressed  # another site: in a new tab
    assert page.find_on_page("the code of Sample Cafe", open_it=True).startswith("Opened")
    assert portfolio.opened[-1] == "https://github.com/someone/sample-cafe"
    assert page.find_on_page("the case study of Ember Sanctum", open_it=True) == "Opened Case Study: Ember Sanctum."
    assert portfolio.pressed == ["CASE STUDY : EMBER SANCTUM"]


def test_the_calendar_on_github(monkeypatch):
    things = [Control("text", n, (0, y, 99, y + 9)) for n, y in (("GitHub activity", 1), ("895 contributions in the last year", 2), ("Contribution activity", 3))]
    monkeypatch.setattr(page, "_window", lambda: 7)
    monkeypatch.setattr(pilot, "page", lambda h: ("https://github.com/someone", things + things[:2]))
    monkeypatch.setattr(pilot, "bring", lambda c: c.box)
    assert page.find_on_page("the calendar that shows how much active I am") == "Here it is: 895 contributions in the last year."


def test_says_so_when_it_really_isnt_there(portfolio):
    assert page.find_on_page("Minecraft server") == "I read the whole page, and I can't find Minecraft server on it."


def test_a_name_heard_as_other_words(portfolio):
    assert page.find_on_page("Emperor's Stick") == "Here it is: Ember Sanctum."  # no AI needed (ctx.gemini is None here)
    for a, b in (("say I'm library", "Siam Library"), ("Tooktook rush", "Tuk-Tuk Rush"), ("mesh trap", "MeshPrep")):
        assert page.sound(a, b) >= page.SOUNDS, (a, b)
    for a, b in (("Minecraft server", "Resonance"), ("spider man", "Sample Hotel"), ("Harry Potter", "Baan Saffron"), ("fortnite", "Portfolio")):
        assert page.sound(a, b) < 65, (a, b)


def test_a_quick_model_finds_what_only_the_meaning_tells(portfolio, monkeypatch):
    def generate(prompt, cfg, models):
        n = re.search(r"^(\d+) \| text \| Say hello$", prompt, re.M)[1]
        return SimpleNamespace(text=f'{{"n": [{n}], "name": "Say hello"}}')
    monkeypatch.setattr(ctx, "gemini", SimpleNamespace(generate=generate))
    assert page.find_on_page("how to reach you") == "Here it is: Say hello."
    monkeypatch.setattr(ctx, "gemini", SimpleNamespace(generate=lambda *a: SimpleNamespace(text='{"n": [3], "name": "Something else"}')))
    assert "can't find" in page.find_on_page("how to reach you")  # its number and name disagree: a guess


def test_names_that_only_look_alike(portfolio):
    assert page.alike("smart", "Start here") < page.GOOD and page.alike("resume", "Resonance") < page.GOOD
    assert page.alike("canteen flow", "CanteenFlow") == 100 and page.alike("the game that I made, Ember Sanctum", "Ember Sanctum") == 100


def test_opens_real_links_and_counts_them(portfolio, monkeypatch):
    def generate(prompt, cfg, models):
        assert "#ember" not in prompt  # links within the page aren't websites
        rows = re.findall(r"^(\d+) \| link \| (?:PLAY|VISIT)", prompt, re.M)
        return SimpleNamespace(text=f'{{"n": [{", ".join(rows)}]}}')
    monkeypatch.setattr(ctx, "gemini", SimpleNamespace(generate=generate))
    monkeypatch.setattr(web, "broken", lambda u: 0)
    assert page.open_links("my projects", 5) == "Opened 2 tabs: Ember Sanctum and Sample Cafe. That's all I could find on this page."
    assert portfolio.opened == ["https://ember.example/", "https://cafe.example/"]
    portfolio.opened.clear()
    monkeypatch.setattr(web, "broken", lambda u: 404 if "cafe" in u else 0)
    assert "left out Sample Cafe, because it shows an error" in page.open_links("my projects", 2) and len(portfolio.opened) == 1


def test_scroll_to_the_calendar_and_the_bottom(portfolio, monkeypatch):
    found = []
    monkeypatch.setattr(page, "find_on_page", lambda what, site="", open_it=False: found.append((what, site, open_it)) or "Here it is.")
    assert quick.handle("Can you scroll it down to the calendar") == "Here it is." and found == [("the calendar", "", False)]
    monkeypatch.setattr(pilot, "scroll_end", lambda h, bottom: True)
    assert quick.handle("scroll all the way down") == "That's the bottom." and quick.handle("go to the top of the page") == "Back at the top."
    assert quick.handle("show me how to change the title on the website") is None  # that's a lesson


def test_scrolling_at_the_end_isnt_done(monkeypatch):
    import pyautogui
    monkeypatch.setattr(pyautogui, "scroll", lambda n: None)
    monkeypatch.setattr(pilot, "snapshot", lambda: ("GitHub", frozenset({"a", "b"})))
    assert screen.scroll("down").startswith("Nothing moved")


# ---------- quick replies, sites, names ----------
def test_openings_are_skipped(opened):
    assert quick.handle("Okay, open my GitHub.") == "Opening your GitHub." and opened == ["https://github.com/someone"]
    assert quick.handle("Open My Profile in GitHub") and opened[-1] == "https://github.com/someone"
    assert quick.bare("As I say, play something on YouTube") == "play something on YouTube" and quick.bare("Okay") == "Okay"
    assert brain.says_itself("Okay, go to example dot com", "open_website", {"target": "https://example.com"}, "Opened https://example.com in the default browser.") == "Opened Example."


def test_open_github_is_the_website_not_copilot(opened, monkeypatch):
    launched = []
    monkeypatch.setattr(apps.App, "launch", lambda self: launched.append(self.name))
    monkeypatch.setattr(apps.INDEX, "apps", lambda: [apps.App("GitHub Copilot", "app", "x"), apps.App("Claude", "app", "y")])
    assert quick.handle("Open GitHub") == "Opening GitHub." and opened == ["https://github.com"] and not launched
    assert quick.handle("Open Claude") == "Opening Claude." and launched == ["Claude"]  # that one is really installed


def test_scroll_down_is_instant(monkeypatch):
    monkeypatch.setattr(screen, "scroll", lambda d, n=5: "Nothing moved, so that's probably as far up as it goes." if d == "up" else "Scrolled down.")
    assert quick.handle("Scroll down a bit") == "Done." and quick.handle("scroll up").startswith("Nothing moved")


def test_my_voice_starts_learning_it(monkeypatch):
    from vedant.tools import owner
    monkeypatch.setattr(owner, "voice_id", lambda a: a)
    assert [quick.handle(t) for t in ("My Voice", "Learn my wife", "Learn my voice.")] == ["learn"] * 3


@pytest.mark.parametrize("args,fits", [
    ({"queries": ["Ember Sanctum", "Ember Sectrum"]}, {"question": "Ember Sanctum, Ember Sectrum"}), ({"question": "x"}, {"question": "x"}), ({}, {})])
def test_small_slips_in_a_tool_call(args, fits):
    assert _fit(screen.look_at_screen, args) == fits


# ---------- answers ----------
def test_claims_and_promises():
    ask = "Tell me, if you can improve yourself, what do you think you lack right now?"
    assert not brain.empty_claim(ask, "I'm running on your laptop, so I can't grow by myself.")
    assert brain.empty_claim("Open Spotify", "Opening it now!")
    assert brain.promised("I'm not quite at the bottom. Let me try scrolling a bit more for you.")
    for fine in ("I'll make sure to look closer next time.", "I'll remind you at 7 PM.", "Let me know if it works.", "Should I look again?"):
        assert not brain.promised(fine), fine


def test_a_long_answer_offers_the_rest():
    long = " ".join(f"This is sentence number {i} of a very long answer." for i in range(20))
    short = quick.not_too_long(long, "What should I build next?")
    assert len(short.split()) < 75 and short.endswith("Want to hear more?")
    assert quick.not_too_long(long, "Explain it in detail") == long and quick.not_too_long("Sure.", "Hi") == "Sure."


def test_camera_answer_to_a_long_question_isnt_worded_again():
    q = "What's the color of my shirt and what am I wearing, and my shoes?"
    assert brain.says_itself(q, "look_through_camera", {}, "A green shirt.") == "A green shirt."
    assert brain.says_itself("Look at me and then play lofi", "look_through_camera", {}, "A green shirt.") == ""
    assert brain.says_itself("Go back to GitHub and close all the other tabs, just keep those 2", "close_tabs", {}, "Closed 3 tabs and kept GitHub.")


# ---------- Claude in a tab ----------
def test_open_claude_and_write_the_prompt(monkeypatch, opened):
    monkeypatch.setattr(browser.time, "sleep", lambda s: None)
    monkeypatch.setattr(page, "_window", lambda: 7)
    monkeypatch.setattr(page, "_read", lambda h, w=0: ("https://claude.ai/new", [Control("text", "Build a website that gets real users.", (0, 0, 9, 9))]))
    monkeypatch.setattr(browser, "_run", lambda *a, **k: pytest.fail("used its own browser"))
    out = browser.ask_ai("Build a website that gets real users.", "Claude", just_write=True)
    assert out == "Claude is open with your prompt written in. Press Enter to send it."
    assert opened == ["https://claude.ai/new?q=Build%20a%20website%20that%20gets%20real%20users."]


def test_not_logged_in_uses_the_users_own_chrome(monkeypatch):
    monkeypatch.setattr(browser, "_run", lambda *a, **k: "I need you to log in to claude.ai once in my browser. ...")
    monkeypatch.setattr(browser, "_write_to", lambda key, prompt: f"{key}: {prompt}")
    assert browser.ask_ai("hi", "claude").endswith("claude: hi")


def test_its_own_window_was_closed(monkeypatch):
    tries = []

    def run(fn):
        tries.append(1)
        if len(tries) == 1:
            raise RuntimeError("Page.goto: Target page, context or browser has been closed")
        return "https://claude.ai"
    monkeypatch.setattr(browser.WORKER, "run", run)
    assert browser.open_vedant_browser("https://claude.ai").startswith("It's open on my screen") and len(tries) == 2


# ---------- lessons ----------
def test_settings_keeps_its_title_but_the_page_changed(monkeypatch):
    first, second = [frozenset(f"{p}{i}" for i in range(12)) for p in "ab"]
    seen = iter([first, first, second])
    monkeypatch.setattr(teach, "_names", lambda h: next(seen, second))
    monkeypatch.setattr(teach, "LOOK_AGAIN", 0.01)
    monkeypatch.setattr(pilot, "front_window", lambda: 5)
    monkeypatch.setattr(pilot, "title_of", lambda h: "Settings")
    assert teach.wait_for_user((0, 0, 9, 9), 5, "Settings", 5, mouse=lambda: (False, 0, 0)) == "moved on"
    assert not teach.another_page(first, first | {"new"})


def test_the_step_is_said_again(monkeypatch):
    monkeypatch.setattr(teach, "_names", lambda h: frozenset())
    monkeypatch.setattr(teach, "REMIND", 0.05)
    monkeypatch.setattr(pilot, "front_window", lambda: 5)
    monkeypatch.setattr(pilot, "title_of", lambda h: "Settings")
    said = []
    assert teach.wait_for_user(None, 5, "Settings", 0.4, mouse=lambda: (False, 0, 0), again=lambda: said.append(1)) == "nothing"
    assert said == [1]
