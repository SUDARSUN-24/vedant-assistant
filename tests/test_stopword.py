"""Hearing "stop" while Vedant itself talks (30 Dec 2026)."""
import numpy as np
import pytest

from test_hearing import ME, app, frames, known, reset_ctx, speakers, talker, vid  # noqa: F401
from vedant import audio, light, main, stopword
from vedant.settings import DATA


class Word:
    """Hears "stop" in these frames (counted from 1)."""
    OWN_SECONDS = 1.0

    def __init__(self, *at, own=()):
        self.at, self.mine, self.n, self.sound, self.cleared = at, own, 0, np.zeros(10, np.int16), 0

    def hear(self, frame):
        self.n += 1
        return self.n in self.at

    def own(self, sound):
        return self.n in self.mine

    def clear(self):
        self.cleared += 1


def talking(word, answers=(True,), **more):
    lst = talker(**more)
    lst.stopword, lst.told, answers = word, [], list(answers)
    lst.own_sound = lambda seconds, ago: np.zeros(int(seconds * audio.RATE), np.float32)
    lst.is_stop = lambda text, sound: (lst.told.append(text), answers.pop(0))[1]
    return lst


def run(lst, steps, speaking=True):
    f = np.zeros(audio.FRAME, np.int16)
    return [n for n in range(1, steps + 1) if lst._stop_step(f, speaking)]


def test_it_stops():
    lst = talking(Word(5))
    assert run(lst, 20) == [5] and lst.told == ["stop"] and lst.soft == []


def test_its_own_words_dont_count():
    lst = talking(Word(5, own=(5,)))
    assert run(lst, 20) == [] and lst.told == [] and lst.soft == []


def test_not_when_it_doesnt_know_what_it_played():
    lst = talking(Word(5))
    lst.own_sound = lambda seconds, ago: None  # the Windows voice
    assert run(lst, 20) == [] and lst.told == []


def test_an_unclear_voice_makes_it_quieter_and_the_second_time_counts():
    lst = talking(Word(5, 7, 20), answers=(False, True))
    assert run(lst, 30) == [20]  # 7 is still the same word
    assert lst.soft == [True] and lst.told == ["stop", "stop"]


def test_it_gets_louder_again_when_nothing_more_is_said():
    lst = talking(Word(5), answers=(False,))
    assert run(lst, 5 + int(audio.HUSH / 0.08) - 1) == [] and lst.soft == [True]
    assert run(lst, 1) == [] and lst.soft == [True, False]


def test_it_gets_louder_again_when_the_answer_ends():
    lst = talking(Word(5), answers=(False,))
    run(lst, 6)
    run(lst, 1, speaking=False)
    assert lst.soft == [True, False] and not lst._hush


@pytest.mark.parametrize("change", [dict(may_cut_in=lambda: False), dict(stopword=None)])
def test_not_during_a_serious_question(change):
    lst = talking(Word(5))
    for k, v in change.items():
        setattr(lst, k, v)
    assert run(lst, 20) == [] and lst.told == []


def test_only_while_it_talks():
    lst = talking(Word(5))
    assert run(lst, 20, speaking=False) == [] and lst.stopword.cleared == 20


def test_a_broken_model_leaves_it_talking():
    lst = talking(Word(5))
    lst.stopword.hear = lambda f: 1 / 0
    assert run(lst, 20) == [] and lst.soft == []


def test_through_the_real_step(monkeypatch):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst = talking(Word(3))
    lst._spotter, lst.is_speaking = object(), lambda: True
    lst._wake_step = lambda f, p: None
    for f in frames((ME, 0.5)):
        lst._frames.put(f)
        lst._one_step()
    assert lst.told == ["stop"]


# ---------- what it just played ----------

def test_the_speaker_remembers_what_it_played(speakers):  # noqa: F811
    s = speakers.Speaker()
    assert s.played(0.1) is None
    s._stream, s.rate, s._tape = object(), 16000, np.zeros(16000, np.float32)
    out = np.zeros((1000, 1), np.float32)
    ramp = np.arange(20500, dtype=np.float32)
    s._job = {"sound": ramp, "at": 0, "gain": 0.1, "stop": lambda: False, "loud": lambda: 0.1, "done": speakers.threading.Event()}
    for _ in range(21):
        s._fill(out, 1000, None, None)
    now = s._when
    speakers.time.monotonic, real = (lambda: now), speakers.time.monotonic
    try:
        got = s.played(0.1)  # full volume, though it was played quietly; silence after the end
        assert np.array_equal(got[:1100], ramp[-1100:]) and not got[1100:].any()
        assert np.array_equal(s.played(0.1, ago=0.5), ramp[11400:13000])
        assert s.played(0.1, ago=0.95) is None and s.played(2.0) is None  # that's gone
        s.rate = 32000
        assert s.played(0.1).size == 1600
    finally:
        speakers.time.monotonic = real


# ---------- the files ----------

def test_missing_files_are_downloaded_and_checked(monkeypatch, tmp_path):
    import io
    import urllib.request

    import openwakeword

    monkeypatch.setattr(openwakeword, "__file__", str(tmp_path / "package" / "__init__.py"))
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout: io.BytesIO(b"something else"))
    with pytest.raises(RuntimeError):
        stopword.small_model("silero_vad.onnx", tmp_path)
    assert not list(tmp_path.glob("*.onnx"))
    monkeypatch.setitem(stopword.FILES, "silero_vad.onnx", stopword.hashlib.sha256(b"something else").hexdigest())
    assert stopword.small_model("silero_vad.onnx", tmp_path).read_bytes() == b"something else"


# ---------- the real thing ----------

@pytest.mark.skipif(not (DATA / "voices" / "en_GB-alan-medium.onnx").exists(), reason="needs the offline voice")
def test_the_real_thing():
    from vedant.voice import Voice

    v = Voice(prefer_offline=True)

    def say(text):
        a, sr = v.synthesize_offline(text)
        n = int(a.size * 16000 / sr)
        a = np.interp(np.arange(n) * sr / 16000, np.arange(a.size), a).astype(np.float32)
        return a / a.std() * 0.06

    word, own = stopword.StopWord().load(), say("Your next reminder is at nine, and it will be warm with some rain in the evening, so take an umbrella.")
    word_said = say("Stop.")
    mic = own * 0.1
    mic[32000:32000 + word_said.size] += word_said
    noise = np.random.default_rng(0).normal(0, 25, mic.size)

    def heard(sound):
        word.clear()
        x = (sound * 32768 + noise).clip(-32768, 32767).astype(np.int16)
        return [i / 16000 for i in range(0, x.size - 1280, 1280) if word.hear(x[i:i + 1280])]

    assert any(2.0 < t < 3.2 for t in heard(mic)) and not heard(own * 0.1)
    assert word.own(word_said if word_said.size > 24000 else np.pad(word_said, (12000, 12000))) and not word.own(own[:int(word.OWN_SECONDS * 16000)])


# ---------- 30 Dec, evening: simple things that didn't work ----------

@pytest.mark.parametrize("text", ["What is on my hand?", "What's in my hand right now?", "What is on my left hand?", "Can you see me?"])
def test_on_my_hand_is_for_the_camera(monkeypatch, text):
    from vedant import quick
    from vedant.tools import ALL_TOOLS, camera

    monkeypatch.setattr(camera, "look_through_camera", lambda q: "A red mug.")
    assert quick.handle(text) == "A red mug."
    monkeypatch.undo()
    assert "look_through_camera" in {f.__name__ for f in light.pick_tools(text, ALL_TOOLS)}


class Brain:
    def __init__(self, *errors):
        self.errors, self.asked = list(errors), 0

    def ask(self, text, **more):
        self.asked += 1
        if self.errors:
            raise self.errors.pop(0)
        return "Opening it."


@pytest.mark.parametrize("online, did, asked, said", [
    ([False, True], False, 2, "Opening it."),  # the Wi-Fi was still connecting
    ([False], False, 1, "I can't reach the internet right now."),
    ([True], True, 1, "I can't reach the internet right now."),  # something was done already: never twice
])
def test_it_waits_for_the_internet(app, monkeypatch, online, did, asked, said):  # noqa: F811
    v, tries = app, list(online)
    monkeypatch.setattr(main, "internet", lambda: tries.pop(0) if len(tries) > 1 else tries[0])
    now = [main.STARTED + 25.0]
    monkeypatch.setattr(main, "time", type("T", (), {"monotonic": staticmethod(lambda: now[0]), "sleep": staticmethod(lambda s: now.__setitem__(0, now[0] + s)), "time": staticmethod(lambda: now[0])}))
    v.brain = Brain(OSError("groq connect error: [Errno 11001] getaddrinfo failed"))
    if did:
        real, v.brain.ask = v.brain.ask, lambda *a, **k: (setattr(v, "_did", True), real(*a, **k))[1]
    main.Vedant._handle(v, "typed", "open my projects")
    assert v.brain.asked == asked and v.said[-1] == said


@pytest.mark.parametrize("text, words, browser", [
    ("Open Chrome for me, open YouTube and search MrBeast.", "mrbeast", "chrome"),
    ("Open YouTube and search for lo-fi music", "lo-fi music", ""),
    ("Search MrBeast on YouTube.", "mrbeast", ""),
    ("Hey Vedant, search YouTube for how to cook rice.", "how to cook rice", ""),
    ("Go to YouTube and then look up Godot shaders please", "godot shaders", ""),
])
def test_youtube_searches_go_to_youtube(monkeypatch, text, words, browser):
    from urllib.parse import parse_qs, urlparse

    from vedant import quick
    from vedant.tools import web

    opened = []
    monkeypatch.setattr(web, "open_website", lambda url, b="": opened.append((url, b)) or f"Opened {url}.")
    assert quick.handle(text) == (f"Here's {words}." if len(words.split()) <= 3 else "Here you go.")
    url = urlparse(opened[0][0])
    assert url.netloc == "www.youtube.com" and parse_qs(url.query)["search_query"] == [words] and opened[0][1] == browser


@pytest.mark.parametrize("text", ["Open YouTube.", "Search the web for MrBeast", "Open YouTube and search MrBeast and play the first video", "Search for it on YouTube"])
def test_other_requests_arent_youtube_searches(text):
    from vedant import quick

    assert quick._youtube(quick._clean(text)) is None


def test_the_ai_can_say_it_in_one_go():
    from vedant.tools.web import to_url

    assert to_url("youtube.com MrBeast") == "https://www.youtube.com/results?search_query=MrBeast"
    assert to_url("youtube.com") == "https://youtube.com" and to_url("youtube premium price").startswith("https://www.youtube.com/results")
    assert to_url("MrBeast net worth").startswith("https://www.google.com/search")


@pytest.mark.parametrize("text", ["Open my project files.", "Open my projects.", "Show me my projects folder", "Hey Vedant, open my projects"])
def test_my_projects_is_the_projects_folder(monkeypatch, text):
    from vedant import quick
    from vedant.context import ctx
    from vedant.tools import files

    opened = []
    ctx.settings["project_folders"] = ["C:/Projects"]
    monkeypatch.setattr(files, "open_path", lambda p: opened.append(p) or f"Opened {p}.")
    assert quick.handle(text) == "Here are your projects." and opened == ["C:/Projects"]
    assert quick._my_projects("open my first project") is None and quick._my_projects("open my portfolio") is None


def test_folders_are_said_by_name():
    from vedant.voice import clean_for_speech as said

    assert said("Opened C:\\Users\\me\\OneDrive - School\\Documents\\Unreal Projects.") == "Opened Unreal Projects."
    assert said("I moved it to D:/Work/2026/notes.txt and closed it.") == "I moved it to notes.txt and closed it."
    assert said("It starts at 7: be ready. Ratio 3:2.") == "It starts at 7: be ready. Ratio 3:2."


@pytest.mark.parametrize("speaking, saying, soft", [(True, "It will rain today.", [True]), (True, "Say Hey Vedant when you need me.", []), (False, "", [])])
def test_a_name_it_couldnt_place_makes_it_quieter(monkeypatch, speaking, saying, soft):
    monkeypatch.setattr(audio, "workstation_locked", lambda: False)
    lst = talking(Word())
    lst._spotter, lst.is_speaking, lst.saying = object(), lambda: speaking, lambda: saying
    lst._wake_step = lambda f, p: [f]
    lst.whose = lambda sound, text, answer: "other"
    lst._frames.put(np.zeros(audio.FRAME, np.int16))
    lst._one_step()
    assert lst.soft == soft


# ---------- "make it say just some word" ----------

FOLDER = ("open_path", {"path": "C:/Users/me/OneDrive - School/Documents/Unreal Projects"}, "Opened C:/Users/me/OneDrive - School/Documents/Unreal Projects.")


@pytest.mark.parametrize("text, ran, said", [
    ("Open my unreal files.", [("find_files", {}, "972 match(es), path | size"), FOLDER], "Opening Unreal Projects."),
    ("Can you open YouTube in Chrome?", [("open_website", {"target": "youtube.com"}, "Opened https://youtube.com in chrome.")], "Opening YouTube."),
    ("Search MrBeast in Chrome", [("open_website", {"target": "https://www.youtube.com/results?search_query=MrBeast"}, "Opened it.")], "Opening MrBeast."),
    ("Open the page about it", [("open_website", {"target": "https://example.com/a?q=a+very+long+search+with+many+words"}, "Opened it.")], "Here you go."),
    ("Open Spotify and VS Code", [("open_app", {"name": "spotify"}, "Launched Spotify."), ("open_app", {"name": "VS Code"}, "Launched VS Code.")], "Opening Spotify and VS Code."),
    ("Start the siam library", [("run_project", {"name": "siam-library"}, "Started the server for siam-library at http://localhost:5173.")], "Opening Siam library."),
    ("Play some jazz", [("play_on_youtube", {"query": "jazz"}, "Playing Relaxing Jazz Music for Work and Study, Ten Hours of Coffee Shop.")], "Playing it."),
    # more than opening, or it went wrong: then the words matter
    ("Open YouTube and tell me a joke", [("open_website", {"target": "youtube.com"}, "Opened https://youtube.com.")], ""),
    ("Open my resume and send it", [FOLDER, ("send_message", {}, "Sent.")], ""),
    ("Open Discord", [("open_app", {"name": "Discord"}, "I couldn't find Discord.")], ""),
    ("Open the game", [("run_project", {"name": "game"}, "Started the game, but its window hasn't shown up.")], ""),
    ("What time is it?", [], ""),
])
def test_opening_takes_a_few_words(text, ran, said):
    from vedant import brain

    assert brain.opened_briefly(text, ran) == said and len(said.split()) <= 5


@pytest.mark.parametrize("did", ["Opened https://youtube.com on my screen.", "Opened https://youtube.com."])
def test_a_web_address_is_not_read_out(did, monkeypatch):
    """"Open YouTube search", as Sun said it at 19:32."""
    from test_improvements import reply, thinker

    b, ran = thinker(monkeypatch, lambda name: did, reply(None, ("open_website", {"target": "youtube.com"})), reply(did))
    assert b.ask("Open YouTube search.") in ("Opened YouTube.", "Opening YouTube.") and ran == ["open_website"]
