"""Fourth talk with Vedant (28 Dec 2026): Pilot, video keys, sound, waking and "did you say"."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import numpy as np
import pytest

from vedant import audio, brain, quick
from vedant.context import ctx
from vedant.ducking import Ducker
from vedant.settings import DEFAULTS, Settings
from vedant.tools import apps, pilot, projects, screen, video
from vedant.tools.pilot import Control


@pytest.fixture(autouse=True)
def reset_ctx(monkeypatch):
    monkeypatch.setattr(ctx, "settings", Settings(dict(DEFAULTS, project_folders=[])))
    monkeypatch.setattr(ctx, "gemini", None)
    monkeypatch.setattr(ctx, "confirm", lambda q, d="": False)
    apps.INDEX.set([apps.App("Notepad", "app", "n")])


# ---------- waking up ----------

@pytest.mark.parametrize("said", ["Hey Vedant", "Vedant", "Vedant, open Spotify", "Okay Vedank, what's the time?",
                                  "Haver Daunt, Open Spotify", "Hey the Daunt", "The Daunt", "Hello. Hey Vedant.",
                                  "Vedant is it raining", "Vedant, Vedant", "Okayvedant, close Spotify", "What's the time, Vedant?"])
def test_wakes_when_called(said):
    assert audio.addressed(said)


@pytest.mark.parametrize("said", ["This is Vedant, this is Vedant.", "My name is Vedant. I'm a guy.", "Vedant is a guy",
                                  "I made Vedant last month", "Vedant's laptop is new", "He said Vedant was late",
                                  "Have you met Vedant", "Vedant and Sun went home"])
def test_a_mention_does_not_wake_it(said):
    assert audio.has_name(said) and not audio.addressed(said)


def test_in_the_middle_of_other_talk_only_hey_vedant_counts():
    from vedant.audio import FRAME, Listener, Transcriber

    for heard, wakes in (("Vedant, that was", False), ("hey Vedant open", True)):
        lst = Listener(ctx.settings, Transcriber(), on_text=lambda t: None)
        lst._spotter = SimpleNamespace(heard_name=lambda pcm, h=heard: (pcm.size > 0 and bool((pcm == 9).any()), h))
        talk = [lst._wake_step(np.full(FRAME, 1, np.int16), 0.9) for _ in range(80)]
        call = [lst._wake_step(np.full(FRAME, 9, np.int16), 0.9) for _ in range(25)]
        assert not any(talk) and any(c is not None for c in call) is wakes


@pytest.mark.parametrize("text,sure,want", [
    ("Landisle, Dhanap, Testor, Chow, Belganda, Anant, Saikan, Manu, Manu, Manu, Manu, Manu", -0.99, "scrambled"),
    ("Manu, Manu, Manu, Manu", -0.3, "scrambled"),
    ("Tiamat Sintu, Mandari, Mahabharat Game, Mahabharat Game, Boro, Sudasun, Mori.", -0.6, "scrambled"),
    ("No, no, no, no, no.", -0.3, ""), ("Milk, eggs, bread, butter, rice, tea", -0.3, ""),
    ("Or YouTube.", -0.82, "unsure"), ("Make This Video Fullscreen In YouTube.", -0.59, ""),
    ("What Have Been Done In This?", -0.60, ""), ("Me.", -1.04, "scrambled"),
])
def test_noise_is_not_a_request(text, sure, want):
    assert audio.doubt(text, sure) == want


# ---------- "Did you say ...?" ----------

def test_unsure_hearing_is_checked_and_nothing_runs(monkeypatch):
    ran = []
    monkeypatch.setattr(brain, "run_tool", lambda n, a: ran.append((n, a)) or "Opened it.")
    monkeypatch.setattr(quick.web, "open_website", lambda url: ran.append(url))
    monkeypatch.setattr(quick, "_SITE_URLS", {})  # these open without the AI now; here it should be asked
    asked = []

    def answer(**k):
        from google.genai import types

        asked.append(k["contents"][-1].parts[0].text)
        part = types.Part.from_text(text="Sure, YouTube?")
        return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))],
                               function_calls=[], text=part.text)

    b = brain.Brain(ctx.settings, SimpleNamespace(models=SimpleNamespace(generate_content=answer)))
    assert b.ask("Or YouTube.", unsure=True) == 'Did you say "Open YouTube"?'
    assert ran == [] and asked == []  # it once started the Mahabharat game here
    b.ask("Yes.")
    assert asked == ["Open YouTube"]
    b.ask("Or YouTube.", unsure=True)
    assert b.ask("No.") == "Okay. What did you want?" and len(asked) == 1
    b.ask("Or YouTube.", unsure=True)
    b.ask("No, open Gmail")
    assert asked[-1] == "open Gmail"
    b.ask("Or YouTube.", unsure=True)
    b.ask("Yes please, do that.", unsure=True)  # a mumbled yes is still a yes
    assert asked[-1] == "Open YouTube"
    b.ask("Yes")  # no question open any more
    assert asked[-1] == "Yes"


def test_simple_commands_still_work_when_unsure(monkeypatch):
    monkeypatch.setattr(quick, "handle", lambda t: "Done.")
    assert brain.Brain(ctx.settings, None).ask("Volume up", unsure=True) == "Done."


# ---------- replies ----------

@pytest.mark.parametrize("raw,want", [
    ("Got it. The arrow fixes are in. Anything else you need?", "Got it. The arrow fixes are in."),
    ("The game is running, boss. Let me know if you want to dive in or check any files.", "The game is running, boss."),
    ("Which game do you mean?", "Which game do you mean?"), ("Anything else?", "Anything else?"),
])
def test_no_empty_question_at_the_end(raw, want):
    assert quick.spoken(raw) == want


def test_lists_become_one_sentence_unless_asked_for():
    raw = "So far I have:\n\n- **Rested** when told.\n- Opened Chrome.\n- Checked the news.\n- Slept."
    assert quick.brief(raw, "what was done") == "So far I have: Rested when told; Opened Chrome; Checked the news, and 1 more."
    assert quick.brief(raw, "list everything you did") == raw


@pytest.mark.parametrize("text,yes", [("What Have Been Done In This?", True), ("what is this", True), ("can you read this", True),
                                      ("what is this song called", False), ("open this", False), ("who are you", False)])
def test_this_means_the_screen(text, yes):
    assert bool(brain._ON_SCREEN.search(text)) is yes


# ---------- finding things by name ----------

PAGE = [Control("button", "Search", (900, 10, 940, 40)), Control("link", "Lofi beats 3 hours", (100, 100, 400, 300)),
        Control("link", "Ember Sanctum trailer 2 minutes", (450, 100, 750, 300)),
        Control("button", "Full screen (f)", (1190, 1050, 1220, 1080)), Control("button", "Subscribe to Lofi", (10, 500, 90, 530)),
        Control("button", "Delete", (5, 5, 25, 25)), Control("button", "Delete", (5, 105, 25, 125))]


@pytest.mark.parametrize("target,name", [("the fullscreen button", "Full screen (f)"), ("search", "Search"),
                                         ("Subscribe button", "Subscribe to Lofi"), ("delete", None),
                                         ("the second video", None), ("settings", None),
                                         ("the video about ember sanctum", "Ember Sanctum trailer 2 minutes"),
                                         ("the lofi video", None)])
def test_match_by_name(target, name):
    hit = pilot.match_name(target, PAGE)
    assert (hit.name if hit else None) == name


def test_videos_are_counted_without_adverts():
    page = [Control("link", n, (0, i * 50, 300, i * 50 + 40)) for i, n in enumerate((
        "Fight Zombies, Rule the World!", "Godot tutorial 1 hour, 17 minutes", "Brackeys", "Godot tutorial 1 hour, 17 minutes",
        "Make a game 43 seconds", "Shorts", "3D course 2 hours"))]
    for said, name in (("the first video", "Godot tutorial"), ("the second video", "Make a game"), ("3rd video", "3D course"),
                       ("the last video", "3D course")):
        assert pilot.nth_video(said, page).name.startswith(name), said
    for said in ("the fourth video", "the second link", "the video about godot"):
        assert pilot.nth_video(said, page) is None, said


def look_at(monkeypatch, found=PAGE, title="Home - YouTube - Google Chrome"):
    monkeypatch.setattr(pilot, "front_window", lambda: 7)
    monkeypatch.setattr(pilot, "title_of", lambda h: title)
    monkeypatch.setattr(pilot, "controls", lambda h=0, hidden_too=False: found)
    monkeypatch.setattr(pilot, "_reachable", lambda c, h: True)


def test_the_ai_picks_from_the_names_when_only_it_can_tell(monkeypatch):
    look_at(monkeypatch)
    sent = []
    monkeypatch.setattr(ctx, "gemini", SimpleNamespace(
        available=lambda **k: ["m"], generate=lambda c, cfg=None, models=None: sent.append(c) or SimpleNamespace(
            text='[{"n": 3, "name": "Ember Sanctum trailer 2 minutes"}, {"n": 2, "name": "Lofi"}]')))
    assert pilot.find("the one under lofi beats")["label"].startswith("Ember Sanctum")
    assert "3 | link | Ember Sanctum trailer" in sent[0]
    ctx.gemini.generate = lambda *a, **k: SimpleNamespace(text='{"n": 0}')
    assert pilot.find("the one under lofi beats") is None  # not sure: the screenshot way takes over
    monkeypatch.setattr(pilot, "controls", lambda h=0, hidden_too=False: (_ for _ in ()).throw(TimeoutError()))
    assert pilot.find("search") is None


@pytest.mark.parametrize("answer,name", [
    ('{"n": 2, "name": "Lofi beats 3 hours"}', "Lofi beats 3 hours"),
    ('{"n": 4, "name": "Lofi beats 3 hours"}', "Lofi beats 3 hours"),  # miscounted: the name decides
    ('{"n": 3, "name": "Delete"}', None), ('{"n": 3}', None), ('{"n": 0}', None), ("sorry", None), ("", None),
])
def test_the_name_and_number_must_agree(answer, name):
    hit = pilot._picked(answer, PAGE)
    assert (hit.name if hit else None) == name


def test_the_search_box_is_not_the_search_button():
    page = PAGE + [Control("text box", "Search", (300, 10, 890, 40))]
    assert pilot.match_name("the search box", page).kind == "text box"
    assert pilot.match_name("the search bar", page).kind == "text box"
    assert pilot.match_name("search button", page).kind == "button"


def test_click_uses_the_name_and_says_what_changed(monkeypatch):
    import pyautogui

    look_at(monkeypatch)
    clicks, titles = [], ["Home - YouTube"]
    monkeypatch.setattr(pyautogui, "moveTo", lambda *a, **k: None)
    monkeypatch.setattr(pyautogui, "click", lambda x, y, **k: clicks.append((x, y)) or titles.append("Lofi beats - YouTube"))
    monkeypatch.setattr(screen, "locate", lambda t: pytest.fail("no screenshot needed"))
    monkeypatch.setattr(pilot, "title_of", lambda h: titles[-1])
    assert screen.click_on("search") == 'Clicked Search. The window now shows "Lofi beats - YouTube".'
    assert clicks == [(920, 25)]
    monkeypatch.setattr(pyautogui, "click", lambda *a, **k: None)
    monkeypatch.setattr(pilot, "what_changed", lambda b, real=pilot.what_changed: real(b, 0.2))
    assert "may not have worked" in screen.click_on("search")


def test_a_risky_name_still_asks(monkeypatch):
    import pyautogui

    look_at(monkeypatch, [Control("button", "Buy now", (0, 0, 40, 40))])
    monkeypatch.setattr(pyautogui, "moveTo", lambda *a, **k: None)
    monkeypatch.setattr(pyautogui, "click", lambda *a, **k: pytest.fail("they said no"))
    assert "said no" in screen.click_on("buy now")


def test_a_frozen_window_does_not_freeze_vedant():
    eyes = pilot._Eyes()
    began = time.monotonic()
    with pytest.raises(TimeoutError):
        eyes.ask(lambda api: time.sleep(3), 0.4)
    assert time.monotonic() - began < 1.5
    assert eyes.ask(lambda api: 5, 4) == 5  # and the next look works


# ---------- video keys ----------

@pytest.mark.parametrize("said,act", [
    ("Make This Video Fullscreen In YouTube.", "fullscreen"), ("full screen", "fullscreen"), ("make it full screen please", "fullscreen"),
    ("put the video in full screen", "fullscreen"), ("fullscreen this video", "fullscreen"), ("exit full screen", "exit_fullscreen"),
    ("close fullscreen", "exit_fullscreen"), ("pause the video", "pause"), ("play this video", "play"), ("mute the video", "mute"),
    ("turn on subtitles", "captions"), ("next video", "next"), ("go back 10 seconds", "back"),
])
def test_video_phrases(monkeypatch, said, act):
    done = []
    monkeypatch.setattr(video, "video_control", lambda a: done.append(a) or "OK.")
    assert quick.handle(said) == "OK." and done == [act]


def test_other_phrases_are_not_video_keys(monkeypatch):
    monkeypatch.setattr(video, "video_control", lambda a: pytest.fail(a))
    for t in ("open the second video", "play lofi on youtube", "what is full screen", "find the next video about cats"):
        assert video.handle(quick._clean(t)) is None, t


def player(monkeypatch, big=False, typing=False, names=("Pause (k)",), key_works=True):
    import pyautogui

    look_at(monkeypatch, [Control("button", n, (0, 0, 40, 40)) for n in names])
    state, pressed = {"big": big}, []

    def press(*keys):
        pressed.append("+".join(keys))
        if key_works and keys == ("f",):
            state["big"] = not state["big"]

    monkeypatch.setattr(apps, "_windows", lambda: [])
    monkeypatch.setattr(pilot, "is_fullscreen", lambda h: state["big"])
    monkeypatch.setattr(pilot, "bring_to_front", lambda h: True)
    monkeypatch.setattr(pilot, "typing_in_box", lambda: typing)
    monkeypatch.setattr(pyautogui, "hotkey", press)
    monkeypatch.setattr(pyautogui, "click", lambda x, y: pressed.append("click"))
    return pressed


def test_fullscreen_is_checked_and_never_undone(monkeypatch):
    keys = player(monkeypatch)
    assert video.video_control("fullscreen") == "It's full screen now." and keys == ["f"]
    assert video.video_control("fullscreen") == "It's already full screen." and keys == ["f"]
    assert video.video_control("exit full screen") == "Back to normal size." and keys == ["f", "f"]
    player(monkeypatch, key_works=False)
    assert "didn't change size" in video.video_control("fullscreen")


def test_play_pause_and_text_boxes(monkeypatch):
    keys = player(monkeypatch)
    assert video.video_control("play") == "It's already playing." and keys == []
    assert video.video_control("pause") == "Paused." and keys == ["k"]
    keys = player(monkeypatch, typing=True, names=("Full screen (f)",))
    video.video_control("fullscreen")
    assert keys == ["click"]  # an f would only be typed into the search box
    keys = player(monkeypatch, typing=True, names=("Search",))
    assert "didn't press" in video.video_control("captions") and keys == []


def test_no_video_open_goes_to_the_ai(monkeypatch):
    look_at(monkeypatch, title="Inbox - Gmail")
    monkeypatch.setattr(apps, "_windows", lambda: [])
    assert video.handle("full screen") is None


# ---------- other sound while listening ----------

class Volume:
    def __init__(self, v): self.v = v
    def GetMasterVolume(self): return self.v
    def SetMasterVolume(self, v, _): self.v = v


def wait_for(test, seconds=3):
    end = time.monotonic() + seconds
    while not test() and time.monotonic() < end:
        time.sleep(0.02)
    return test()


def test_sound_goes_down_while_listening_and_comes_back(tmp_path):
    chrome, memo = Volume(0.8), tmp_path / "ducked.json"
    d = Ducker(25, memo, lambda: [("chrome.exe", chrome)])
    d.state("listening")
    assert wait_for(lambda: abs(chrome.v - 0.2) < 0.01) and json.loads(memo.read_text())["chrome.exe"][0] == 0.8
    for s in ("transcribing", "idle", "speaking"):  # a short gap doesn't bring it back
        d.state(s)
    time.sleep(0.8)
    assert abs(chrome.v - 0.2) < 0.01
    d.state("idle")
    assert wait_for(lambda: chrome.v == 0.8) and wait_for(lambda: not memo.exists())


def test_sound_is_put_back_after_a_crash_and_your_own_change_is_kept(tmp_path):
    memo = tmp_path / "ducked.json"
    memo.write_text(json.dumps({"chrome.exe": [0.8, 0.2]}))
    chrome = Volume(0.2)
    d = Ducker(25, memo, lambda: [("chrome.exe", chrome)])
    assert wait_for(lambda: chrome.v == 0.8) and wait_for(lambda: not memo.exists())
    d.state("listening")
    assert wait_for(lambda: abs(chrome.v - 0.2) < 0.01)
    chrome.v = 0.5  # the user moved it
    d.close()
    assert chrome.v == 0.5


def test_sound_can_be_left_alone():
    chrome = Volume(0.8)
    Ducker(0, None, lambda: [("chrome.exe", chrome)]).state("listening")
    time.sleep(0.2)
    assert chrome.v == 0.8


# ---------- a game that is already open ----------

def test_an_open_game_is_brought_forward_not_started_twice(tmp_path, monkeypatch):
    import psutil

    game = tmp_path / "mahabharat-game"
    game.mkdir()
    (game / "project.godot").write_text("")
    ctx.settings["project_folders"] = [str(tmp_path)]
    started, front, running = [], [], []
    monkeypatch.setattr(projects, "_godot_exe", lambda: "godot.exe")
    monkeypatch.setattr(projects.subprocess, "Popen", lambda cmd, **k: started.append(cmd))
    monkeypatch.setattr(psutil, "process_iter", lambda f: [SimpleNamespace(info=i) for i in running])
    monkeypatch.setattr(pilot, "windows_of", lambda pid: [pid * 10])
    monkeypatch.setattr(pilot, "bring_to_front", lambda h: front.append(h) or True)
    running.append({"pid": 3, "name": "Godot_v4.exe", "cmdline": ["godot", "--headless", "--path", str(game)]})  # a test run
    assert projects.run_project("mahabharat") == "Started the game Mahabharat Game. It opens in its own window."
    running.append({"pid": 4, "name": "Godot_v4.exe", "cmdline": ["godot", "--path", str(game)]})
    assert "already open" in projects.run_project("mahabharat") and front == [40] and len(started) == 1
