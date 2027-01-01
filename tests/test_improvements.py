"""Quicker hearing, Voice ID, a stop that stops everything, and Pilot doing whole tasks (28 Dec 2026)."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from vedant import audio, brain, light, main, quick, voiceid
from vedant.context import ctx
from vedant.settings import DEFAULTS, Settings
from vedant.tools import ALL_TOOLS, desktop, pilot, screen
from vedant.tools.desktop import View
from vedant.tools.pilot import Control


@pytest.fixture(autouse=True)
def reset_ctx(monkeypatch):
    monkeypatch.setattr(ctx, "settings", Settings(dict(DEFAULTS, project_folders=[])))
    monkeypatch.setattr(ctx, "gemini", None)
    monkeypatch.setattr(ctx, "confirm", lambda q, d="": False)
    monkeypatch.setattr(ctx, "voiceid", None)
    monkeypatch.setattr(ctx, "learn_voice", None)
    ctx.cancel.clear()
    yield
    ctx.cancel.clear()


# ---------- quicker hearing ----------

@pytest.fixture
def whisper(monkeypatch):
    """load_whisper() with a pretend model that notes how much of the window it was given."""
    import faster_whisper

    given = []

    class Model:
        def __init__(self, *a, **k):
            pass

        def encode(self, features):
            given.append(features.shape[1])
            return features

    monkeypatch.setattr(faster_whisper, "WhisperModel", Model)
    return audio.load_whisper("small", 4, 8.0), given


def test_only_the_part_with_sound_is_worked_through(whisper):
    model, given = whisper
    for spoken, expect in ((300, 800), (900, 1150), (2900, 3000)):
        window = np.zeros((80, 3000), np.float32)
        window[:, :spoken] = 0.5
        model.encode(window)
        assert given[-1] == expect
    model.shortest = None  # the thorough way
    model.encode(np.zeros((80, 3000), np.float32))
    assert given[-1] == 3000


def test_a_stuck_model_is_noticed():
    for text in ("Open Open Open Open Open Open Open Open", "can you can you can you can you can you can you"):
        assert audio.repeating(text), text
    for text in ("No, no, no, no.", "Open YouTube and play the second video", "very very very good song that one",
                 "I said open the door and then close the door and open the window"):
        assert not audio.repeating(text), text
    assert audio.most_words(np.zeros(16000 * 3)) < 60 and audio.most_words(np.zeros(16000 * 60)) == 200


def test_stuck_hearing_gets_one_thorough_try():
    calls = []

    class Model:
        shortest = 8.0

        def transcribe(self, pcm, temperature=0, **k):
            calls.append((self.shortest, temperature))
            text = "Open open open open open open open open open" if len(calls) == 1 else "Open Spotify."
            return [SimpleNamespace(text=text, no_speech_prob=0.0, avg_logprob=-0.3)], None

    t = audio.Transcriber()
    t._model = Model()
    assert t.transcribe(np.ones(16000, np.float32)) == "Open Spotify."
    assert calls[0][0] == 8.0 and calls[1][0] is None and t._model.shortest == 8.0 and t.sure == -0.3


class STT:
    def __init__(self, *lines, slow=0.0):
        self.lines, self.sizes, self.sure, self.slow = list(lines), [], -0.2, slow

    def transcribe(self, pcm, named=False):
        self.sizes.append(len(pcm))
        time.sleep(self.slow)
        return self.lines.pop(0)


def listener(stt, talking):
    lst = audio.Listener(ctx.settings, stt, on_text=lambda t: None)
    lst.running.set()
    for on in talking:
        lst._frames.put(np.full(audio.FRAME, 3000 if on else 0, np.int16))
    lst._speech_prob = lambda frame, rms: 1.0 if rms > 100 else 0.0
    return lst


def test_starts_working_out_the_words_during_the_pause():
    got, stt = [], STT("Open Spotify.")
    lst = listener(stt, [1] * 10 + [0] * 12)
    lst._capture(audio.CaptureRequest(2, got.append, beep=False))
    assert got == ["Open Spotify."] and len(stt.sizes) == 1  # heard once, not twice
    assert stt.sizes[0] < audio.FRAME * (10 + 8)  # without waiting for the end of the pause


def test_going_on_talking_after_a_short_pause_is_heard_whole():
    got, stt = [], STT("Open", "Open Spotify and play jazz.")
    lst = listener(stt, [1] * 10 + [0] * 5 + [1] * 10 + [0] * 12)
    lst._capture(audio.CaptureRequest(2, got.append, beep=False))
    assert got == ["Open Spotify and play jazz."] and stt.sizes[1] > stt.sizes[0]


# ---------- Voice ID ----------

def tone(hz: float, seconds: float = 2.0) -> np.ndarray:
    """A pretend voice: buzz at one pitch."""
    t = np.arange(int(16000 * seconds)) / 16000
    return (0.2 * np.sign(np.sin(2 * np.pi * hz * t)) * (0.6 + 0.4 * np.sin(20 * t))).astype(np.float32)


def test_features_look_like_the_model_expects():
    f = voiceid.features(tone(150))
    assert f.shape == (198, 80) and abs(float(f.mean())) < 1e-3 and np.isfinite(f).all()


@pytest.fixture
def app():
    v = main.Vedant.__new__(main.Vedant)
    quiet = SimpleNamespace(**{n: (lambda *a, **k: None) for n in (
        "show_user", "show_reply", "set_status", "set_state", "add", "post")})
    v.s, v.hud, v.phone, v.source = ctx.settings, quiet, quiet, "voice"
    v.said = []
    v.voice = SimpleNamespace(say=v.said.append, stop=lambda: None)
    v._cancel_confirm, v._declined, v._did, v._doubt, v._answer = None, False, False, ("", ""), ""
    v.busy = threading.Event()
    v.listener = SimpleNamespace(muted=False, running=threading.Event(), resting=False,
                                 in_talk=False, capturing=False, stay_open=lambda s: None, close_talk=lambda: None)
    v.voiceid = SimpleNamespace(knows_owner=True)
    v.listener.running.set()
    v.transcriber = SimpleNamespace(sure=-0.2)
    import queue
    v.requests = queue.Queue()
    return v


# ---------- "stop" stops everything ----------

@pytest.mark.parametrize("said", ["Stop.", "stop it", "No, stop that please", "wait, stop", "okay Vedant stop", "cancel that"])
def test_ways_to_say_stop(app, said):
    app.busy.set()
    app.heard(said)
    assert ctx.cancel.is_set() and app.requests.empty()


@pytest.mark.parametrize("said", ["stop the music", "cancel my reminder", "quit Chrome", "wait for me"])
def test_these_are_requests_not_stop(app, said):
    app.busy.set()
    app.heard(said)
    assert not ctx.cancel.is_set() and app.requests.get_nowait() == ("voice", said)


def reply(text=None, *calls):
    from google.genai import types

    parts = [types.Part.from_function_call(name=n, args=a) for n, a in calls] or [types.Part.from_text(text=text)]
    return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=parts))],
                           function_calls=[SimpleNamespace(name=n, args=a) for n, a in calls], text=text)


def thinker(monkeypatch, tool, *replies):
    left, ran = list(replies), []

    def generate(**k):
        r = left.pop(0)
        return r() if callable(r) else r

    monkeypatch.setattr(brain, "run_tool", lambda n, a: ran.append(n) or tool(n))
    return brain.Brain(ctx.settings, SimpleNamespace(models=SimpleNamespace(generate_content=generate))), ran


def test_stop_said_while_the_ai_is_thinking(monkeypatch):
    def late():
        ctx.cancel.set()
        return reply(None, ("open_app", {"name": "Spotify"}))

    b, ran = thinker(monkeypatch, lambda n: "Opened Spotify.", late)
    assert b.ask("get my music app going for me and then the lights") == "Okay, I stopped." and ran == []


def test_stop_between_two_tools_says_what_was_done(monkeypatch):
    def tool(name):
        ctx.cancel.set()
        return "Opened Spotify."

    b, ran = thinker(monkeypatch, tool, reply(None, ("open_app", {"name": "Spotify"}), ("set_volume", {"level": "50"})))
    assert b.ask("music app and then louder please thanks") == "Okay, I stopped. Before that I opened Spotify."
    assert ran == ["open_app"]


def test_pilot_says_itself_how_far_it_got(monkeypatch):
    def tool(name):
        ctx.cancel.set()
        return "Stopped, as you asked. So far I filled in City."

    b, _ = thinker(monkeypatch, tool, reply(None, ("desktop_task", {"task": "fill it"})))
    assert b.ask("fill in this form with my details") == "Okay, I stopped. So far I filled in City."


def test_an_old_stop_doesnt_kill_the_next_request_and_a_stopped_answer_is_silent(app):
    ctx.cancel.set()
    seen = []
    app.brain = SimpleNamespace(ask=lambda text, **k: seen.append(ctx.cancel.is_set()) or "Hello.")
    app.s["follow_up"] = "never"
    app._handle("voice", "hello there")
    assert seen == [False] and app.said == ["Hello."]
    app.brain.ask = lambda text, **k: ctx.cancel.set() or "A long answer."
    app._handle("voice", "tell me a story")
    assert app.said == ["Hello."]


# ---------- Pilot: whole tasks ----------

def ctl(name, kind="button", state="", box=(10, 10, 60, 30)):
    return Control(kind, name, box, state)


class Desk:
    """A pretend window. do() changes it the way a real one would."""

    def __init__(self, monkeypatch, *replies, controls=None, answer=True):
        self.controls = controls or [ctl("Name", "text box"), ctl("Tea", "checkbox", "not ticked"), ctl("Save"),
                                     ctl("Delete trip"), ctl("Send"), ctl("Class", "dropdown")]
        self.words, self.title = ["Nothing saved"], "Trip - Google Chrome"
        self.did, self.asked, self.prompts, self.left, self.answer = [], [], [], list(replies), answer
        monkeypatch.setattr(pilot, "front_window", lambda: 5)
        monkeypatch.setattr(pilot, "title_of", lambda h: self.title)
        monkeypatch.setattr(pilot, "snapshot", lambda: (self.title, frozenset()))
        monkeypatch.setattr(desktop.time, "sleep", lambda s: None)

    def see(self):
        return View(5, self.title, list(self.controls), 0, list(self.words))

    def do(self, step, c, view):
        self.did.append((step["action"], c.name if c else step.get("keys") or step.get("name"), step.get("text") or step.get("mouse")))
        if c and c.name == "Save":
            self.words = [f"Saved {len(self.did)}"] if self.words == ["Nothing saved"] else self.words
        return "typed" if step["action"] == "type" else "pressed"

    def decide(self, prompt, models):
        self.prompts.append(prompt)
        r = self.left.pop(0)
        return {"action": "batch", "actions": r} if isinstance(r, list) else r

    def run(self, goal="fill in my name and save", **k):
        return desktop.run_pilot(goal, see=self.see, decide=self.decide, do=self.do,
                                 confirm=lambda q, d: self.asked.append(q) or self.answer, **k)


def click(n, name, **k):
    return {"action": "click", "n": n, "name": name, **k}


DONE = {"action": "done", "success": True, "summary": "Saved it."}


def test_several_steps_from_one_answer_then_a_look_at_the_result(monkeypatch):
    d = Desk(monkeypatch, [{"action": "type", "n": 1, "name": "Name", "text": "Sun"}, click(2, "Tea"), click(3, "Save"), DONE],
             [DONE])
    assert d.run() == "Saved it."
    assert [x[:2] for x in d.did] == [("type", "Name"), ("click", "Tea"), ("click", "Save")] and d.asked == []
    assert len(d.prompts) == 2 and "Saved 3" in d.prompts[1]  # "done" only counted after it had looked


def test_final_steps_ask_and_a_no_ends_it(monkeypatch):
    d = Desk(monkeypatch, [click(4, "Delete trip")], answer=False)
    assert "didn't do it" in d.run("delete the trip") and d.did == [] and d.asked == ['Click "Delete trip"?']
    d = Desk(monkeypatch, [click(5, "Send")], [DONE])
    d.run("send it")
    assert d.asked == ['Click "Send"?'] and d.did
    d = Desk(monkeypatch, [click(3, "Save", final=True, confirm="Save it?")], [DONE])
    d.run()
    assert d.asked == [] and d.did  # they said "and save": no need to ask


def test_going_in_circles_ends_and_never_presses_twice(monkeypatch):
    d = Desk(monkeypatch, *[[click(3, "Save")]] * 5)
    assert d.run() == "Done. I pressed Save." and len(d.did) == 1
    assert "not done again" in d.prompts[2]
    d = Desk(monkeypatch, [click(3, "Save")], [click(3, "Save")], [DONE])
    d.controls = [ctl("Name", "text box"), ctl("Tea", "checkbox"), ctl("Save")]
    d.run("press save three times")
    assert len(d.did) == 2  # they asked for repeats


def test_the_real_mouse_is_only_a_second_choice(monkeypatch):
    d = Desk(monkeypatch, [click(2, "Tea", mouse=True)], [click(2, "Tea", mouse=True)], [DONE])
    d.run("tick tea again")
    assert [x[2] for x in d.did] == [None, True]


def test_wrong_number_or_name_presses_nothing(monkeypatch):
    d = Desk(monkeypatch, *[[click(4, "Save the whales")]] * 5)
    assert "couldn't find Save the whales" in d.run() and d.did == []


def test_tickboxes_chosen_like_a_list(monkeypatch):
    def choose(option):
        return {"action": "choose", "n": 2, "name": "Tea", "option": option}

    d = Desk(monkeypatch, [choose("untick"), click(3, "Save")], [DONE])
    d.run()
    assert [x[1] for x in d.did] == ["Save"]  # it wasn't ticked to begin with
    d = Desk(monkeypatch, [choose("tick")], [DONE])
    d.run()
    assert d.did == [("click", "Tea", None)]


def test_never_types_a_password(monkeypatch):
    d = Desk(monkeypatch, [{"action": "type", "n": 1, "name": "Password", "text": "x"}],
             controls=[ctl("Password", "text box", "password"), ctl("a"), ctl("b")])
    assert "never type those" in d.run("log in") and d.did == []


def test_enter_in_a_search_box_searches_but_in_a_chat_it_asks():
    enter = {"action": "type", "text": "hi", "enter": True, "search": True}
    assert desktop.ask_first(enter, ctl("Search Wikipedia", "text box")) is None
    assert desktop.ask_first(enter, ctl("Address and search bar", "text box")) is None
    assert desktop.ask_first(enter, ctl("Message Ploy", "text box"))
    assert desktop.ask_first(enter, ctl("Search or write a message", "text box"))
    assert desktop.ask_first({"action": "press", "keys": "alt+f4"}, None)
    assert desktop.ask_first({"action": "press", "keys": "ctrl+s"}, None) is None
    for risky in ("Install", "Yes", "Turn off", "Uninstall", "Place order", "OK"):
        assert desktop.ask_first({"action": "click"}, ctl(risky)), risky
    for plain in ("Next", "Bluetooth", "Continue", "Save", "Window seat"):
        assert desktop.ask_first({"action": "click", "final": plain != "Bluetooth" and plain != "Window seat"}, ctl(plain)) is None, plain


def test_stop_between_steps(monkeypatch):
    d = Desk(monkeypatch, [{"action": "type", "n": 1, "name": "Name", "text": "Sun"}, click(3, "Save")])
    real = d.do

    def do(step, c, view):
        ctx.cancel.set()
        return real(step, c, view)

    d.do = do
    assert d.run() == "Stopped, as you asked. So far I filled in Name." and len(d.did) == 1


def test_esc_stops_it_but_not_its_own_esc(monkeypatch):
    monkeypatch.setitem(desktop._ours, "esc", time.monotonic() + 5)
    desktop.StopKey._pressed()
    assert not ctx.cancel.is_set()
    monkeypatch.setitem(desktop._ours, "esc", 0.0)
    desktop.StopKey._pressed()
    assert ctx.cancel.is_set()


def test_a_window_with_nothing_to_read_uses_a_picture(monkeypatch):
    d = Desk(monkeypatch, controls=[ctl("x")])
    looks = []
    r = d.run("start the game", by_picture=lambda goal, steps, *a: looks.append(1) or (None if len(looks) < 2 else "It's running."))
    assert r == "It's running." and len(looks) == 2 and d.prompts == []


def test_no_picture_doesnt_crash(monkeypatch):
    monkeypatch.setattr(desktop, "_mouse_is_free", lambda wait=6: True)
    monkeypatch.setattr(screen, "screenshot", lambda *a: 1 / 0)
    d = Desk(monkeypatch, [{"action": "look"}], [{"action": "look"}])
    assert "couldn't see" in d.run("find the cat")


def test_what_the_ai_is_told(monkeypatch):
    text = desktop.describe(View(5, "Trip", [ctl("City", "text box", 'has "Bangkok"'), ctl("Tea", "checkbox", "ticked")], 7,
                                 ["City", "Saved: Bangkok"]))
    assert '1 | text box | City | has "Bangkok"' in text and "2 | checkbox | Tea | ticked" in text
    assert "7 more further down" in text and text.count("City") == 1 and "Saved: Bangkok" in text


def test_it_uses_windows_own_ways_before_the_mouse(monkeypatch):
    used, pointed = [], []
    monkeypatch.setattr(ctx, "point", lambda x, y, label="": pointed.append((x, y, label)))
    monkeypatch.setattr(pilot, "use", lambda c: used.append(c.name) or True)
    monkeypatch.setattr(pilot, "fill", lambda c, t: used.append(t) or True)
    view = View(5, "Trip", [])
    assert desktop.use_control({"action": "click"}, ctl("Save"), view) == "pressed"  # conftest blocks the real mouse
    assert desktop.use_control({"action": "type", "text": "สวัสดี"}, ctl("Name", "text box"), view) == "typed"
    assert used == ["Save", "สวัสดี"] and pointed == [(35, 20, "Save"), (35, 20, "Name")]


class Way:
    def __init__(self, log, *names):
        for n in names:
            setattr(self, n, lambda n=n: log.append(n))


@pytest.mark.parametrize("kind,ways,expect", [
    ("button", {10000: ("Invoke",)}, ["Invoke"]), ("checkbox", {10000: ("Invoke",), 10015: ("Toggle",)}, ["Toggle"]),
    ("radio button", {10010: ("Select",)}, ["Select"]), ("dropdown", {10005: ("Expand",)}, ["Expand"]), ("button", {}, [])])
def test_how_each_kind_is_pressed(monkeypatch, kind, ways, expect):
    api, log = pilot._Api.__new__(pilot._Api), []
    api._way = lambda e, number, name: Way(log, *ways[number]) if number in ways else None
    assert api.use(ctl("x", kind)) is bool(expect) and log == expect


def test_a_whole_task_goes_to_pilot():
    for said in ("fill in this form with my details", "tick the second option and then save"):
        assert "desktop_task" in {t.__name__ for t in light.pick_tools(said, ALL_TOOLS)}, said


# ---------- typing without losing copied pictures ----------

def test_copied_pictures_survive_typing(monkeypatch):
    import pyautogui
    import pyperclip

    box = {"text": "", "typed": [], "pasted": []}
    monkeypatch.setattr(pyperclip, "paste", lambda: box["text"])
    monkeypatch.setattr(pyperclip, "copy", lambda t: box.update(text=t))
    monkeypatch.setattr(pyautogui, "hotkey", lambda *k: box["pasted"].append(box["text"]))
    monkeypatch.setattr(screen, "type_keys", box["typed"].append)
    monkeypatch.setattr(screen.time, "sleep", lambda s: None)
    monkeypatch.setattr(screen, "_something_copied", lambda: True)
    screen.enter_text("which is better?")  # a picture is copied: it can't be put back, so type instead
    assert box["typed"] == ["which is better?"] and box["pasted"] == []
    box["text"] = "old words"
    screen.enter_text("hello")
    assert box["pasted"] == ["hello"] and box["text"] == "old words"
    assert screen.key_events("a") == [(97, 4), (97, 6)] and len(screen.key_events("😀")) == 4


# ---------- the panel ----------

def test_one_bad_update_doesnt_freeze_the_panel():
    import queue

    from vedant import hud

    h = hud.HUD.__new__(hud.HUD)
    seen, later = [], []
    h._q = queue.Queue()
    h._q.put((lambda: 1 / 0, ()))
    h._q.put((seen.append, ("still here",)))
    h.root = SimpleNamespace(state=lambda: "withdrawn", winfo_exists=lambda: 1, after=lambda ms, fn: later.append(fn))
    h._tick()
    assert seen == ["still here"] and later == [h._tick]
