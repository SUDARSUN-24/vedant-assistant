"""30 Dec 2026: a better ear (Parakeet), names put right, and talking over Vedant."""
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from test_conversation import GUEST, ME, QUIET, Ears, frames, listener, play, voices  # noqa: F401
from test_improvements import reset_ctx, tone  # noqa: F401 - reset_ctx runs for every test here too
from test_master_voice import app, known, vid  # noqa: F401 - fixtures

from vedant import audio, main, names, parakeet
from vedant.context import parse_yes_no
from vedant.settings import DATA

WORDS = ["Vedant", "YouTube", "VS Code", "Claude", "Sudarsun", "Siam University", "Ember Sanctum", "MeshPrep", "MrBeast", "CanteenFlow",
         "Sample Cafe", "LevelUp Daily", "Mahabharat", "Antigravity", "Resonance", "Smart", "Resume"]


# ---------- names ----------

@pytest.mark.parametrize("heard, meant", [
    ("Show me the Canteen Flow website.", "Show me the CanteenFlow website."),
    ("Show me the Tentin Flow website.", "Show me the CanteenFlow website."),
    ("open my amber sanctum project.", "open my Ember Sanctum project."),
    ("Open MeshPread in the browser.", "Open MeshPrep in the browser."),
    ("Open the Level Off Daily website.", "Open the LevelUp Daily website."),
    ("what is Antegradity doing right now.", "what is Antigravity doing right now."),
    ("My name is Suda Sun and I study at Ziyan University.", "My name is Sudarsun and I study at Siam University."),
    ("Tell me about Mr Beast.", "Tell me about MrBeast."),
    ("Open BS Code", "Open VS Code"),
])
def test_names_are_put_right(heard, meant):
    assert names.Names(WORDS, ["Chrome", "Discord"]).fix(heard) == meant


@pytest.mark.parametrize("text", [
    "Claudia told him she meant to go.", "Open the browser and search for coffee.", "Open Chrome.", "Open Discord.", "The canteen is closed today.",
    "I need a sample of the coffee.", "Turn the level up a bit, please.", "What does resonate mean?", "Yes.", "", "Open the door.",
    "That was a smart thing to say.", "Set a timer for ten minutes.", "Remind me to call home at 6.30.",
])
def test_ordinary_words_stay(text):
    assert names.Names(WORDS, ["Chrome", "Discord"]).fix(text) == text


def test_commands_said_right_after_the_name():
    t = audio.Transcriber(fast=Path("nowhere"), hotwords=", ".join(WORDS))

    class Fast:
        said = ("closed the video.", -0.05)

        def hear(self, sound, named=False):
            return self.said

    t._fast = Fast()
    sound = np.zeros(16000, np.int16)
    assert t.transcribe(sound, named=True) == "close the video." and -0.2 < t.sure <= 0
    assert t.transcribe(sound) == "closed the video."  # "I closed the video": only right after the name it's an order
    t._fast.said = ("I'm going to go to the next store.", -1.24)  # what it makes up when only the name was said
    assert t.transcribe(sound, named=True) == ""
    t._fast.said = ("Reality", -1.16)
    assert audio.doubt(t.transcribe(sound), t.sure) == "scrambled"
    t._fast.said = ("Open claw and write the prompt for me.", -0.04)
    assert audio.strip_wake(t.transcribe(sound)) == "Open Claude and write the prompt for me."


def test_whisper_takes_over_when_it_cant_be_used(monkeypatch):
    t = audio.Transcriber(fast=Path("nowhere"))
    t._fast.load = lambda: 1 / 0
    monkeypatch.setattr(audio, "load_whisper", lambda *a: "whisper")
    assert t.ears == "Parakeet" and t.load() == "whisper" and t.ears == "Whisper small"


def test_other_languages_use_whisper():
    assert audio.Transcriber(language="th", fast=Path("nowhere"))._fast is None


def test_a_bad_download_is_thrown_away(monkeypatch, tmp_path):
    import io
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"not the model"))
    with pytest.raises(RuntimeError, match="didn't download"):
        parakeet.Parakeet(tmp_path)._get()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("text", ["Yes Vedant, I'm really sure Blue Mountain", "Yes William, I'm really sure, blue mountain."])
def test_the_spoken_yes_survives_a_misheard_name(text):
    assert parse_yes_no(text) is True


# ---------- the push for known words ----------

def test_known_words_are_only_pushed_once_theyve_started():
    pieces = ["▁c", "an", "te", "en", "F", "low", "▁can", "▁the", "<blk>"]
    k = parakeet.Known(pieces, ["canteenFlow"])
    scores = np.zeros(len(pieces), np.float32)
    begin = k.push(scores, set())
    assert begin[0] == begin[6] == parakeet.FIRST and begin[4] == 0  # "F" gets nothing out of the blue
    half = k.after(set(), 6)  # "▁can"
    assert k.push(scores, half)[2] == parakeet.GO_ON and k.after(half, 7) == set()  # "the": something else after all


# ---------- talking over Vedant ----------

def over(lst, *parts):
    """Vedant is talking the whole time. What the microphone gets of its own voice is left out here."""
    for f in frames(*parts):
        got = lst._over_step(f, 1.0 if f[0] else 0.0, True)
        if got is not None:
            return got
    return None


def talker(**more):
    lst = listener(**more)
    lst.soft = []
    lst.soften = lst.soft.append
    lst.like = lambda sound: 0.5 if (sound == ME).sum() > 0.5 * audio.RATE else 0.05
    lst.stay_open(60)
    return lst


def test_the_master_can_talk_over_it():
    lst = talker()
    said, own = over(lst, (QUIET, 2), (ME, 4))
    assert lst.soft == [True]  # it lowered its voice first
    spoken = sum(1 for f in said if f[0] == ME) * audio.FRAME / audio.RATE
    assert 1.2 < spoken < 2.6 and 0 < own < len(said) * audio.FRAME  # nothing of what was said is lost


def test_nobody_else_can():
    lst = talker()
    assert over(lst, (QUIET, 1), (GUEST, 8)) is None and lst.soft == []


def test_it_goes_on_when_it_was_nothing():
    lst = talker(talk_voice=lambda s, t: "unsure")
    assert over(lst, (QUIET, 1), (ME, 1.2), (QUIET, 3)) is None
    assert lst.soft == [True, False]  # and it talks normally again


def test_it_doesnt_go_up_and_down_all_the_time():
    lst = talker(talk_voice=lambda s, t: "unsure")
    over(lst, (ME, 10))
    assert lst.soft.count(True) <= 3


@pytest.mark.parametrize("change", [dict(like=None), dict(may_cut_in=lambda: False), dict(open_until=0.0)])
def test_only_in_a_conversation_and_not_in_a_check(change):
    lst = talker()
    for k, v in change.items():
        setattr(lst, k, v)
    assert over(lst, (ME, 5)) is None and lst.soft == []


def test_a_broken_check_leaves_it_talking():
    lst = talker(talk_voice=lambda s, t: 1 / 0)
    assert over(lst, (ME, 3)) is None and lst.soft[-1] is False


def test_said_over_the_end_of_an_answer():
    lst = talker(talk_voice=lambda s, t: "unsure")
    for f in frames((QUIET, 1), (ME, 1.2)):
        lst._over_step(f, 1.0 if f[0] else 0.0, True)
        lst._talk_step(f, 1.0 if f[0] else 0.0, True)
    lst.talk_voice = voices
    for f in frames((ME, 1.5)):
        assert lst._over_step(f, 1.0, False) is None
        said = lst._talk_step(f, 1.0, False)
        if said:
            break
    assert said and sum(1 for f in said if f[0] == ME) * audio.FRAME / audio.RATE > 1.2 and lst._talk_own > 0


def test_a_stumble_doesnt_make_it_deaf(monkeypatch):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst, calls, real = listener(), [], audio.Listener._talk_step

    def shaky(*a):
        calls.append(1)
        if len(calls) == 5:
            raise ValueError("something odd")
        return real(lst, *a)

    lst._talk_step = shaky
    lst.stay_open(60)
    assert play(lst, (QUIET, 1), (ME, 2), (QUIET, 2)) == [("talk", "What's the time?")]


def test_a_microphone_that_went_away_is_opened_again(monkeypatch):
    opened, told = [], []

    class Mic:
        def __init__(self, **k):
            if len(opened) == 1:
                opened.append("none")
                raise OSError("no device")
            opened.append(self)

        start = abort = close = lambda self: None

    monkeypatch.setattr(audio.sd, "InputStream", Mic)
    monkeypatch.setattr(audio.sd, "_terminate", lambda: None)
    monkeypatch.setattr(audio.sd, "_initialize", lambda: None)
    lst = listener()
    lst.on_mic = told.append
    lst._open_mic()
    lst._mic_again()
    assert len(opened) == 1  # it only just started
    lst._last_frame -= 10
    lst.is_speaking = lambda: True
    lst._mic_again()
    assert len(opened) == 1  # not in the middle of an answer: that would cut it off
    lst.is_speaking = lambda: False
    lst._mic_again()
    lst._mic_again()  # not over and over
    assert len(opened) == 2 and "no microphone" in told[-1]
    lst._mic_retry = 0
    lst._mic_again()
    assert len(opened) == 3 and told[-1] == ""


def test_through_the_real_loop(monkeypatch):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst, talking = talker(), threading.Event()
    talking.set()
    lst.is_speaking, lst.on_barge_in = talking.is_set, talking.clear
    assert play(lst, (QUIET, 1), (ME, 4), (QUIET, 2), seconds=8) == [("talk", "What's the time?")]
    assert not talking.is_set() and not lst.capturing


ANSWER = "I open websites, YouTube and PDFs on my own screen, find and click things on a page, and fill in forms."


@pytest.mark.parametrize("heard, meant", [
    ("Websites YouTube and PDFs on my own. And how full is the battery of my laptop?", "And how full is the battery of my laptop?"),
    ("Websites, YouTube and PDFs on my own. No way. What time is it right now?", "No way. What time is it right now?"),
    ("Open GitHub for me please.", "Open GitHub for me please."),
    ("Open YouTube for me.", "Open YouTube for me."),  # one word of its own is no reason to throw it away
    ("my own screen, find and click things", ""),
    ("", ""),
])
def test_its_own_words_are_taken_out(heard, meant):
    assert audio.without_own(heard, ANSWER) == meant


def test_stop_in_the_middle_of_its_own_words():
    assert audio.beyond_own("websites YouTube stop and PDFs", ANSWER) == "stop"
    assert audio.beyond_own("find and click thing on a page", ANSWER) == ""
    assert audio.beyond_own("Stop, how to do it", "I show you how to do it step by step") == "Stop"
    lst = listener()
    lst.stt.heard_name = lambda sound: (False, "YouTube and PDFs stop on my own")
    told = []
    lst.is_speaking, lst.saying, lst.is_stop = lambda: True, lambda: ANSWER, lambda t, s: told.append(t) or True
    for f in frames((ME, 2.5)):
        lst._wake_step(f, 1.0)
    assert told == ["stop"]


def test_it_listens_again_when_its_own_voice_was_in_the_way(monkeypatch):
    from vedant import voice

    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    beeps = []
    monkeypatch.setattr(voice, "chime", beeps.append)
    lst, talking = talker(ears=Ears(mine=["my own screen, find and click", "Open GitHub."])), threading.Event()
    talking.set()
    lst.saying, lst.is_speaking, lst.on_barge_in = lambda: ANSWER, talking.is_set, talking.clear
    lst.whose = lambda sound, text, answer=False: ""
    assert play(lst, (QUIET, 1), (ME, 4), (QUIET, 1.5), (ME, 2), (QUIET, 2), seconds=8) == [("talk", "Open GitHub.")] and beeps == ["start"]


def test_stop_over_its_voice(app, monkeypatch):  # noqa: F811
    v, stopped = app, []
    monkeypatch.setattr(v, "stop_talking", lambda: stopped.append(1))
    sound = np.zeros(16000, np.float32)
    v.voiceid.who = lambda s: "short"
    assert v._said_stop("Stop.", sound) and v._said_stop("Okay, wait.", sound) and len(stopped) == 2
    assert not v._said_stop("Stop the car, he said.", sound)
    v.voiceid.who = lambda s: "other"
    assert not v._said_stop("Stop.", sound)
    v.voiceid.who, v._cancel_confirm = (lambda s: "me"), lambda: None  # answering a question: that has its own way
    assert not v._said_stop("Stop.", sound) and len(stopped) == 2


def test_no_second_beep_after_talking_over_a_question(app):  # noqa: F811
    v = app
    v.listener.capturing = True
    states = []
    v.hud.set_state = states.append
    v._go_idle()
    assert states == []
    v.listener.capturing = False
    v._go_idle()
    assert states


# ---------- its voice ----------

class Out:
    """Pretend speakers: they take a block at once, whenever one is wanted."""
    made = []
    latency = 0.01

    def __init__(self, samplerate, channels, dtype, callback):
        self.rate, self.cb, self.active, self.heard = samplerate, callback, False, []
        Out.made.append(self)

    def start(self):
        self.active = True
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        from vedant import voice

        while self.active:
            block = np.ones((100, 1), np.float32)
            try:
                self.cb(block, 100, None, None)
            except voice.sd.CallbackStop:
                self.active = False
            self.heard.append(block[:, 0])
            time.sleep(0.002)

    def abort(self):
        self.active = False

    close = abort


@pytest.fixture
def speakers(monkeypatch):
    from vedant import voice

    Out.made = []
    monkeypatch.setattr(voice.sd, "OutputStream", Out)
    monkeypatch.setattr(voice, "SPEAKER", voice.Speaker())
    yield voice
    voice.SPEAKER.close()


def test_playing_lowers_and_ends_without_a_click(speakers):
    v = speakers.Voice()
    threading.Timer(0.03, v.soften, (True,)).start()
    v._play_pcm(np.full(5000, 16384, np.int16), 24000)
    out = np.concatenate(Out.made[0].heard)
    out = out[np.flatnonzero(out)]
    assert out.size == 5000 and out[0] == pytest.approx(0.5) and out[-1] == pytest.approx(0.05) and abs(np.diff(out)).max() < 0.01


def test_the_speakers_stay_open_between_sentences(speakers, monkeypatch):
    v = speakers.Voice(prefer_offline=True)
    monkeypatch.setattr(v, "synthesize_offline", lambda t: (np.full(400, 0.5, np.float32), 22050))
    v.say("One sentence that is long enough to be on its own, really. " * 3)
    v.warm()
    speakers.chime()
    time.sleep(0.1)
    assert len(Out.made) == 1 and Out.made[0].rate == 22050 and not v.speaking.is_set()


def test_stop_means_now_and_nothing_more_is_played(speakers):
    v, began = speakers.Voice(), time.monotonic()
    threading.Timer(0.05, v.stop).start()
    v._play_pcm(np.full(24000 * 20, 0.5, np.float32), 24000)
    assert time.monotonic() - began < 1
    v._play_pcm(np.full(24000, 0.5, np.float32), 24000)  # _stop is still set
    assert speakers.SPEAKER._job is None


def test_speakers_that_stop_answering_are_opened_again(speakers, monkeypatch):
    monkeypatch.setattr(Out, "run", lambda self: None)  # they take nothing
    speakers.SPEAKER.play(np.zeros(10, np.float32), 24000)
    assert speakers.SPEAKER._stream is None
    monkeypatch.undo()


def test_they_are_let_go_after_a_while(speakers):
    speakers.SPEAKER.IDLE = 0.02
    speakers.SPEAKER.open(24000)
    end = time.monotonic() + 3
    while Out.made[0].active and time.monotonic() < end:
        time.sleep(0.01)
    assert not Out.made[0].active
    speakers.SPEAKER.IDLE = 25
    speakers.SPEAKER.open(24000)
    assert len(Out.made) == 2


# ---------- the real model, when it's on this laptop ----------

HERE = DATA / "voices" / "parakeet"


@pytest.mark.skipif(not (HERE / "encoder-model.int8.onnx").exists(), reason="the model isn't downloaded")
def test_the_real_thing_hears_an_order():
    clip = DATA / "hearing_cache" / "en-IN-NeerjaNeural_0.npy"
    if not clip.exists():
        pytest.skip("no sound to try")
    t = audio.Transcriber(fast=HERE, threads=6)
    a = np.load(clip).astype(np.float32)
    a = a / np.abs(a).max() * 0.3
    began = time.monotonic()
    t.load()
    assert "open chrome and search for the weather in bangkok" in t.transcribe(a).lower().replace(",", "") and t.sure > audio.UNSURE
    assert t.transcribe(np.zeros(16000 * 2, np.float32)) == "" and time.monotonic() - began < 60
