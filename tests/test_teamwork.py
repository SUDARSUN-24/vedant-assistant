"""Correcting Pilot while it works, "keep going", teaching with a ring, the camera, quicker replies (28 Dec 2026)."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from vedant import brain, light, main, providers, quick, voice
from vedant.context import Context, ctx
from vedant.settings import DEFAULTS, Settings
from vedant.tools import ALL_TOOLS, apps, camera, desktop, files, pilot, reminders, screen, system, teach, web
from vedant.tools.desktop import View
from vedant.tools.pilot import Control


@pytest.fixture(autouse=True)
def reset_ctx(monkeypatch):
    monkeypatch.setattr(ctx, "settings", Settings(dict(DEFAULTS, project_folders=[])))
    monkeypatch.setattr(ctx, "gemini", None)
    for name in ("say", "status", "later"):
        monkeypatch.setattr(ctx, name, lambda t="": None)
    monkeypatch.setattr(ctx, "mark", lambda *a, **k: None)
    monkeypatch.setattr(ctx, "confirm", lambda q, d="": False)
    ctx.cancel.clear()
    desktop._paused.clear()
    yield
    ctx.cancel.clear()
    desktop._paused.clear()


# ---------- words said while a task runs ----------

def test_words_go_to_the_running_task_and_leftovers_come_after():
    c, after = Context(), []
    c.later = after.append
    assert c.tell("the other one") is False and c.notes == []  # nothing is running
    with c.listening_in():
        assert c.tell("the other one") and c.take_notes() == ["the other one"] and c.take_notes() == []
        c.tell("and open Spotify")  # said just as it finished
    assert after == ["and open Spotify"] and c.tell("hello") is False
    with c.listening_in():
        c.tell("wait")
        c.cancel.set()
    assert after == ["and open Spotify"]  # they said stop: nothing is left to do


@pytest.fixture
def app():
    import queue

    v = main.Vedant.__new__(main.Vedant)
    quiet = SimpleNamespace(**{n: (lambda *a, **k: None) for n in ("show_user", "set_status", "set_state", "add")})
    v.hud = v.phone = quiet
    v.voice = SimpleNamespace(stop=lambda: None)
    v.transcriber = SimpleNamespace(sure=-0.2)
    v.listener = SimpleNamespace(resting=False)
    v.busy, v.requests, v._cancel_confirm, v.source = threading.Event(), queue.Queue(), None, "voice"
    v.busy.set()
    return v


def test_corrections_reach_pilot_but_stop_still_stops(app):
    with ctx.listening_in():
        app.heard("no, the blue one")
        app._phone_ask("and tick tea", False)
        assert ctx.take_notes() == ["no, the blue one", "and tick tea"] and app.requests.empty()
        app._cancel_confirm = lambda: None  # a yes/no is open: this isn't a correction
        app.heard("open Spotify")
        assert app.requests.get_nowait() == ("voice", "open Spotify") and ctx.notes == []
        app._cancel_confirm = None
        app.heard("stop it")
        assert ctx.cancel.is_set() and ctx.notes == []
    app.heard("open Discord")
    assert app.requests.get_nowait() == ("voice", "open Discord")


def ctl(name, kind="button", state="", box=(10, 10, 60, 30)):
    return Control(kind, name, box, state)


def click(n, name, **k):
    return {"action": "click", "n": n, "name": name, **k}


DONE = {"action": "done", "success": True, "summary": "All saved."}


class Desk:
    def __init__(self, monkeypatch, *replies):
        self.controls = [ctl("Tea", "checkbox", "not ticked"), ctl("Coffee", "checkbox", "not ticked"), ctl("Save")]
        self.left, self.did, self.prompts, self.on = list(replies), [], [], {}
        monkeypatch.setattr(pilot, "front_window", lambda: 5)
        monkeypatch.setattr(pilot, "title_of", lambda h: "Order")
        monkeypatch.setattr(pilot, "snapshot", lambda: ("Order", frozenset()))
        monkeypatch.setattr(desktop.time, "sleep", lambda s: None)

    def do(self, step, c, view):
        self.did.append(c.name if c else step["action"])
        if len(self.did) in self.on:
            self.on[len(self.did)]()
        return "pressed"

    def decide(self, prompt, models):
        self.prompts.append(prompt)
        r = self.left.pop(0)
        return {"action": "batch", "actions": r} if isinstance(r, list) else r

    def run(self, goal="tick tea and save", **k):
        with ctx.listening_in():
            return desktop.run_pilot(goal, see=lambda: View(5, "Order", list(self.controls), 0, [f"step {len(self.did)}"]),
                                     decide=self.decide, do=self.do, confirm=lambda q, d: True, **k)


def test_a_correction_stops_the_old_plan_at_once(monkeypatch):
    d = Desk(monkeypatch, [click(1, "Tea"), click(3, "Save")], [click(2, "Coffee"), click(3, "Save")], [DONE])
    d.on[1] = lambda: ctx.tell("no, coffee instead")
    assert d.run() == "All saved."
    assert d.did == ["Tea", "Coffee", "Save"]  # the old "Save" never happened with tea
    assert 'SAID WHILE YOU WORK' in d.prompts[1] and "no, coffee instead" in d.prompts[1] and "just_said_is" in d.prompts[1]
    assert "just_said_is" not in d.prompts[2] and "no, coffee instead" in d.prompts[2]


def test_a_correction_while_the_ai_is_thinking(monkeypatch):
    d = Desk(monkeypatch, None, [click(2, "Coffee")], [DONE])
    real = d.decide

    def decide(prompt, models):
        if not d.prompts:
            ctx.tell("coffee, not tea")
            d.prompts.append(prompt)
            d.left.pop(0)
            return {"action": "batch", "actions": [click(1, "Tea")]}
        return real(prompt, models)

    d.decide = decide
    d.run()
    assert d.did == ["Coffee"]


def test_something_else_waits_its_turn(monkeypatch):
    after = []
    monkeypatch.setattr(ctx, "later", after.append)
    d = Desk(monkeypatch, [click(1, "Tea"), click(3, "Save")],
             {"action": "batch", "just_said_is": "something else", "actions": [click(3, "Save")]}, [DONE])
    d.on[1] = lambda: ctx.tell("what's the weather tomorrow")
    assert d.run() == "All saved." and after == ["what's the weather tomorrow"]
    assert d.did == ["Tea", "Save"] and "weather" not in d.prompts[2]


def test_a_long_task_pauses_and_keep_going_carries_on(monkeypatch):
    d = Desk(monkeypatch, [click(1, "Tea")], [click(2, "Coffee")], [click(3, "Save")], [DONE])
    assert "Say keep going" in d.run("tick everything and save", max_steps=2)
    assert desktop.paused()
    monkeypatch.setattr(desktop, "StopKey", lambda: __import__("contextlib").nullcontext())
    real = desktop.run_pilot
    monkeypatch.setattr(desktop, "run_pilot", lambda goal, **k: real(
        goal, see=lambda: View(5, "Order", d.controls, 0, [str(len(d.did))]), decide=d.decide, do=d.do,
        confirm=lambda q, x: True, **k))
    assert quick.handle("Keep going.") == "All saved."
    assert d.did == ["Tea", "Coffee", "Save"] and "click Tea" in d.prompts[2] and not desktop.paused()
    assert quick._keep_going("keep going") is None  # nothing left to carry on with


def test_a_stopped_task_can_go_on_but_not_an_old_one(monkeypatch):
    d = Desk(monkeypatch, [click(1, "Tea"), click(3, "Save")])
    d.on[1] = ctx.cancel.set
    assert d.run().startswith("Stopped, as you asked.") and desktop.paused()
    desktop._paused["at"] -= desktop.KEEP_FOR + 1
    assert not desktop.paused() and quick._keep_going("continue") is None


# ---------- teaching ----------

class Class:
    """A lesson with a pretend AI, screen and pupil."""

    def __init__(self, monkeypatch, *steps, pupil=("pressed",) * 9):
        self.steps, self.pupil, self.prompts, self.said, self.rings, self.waits = list(steps), list(pupil), [], [], [], []
        monkeypatch.setattr(ctx, "say", self.said.append)
        monkeypatch.setattr(ctx, "mark", lambda box=None, label="", stay=0: self.rings.append((box, label)))
        monkeypatch.setattr(teach.time, "sleep", lambda s: None)
        monkeypatch.setattr(teach, "_bring_up", lambda n: f"Opened {n}.")

    def decide(self, prompt, models):
        self.prompts.append(prompt)
        return self.steps.pop(0)

    def wait(self, box, hwnd, title, typing=""):
        self.waits.append(typing)
        r = self.pupil.pop(0)
        if r.startswith("said:"):
            ctx.notes.append(r[5:])
            return "said"
        return r

    def run(self, goal="change my wallpaper", locate=None):
        shown = View(5, "Settings", [ctl("Personalisation", box=(100, 100, 200, 140)), ctl("Name", "text box", box=(1, 2, 30, 40)), ctl("Save")])
        return teach.run_lesson(goal, see=lambda: shown, decide=self.decide, wait=self.wait, locate=locate)


def point(n, name, say, last=False):
    return {"action": "point", "n": n, "name": name, "say": say, "last": last}


def test_a_lesson_step_by_step(monkeypatch):
    c = Class(monkeypatch, {"action": "open_app", "name": "Settings", "say": "I'll open Settings."},
              point(1, "Personalisation", "Click Personalisation."), point(2, "Name", "Type a name."), point(3, "Save", "Now press Save.", True))
    assert c.run() == "Now press Save."  # spoken as the answer
    assert c.said == ["I'll open Settings.", "Click Personalisation.", "Type a name."]
    assert c.rings == [((100, 100, 200, 140), "Click Personalisation."), (None, ""), ((1, 2, 30, 40), "Type a name."), (None, ""),
                       ((10, 10, 60, 30), "Now press Save.")]
    assert c.waits == ["", "Name"] and "Click Personalisation. -> they did it" in c.prompts[2]


def test_a_lesson_listens(monkeypatch):
    c = Class(monkeypatch, point(1, "Personalisation", "Click it."), point(3, "Save", "Try Save."), {"action": "done", "say": "Done!"},
              pupil=("said:I can't see that", "said:okay, next"))
    assert c.run() == "Done!"
    assert "they said \"I can't see that\"" in c.prompts[1] and "Try Save. -> they did it" in c.prompts[2]


def test_a_lesson_ends_politely(monkeypatch):
    assert "leave it there" in Class(monkeypatch, point(1, "Personalisation", "Click."), pupil=("nothing",)).run()
    assert Class(monkeypatch, point(1, "Personalisation", "Click."), pupil=("stopped",)).run() == "Okay, I stopped."
    assert "couldn't find Paint" in Class(monkeypatch, *[point(9, "Paint", "x")] * 3).run()
    c = Class(monkeypatch, *[{"action": "open_app", "name": "Paint", "say": ""}] * 2)
    assert "couldn't get Paint open" in c.run()


def test_a_lesson_can_use_a_picture(monkeypatch):
    look = {"action": "look", "target": "the brush", "say": "Click the brush.", "last": True}
    c = Class(monkeypatch, look)
    assert c.run(locate=lambda t: {"found": True, "x": 300, "y": 200}) == "Click the brush." and c.rings[-1][0] == (272, 172, 328, 228)
    assert "couldn't find the brush" in Class(monkeypatch, look, look).run(locate=lambda t: {"found": False})


def test_waiting_for_the_pupil(monkeypatch):
    monkeypatch.setattr(pilot, "front_window", lambda: 5)
    monkeypatch.setattr(pilot, "title_of", lambda h: "Settings")
    clicks = [(False, 0, 0), (True, 500, 500), (True, 120, 110)]  # nothing, a click elsewhere, a click in the ring
    assert teach.wait_for_user((100, 100, 200, 140), 5, "Settings", 5, mouse=lambda: clicks.pop(0) if clicks else (False, 0, 0)) == "nothing" or not clicks
    mouse = iter([(False, 0, 0), (True, 500, 500), (True, 120, 110)])
    assert teach.wait_for_user((100, 100, 200, 140), 5, "Settings", 5, mouse=lambda: next(mouse)) == "pressed"
    assert teach.wait_for_user(None, 5, "Old page", 5, mouse=lambda: (False, 0, 0)) == "moved on"
    assert teach.wait_for_user(None, 5, "Settings", 0.05, mouse=lambda: (False, 0, 0)) == "nothing"
    ctx.cancel.set()
    assert teach.wait_for_user(None, 5, "Settings", 5, mouse=lambda: (False, 0, 0)) == "stopped"


def test_typing_in_a_lesson_isnt_cut_short(monkeypatch):
    monkeypatch.setattr(pilot, "front_window", lambda: 5)
    monkeypatch.setattr(pilot, "title_of", lambda h: "Settings")
    clock, text = [0.0], [""]

    def sleep(s):
        clock[0] += 0.2
        text[0] = "Lisbon"[:max(0, int((clock[0] - 2) / 0.7))]

    monkeypatch.setattr(teach, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    monkeypatch.setattr(teach, "_written", lambda name, hwnd: text[0])
    how = teach.wait_for_user((0, 0, 50, 50), 5, "Settings", 60, mouse=lambda: (True, 10, 10), typing="City")
    assert how == "typed" and text[0] == "Lisbon" and clock[0] < 12  # pressing the box alone didn't count


# ---------- the camera ----------

LISTING = '''"OBS Virtual Camera" (none)
  Alternative name "@device_sw_{860}"
"USB2.0 HD UVC WebCam" (video)
  Alternative name "@device_pnp_x"
"Microphone Array (2- Realtek(R) Audio)" (audio)
'''


def test_picks_the_real_camera():
    assert camera.pick_cameras(LISTING) == ["USB2.0 HD UVC WebCam", "OBS Virtual Camera"]
    assert camera.pick_cameras("") == []


def test_camera_is_only_used_when_allowed(monkeypatch):
    asked = []
    monkeypatch.setattr(camera, "take_photo", lambda: b"jpg")
    monkeypatch.setattr(screen, "_vision", lambda prompt, image: asked.append((prompt, image)) or "A red mug.")
    assert camera.look_through_camera("what am I holding?") == "A red mug." and asked[0][1] == b"jpg" and "holding" in asked[0][0]
    ctx.settings["camera"] = False
    assert "switched off" in camera.look_through_camera("x") and len(asked) == 1
    ctx.settings["camera"] = True
    monkeypatch.setattr(camera, "cameras", lambda: [])
    monkeypatch.undo()


def test_camera_that_cant_be_used(monkeypatch):
    monkeypatch.setattr(camera, "cameras", lambda: [])
    assert "can't find a camera" in camera.look_through_camera("x")


# ---------- one AI call instead of two ----------

@pytest.mark.parametrize("said,tool,args,result,reply", [
    ("Open Spotify", "open_app", {}, "Launched Spotify.", "Launched Spotify."),
    ("Open Spotify and turn it up", "open_app", {}, "Launched Spotify.", ""),
    ("open minecraft", "open_app", {}, "I couldn't find an app or game called minecraft.", ""),
    ("play lofi", "open_website", {"target": "youtube.com"}, "Opened https://youtube.com in Edge.", ""),
    ("open Gmail", "open_website", {"target": "gmail.com"}, "Opened https://gmail.com in Edge.", "Opened Gmail."),
    ("turn it down to 30", "set_volume", {}, "Volume set to 30%.", "Volume set to 30%."),
    ("what does this error mean", "look_at_screen", {}, "The disk is full.", "The disk is full."),
    ("what does this error mean and how do I fix it", "look_at_screen", {}, "The disk is full.", ""),
    ("fill in the form, then save it", "desktop_task", {}, "Saved it.", "Saved it."),
    ("fill in the form", "desktop_task", {}, "I need to ask you something first: which city?", ""),
    ("move my files", "move_files", {}, "Moved 3 item(s) to D:/x.", ""),
])
def test_simple_results_are_said_as_they_are(said, tool, args, result, reply):
    assert brain.says_itself(said, tool, args, result) == reply


def answers(monkeypatch, tool, *replies):
    from google.genai import types

    def reply(r):
        parts = [types.Part.from_text(text=r)] if isinstance(r, str) else [types.Part.from_function_call(name=r[0], args=r[1])]
        return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=parts))], text=r if isinstance(r, str) else None,
                               function_calls=[] if isinstance(r, str) else [SimpleNamespace(name=r[0], args=r[1])])

    left, ran = [reply(r) for r in replies], []
    monkeypatch.setattr(brain, "run_tool", lambda n, a: ran.append(n) or tool)
    return brain.Brain(ctx.settings, SimpleNamespace(models=SimpleNamespace(generate_content=lambda **k: left.pop(0)))), ran, left


def test_the_second_ai_call_is_skipped(monkeypatch):
    b, ran, left = answers(monkeypatch, "Launched Blender.", ("open_app", {"name": "Blender"}), "Blender's opening!")
    assert b.ask("start Blender up") == "Launched Blender." and ran == ["open_app"] and len(left) == 1


# ---------- no made-up answers ----------

def test_whats_on_the_laptop_is_never_guessed(monkeypatch):
    for q in ("which apps are running on this", "what's in my downloads folder", "any new emails? what are my latest emails", "what's on my calendar tomorrow"):
        assert brain.made_up(q, "You've got four: VS Code, Chrome, Spotify and Files."), q
    assert not brain.made_up("what's on my calendar tomorrow", "I can't see your calendar.")
    assert not brain.made_up("what games are good", "Try Hades.")
    b, ran, _ = answers(monkeypatch, "Downloads: a.zip, b.pdf", "You have three files there.", ("list_folder", {"folder": "downloads"}), "Two files: a.zip and b.pdf.")
    assert b.ask("what's in my downloads folder") == "Two files: a.zip and b.pdf." and ran == ["list_folder"]


@pytest.mark.parametrize("raw,clean", [("<think>hm</think>Hi", "Hi"), ("Hi there.\n</think>\n", "Hi there."), ("let me see</think> Hi", "Hi"),
                                       ("Hi", "Hi"), (None, ""), ("Hi <think>cut off", "Hi")])
def test_private_reasoning_is_never_spoken(raw, clean):
    assert providers._strip_think(raw) == clean


def test_this_means_the_screen():
    for t in ("translate this page to Thai", "buy this for me", "can you summarise this article", "what is this"):
        assert brain._ON_SCREEN.search(t), t
    for t in ("close this tab", "translate good morning to Thai", "buy milk"):
        assert not brain._ON_SCREEN.search(t), t


# ---------- instant commands ----------

@pytest.mark.parametrize("said,when", [
    ("Set a timer for ten minutes.", "in 10 minutes"), ("set a twenty five minute timer", "in 25 minutes"), ("timer 90 seconds", "in 90 seconds"),
    ("set a timer for half an hour", "in 30 minutes"), ("start a timer for an hour and a half", "in 90 minutes"),
    ("Remind me in twenty minutes to check the oven before it burns please", "in 20 minutes"), ("remind me to call mum in an hour", "in 1 hours")])
def test_timers_need_no_ai(monkeypatch, said, when):
    got = []
    monkeypatch.setattr(reminders, "set_reminder", lambda m, w, repeat="none": got.append(w) or "Reminder 1 set for later")
    assert quick.handle(said) and got == [when]


def test_other_timers_go_to_the_ai():
    for t in ("set a timer for the pasta", "remind me to call mum at half past six", "remind me to buy milk"):
        assert quick._timer(quick._clean(t)) is None, t


def test_play_on_youtube(monkeypatch):
    opened = []
    page = ('"adSlotRenderer":{"videoId":"ADADADADADA"},"videoRenderer":{"videoId":"abc123DEF_-","x":1,"title":{"runs":[{"text":"Lofi \\u0026 chill [24/7 live]"}]}},'
            '"videoRenderer":{"videoId":"zzzzzzzzzzz","title":{"runs":[{"text":"Other"}]}}')
    import io
    monkeypatch.setattr(web.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(page.encode()))
    monkeypatch.setattr(web.webbrowser, "open", opened.append)
    assert quick.handle("Play some lofi on YouTube") == "Playing Lofi & chill." and opened == ["https://www.youtube.com/watch?v=abc123DEF_-"]
    monkeypatch.setattr(web.urllib.request, "urlopen", lambda *a, **k: 1 / 0)
    assert "opened the YouTube results" in web.play_on_youtube("lofi beats") and opened[-1].endswith("search_query=lofi+beats")
    assert quick._play("play the second video on youtube") is None and quick._play("play this on youtube") is None


def test_brightness_and_windows_in_words(monkeypatch):
    steps = []
    monkeypatch.setattr(system, "change_brightness", lambda by: steps.append(by) or "Brightness set to 70%.")
    for t in ("make the screen brighter", "make it a bit darker", "turn the brightness down", "brightness up"):
        assert quick.handle(t) == "Brightness set to 70%.", t
    assert steps == [20, -20, -20, 20]
    monkeypatch.setattr(apps, "list_open_windows", lambda: "Open windows: Lofi - YouTube - Google Chrome; ✳ notes; Mail - Google Chrome")
    assert quick.handle("What windows are open?") == "You've got Google Chrome and notes open."


def test_invented_user_folders_become_the_real_ones(monkeypatch, tmp_path):
    monkeypatch.setattr(files, "known_folder", lambda name: tmp_path / name if name in ("pictures", "downloads") else None)
    assert files.resolve_folder("C:/Users/yourname/Pictures/Screens") == tmp_path / "pictures" / "Screens"
    out = files.move_files(["C:/Users/yourname/Downloads/nope.png"], str(tmp_path / "new"))
    assert out.startswith("Nothing was moved") and "find_files" in out and not (tmp_path / "new").exists()
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "a.png").write_text("x")
    assert files.move_files(["C:/Users/yourname/Downloads/a.png"], str(tmp_path / "new")).startswith("Moved 1")


def test_right_voice_for_the_alphabet():
    assert voice.voice_for("สวัสดีครับ ยินดีต้อนรับ").startswith("th-TH") and voice.voice_for("नमस्ते दोस्त").startswith("hi-IN")
    assert voice.voice_for("Opened Spotify.") == "" and voice.voice_for("The Thai word is สวัสดี, which means hello there.") == ""


@pytest.mark.parametrize("said,tool", [("show me how to change my wallpaper", "show_me"), ("where do I click to export", "show_me"),
                                       ("what am I holding", "look_through_camera"), ("play some jazz", "play_on_youtube"),
                                       ("read my latest emails", "browser_task"), ("what's on my calendar", "browser_task")])
def test_small_requests_carry_the_new_tools(said, tool):
    assert tool in {t.__name__ for t in light.pick_tools(said, ALL_TOOLS)}


def test_tests_cant_touch_the_real_windows():
    with pytest.raises(AssertionError, match="real screen"):
        system.show_desktop()


def test_screenshot_and_minimise(monkeypatch):
    done = []
    monkeypatch.setattr(system, "show_desktop", lambda back=False: done.append(back) or "ok")
    monkeypatch.setattr(screen, "take_screenshot", lambda: done.append("shot") or "Got it.")
    for t in ("minimise everything", "Minimize all windows", "show the desktop", "bring them back", "Take a screenshot please"):
        assert quick.handle(t), t
    assert done == [False, False, False, True, "shot"]


# ---------- a slow AI model doesn't hold everything up ----------

def chain(monkeypatch, answers, wait=0.05):
    """answers: model -> (seconds, reply or exception)"""
    from vedant import gemini

    monkeypatch.setattr(gemini, "SECOND_ASK", wait)
    g = gemini.Gemini(Settings(dict(DEFAULTS, models=list(answers), groq_models=[], openrouter_models=[], cerebras_models=[])), object())
    asked = []

    def call(spec, contents, config):
        asked.append(spec)
        seconds, reply = answers[spec]
        time.sleep(seconds)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(g, "_call_one", call)
    return g, asked


def test_the_first_answer_wins(monkeypatch):
    g, asked = chain(monkeypatch, {"a": (1.5, "late"), "b": (0.02, "quick"), "c": (0, "never asked")})
    models = ["a", "b", "c"]
    began = time.monotonic()
    assert g.generate("hi", models=models) == "quick" and time.monotonic() - began < 0.8
    assert models == ["b", "a", "c"] and asked == ["a", "b"]  # the next step starts with the quick one


def test_a_quick_model_is_asked_alone(monkeypatch):
    g, asked = chain(monkeypatch, {"a": (0, "yes"), "b": (0, "no")})
    assert g.generate("hi", models=["a", "b"]) == "yes" and asked == ["a"]
    g, asked = chain(monkeypatch, {"a": (0.3, "yes"), "b": (0, "no")})
    g.s["ask_second_model"] = False
    assert g.generate("hi", models=["a", "b"]) == "yes" and asked == ["a"]


def test_a_failure_in_the_race_doesnt_end_it(monkeypatch):
    class Full(Exception):
        code = 429

    g, asked = chain(monkeypatch, {"a": (0.3, "slow but fine"), "b": (0, Full("quota")), "c": (0, Full("quota"))})
    models = ["a", "b", "c"]
    assert g.generate("hi", models=models) == "slow but fine" and models == ["a"]
    assert g.is_resting("b") and g.is_resting("c") and not g.is_resting("a")
    g, _ = chain(monkeypatch, {"a": (0, Full("quota")), "b": (0, Full("quota"))})
    with pytest.raises(Full):
        g.generate("hi", models=["a", "b"])


def test_this_folder_means_the_one_in_front():
    for t in ("sort this folder by date", "star this repo", "please rename this file"):
        assert brain._DO_HERE.match(t), t
        assert {"click_on", "desktop_task"} <= {f.__name__ for f in light.pick_tools(t, ALL_TOOLS)}, t


def test_groqs_daily_limit_comes_back_bit_by_bit():
    from vedant.gemini import rest_seconds

    def full(msg):
        e = RuntimeError(msg)
        e.code = 429
        return rest_seconds(e)

    assert full("on requests per day (RPD): Limit 100, Used 100. Please try again in 14m24s. Need more?") == 865
    assert full("tokens per minute (TPM). Please try again in 7.5s.") == 8.5 and full("per day. try again in 1h2m3s") == 3724
    assert full("quota GenerateRequestsPerDayPerProject. Please retry in 23s") > 23  # Gemini's daily one: until its reset


def test_no_library_runs_the_tools_by_itself():
    """A check of mine once opened Settings on the real screen this way."""
    b = brain.Brain(ctx.settings, SimpleNamespace())
    assert b._light_config("open Spotify").automatic_function_calling.disable and b._config().automatic_function_calling.disable
