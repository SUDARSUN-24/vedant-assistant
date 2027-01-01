"""29 Dec 2026: Vedant only listens to one voice, and that voice has to allow the serious things twice."""
import io
import queue
import threading
import time
import urllib.request
from types import SimpleNamespace

import numpy as np
import pytest

from test_improvements import STT, listener, reset_ctx, tone  # noqa: F401 - reset_ctx runs for every test here too
from vedant import audio, light, main, quick, voiceid
from vedant.context import Context, ctx
from vedant.phone import PhoneLink
from vedant.tools import ALL_TOOLS, browser, owner, projects, system


# ---------- telling voices apart ----------

def unit(like: float) -> np.ndarray:
    """A voice that is this much like the master's."""
    v = np.zeros(256, np.float32)
    v[0], v[1] = like, (1 - like ** 2) ** 0.5
    return v


@pytest.fixture
def vid(tmp_path):
    """Voice ID with pretend models: vid.like says how close the voice is to the master's."""
    v = voiceid.VoiceID(tmp_path)
    v.like = 1.0

    class Net:
        def get_inputs(self):
            return [SimpleNamespace(name="x")]

        def run(self, _, feeds):
            assert feeds["x"].shape[2] == 80
            return [unit(v.like)[None]]

    v._nets = [Net(), Net()]
    return v


@pytest.fixture
def known(vid):
    assert vid.learn([tone(150)] * 6) == ""
    return vid


def test_learns_one_voice_and_keeps_only_numbers(vid, tmp_path):
    assert vid.who(tone(150)) == "" and not vid.knows_owner
    assert "enough" in vid.learn([tone(150)] * 3) and "enough" in vid.learn([np.zeros(16000, np.float32)] * 8)
    assert vid.learn([tone(150)] * 6) == "" and vid.knows_owner
    again = voiceid.VoiceID(tmp_path)  # after a restart
    assert again.knows_owner and all(np.allclose(a, b) for a, b in zip(again._owner, vid._owner))
    with np.load(tmp_path / "voice_id.npz") as saved:
        assert sorted(saved.files) == ["rooms", "voice0", "voice1"] and saved["voice0"].size == 256 and saved["rooms"].size == 1  # numbers only, no sound


def test_two_people_talking_while_it_learns(vid):
    rng = np.random.default_rng(1)
    people = [rng.standard_normal(256) / 16 for _ in range(2)]

    def speaker(who):  # two clips of the same person are about 0.55 alike, like real ones
        return [SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name="x")],
                                run=lambda _, feeds: [(0.55 ** 0.5 * people[next(who) // 2 % 2] + 0.45 ** 0.5 * rng.standard_normal(256) / 16)[None]])] * 2

    vid._nets = speaker(iter(range(16)))  # turn by turn, two models each
    assert "one person" in vid.learn([tone(150)] * 8) and not vid.knows_owner
    vid._nets = speaker(iter([0] * 48))  # each line is learned three times: as it was said, and from two places in a room
    assert vid.learn([tone(150)] * 8) == "" and vid.knows_owner


@pytest.mark.parametrize("seconds,like,who,sure", [
    (3.0, 0.90, "me", "me"), (3.0, 0.48, "me", "unsure"), (3.0, 0.35, "unsure", "unsure"), (3.0, 0.10, "other", "other"),
    (1.2, 0.60, "me", "short"), (0.6, 0.60, "me", "short"), (0.6, 0.30, "short", "short"), (0.6, 0.05, "other", "other"), (0.2, 0.90, "short", "short")])
def test_what_counts_as_the_master(known, seconds, like, who, sure):
    known.like = like
    assert known.who(tone(150, seconds)) == who and known.sure(tone(150, seconds)) == sure


def test_if_the_check_breaks_nobody_gets_in(known):
    known._nets = [SimpleNamespace(get_inputs=lambda: 1 / 0)] * 2
    assert known.who(tone(150)) == "broken" and known.sure(tone(150)) == "broken"


def test_the_models_must_be_the_real_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"something else"))
    with pytest.raises(RuntimeError, match="download"):
        voiceid.VoiceID(tmp_path).load()
    assert not list(tmp_path.rglob("*.onnx"))


# ---------- who may give orders ----------

@pytest.fixture
def app(monkeypatch):
    v = main.Vedant.__new__(main.Vedant)
    v.shown, v.said, v.heard_next, v.stayed = [], [], [], []
    phone = SimpleNamespace(**{n: (lambda *a, **k: None) for n in ("ask_confirm", "clear_confirm", "set_status", "add")})
    quiet = SimpleNamespace(**{n: (lambda *a, **k: None) for n in ("show_user", "show_reply", "set_state", "add", "post", "quit", "hide_confirm", "clear_confirm", "set_status")})
    quiet.set_status = lambda *a: v.shown.append(a[-1])
    quiet.ask_confirm = lambda q, d, cb, **k: v.shown.append((q, k))
    v.s, v.hud, v.phone, v.source, v.stage = ctx.settings, quiet, phone, "voice", SimpleNamespace(tell=lambda *a, **k: None)
    v.voice = SimpleNamespace(say=v.said.append, stop=lambda: None)
    v._cancel_confirm, v._declined, v._did, v._doubt, v._answer = None, False, False, ("", ""), ""
    v.busy, v.requests, v._phone_sound, v._learning = threading.Event(), queue.Queue(), None, False
    v._last_me = v._asked_again = -99.0
    v.listener = SimpleNamespace(muted=False, running=threading.Event(), resting=False, cancel=lambda r: None,
                                 in_talk=False, capturing=False, stay_open=lambda s: v.stayed.append(s), close_talk=lambda: v.stayed.append(0))
    v.listener.running.set()
    v.voiceid = SimpleNamespace(knows_owner=True, last=0.6, seconds=3.0, answer="me", ruled_out=lambda: v.voiceid.seconds >= 1.6 and v.voiceid.last < 0.1, beyond_doubt=lambda: v.voiceid.last >= 0.58, who=lambda a: v.voiceid.answer, sure=lambda a: v.voiceid.answer,
                                enough=lambda a: True, load=lambda: None, learn=lambda clips: "")

    def capture(callback=None, start_timeout=None, anyone=False, keep_sound=False, **k):
        words, who = v.heard_next.pop(0) if v.heard_next else ("", "me")
        v.voiceid.answer = who
        callback(words)
        req = audio.CaptureRequest(1, callback, audio=np.ones(10) if words else None)
        req.done.set()
        return req

    v.listener.request_capture = capture
    return v


def test_only_the_masters_orders_get_through(app):
    v = app.voiceid
    assert app._whose(None, "Open Spotify.") == ""
    for who in ("other", "broken"):  # even right after him
        v.answer = who
        assert app._whose(None, "Open Spotify.") == who and app._whose(None, "yes", True) == who
    v.answer = "short"
    assert app._whose(None, "yes", True) == ""  # a short answer, soon after his voice
    app._last_me = time.monotonic() - 60
    assert app._whose(None, "Pause it.") == "short" and app._whose(None, "yes", True) == ""
    app._last_me = time.monotonic() - 300
    assert app._whose(None, "yes", True) == "short"
    v.answer, v.last, app._last_me = "unsure", 0.25, time.monotonic()
    assert app._whose(None, "Pause it.") == "unsure"
    v.last = 0.33
    assert app._whose(None, "Pause it.") == ""


def test_stop_is_never_made_difficult_except_for_strangers(app):
    app.voiceid.answer = "unsure"
    assert app._whose(None, "Stop.") == "" and app._whose(None, "Delete it.") == "unsure"
    app.voiceid.answer = "other"
    assert app._whose(None, "Stop.") == "other"


def test_a_stranger_cannot_even_wake_it(app):
    app.voiceid.answer, app.voiceid.last = "other", 0.05
    assert app._whose(None, None) == "other"
    app.voiceid.answer = "short"  # the name alone: the order after it is checked
    assert app._whose(None, None) == ""


def test_before_it_knows_a_voice_it_only_learns(app):
    app.voiceid.knows_owner = False
    assert app._whose(None, None) == "" and app._whose(None, "Delete my files.") == "unknown"
    app._not_master("unknown")
    app._not_master("unknown")
    assert app.requests.get_nowait() == ("learn", "") and app.requests.empty()


def test_asks_again_only_now_and_then(app):
    app._not_master("unsure")
    app._not_master("unsure")
    assert app.requests.get_nowait() == ("again", "") and app.requests.empty() and "sure that was you" in app.shown[-1]
    app._asked_again = -99.0
    app._was_answer = True  # talk in the room after an answer: don't butt in
    app._not_master("unsure")
    app._was_answer = False
    app.busy.set()
    app._not_master("unsure")
    assert app.requests.empty()
    app._not_master("other")
    assert "wasn't Master Sun" in app.shown[-1]


def test_the_listener_leaves_strangers_alone(caplog):
    got, why = [], []
    caplog.set_level("INFO")
    lst = listener(STT("Delete all my files."), [1] * 20 + [0] * 12)
    lst.whose, lst.on_stranger = (lambda pcm, text, answer: "other"), why.append
    lst._capture(audio.CaptureRequest(2, got.append, beep=False))
    assert got == [""] and why == ["other"] and "Delete all" not in caplog.text
    seen = []
    lst = listener(STT("Open Discord."), [1] * 20 + [0] * 12)
    lst.whose = lambda pcm, text, answer: seen.append((len(pcm), text, answer)) or ""
    lst._capture(audio.CaptureRequest(2, got.append, beep=False, answer=True, name_sound=[np.zeros(8000, np.int16)]))
    assert got[-1] == "Open Discord." and seen[0][1:] == ("Open Discord.", True) and seen[0][0] > 8000  # "Hey Vedant" counts too


def test_the_hotkey_is_checked_too(app):
    asked = []
    app.listener.request_capture = lambda **k: asked.append(k)
    app.listen_now()
    assert asked == [{}]  # it used to say anyone=True


# ---------- the serious things ----------

def go_ahead(app, *more):
    app.heard_next = [("Yes Vedant, this is Master Sun, go ahead.", "me"), *more]


def second(app, who="me", words=None):
    """The second check, with the two words Vedant asked for."""
    real = app.listener.request_capture

    def capture(**k):
        if not app.heard_next:
            w = words or app.said[-1].split("really sure, ")[1].strip(". ")
            app.heard_next.append((f"Yes Vedant, I am really sure, {w}", who))
        return real(**k)

    app.listener.request_capture = capture


def test_two_spoken_checks_and_then_it_does_it(app):
    go_ahead(app)
    second(app)
    assert app.confirm_master("Delete 3 items?") is True
    assert len(app.said) == 2 and "go ahead" in app.said[0] and "Second check" in app.said[1]
    asked = [s for s in app.shown if isinstance(s, tuple)]
    assert len(asked) == 2 and all(k["voice"] for _, k in asked)  # no Yes button on either
    assert app._cancel_confirm is None and not app._declined


@pytest.mark.parametrize("who", ["other", "unsure", "short", "broken", ""])
def test_nobody_elses_yes_counts(app, who):
    app.heard_next = [("Yes Vedant, this is Master Sun, go ahead.", who)] * 3
    assert app.confirm_master("Delete 3 items?") is False and app._declined


def test_a_recording_of_the_first_yes_is_no_use_for_the_second(app):
    go_ahead(app)
    second(app, words="blue mountain bicycle")
    app.WORDS = ("river", "coffee")
    assert app.confirm_master("Delete 3 items?") is False


def test_another_voice_at_the_second_check(app):
    go_ahead(app)
    second(app, who="other")
    assert app.confirm_master("Shut down the laptop?") is False


@pytest.mark.parametrize("words", ["No.", "Stop.", "no, don't do it"])
def test_a_no_ends_it_at_once_from_anyone(app, words):
    app.heard_next = [(words, "other")]
    assert app.confirm_master("Quit Vedant?") is False and len(app.said) == 1


def test_without_his_voice_or_a_microphone_it_does_nothing_serious(app):
    app.listener.muted = True
    assert app.confirm_master("Delete it?") is False and "microphone" in app.said[-1]
    app.listener.muted, app.voiceid.knows_owner = False, False
    assert app.confirm_master("Delete it?") is False and "learn my voice" in app.said[-1]


def test_a_button_can_only_say_no(app):
    app.hud.ask_confirm = lambda q, d, cb, **k: cb(True)
    app.phone.ask_confirm = lambda q, d, cb, **k: cb(True)
    app.heard_next = [("", "me")] * 3
    assert app.confirm_master("Delete it?") is False
    link = PhoneLink.__new__(PhoneLink)
    got = []
    link._lock, link.pending = threading.RLock(), None
    cid = link.ask_confirm("Delete it?", "", got.append, voice=True)
    assert link.answer(cid, True) is False and got == [] and link.answer(cid, False) is True and got == [False]


def test_from_the_phone_it_takes_voice_messages(app):
    app.source = "phone"
    notes = []
    app.phone.add = lambda kind, text: notes.append(text)
    asked = []

    def ask(q, d, cb, voice=False):
        asked.append(d)
        line = d.split("“")[1].split("”")[0]
        app._phone_sound.put((line, np.ones(10)))

    app.phone.ask_confirm = ask
    assert app.confirm_master("Delete it?") is True and len(asked) == 2 and app._phone_sound is None


@pytest.mark.parametrize("kind,question,detail,times", [
    ("delete", "Delete 1 item?", "", 2), ("power", "Restart the laptop?", "", 2), ("quit", "Quit Vedant?", "", 2),
    ("send", 'On trello.com, click "Delete"?', "", 2), ("input", "Click Empty Recycle Bin?", "", 2), ("input", "Press delete in Files?", "", 2),
    ("commands", "Run a command to tidy up?", "Remove-Item C:/x -Recurse", 2), ("commands", "Run a command to list files?", "Get-ChildItem", 1),
    ("send", "Send this to Tom?", "Message: please delete it", 0), ("input", "Type: delete the old one?", "", 0), ("send", 'Send "remove me" to Mum?', "", 0),
    ("projects", "Start portfolio locally?", "npm run dev", 0)])
def test_what_needs_his_voice(kind, question, detail, times):
    assert Context.spoken_checks(kind, question, detail) == times


def test_no_setting_can_turn_it_off(monkeypatch):
    asked = []
    monkeypatch.setattr(ctx, "settings", {"confirm": {k: False for k in ("delete", "power", "quit", "commands", "send", "input")}})
    monkeypatch.setattr(ctx, "confirm_master", lambda q, d="", times=2: asked.append(times) or False)
    assert not ctx.ask_permission("delete", "Delete it?") and not ctx.ask_permission("commands", "Run it?", "dir") and asked == [2, 1]


def test_the_question_cannot_hide_a_delete_button():
    assert "Delete forever" in browser.named_button("Finish it?", "Delete forever")
    assert browser.named_button("Send it to Tom?", "Send") == "Send it to Tom?"


def test_quitting_from_the_menu_asks_too(app):
    left = []
    app.hud.quit, app.hud.post = (lambda: left.append("quit")), (lambda fn: fn())
    app.ask_to_quit()
    assert app.requests.get_nowait() == ("quit", "") and left == []
    app.voiceid.knows_owner = False  # nobody could say yes: then the menu is the only way out
    app.ask_to_quit()
    assert left == ["quit"]


# ---------- learning the voice ----------

def test_learns_eight_lines_at_the_first_start(app):
    learned = []

    def learn(clips):
        learned.append(len(clips))
        app.voiceid.knows_owner = True
        return ""

    app.voiceid.knows_owner, app.voiceid.learn = False, learn
    lines = [(line, "me") for line in app.LINES]
    lines[0] = ("What's the weather like today?", "me")  # the name is cut off before the words get here
    app.heard_next = lines[:1] + [("", "me"), ("Is this thing on?", "me")] + lines[1:]  # missed, then something else
    assert "only listen to you" in app.learn_voice() and learned == [8] and not app._learning
    assert sum("wasn't the line" in s for s in app.said) == 1 and app.stayed == [60]  # and then he can just go on


def test_nobody_there(app):
    app.voiceid.knows_owner, app.voiceid.learn = False, lambda clips: pytest.fail("nothing was said")
    assert "didn't hear anything" in app.learn_voice() and len(app.said) == 4  # hello, and the first line three times


def test_only_he_can_have_it_learned_again(app):
    app.voiceid.learn = lambda clips: pytest.fail("a stranger replaced his voice")
    app.heard_next = [("Yes Vedant, this is Master Sun, go ahead.", "other")] * 3
    assert "keeping the voice I know" in app.learn_voice()
    app.source = "phone"
    assert "laptop's microphone" in app.learn_voice()


def test_stop_while_learning_saves_nothing(app):
    app.voiceid.knows_owner, app.voiceid.learn = False, lambda c: pytest.fail("stopped")
    app.heard_next = [("Stop.", "me")]
    assert app.learn_voice() == "Okay, I stopped."


def test_learning_goes_on_from_where_it_stopped(app):
    learned = []
    app.voiceid.knows_owner, app.voiceid.learn = False, lambda clips: learned.append(len(clips)) or ""
    app.heard_next = [(line, "me") for line in app.LINES[:3]] + [("Stop.", "me")]
    assert "keep the lines" in app.learn_voice() and not learned
    app.said.clear()
    app.heard_next = [(line, "me") for line in app.LINES[3:]]
    assert "only listen to you" in app.learn_voice() and learned == [8]
    assert "where we stopped" in app.said[0] and not any("weather" in s for s in app.said)


@pytest.mark.parametrize("n", range(8))
def test_the_line_or_something_else(app, n):
    line = app.LINES[n]
    assert main.same_line(line, line) and main.same_line(line.lower().replace("Vedant", "Vidant"), line)
    assert not any(main.same_line(other, line) for other in app.LINES if other != line)
    assert not main.same_line("Your name is Jarvis from now on.", line) and not main.same_line("What do I have to say?", line)


@pytest.mark.parametrize("said,action", [
    ("learn my voice", "learn"), ("Only listen to me.", "on"), ("Don't listen to other people", "on"),
    ("listen to everyone", "off"), ("Forget my voice", "forget"), ("do you know my voice", "status")])
def test_voice_id_by_voice(monkeypatch, said, action):
    monkeypatch.setattr(owner, "voice_id", lambda a: f"did {a}")
    assert quick.handle(said) == f"did {action}"


def test_nobody_can_open_it_up_to_everyone(monkeypatch, known, tmp_path):
    assert "microphone" in owner.voice_id("status")
    monkeypatch.setattr(ctx, "voiceid", known)
    monkeypatch.setattr(ctx, "learn_voice", lambda: "learning")
    for said in ("off", "forget"):
        assert "never changes" in owner.voice_id(said) and known.knows_owner and (tmp_path / "voice_id.npz").exists()
    assert "only listen to you" in owner.voice_id("on") and owner.voice_id("learn") == "learning"
    assert "voice_id" in {t.__name__ for t in light.pick_tools("can you only listen to me", ALL_TOOLS)}


# ---------- putting the laptop to sleep ----------

def test_laptops_that_only_sleep_with_the_screen_off(monkeypatch):
    later = []
    monkeypatch.setattr(system, "_later", lambda s, fn: later.append(fn))
    monkeypatch.setattr(system, "_sleeps_like_a_phone", lambda: True)
    assert "sleep in 4 seconds" in system.power_now("sleep") and later == [system._screen_off]
    assert "can't hibernate" in system.power_now("hibernate")
    monkeypatch.setattr(system, "_sleeps_like_a_phone", lambda: False)
    ran = []
    monkeypatch.setattr(system, "_ps", ran.append)
    system.power_now("sleep")
    later[-1]()
    assert "Suspend" in ran[0] and ctx.sleep_now.is_set()
    ctx.sleep_now.clear()


# ---------- 30 Dec 2026: "it was me, fix the voice check" ----------

def name_said(app, last=0.06, seconds=1.0):
    """"Vedant" from across the room: half a second that sounds like nobody."""
    app.voiceid.answer, app.voiceid.last, app.voiceid.seconds = "other", last, seconds
    return app._whose(None, None)


def test_a_doubtful_name_lets_the_order_settle_it(app):
    assert name_said(app) == "doubt"
    app.voiceid.answer, app.voiceid.last, app.voiceid.seconds = "me", 0.66, 2.4
    assert app._whose(None, "Open Spotify.") == "" and app._name_doubt < 0


def test_after_a_doubtful_name_the_order_has_to_be_clearer(app):
    app._last_me = time.monotonic()  # even right after a sentence of his
    for answer, last, seconds in (("me", 0.47, 2.0), ("me", 0.40, 0.6), ("short", 0.3, 0.5), ("unsure", 0.35, 1.5)):
        assert name_said(app) == "doubt"
        app.voiceid.answer, app.voiceid.last, app.voiceid.seconds = answer, last, seconds
        for _again in range(2):
            assert app._whose(None, "Delete my files.") == ("short" if answer == "short" else "unsure")  # and so does what's said when it asks again


def test_called_by_name_it_asks_instead_of_saying_nothing(app):
    app.voiceid.answer, app.voiceid.last = "short", 0.3
    assert app._whose(None, None) == ""
    app.voiceid.answer, app.voiceid.last, app.voiceid.seconds = "other", 0.14, 3.3
    assert app._whose(None, "Open Spotify.") == "unsure"
    assert app._whose(None, "Open Spotify.") == "other"  # asked once: it doesn't go on and on
    app.voiceid.answer = "me"
    app.voiceid.last = 0.47
    assert app._whose(None, "Open Spotify.") == "unsure"  # the second try has to be clearer too


def test_surely_someone_else_is_still_left_alone(app):
    assert name_said(app, 0.02, 2.2) == "other"
    assert name_said(app) == "doubt"
    app.voiceid.answer, app.voiceid.last, app.voiceid.seconds = "other", 0.03, 2.5
    assert app._whose(None, "Open Spotify.") == "other"


def test_talk_nobody_called_for_is_never_asked_about(app):
    app.voiceid.answer, app.voiceid.last, app.voiceid.seconds = "other", 0.14, 1.3
    assert app._whose(None, "What is on my hand?") == "other" and app._whose(None, "yes", True) == "other"


@pytest.mark.parametrize("why, speaking, wakes", [("", False, True), ("doubt", False, True), ("other", False, False), ("doubt", True, False)])
def test_the_listener_goes_on_when_the_name_was_doubtful(why, speaking, wakes, monkeypatch):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst, called = listener(STT("Vedant."), [0]), []
    lst.whose, lst.is_speaking, lst.saying = (lambda *a: why), (lambda: speaking), (lambda: "Here you go.")
    monkeypatch.setattr(lst, "_wake_step", lambda *a: [np.zeros(8000, np.int16)])
    monkeypatch.setattr(lst, "_called", lambda phrase, bare: called.append(1))
    monkeypatch.setattr(lst, "_quieter", lambda: None)
    lst._last_wake = 0
    lst.muted, lst.wake_enabled, lst._spotter, lst._frames = False, True, object(), queue.Queue()
    lst._frames.put(np.zeros(audio.FRAME, np.int16))
    lst._one_step()
    assert bool(called) is wakes


def test_the_real_limits(known):
    rate = voiceid.RATE
    known.like = 0.05
    assert known.who(tone(150)[:rate // 2]) in ("other", "short") and not known.ruled_out()  # half a second rules nobody out
    known.who(np.tile(tone(150), 4)[:3 * rate])
    assert known.seconds >= 1.6 and known.ruled_out() and not known.beyond_doubt()
    known.like = 0.95
    assert known.who(np.tile(tone(150), 4)[:3 * rate]) == "me" and known.beyond_doubt()


def test_a_voice_learned_before_still_works(known, tmp_path):
    with np.load(tmp_path / "voice_id.npz") as d:
        np.savez(tmp_path / "voice_id.npz", voice0=d["voice0"], voice1=d["voice1"])
    old = voiceid.VoiceID(tmp_path)
    assert old.knows_owner and not old.rooms and known.rooms and old.limit(2.0) < known.limit(2.0)
    assert known.learn([tone(150)] * 6) == "" and (tmp_path / "voice_id.before.npz").exists()
