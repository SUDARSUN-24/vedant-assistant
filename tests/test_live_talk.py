"""What went wrong in the first long talk with Vedant (28 Dec 2026), one test per problem."""
from __future__ import annotations

import json
import queue
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from vedant import audio, quick
from vedant.context import ctx
from vedant.settings import DEFAULTS, Settings


@pytest.fixture(autouse=True)
def reset_ctx(monkeypatch):
    monkeypatch.setattr(ctx, "settings", Settings(dict(DEFAULTS)))
    monkeypatch.setattr(ctx, "rest", None)
    monkeypatch.setattr(ctx, "confirm", lambda q, d="": False)


# ---------- "go to sleep" ----------

@pytest.mark.parametrize("said", ["Go to sleep.", "Hey Vedant, go to sleep", "Take a rest.", "sleep",
                                  "You can rest now", "stop listening", "take a break please",
                                  "You go to sleep, not the laptop. You rest. Take a rest.",
                                  "No, no, I meant you. Go to sleep."])
def test_go_to_sleep_rests_vedant_not_the_laptop(monkeypatch, said):
    rested = []
    monkeypatch.setattr(ctx, "rest", lambda: rested.append(1))
    monkeypatch.setattr(quick.system, "power", lambda a: pytest.fail("the laptop must stay awake"))
    assert "Resting" in quick.handle(said)
    assert rested == [1]


@pytest.mark.parametrize("said", ["put my laptop to sleep", "close my laptop", "sleep the computer"])
def test_laptop_sleep_still_works_and_a_no_sounds_normal(said):
    assert quick.handle(said) == "Okay, I won't."  # confirm says no


def test_talking_about_sleep_is_not_an_order(monkeypatch):
    monkeypatch.setattr(ctx, "rest", lambda: pytest.fail("nobody asked it to rest"))
    for t in ("I need to go to sleep early tonight", "should I take a break?, I'm tired", "No, no, no, no."):
        assert quick._rest(t) is None, t


def test_internal_notes_are_never_spoken():
    assert quick.spoken("The user said no.") == "Okay, I won't."
    assert quick.spoken("The user said no, so I didn't click.") == "Okay, I won't."
    assert quick.spoken("Opening Spotify.") == "Opening Spotify."


def test_resting_needs_a_real_call():
    for t in ("Hey Vedant", "Hello Vedant", "Haverdant", "Vedant, wake up", "Okay, hey Vedant."):
        assert audio.called(t), t
    for t in ("Vedant", "I made Vedant last month", "this is my assistant Vedant"):
        assert not audio.called(t), t


# ---------- hearing ----------

@pytest.mark.parametrize("text,cut,scrap", [
    ("So, it is...", True, True), ("Open the", True, True), ("I want to see the graphics and the", True, False),
    ("Open Chrome.", False, False), ("Play lofi...", True, False), ("What is it for?", False, False),
    ("Open", True, True), ("Open.", True, True), ("Stop", False, False),
    ("Go to sleep.", False, False), ("Turn it on.", False, False), ("Yes.", False, False), ("", False, False),
])
def test_half_sentences(text, cut, scrap):
    assert audio.unfinished(text) is cut
    assert audio.fragment(text) is scrap


class FakeSTT:
    """Hears each clip as the next line; remembers how long the clips were."""

    def __init__(self, *lines):
        self.lines, self.sizes, self.sure = list(lines), [], -0.2

    def transcribe(self, pcm, named=False):
        self.sizes.append(len(pcm))
        return self.lines.pop(0)


def listener(stt, talking, on_text=lambda t: None):
    """A Listener fed by hand: talking = 1/0 per 80 ms frame."""
    lst = audio.Listener(ctx.settings, stt, on_text=on_text)
    lst.running.set()
    for on in talking:
        lst._frames.put(np.full(audio.FRAME, 3000 if on else 0, np.int16))
    lst._speech_prob = lambda frame, rms: 1.0 if rms > 100 else 0.0
    return lst


def test_a_pause_in_the_middle_keeps_listening():
    got = []
    stt = FakeSTT("So, it is...", "So, it is running on my laptop.")
    lst = listener(stt, [1] * 10 + [0] * 12 + [1] * 10 + [0] * 12)
    lst._capture(audio.CaptureRequest(2, got.append, beep=False, keep_audio=True))
    assert got == ["So, it is running on my laptop."]
    assert stt.sizes[1] > stt.sizes[0]  # both halves, heard as one


def test_an_answered_question_stops_listening():
    """The button was clicked while the mic was still open: the next words were swallowed."""
    got = []
    lst = listener(FakeSTT("No, no, no, no."), [0] * 50)
    req = lst.request_capture(got.append, beep=False)
    lst.cancel(req)
    assert req.done.is_set() and lst._pending is None
    running = audio.CaptureRequest(30, got.append, beep=False, keep_audio=True)
    t = threading.Thread(target=lst._capture, args=(running,))
    t.start()
    lst.cancel(running)
    t.join(3)
    assert not t.is_alive() and running.done.is_set() and got == []


# ---------- the app as a whole, with a pretend screen, voice and mic ----------

@pytest.fixture
def app(monkeypatch):
    from vedant import main

    v = main.Vedant.__new__(main.Vedant)
    said, asked, captures, cancelled = [], [], [], []
    quiet = SimpleNamespace(**{n: (lambda *a, **k: None) for n in (
        "show_user", "show_reply", "set_status", "set_state", "add", "hide_confirm", "clear_confirm", "ask_confirm")})
    v.s, v.hud, v.phone = ctx.settings, quiet, quiet
    v.voice = SimpleNamespace(say=said.append, stop=lambda: None)

    def capture(callback=None, start_timeout=None, beep=True, **k):
        req = audio.CaptureRequest(1, callback)
        captures.append(req)
        return req

    v.listener = SimpleNamespace(resting=False, muted=False, running=threading.Event(),
                                 request_capture=capture, cancel=cancelled.append,
                                 in_talk=False, capturing=False, stay_open=lambda s: None, close_talk=lambda: None)
    v.listener.running.set()
    v.voiceid = SimpleNamespace(knows_owner=True)
    v.brain = SimpleNamespace(ask=lambda text, **k: asked.append((text, k)) or "Sure.")
    v._cancel_confirm, v.source, v.busy = None, "", threading.Event()
    v._doubt, v._declined, v._answer, v._did = ("", ""), False, "", False
    v.requests = queue.Queue()
    v.said, v.asked, v.captures, v.cancelled = said, asked, captures, cancelled
    return v


def test_button_answer_drops_the_recording(app):
    app.hud = SimpleNamespace(**vars(app.hud))
    app.hud.ask_confirm = lambda q, d, decide, **k: threading.Timer(0.3, decide, (True,)).start()
    assert app.confirm("Click Sudarsun?") is True
    assert app.cancelled == app.captures and len(app.captures) == 1


def test_after_a_no_it_listens_for_what_you_meant(app):
    def ask(text, **k):
        app._declined = True
        return "Okay, I won't."

    app.brain.ask = ask
    app._handle("voice", "put my laptop to sleep")
    assert len(app.captures) == 1


def test_resting_opens_no_microphone(app):
    app.brain.ask = lambda text, **k: app.rest() or "Resting?"
    app._handle("voice", "go to sleep")
    assert app.listener.resting and app.captures == []


def test_half_a_sentence_and_unsure_hearing_reach_the_brain(app):
    app._handle("voice", "So, it is...")
    assert app.asked[-1][1]["scrap"] is True
    app._answer = "Sudarsun..."
    app._handle("voice", "Sudarsun...")  # an answer to Vedant's own question
    assert app.asked[-1][1]["scrap"] is False
    app._doubt = ("And Sudarsan One Open-Net Formal.", "unsure")
    app._handle("voice", "And Sudarsan One Open-Net Formal.")
    assert app.asked[-1][1]["unsure"] is True


def test_a_slow_answer_gets_a_word_first(app, monkeypatch):
    from vedant import main

    monkeypatch.setattr(main, "NUDGES", ((0.05, "Still on it."),))
    app.brain.ask = lambda text, **k: time.sleep(0.4) or "Done."
    app._handle("voice", "what is this")
    assert app.said == ["Still on it.", "Done."]
    app.said.clear()
    app.brain.ask = lambda text, **k: "Fast."
    app._handle("voice", "what is this")
    assert app.said == ["Fast."]


def test_scrap_asks_without_using_the_ai():
    from vedant.brain import Brain

    b = Brain(ctx.settings, None)
    reply = b.ask("So, it is...", scrap=True)
    assert "I only caught" in reply and "So, it is" in reply and reply.endswith("?")


# ---------- AI models ----------

class Overloaded(Exception):
    code = 503


def chain(behaviour, models=("big", "x-lite")):
    from vedant.gemini import Gemini

    calls = []

    class Models:
        def generate_content(self, model, contents, config):
            calls.append(model)
            return behaviour(model)

    return Gemini({"models": list(models)}, SimpleNamespace(models=Models())), calls


def test_a_model_that_keeps_failing_rests_longer_each_time():
    def behave(model):
        if model == "big":
            raise Overloaded("503")
        return "hi"

    g, calls = chain(behave)
    rests = []
    for _ in range(4):
        assert g.generate("hi") == "hi"
        rests.append(round(g._rest["big"] - time.time()))
        g._rest.clear()  # its rest is over, and so are its ten minutes at the back of the line
        g._slow.clear()
    assert rests == [60, 300, 1500, 3600]


def test_a_slow_model_goes_to_the_back_of_the_line(monkeypatch):
    from vedant import gemini

    monkeypatch.setattr(gemini, "SLOW_SECONDS", 0.05)
    g, calls = chain(lambda m: time.sleep(0.1 if m == "big" else 0) or m)
    assert g.generate("hi") == "big"
    assert g.available() == ["x-lite", "big"]
    assert g.generate("hi") == "x-lite"


def test_each_call_has_a_time_limit():
    from google.genai import types

    from vedant import gemini

    text = gemini.Gemini._with_timeout(None, "hi")
    assert text.http_options.timeout == gemini.TEXT_TIMEOUT * 1000
    pic = [types.Part.from_bytes(data=b"x", mime_type="image/jpeg"), "what is this"]
    cfg = types.GenerateContentConfig(temperature=0.2)
    out = gemini.Gemini._with_timeout(cfg, pic)
    assert out.http_options.timeout == gemini.VISION_TIMEOUT * 1000 and out.temperature == 0.2
    assert cfg.http_options is None  # the caller's config is left alone


def test_small_talk_goes_to_a_quick_model():
    from vedant.brain import quick_first, small_talk

    assert small_talk("I'll probably like improve the graphics and then I will take your suggestion")
    for t in ("open chrome", "what do you think?", "can you see my game", "remind me at 5"):
        assert not small_talk(t), t
    assert quick_first(["gemini-3-flash", "gemini-lite", "groq:x"]) == ["gemini-lite", "groq:x", "gemini-3-flash"]


# ---------- Chrome, clicks, projects ----------

@pytest.fixture
def chrome(tmp_path, monkeypatch):
    from vedant.tools import apps, web

    d = tmp_path / "Google/Chrome/User Data"
    d.mkdir(parents=True)
    (d / "Local State").write_text(json.dumps({"profile": {"last_used": "Profile 5", "info_cache": {
        "Profile 1": {"name": "Work"}, "Profile 2": {"name": "someone@example.com"},
        "Profile 5": {"name": "Sudarsun"}}}}), encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(web, "browser_exe", lambda name: "chrome.exe")
    ran = []
    monkeypatch.setattr(apps.subprocess, "Popen", lambda cmd, **k: ran.append(cmd))
    return ran


def test_open_chrome_skips_the_profile_picker(chrome):
    from vedant.tools import apps

    apps.App("Google Chrome", "app", "Chrome").launch()
    assert chrome == [["chrome.exe", "--profile-directory=Profile 5"]]
    assert quick.handle("open chrome with the work profile") == "Opening Chrome with Work."
    assert "Sudarsun" in apps.open_app("chrome", profile="Sudarsan")  # misheard by one letter
    assert [c[1][-1] for c in chrome] == ["5", "1", "5"]
    assert "someone" in apps.open_app("chrome", profile="zebra")
    assert "@" not in apps.open_app("chrome", profile="zebra")  # no email addresses to the AI
    ctx.settings["chrome_profile"] = "Work"
    assert apps.find_chrome_profile()[1] == "Work"


def test_only_risky_clicks_ask(monkeypatch):
    import pyautogui

    from vedant.tools import screen

    clicks, asked = [], []
    monkeypatch.setattr(pyautogui, "moveTo", lambda *a, **k: None)
    monkeypatch.setattr(pyautogui, "click", lambda *a, **k: clicks.append(a))
    monkeypatch.setattr(ctx, "confirm", lambda q, d="": asked.append(q) or False)
    monkeypatch.setattr(ctx, "confirm_master", lambda q, d="", times=2: asked.append(q) or False)
    monkeypatch.setattr(screen, "locate", lambda t: {"found": True, "x": 5, "y": 6, "label": t})
    assert screen.click_on("the Sudarsun profile").startswith("Clicked")
    assert clicks == [(5, 6)] and asked == []
    for risky in ("Send button", "Delete", "Buy now", "Install", "Allow", "OK", "Shut down", "Don't save"):
        assert "said no" in screen.click_on(risky), risky
    assert len(clicks) == 1 and len(asked) == 8


def test_project_opens_on_the_port_it_really_uses(monkeypatch):
    from vedant.tools import projects

    pages = {5173}
    monkeypatch.setattr(projects, "_serves_page", lambda port, host="": port in pages)
    monkeypatch.setattr(projects, "_family", lambda pid: ({pid, 2}, True))
    monkeypatch.setattr(projects, "_ports_of", lambda pids: {9229: "127.0.0.1", 5173: "[::1]"})
    began = time.monotonic()
    assert projects._wait_ready(1, expected=3000, seconds=5) == 5173
    assert time.monotonic() - began < 1
    monkeypatch.setattr(projects, "_family", lambda pid: ({pid}, False))
    monkeypatch.setattr(projects, "_ports_of", lambda pids: {})
    monkeypatch.setattr(projects.time, "sleep", lambda s: None)
    assert projects._wait_ready(1, 3000, 5) == "stopped"


def test_a_slow_project_does_not_hold_up_the_talk(tmp_path, monkeypatch):
    from vedant.tools import projects, web

    (tmp_path / "ember-sanctum").mkdir()
    (tmp_path / "ember-sanctum/package.json").write_text(json.dumps({"scripts": {"dev": "node dev.mjs"}}))
    ctx.settings["project_folders"] = [str(tmp_path)]
    told, opened, envs = [], [], []
    monkeypatch.setattr(ctx, "confirm", lambda q, d="": True)
    monkeypatch.setattr(ctx, "announce", told.append)
    monkeypatch.setattr(web, "open_website", lambda url: opened.append(url))
    monkeypatch.setattr(projects, "running_port", lambda folder, expected=0: None)
    monkeypatch.setattr(projects.subprocess, "Popen",
                        lambda *a, **k: envs.append(k["env"]) or SimpleNamespace(pid=1))
    answers = [None, 5173]
    monkeypatch.setattr(projects, "_wait_ready", lambda pid, port, seconds: answers.pop(0))
    assert "still starting" in projects.run_project("Ember Sanctum")
    for _ in range(50):
        if told:
            break
        time.sleep(0.02)
    assert opened == ["http://localhost:5173"] and "Ember Sanctum is running" in told[0]
    assert envs[0]["NO_OPEN"] == "1"  # only one browser tab


# ---------- second and third talk ----------

@pytest.mark.parametrize("text,sure,want", [
    ("Go to sleep.", -0.56, ""), ("Open Chrome.", -0.44, ""), ("Peakhouse, S.S.S.S.S.S.S", -1.45, "scrambled"),
    ("Highkey.", -0.65, "scrambled"), ("Lowkey I'm bored", -0.45, ""), ("N O I S A T, Open Ember Sanctum,", -0.71, "unsure"),
])
def test_how_unclear_was_it(text, sure, want):
    assert audio.doubt(text, sure) == want


def test_first_word_is_kept_when_you_answer_straight_away():
    """"Open Google Chrome" became "Google Chrome": the first half second was thrown away."""
    stt = FakeSTT("Open Google Chrome.")
    got = []
    lst = listener(stt, [1] * 5 + [0] * 12)
    for on, own in [(0, True)] * 6 + [(0, False)] + [(1, False)] * 4:  # Vedant's voice, a gap, then "Open"
        lst._recent.append((np.full(audio.FRAME, 3000 if on else 0, np.int16), own))
    lst._capture(audio.CaptureRequest(2, got.append, beep=False))
    frames = stt.sizes[0] / audio.FRAME
    assert got == ["Open Google Chrome."]
    assert frames >= 4 + 5  # the four frames of "Open" are in the recording


def test_only_a_name_goes_straight_to_listening():
    lst = listener(FakeSTT(), [])
    lst._spotter = SimpleNamespace(heard_name=lambda pcm: (True, "Hey Vedant"))
    out = [lst._wake_step(np.full(audio.FRAME, 3000, np.int16), 1.0) for _ in range(8)]
    out += [lst._wake_step(np.zeros(audio.FRAME, np.int16), 0.0) for _ in range(6)]
    assert any(out) and lst._bare
    lst._spotter = SimpleNamespace(heard_name=lambda pcm: (True, "Hey Vedant, open"))
    [lst._wake_step(np.full(audio.FRAME, 3000, np.int16), 1.0) for _ in range(8)]
    [lst._wake_step(np.zeros(audio.FRAME, np.int16), 0.0) for _ in range(6)]
    assert not lst._bare


def test_scrambled_speech_is_not_sent_to_the_ai(app):
    from vedant.brain import Brain

    app._doubt = ("Highkey.", "scrambled")
    app._handle("voice", "Highkey.")
    assert app.asked[-1][1]["scrambled"] is True
    assert Brain(ctx.settings, None).ask("Highkey.", scrambled=True).endswith("again?")


def test_an_old_answer_is_skipped_when_you_already_said_it_again(app):
    app.requests.put(("voice", "Open Ember Sanctum"))
    app._handle("voice", "what is this")
    assert app.said == []
    app.brain.ask = lambda text, on_tool=None, **k: on_tool("open_app", {}) or "Opened it."
    app._handle("voice", "open chrome")  # something was done: always say so
    assert app.said == ["Opened it."]


def reply(text=None, call=None):
    from google.genai import types

    part = types.Part.from_function_call(name=call[0], args=call[1]) if call else types.Part.from_text(text=text)
    return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))],
                           function_calls=[SimpleNamespace(name=call[0], args=call[1])] if call else [], text=text)


def brain_with(monkeypatch, *replies):
    from vedant import brain

    ran, left = [], list(replies)
    monkeypatch.setattr(brain, "run_tool", lambda name, args: ran.append(name) or "Started.")
    client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **k: left.pop(0)))
    return brain.Brain(ctx.settings, client), ran


def test_it_cannot_say_it_did_something_it_did_not_do(monkeypatch):
    b, ran = brain_with(monkeypatch, reply("Starting Ember Sanctum right up for you, boss!"),
                        reply(call=("run_project", {"name": "ember-sanctum"})), reply("It's starting."))
    assert b.ask("please get my ember game going, open it") == "It's starting." and ran == ["run_project"]
    b, ran = brain_with(monkeypatch, reply("Starting it now!"), reply("Launching it!"))
    assert "haven't actually done" in b.ask("please get my ember game going, open it") and ran == []
    b, ran = brain_with(monkeypatch, reply("Haha, I'm just chilling, running on vibes."))
    assert "vibes" in b.ask("nice one my friend")  # small talk isn't checked


def test_project_by_name_needs_no_ai(tmp_path, monkeypatch):
    from vedant.brain import Brain
    from vedant.tools import apps, projects

    for d in ("ember-sanctum", "mahabharat-game", "portfolio"):
        (tmp_path / d).mkdir()
    ctx.settings["project_folders"] = [str(tmp_path)]
    apps.INDEX.set([apps.App("Notepad", "app", "n")])
    ran = []
    monkeypatch.setattr(projects, "run_project", lambda name: ran.append(name) or "Ember Sanctum is running.")
    assert projects.named_project("Mahabharat game").name == "mahabharat-game"
    assert projects.named_project("embers") is None
    assert "running" in quick.handle("Open Ember Sanctum,")
    monkeypatch.setattr("vedant.brain.run_tool", lambda name, args: ran.append(name) or "Ember Sanctum is running.")
    assert "running" in Brain(ctx.settings, None).ask("Ember Sanctum,", scrap=True)
    assert len(ran) == 2 and ran[1] == "run_project"


# ---------- Groq's size limit ----------

def test_small_request_fits_groq(monkeypatch):
    from google.genai import types

    from vedant import light, providers
    from vedant.brain import Brain
    from vedant.tools import ALL_TOOLS

    sent = []

    class Answer:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"choices":[{"message":{"content":"Hi"}}]}'

    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setattr(providers.urllib.request, "urlopen", lambda req, timeout: sent.append(req.data) or Answer())
    b = Brain(ctx.settings, None)
    for i in range(30):
        b._store("a long question " * 60, "a long answer " * 60, [])
    ask = "message Ploy on LINE, delete the old files, remind me and turn the volume down"
    assert b.ask(ask) == "Hi"
    assert len(sent[0]) < 20_000  # about 5,000 tokens at worst; the full one was over 45,000 letters
    names = {f.__name__ for f in light.pick_tools(ask, ALL_TOOLS)}
    assert {"send_message", "delete_files", "set_reminder", "set_volume", "open_app"} <= names
    long = types.Content(role="user", parts=[types.Part.from_function_response(name="x", response={"result": "y" * 9000})])
    cut = light.light_contents([], [long])[0].parts[0].function_response.response["result"]
    assert len(cut) < 2100


def test_every_tool_named_in_the_small_request_exists():
    from vedant import light
    from vedant.tools import TOOLS_BY_NAME

    named = set(light._CORE).union(*(tools for _, tools in light._GROUPS))
    assert named <= set(TOOLS_BY_NAME)


def test_too_big_is_not_sent_twice_and_missing_models_rest():
    class TooBig(Exception):
        code = 413

    class Gone(Exception):
        code = 404

    def behave(model):
        if model in ("big", "gone"):
            raise (TooBig if model == "big" else Gone)("no")
        return "hi"

    g, calls = chain(behave, ("big", "gone", "ok"))
    assert g.generate("hi") == "hi" and calls == ["big", "gone", "ok"]
    assert g._rest["gone"] - time.time() > 80_000 and "big" not in g._rest


def test_small_model_can_hand_over_to_a_bigger_one(monkeypatch):
    b, _ = brain_with(monkeypatch, reply("NEED_MORE"), reply("The big one did it for you?"))
    assert b.ask("organise my whole week") == "The big one did it for you?"


def test_live_facts_are_looked_up_not_made_up(monkeypatch):
    b, ran = brain_with(monkeypatch, reply("Tomorrow in Bangkok: 30-34 degrees, 20% rain."),
                        reply(call=("get_weather", {"place": "Bangkok"})), reply("24 to 31 and dry."))
    assert b.ask("what will the weather be like in Bangkok tomorrow") == "24 to 31 and dry." and ran == ["get_weather"]
    b, ran = brain_with(monkeypatch, reply("Bitcoin is 90,000."), reply("It's 91,000."))
    assert "don't want to guess" in b.ask("what's the price of bitcoin")
    b, ran = brain_with(monkeypatch, reply("Seven times eight is 56."))
    assert "56" in b.ask("what is seven times eight")  # not a live fact


@pytest.mark.parametrize("ask,answer,claim,guess", [
    ("N O I S A T, Open Ember Sanctum,", "Starting Ember Sanctum right up for you, boss!", True, False),
    ("please get my ember game going, open it", "On it, boss.", True, False),
    ("can you close Spotify", "Closed Spotify.", True, False),
    ("open chrome", "Which profile do you want?", False, False),
    ("what's a good exercise to start with", "Running is great for you.", False, False),
    ("I'm done with my homework", "Nice, all done then. Go play!", False, False),
    ("I have an exam at 9 tomorrow", "Good luck at 9. Get some sleep.", False, False),
    ("write a two line poem about the sea", "Waves are moving, night is near.", True, False),  # costs one retry
    ("weather in Bangkok tomorrow", "30 to 34 degrees.", False, True),
    ("weather in Bangkok tomorrow", "Sunny.\n[tools used: get_weather({'place': 'Bangkok'})]", True, False),
])
def test_what_counts_as_a_false_claim(ask, answer, claim, guess):
    from vedant import brain

    assert brain.empty_claim(ask, answer) is claim
    assert brain.made_up(ask, answer) is guess


def test_a_caught_answer_goes_to_the_next_model(monkeypatch):
    from vedant import brain

    monkeypatch.setattr(brain, "run_tool", lambda name, args: "Started.")
    asked = []

    def answer(model, **k):
        asked.append(model)
        return reply("Starting it now!") if len(asked) == 1 else reply("Which game do you mean?")

    b = brain.Brain(ctx.settings, SimpleNamespace(models=SimpleNamespace(generate_content=answer)))
    assert b.ask("please get my ember game going, open it") == "Which game do you mean?"
    assert len(asked) == 2 and asked[0] != asked[1]


def test_small_models_do_not_see_the_tool_log_in_their_own_replies():
    from google.genai import types

    from vedant import light

    def say(role, text):
        return types.Content(role=role, parts=[types.Part.from_text(text=text)])

    old = [say("user", "weather?"), say("model", "Dry.\n[tools used: get_weather({'place': 'x'}) -> 24; look_at_screen({}) -> y]")]
    out = [c.parts[0].text for c in light.light_contents(old, [say("user", "and tomorrow?")])]
    assert out == ["weather?", "Dry.", "(Laptop log: get_weather, look_at_screen ran for the last request.) and tomorrow?"]


@pytest.mark.parametrize("raw,want", [
    ("Done.Your video is playing.", "Done. Your video is playing."),
    ("Up to 4 m.That's the top headline.", "Up to 4 m. That's the top headline."),
    ("Opened baan-saffron.pages.dev for you.", "Opened baan-saffron.pages.dev for you."),
    ("It's 3.5 GB. All good.", "It's 3.5 GB. All good."),
])
def test_space_between_sentences(raw, want):
    assert quick.spoken(raw) == want


def test_special_spacing_is_cleaned():
    assert quick.spoken("Up to 4\u202fm.\u2028Stay\u00a0dry!") == "Up to 4 m.\nStay dry!"
