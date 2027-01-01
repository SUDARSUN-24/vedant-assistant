"""What came out of the seventh live talk (29 Dec 2026, 18:03 to 18:09): "I have to say Hey Vedant all the time".
After an answer the master can just go on talking, and still nobody else can."""
import queue
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from test_improvements import reply, reset_ctx, thinker, tone  # noqa: F401 - reset_ctx runs for every test here too
from test_master_voice import app, known, vid  # noqa: F401 - fixtures

from vedant import audio, brain, light, main, master, quick, voiceid
from vedant.context import ctx
from vedant.memory_store import MemoryStore
from vedant.settings import DEFAULTS, Settings
from vedant.tools import screen, system

ME, GUEST, QUIET = 3000, 2000, 0


def voices(sound, text=None):
    """A pretend voice check: the master is loud, the guest isn't. Under a second is too short to tell."""
    loud = sound[sound > 100]
    if loud.size < audio.RATE:
        return "short"
    return "" if (loud == ME).mean() > 0.8 else "other"


class Ears:
    """A pretend Whisper that hears what each voice says."""
    sure = -0.2

    def __init__(self, mine="What's the time?", names=()):
        self.mine, self.names, self.heard = mine, names, 0

    def transcribe(self, sound, named=False):
        self.heard += 1
        return self.mine.pop(0) if isinstance(self.mine, list) else self.mine

    def heard_name(self, sound):
        return False, ""


def listener(ears=None, **more):
    got = []
    lst = audio.Listener(ctx.settings, ears or Ears(), on_text=lambda t: got.append(("named", t)))
    lst.talk_voice, lst.on_talk = voices, lambda t: got.append(("talk", t))
    lst._spotter, lst.got = lst.stt, got
    lst._speech_prob = lambda frame, rms: 1.0 if rms > 100 else 0.0
    for k, v in more.items():
        setattr(lst, k, v)
    return lst


def frames(*parts):
    return [np.full(audio.FRAME, loud, np.int16) for loud, seconds in parts for _ in range(round(seconds * audio.RATE / audio.FRAME))]


def steps(lst, *parts, speaking=False):
    for f in frames(*parts):
        said = lst._talk_step(f, 1.0 if f[0] else 0.0, speaking)
        if said is not None:
            return said
    return None


def play(lst, *parts, seconds=3.0):
    """Through the real loop, as if the microphone had heard it."""
    for f in frames(*parts):
        lst._frames.put(f)
    lst.running.set()
    t = threading.Thread(target=lst._run, daemon=True)
    t.start()
    end = time.monotonic() + seconds
    while time.monotonic() < end and (lst._frames.qsize() or not lst.got):
        time.sleep(0.02)
    lst.running.clear()
    t.join(3)
    assert not t.is_alive()
    return lst.got


# ---------- who is listened to, and when ----------

def test_the_masters_voice_is_enough_in_a_conversation(monkeypatch):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst = listener()
    lst.stay_open(60)
    assert play(lst, (QUIET, 1), (ME, 2), (QUIET, 2)) == [("talk", "What's the time?")]


def test_without_a_conversation_the_name_is_needed(monkeypatch):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst = listener()
    assert play(lst, (QUIET, 1), (ME, 2), (QUIET, 2), seconds=1) == [] and lst.stt.heard == 0


def test_someone_else_is_never_even_written_down(monkeypatch):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst = listener()
    lst.stay_open(60)
    assert play(lst, (QUIET, 1), (GUEST, 8), (QUIET, 2), seconds=1) == [] and lst.stt.heard == 0


def test_the_master_right_after_someone_else():
    lst = listener()
    lst.stay_open(60)
    said = steps(lst, (GUEST, 6), (QUIET, 0.3), (ME, 4))
    guest = sum(1 for f in said if f[0] == GUEST) * audio.FRAME / audio.RATE
    assert said is not None and guest <= 1.0  # their words don't come along


def test_two_words_wait_for_more():
    lst = listener()
    lst.stay_open(60)
    assert steps(lst, (ME, 0.5), (QUIET, 2)) is None and lst._talk is None
    assert steps(lst, (ME, 2)) is not None


def test_its_own_voice_is_not_the_master():
    lst = listener()
    lst.stay_open(60)
    assert steps(lst, (ME, 5), speaking=True) is None and lst._talk is None
    assert steps(lst, (ME, 0.16)) is None and lst._talk is None  # the echo just after it


def test_a_broken_check_lets_nobody_in():
    lst = listener(talk_voice=lambda s, t: 1 / 0)
    lst.stay_open(60)
    assert steps(lst, (ME, 6)) is None


def test_it_ends_after_a_while(monkeypatch):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    over = []
    lst = listener(on_talk_over=lambda: over.append(1))
    lst.stay_open(0.05)
    assert lst.in_talk
    time.sleep(0.1)
    assert not lst.in_talk and play(lst, (QUIET, 0.5), (ME, 2), (QUIET, 1), seconds=1) == [] and over == [1]


def test_a_sentence_begun_in_time_counts():
    lst = listener()
    lst.stay_open(60)
    steps(lst, (ME, 0.8))
    lst.open_until = time.monotonic() - 1
    assert steps(lst, (ME, 1)) is not None


def test_the_words_must_be_the_masters_too(monkeypatch):
    """Checked again with everything that was said, not only the first second."""
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst = listener()
    lst.stay_open(60)
    assert play(lst, (QUIET, 1), (ME, 1.3), (GUEST, 6), (QUIET, 2)) == [("talk", "")]


def test_the_name_still_works_in_a_conversation(monkeypatch):
    from vedant import voice

    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    monkeypatch.setattr(voice, "chime", lambda *a: None)
    lst = listener(Ears(["Hey Vedant.", "Open Spotify."]))
    lst.stay_open(60)
    assert play(lst, (QUIET, 1), (ME, 1.4), (QUIET, 1.6), (ME, 1.5), (QUIET, 2), seconds=4) == [("talk", "Open Spotify.")]
    lst = listener(Ears("Hey Vedant, what's the time?"))
    lst.stay_open(60)
    assert play(lst, (QUIET, 1), (ME, 2), (QUIET, 2))[0][1].lower() == "what's the time?"


def test_the_name_out_of_habit_is_heard_the_good_way(monkeypatch):
    """"Hey Vedant, how full is the battery" became "K Vedant, half full is the battery" when it was heard as plain talk."""
    from vedant import voice

    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    monkeypatch.setattr(voice, "chime", lambda *a: None)
    ears = Ears("Hey Vedant, how full is the battery?")
    ears.heard_name = lambda sound: (True, "Hey Vedant, how full")
    ears.transcribe = lambda sound, named=False: ears.mine if named else "K Vedant, half full is the battery."
    lst = listener(ears)
    lst.stay_open(60)
    (path, text), = play(lst, (QUIET, 1), (ME, 2), (QUIET, 2))
    assert path == "named" and text.lower() == "how full is the battery?"
    ears = Ears("Open Spotify.")  # only the name, then the order
    ears.heard_name = lambda sound: (True, "Hey Vedant.")
    lst = listener(ears)
    lst.stay_open(60)
    assert play(lst, (QUIET, 1), (ME, 1.2), (QUIET, 1), (ME, 1.5), (QUIET, 2), seconds=4) == [("named", "Open Spotify.")]


def test_muted_means_muted(monkeypatch):
    lst = listener(muted=True)
    lst.stay_open(60)
    assert play(lst, (ME, 3), (QUIET, 1), seconds=0.6) == []


def test_it_only_opens_with_a_voice_check():
    lst = listener(talk_voice=None)
    lst.stay_open(60)
    assert not lst.in_talk and steps(lst, (ME, 4)) is None


@pytest.mark.parametrize("like,seconds,what", [
    (0.60, 3.0, "me"), (0.46, 3.0, "unsure"), (0.10, 3.0, "other"), (0.50, 1.3, "me"), (0.41, 1.3, "unsure"), (0.90, 0.2, "short")])
def test_without_the_name_it_wants_to_be_surer(known, like, seconds, what):  # noqa: F811
    known.like = like
    assert known.clearly(tone(150, seconds)) == what


# ---------- when it stays open ----------

@pytest.fixture
def talk(app):  # noqa: F811
    app.said_to_ai = []
    app.answers = "Sure."
    app.brain = SimpleNamespace(ask=lambda text, **k: app.said_to_ai.append((text, k)) or app.answers, reset=lambda: None)
    app.transcriber = SimpleNamespace(sure=-0.2)
    app.voiceid.clearly = lambda a: app.voiceid.answer
    return app


def test_after_an_answer_the_master_can_go_on(talk):
    talk._handle("voice", "What's the time?")
    assert talk.stayed == [900, 60, 60] and talk.said == ["Sure."]  # while it works, then from the end of the answer


@pytest.mark.parametrize("source", ["typed", "phone", "phone_voice"])
def test_typing_or_the_phone_opens_no_conversation(talk, source):
    talk._handle(source, "What's the time?")
    assert talk.stayed == []


def test_it_can_be_switched_off(talk):
    assert DEFAULTS["conversation_seconds"] == 60
    talk.s = Settings(dict(DEFAULTS, conversation_seconds=0))
    talk._handle("voice", "What's the time?")
    assert talk.stayed == []


def test_never_before_the_voice_is_known(talk):
    talk.voiceid.knows_owner = False
    talk._stay("voice")
    assert talk.stayed == []


@pytest.mark.parametrize("said", ["That's all.", "Be quiet.", "nothing"])
def test_thats_all_ends_it(talk, said):
    talk._handle("voice", said)
    assert talk.stayed[-1] == 0 and talk.said_to_ai == []


def test_muting_ends_it_and_it_never_says_just_talk_while_muted(talk):
    talk.listener.in_talk, seen = True, []
    talk.hud.set_state = seen.append
    talk.stage = SimpleNamespace(tell=lambda *a, **k: None)
    talk.listener.close_talk = lambda: setattr(talk.listener, "in_talk", False)
    talk.set_muted(True)
    talk._stay("voice")
    assert seen == ["idle"] and talk.stayed == [] and talk.listener.muted


def test_going_to_sleep_ends_it(talk):
    closed = []
    talk.listener.close_talk = lambda: closed.append(1)
    talk.rest()
    talk._stay("voice")
    assert talk.listener.resting and talk.stayed == [] and closed


def test_what_it_says_to_the_ai(talk):
    talk._talked("What about tomorrow?")
    assert talk.requests.get_nowait() == ("voice", "What about tomorrow?")
    talk._handle("voice", "What about tomorrow?")
    assert talk.said_to_ai[-1][1]["unnamed"] is True
    talk._handle("voice", "What about tomorrow?")  # the same words, now with the name first
    assert talk.said_to_ai[-1][1]["unnamed"] is False


def test_words_for_someone_else_get_no_answer(talk):
    talk.answers = ""
    talk._talked("Mum, I'm coming down in a minute.")
    talk._handle(*talk.requests.get_nowait())
    assert talk.said == [] and talk.stayed[-1] == 60


def test_noise_is_not_a_request(talk):
    talk.transcriber.sure = -1.6
    talk._talked("Dun-Tang-Rum")
    talk._talked("")
    assert talk.requests.empty()


def test_only_corrections_reach_a_running_task_without_the_name(talk):
    talk.busy.set()
    with ctx.listening_in():
        talk._talked("I'll have the rice, thanks.")
        assert ctx.take_notes() == [] and talk.requests.empty()
        talk._talked("No, the other one.")
        assert ctx.take_notes() == ["No, the other one."]
        talk._talked("Stop.")
        assert ctx.cancel.is_set()


def test_stop_is_enough_while_it_works(talk):
    talk.voiceid.answer = "short"
    assert talk._talk_voice(None, None) == "short"
    talk.busy.set()
    assert talk._talk_voice(None, None) == "" and talk._talk_voice(None, "Stop.") == ""
    assert talk._talk_voice(None, "Okay.") == "short"  # any other word that short could be anyone's
    talk.voiceid.answer = "other"
    assert talk._talk_voice(None, "Stop.") == "other"


def test_the_time_counts_from_the_end_of_the_answer(talk):
    talk.listener.in_talk = True
    seen = []
    talk._handle = lambda s, t: seen.append(t)
    talk._go_idle = lambda: seen.append("idle")
    threading.Thread(target=talk._worker, daemon=True).start()
    talk.requests.put(("voice", "hello"))
    end = time.monotonic() + 2
    while time.monotonic() < end and "idle" not in seen:
        time.sleep(0.01)
    assert seen == ["hello", "idle"] and talk.stayed == [60]


# ---------- the AI's side of it ----------

def test_the_ai_can_say_it_was_not_for_vedant(monkeypatch):
    b, ran = thinker(monkeypatch, lambda n: "", reply(light.NOT_FOR_ME))
    assert b.ask("tell your brother the food is ready", source="voice", unnamed=True) == "" and ran == [] and b.turns == []


def test_with_the_name_it_always_gets_an_answer(monkeypatch):
    seen = []
    b, _ = thinker(monkeypatch, lambda n: "", reply("At seven."))
    real = b.gemini.generate
    b.gemini.generate = lambda c, *a, **k: seen.append(c[-1].parts[0].text) or real(c, *a, **k)
    assert b.ask("when should we eat tonight", source="voice") == "At seven." and light.NOT_FOR_ME not in seen[0]


def test_unclear_words_without_the_name_are_left(monkeypatch):
    b, _ = thinker(monkeypatch, lambda n: "")
    assert b.ask("Dun-Tang-Rum", source="voice", scrambled=True, unnamed=True) == ""
    assert b.ask("So, it is...", source="voice", scrap=True, unnamed=True) == ""
    assert b.ask("Open the...", source="voice", scrap=True, unnamed=True).startswith("Sorry, I only caught")  # an order all the same


def test_an_order_it_did_not_understand_is_not_dropped_silently(monkeypatch):
    b, _ = thinker(monkeypatch, lambda n: "")
    said = dict(source="voice", unsure=True, unnamed=True)
    assert "say it again" in b.ask("Okangithab for me please.", **said)  # "Open GitHub for me please."
    assert b.ask("Yeah bro six o'clock then", **said) == ""  # only once: this isn't for Vedant
    b._asked_back = -99.0
    assert b.ask("Mm, okay.", **said) == ""


def test_facts_are_only_kept_from_what_was_said_to_vedant(monkeypatch, tmp_path):
    kept = []
    for text, expected in ((light.NOT_FOR_ME, 0), ("Nice.", 1)):
        b, _ = thinker(monkeypatch, lambda n: "", reply(text))
        b.memory_store = store = MemoryStore(tmp_path / f"{expected}.db")
        monkeypatch.setattr(store, "add_fact", lambda *a, **k: kept.append(a))
        monkeypatch.setattr("vedant.memory_store.extract_facts", lambda t: [("food", "likes", "likes mango rice")])
        b.ask("I like mango rice", source="voice", unnamed=True)
        assert len(kept) == expected


# ---------- the other things from that talk ----------

def test_yes_i_did_say_that(monkeypatch):
    b, _ = thinker(monkeypatch, lambda n: "")
    b._guess = ("where is your screen", time.monotonic())
    assert b._settle("Yes, I did say that.") == "where is your screen"


@pytest.mark.parametrize("said", ["I'm looking at the Antigravity window right now.", "I can see your code in the editor.", "Your screen shows a video."])
def test_it_never_says_it_sees_what_it_did_not_look_at(said):
    assert brain.made_up("What is Antigravity doing?", said)


@pytest.mark.parametrize("said", ["I can look at your screen if you like.", "I don't see your screen right now.", "I'm looking forward to it.", "I see what you mean."])
def test_and_other_sentences_are_fine(said):
    assert not brain.made_up("What do you think of my idea?", said)


@pytest.mark.parametrize("said", ["Where is your separated windows?", "Where is your screen?", "where are you", "I can't see your screen"])
def test_where_is_your_window_brings_it_up(monkeypatch, said):
    monkeypatch.setattr(ctx, "stage", SimpleNamespace(front=False))
    monkeypatch.setattr(screen, "vedant_screen", lambda a: f"did {a}")
    assert quick.handle(said) == "did show"


@pytest.mark.parametrize("said,action", [("Show your screen again.", "show"), ("Hide your screen now", "hide"), ("Come back now", "show")])
def test_again_and_now_change_nothing(monkeypatch, said, action):
    monkeypatch.setattr(ctx, "stage", SimpleNamespace(front=False))
    monkeypatch.setattr(screen, "vedant_screen", lambda a: f"did {a}")
    assert quick.handle(said) == f"did {action}"


@pytest.mark.parametrize("said", ["And how full is the battery of my laptop?", "How full is the battery?", "what is my laptop battery right now", "battery"])
def test_the_battery_is_instant(monkeypatch, said):
    monkeypatch.setattr("psutil.sensors_battery", lambda: SimpleNamespace(percent=64, power_plugged=True, secsleft=-2))
    assert "64" in quick.handle(said)


@pytest.mark.parametrize("said", ["So, what are your capabilities, what you can do?", "What can you do?", "what all can you do for me"])
def test_what_can_you_do(said):
    assert quick.handle(said) == quick.WHAT_I_CAN


@pytest.mark.parametrize("said,answer", [
    ("Your master name is James.", "only"), ("Your Name Is Jarvis", "name is Vedant"), ("So your master cannot be changed.", "right"),
    ("So, are you sure that you only listen to me now?", "Only to you"), ("You only listen to me, right?", "Only to you"),
    ("your masters degree is good", None), ("only listen to the radio", None), ("your name is nice", None)])
def test_names_and_master_as_they_were_said(said, answer):
    got = master.answer(said)
    assert (got is None) if answer is None else (got and (answer in got or answer == "only" and "never changes" in got))


@pytest.mark.parametrize("said,sleeps", [
    ("I'm a little bit tired today.", False), ("I need to rest my eyes", False), ("I'll go to sleep early tonight", False), ("I'm done for today, go to sleep.", True),
    ("Go to sleep now, Vedant.", True), ("you can rest", True), ("Take a break.", True)])
def test_only_an_order_makes_it_rest(monkeypatch, said, sleeps):
    did = []
    monkeypatch.setattr(ctx, "rest", lambda: did.append(1), raising=False)
    monkeypatch.setattr(ctx, "request", said)
    assert system.rest().startswith("NOT DONE") is not sleeps and bool(did) is sleeps


# ---------- a program they ask about by name ----------

@pytest.fixture
def desk(monkeypatch):
    from PIL import Image

    from vedant import winshot
    from vedant.tools import apps

    did = []
    windows = [SimpleNamespace(_hWnd=1, title="Vedant"), SimpleNamespace(_hWnd=2, title="main.py - myproject - Antigravity"),
               SimpleNamespace(_hWnd=3, title="Inbox - Google Chrome"), SimpleNamespace(_hWnd=4, title="New tab - Home")]
    monkeypatch.setattr(apps, "_windows", lambda: windows)
    monkeypatch.setattr(screen.pilot, "front_window", lambda: 3)
    monkeypatch.setattr(screen.pilot, "bring_to_front", lambda h: did.append(("front", h)))
    monkeypatch.setattr(screen, "screenshot", lambda *a: (b"all of it", None))
    monkeypatch.setattr(winshot, "picture", lambda h: did.append(("picture", h)) or (Image.new("RGB", (2400, 1500), "navy") if did[0] != "blind" else None))
    monkeypatch.setattr(screen.time, "sleep", lambda s: None)
    return did


@pytest.mark.parametrize("said", ["Can you see the screen of mine, like check what is anti-gravity doing?", "what's in Antigravity", "check my anti gravity window"])
def test_a_named_window_is_looked_at_where_it_is(desk, said):
    name, picture = screen._asked_window(said)
    assert name == "Antigravity" and picture[:2] == b"\xff\xd8" and desk == [("picture", 2)]  # nothing moved


@pytest.mark.parametrize("said", ["What's on my screen?", "what is in Google Chrome", "is this page good", "what does vedant show", "open a new tab at home"])
def test_otherwise_it_looks_at_the_screen(desk, said):
    assert screen._asked_window(said) == ("", b"") and desk == []


def test_one_that_cannot_be_seen_from_behind_comes_to_the_front(desk):
    desk.append("blind")
    assert screen._asked_window("what is Antigravity doing") == ("Antigravity", b"all of it") and ("front", 2) in desk


def test_quick_eyes_for_quick_questions(monkeypatch):
    asked = []
    monkeypatch.setattr(ctx, "gemini", SimpleNamespace(models=["gemini-3-flash-preview", "gemini-flash-lite-latest"],
                                                       available=lambda prefer=(), vision=False: asked.append(prefer) or ["x"]))
    assert screen._lookers("what is on my screen") == ["x"] and asked == [["gemini-flash-lite-latest"]]
    assert screen._lookers("which of these is better") is None
