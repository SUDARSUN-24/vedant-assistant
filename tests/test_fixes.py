"""Regression tests for reliability, safety, concurrency, and tool edge-case fixes."""
from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from vedant.context import ctx
from vedant.settings import DEFAULTS, Settings


@pytest.fixture(autouse=True)
def reset_ctx():
    ctx.settings = Settings(dict(DEFAULTS))
    ctx.confirm = lambda q, d="": False
    ctx.quit = None
    yield
    ctx.quit = None


def test_gemini_fails_fast_on_offline_dns_error(monkeypatch):
    from vedant.gemini import Gemini

    monkeypatch.setattr("vedant.gemini.time.sleep", lambda s: None)
    calls = []

    class OfflineModels:
        def generate_content(self, model, contents, config):
            calls.append(model)
            raise OSError("[Errno 11001] getaddrinfo failed")

    monkeypatch.setattr("vedant.gemini.SECOND_ASK", 60)  # a busy laptop mustn't bring in the second model here
    g = Gemini({"models": ["m1", "m2", "m3", "m4"]}, SimpleNamespace(models=OfflineModels()))
    with pytest.raises(OSError):
        g.generate("hi")
    # Tried m1 twice (one quick retry), did not loop through m2..m4.
    assert calls == ["m1", "m1"]


def test_gemini_caps_consecutive_timeouts():
    from vedant.gemini import Gemini

    calls = []

    class SlowModels:
        def generate_content(self, model, contents, config):
            calls.append(model)
            raise TimeoutError("The read operation timed out")

    g = Gemini({"models": ["m1", "m2", "m3", "m4"]}, SimpleNamespace(models=SlowModels()))
    with pytest.raises(TimeoutError):
        g.generate("hi")
    # One attempt on m1, one backup attempt on m2, then raises.
    assert calls == ["m1", "m2"]


def test_friendly_error_handles_timeouts_and_network():
    from vedant.main import friendly_error

    assert "too long" in friendly_error(TimeoutError("The read operation timed out")).lower()
    assert "internet" in friendly_error(OSError("[Errno 11001] getaddrinfo failed")).lower()


def test_voice_synthesize_times_out_and_strips_tool_tag(monkeypatch):
    from vedant.voice import Voice, clean_for_speech

    assert clean_for_speech("Done! [tools used: look_at_screen]") == "Done!"

    v = Voice()

    async def stall(_text):
        await asyncio.sleep(5)
        return b""

    monkeypatch.setattr(v, "_edge", stall)
    with pytest.raises(asyncio.TimeoutError):
        v.synthesize("hello", timeout=0.05)


def test_brain_strips_leaked_tools_used_from_reply():
    from google.genai import types
    from vedant.brain import Brain

    part = types.Part.from_text(text="It's 56.\n\n[tools used: look_at_screen, search_web]")
    resp = SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))],
                           function_calls=[], text=part.text)

    class Models:
        def generate_content(self, model, contents, config):
            return resp

    b = Brain(ctx.settings, SimpleNamespace(models=Models()))
    assert b.ask("what is seven times eight") == "It's 56."
    part.text = resp.text = "All set!\n\n[tools used: look_at_screen, search_web]"
    assert "haven't actually done" in b.ask("check something")  # no tool ran, so it isn't all set


def test_listener_request_capture_never_deadlocks_without_mic():
    from vedant.audio import Listener, Transcriber

    lst = Listener(ctx.settings, Transcriber(), on_text=lambda t: None)
    # Not started -> done is set immediately
    req = lst.request_capture()
    assert req.done.is_set()

    # Running, displaced pending request gets done set
    lst.running.set()
    r1 = lst.request_capture()
    assert not r1.done.is_set()
    r2 = lst.request_capture()
    assert r1.done.is_set()
    assert not r2.done.is_set()
    lst.stop()
    assert r2.done.is_set()


def test_screen_horizontal_scroll_uses_hwheel(monkeypatch):
    from vedant import remote
    from vedant.tools import screen

    monkeypatch.setattr(screen.pilot, "snapshot", lambda: ("", frozenset()))  # don't look at the real screen
    wheels = []
    monkeypatch.setattr(remote, "_wheel", lambda amt, horizontal=False: wheels.append((amt, horizontal)))
    assert screen.scroll("left", 3) == "Scrolled left."
    assert screen.scroll("right", 2) == "Scrolled right."
    assert wheels == [(-360, True), (240, True)]


def test_close_app_case_insensitive_and_safe_fallback(monkeypatch):
    from vedant.tools import apps

    closed = []

    class FakeWin:
        def __init__(self, title):
            self.title = title
            self.visible = True

        def close(self):
            closed.append(self.title)

    monkeypatch.setattr(apps, "_windows", lambda: [FakeWin("Google Chrome")])
    killed = []
    monkeypatch.setattr(apps.subprocess, "run", lambda cmd, **kw: killed.append(cmd))

    out = apps.close_app("chrome")
    assert "Closed 1 window(s)" in out
    assert closed == ["Google Chrome"]
    assert killed == []

    # Short name must not taskkill unrelated processes
    monkeypatch.setattr(apps, "_windows", lambda: [])
    import psutil

    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [
        SimpleNamespace(info={"name": "WindowsTerminal.exe"}),
        SimpleNamespace(info={"name": "wininit.exe"}),
    ])
    assert "Nothing called win is open" in apps.close_app("win")
    assert killed == []


def test_power_sleep_and_quit_vedant_require_confirmation(monkeypatch):
    from vedant.tools import system

    scheduled = []
    monkeypatch.setattr(system, "_later", lambda s, fn: scheduled.append((s, fn)))

    ctx.confirm = lambda q, d="": pytest.fail("only the master's own voice can do this")
    ctx.confirm_master = lambda q, d="", times=2: False
    assert "said no" in system.power("sleep")
    assert scheduled == []

    ctx.confirm_master = lambda q, d="", times=2: times == 2
    assert "sleep in 4 seconds" in system.power("sleep")
    assert len(scheduled) == 1

    # quit_vedant
    quit_called = []
    ctx.quit = lambda: quit_called.append(True)
    ctx.confirm_master = lambda q, d="", times=2: False
    assert "said no" in system.quit_vedant()
    ctx.confirm_master = lambda q, d="", times=2: times == 2
    assert "Shutting myself down" in system.quit_vedant()
    assert len(scheduled) == 2


def test_set_volume_handles_low_values(monkeypatch):
    import pyautogui
    from vedant.tools import system

    presses_log = []
    monkeypatch.setattr(pyautogui, "press", lambda k, presses=1: presses_log.append((k, presses)))

    system.set_volume("1")
    assert ("volumeup", 1) in presses_log
    presses_log.clear()
    system.set_volume("0")
    assert presses_log == [("volumedown", 50)]


def test_files_move_rejects_relative_and_create_folder_blocks_protected(tmp_path):
    from vedant.settings import ROOT
    from vedant.tools import files

    out = files.move_files(["relative.txt"], str(tmp_path))
    assert "not a full path" in out

    assert "won't create" in files.create_folder(r"C:\Windows\System32\vedant_test_dir")
    assert "won't create" in files.create_folder(str(ROOT / "bad_subdir"))


def test_recall_conversation_supports_short_keywords(tmp_path, monkeypatch):
    from vedant.tools import memory

    logf = tmp_path / "conv.jsonl"
    monkeypatch.setattr(memory, "LOG", logf)
    memory.log_exchange("Let's build an AI tool", "Sounds great.", path=logf)
    memory.log_exchange("Wait for the bus", "Okay.", path=logf)

    res = memory.recall_conversation("AI")
    assert "build an AI tool" in res
    assert "Wait for the bus" not in res


def test_reminders_parse_when_empty_in_raises_value_error(monkeypatch, tmp_path):
    from vedant.tools import reminders

    monkeypatch.setattr(reminders, "STORE", reminders.ReminderStore(tmp_path / "r.json"))
    with pytest.raises(ValueError):
        reminders.parse_when("in ", datetime(2026, 12, 27, 8, 0))
    assert "couldn't understand" in reminders.set_reminder("test", "in ")


def test_gemini_search_checks_is_resting_even_outside_models_list():
    from vedant.gemini import Gemini
    from vedant.tools import web

    g = Gemini({"models": ["other-model"]}, object())
    g.rest("gemini-2.5-flash", 3600)
    ctx.gemini = g
    ctx.settings = Settings(dict(DEFAULTS, models=["other-model"], search_model="gemini-2.5-flash"))
    try:
        assert web._gemini_search("latest news") is None
    finally:
        ctx.gemini = None


def test_phone_check_is_thread_safe(tmp_path):
    from vedant.phone import PhoneLink

    link = PhoneLink(0, token_file=tmp_path / "tok.txt")
    errors = []

    def worker(i):
        try:
            for _ in range(20):
                link.check(f"10.0.0.{i % 5}", link.token if i % 2 == 0 else "bad")
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_phone_page_prevents_duplicate_polls_and_resets_zoom():
    html = (Path(__file__).resolve().parent.parent / "vedant" / "phone_page.html").read_text(encoding="utf-8")
    assert "let first = true, pollTimer = null, polling = false;" in html
    assert "clearTimeout(pollTimer); poll();" in html
    assert "src = which; shotErrors = 0; zoom = 1;" in html


def test_desktop_bad_counter_resets_after_valid_step():
    from vedant.tools import desktop

    steps = iter([
        {"action": "invalid"},
        {"action": "invalid"},
        {"action": "wait", "seconds": 0.5},
        {"action": "invalid"},
        {"action": "done", "summary": "recovered"},
    ])
    ctx.cancel.clear()
    res = desktop.run_task(
        "test",
        decide=lambda p, i, m: next(steps),
        shoot=lambda: (b"jpg", {"left": 0, "top": 0, "width": 100, "height": 100}),
        do=lambda s, g: "ok",
    )
    assert res == "recovered"


# ---------- multi-provider free cloud routing & expanded quick commands ----------

def test_all_tools_convert_to_valid_openai_tool_schemas():
    from vedant.providers import function_to_openai_tool
    from vedant.tools import ALL_TOOLS

    names = set()
    for fn in ALL_TOOLS:
        schema = function_to_openai_tool(fn)
        assert schema["type"] == "function"
        f = schema["function"]
        assert f["name"] == fn.__name__
        assert f["description"]
        assert f["parameters"]["type"] == "object"
        names.add(f["name"])
    assert len(names) == len(ALL_TOOLS)


def test_contents_to_messages_handles_vision_and_tool_roundtrip():
    from google.genai import types
    from vedant.providers import contents_to_messages, has_image

    # Multimodal bare parts (like screen.py)
    parts = [types.Part.from_bytes(data=b"\xff\xd8jpg", mime_type="image/jpeg"), "What is on screen?"]
    assert has_image(parts) is True
    msgs = contents_to_messages(parts, system_instruction="Be brief.")
    assert msgs[0] == {"role": "system", "content": "Be brief."}
    assert msgs[1]["role"] == "user"
    assert msgs[1]["content"][0]["type"] == "image_url"
    assert msgs[1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert msgs[1]["content"][1] == {"type": "text", "text": "What is on screen?"}

    # Tool call + tool response roundtrip (like brain.py)
    turn = [
        types.Content(role="user", parts=[types.Part.from_text(text="check battery")]),
        types.Content(role="model", parts=[types.Part.from_function_call(name="system_status", args={})]),
        types.Content(role="user", parts=[types.Part.from_function_response(name="system_status", response={"result": "Battery 80%"})]),
    ]
    tmsgs = contents_to_messages(turn)
    assert [m["role"] for m in tmsgs] == ["user", "assistant", "tool"]
    call_id = tmsgs[1]["tool_calls"][0]["id"]
    assert tmsgs[2]["tool_call_id"] == call_id
    assert tmsgs[2]["content"] == "Battery 80%"


def test_smart_routing_prioritizes_fast_text_and_filters_vision(monkeypatch):
    from vedant.gemini import Gemini

    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    monkeypatch.setenv("GROQ_API_KEY", "q-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o-key")

    s = Settings(dict(DEFAULTS))
    g = Gemini(s, client=object())

    # Fast text puts Groq first (saves Gemini daily quota)
    fast = g.available(fast_text=True)
    assert fast[0].startswith("groq:")
    assert any(m.startswith("gemini-") for m in fast)
    assert "openrouter:openrouter/free" in fast

    # Vision filters out text-only Groq models (gpt-oss-120b, llama-3.3-70b)
    vis = g.available(vision=True)
    assert "groq:openai/gpt-oss-120b" not in vis
    assert "groq:llama-3.3-70b-versatile" not in vis
    assert "groq:qwen/qwen3.8-27b" in vis
    assert "openrouter:openrouter/free" in vis
    assert vis[0].startswith("gemini-")


def test_multi_provider_failover_survives_bad_key_on_one_provider(monkeypatch):
    from google.genai import types
    from vedant.gemini import Gemini
    from vedant.providers import ProviderError

    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    monkeypatch.setenv("GROQ_API_KEY", "bad-groq-key")

    called = []
    ok_resp = SimpleNamespace(
        candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="hi from gemini")]))],
        function_calls=[],
        text="hi from gemini",
    )

    class FakeGeminiModels:
        def generate_content(self, model, contents, config):
            called.append(f"gemini:{model}")
            return ok_resp

    def fake_openai(prov, model, contents, config=None, settings=None, timeout=30.0):
        called.append(f"{prov}:{model}")
        raise ProviderError("invalid api key", code=401, provider=prov)

    monkeypatch.setattr("vedant.gemini.generate_openai_compat", fake_openai)
    s = Settings(dict(DEFAULTS, models=["gemini-3-flash-preview"], groq_models=["groq:m1", "groq:m2"]))
    g = Gemini(s, client=SimpleNamespace(models=FakeGeminiModels()))

    resp = g.generate("hello", models=g.available(fast_text=True))
    assert resp.text == "hi from gemini"
    # Groq m1 got 401 -> skipped m2 too and immediately fell back to Gemini!
    assert called == ["groq:m1", "gemini:gemini-3-flash-preview"]
    assert g.is_resting("groq:m1") and g.is_resting("groq:m2")


def test_brain_works_without_gemini_key_when_groq_configured(monkeypatch):
    from google.genai import types
    from vedant.brain import Brain

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "q-key")

    ok_resp = SimpleNamespace(
        candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="fast reply")]))],
        function_calls=[],
        text="fast reply",
    )
    monkeypatch.setattr("vedant.gemini.generate_openai_compat", lambda *a, **kw: ok_resp)

    b = Brain(Settings(dict(DEFAULTS)), client=None)
    assert b.ready is True
    assert b.ask("tell me a joke") == "fast reply"


def test_expanded_quick_commands(monkeypatch):
    from vedant import quick

    opened = []
    monkeypatch.setattr(quick.web, "open_website", lambda url: opened.append(url) or "ok")
    monkeypatch.setattr(quick.reminders, "list_reminders", lambda: "1: call mum")
    monkeypatch.setattr(quick.system, "power", lambda a: f"power:{a}")

    ctx.settings = Settings(dict(DEFAULTS, my_sites={"portfolio": "https://sudasun.vercel.app"}))
    assert quick.handle("open my portfolio") == "Opening portfolio."
    assert opened == ["https://sudasun.vercel.app"]
    assert quick.handle("what are my reminders") == "1: call mum"
    assert quick.handle("cancel shutdown") == "power:cancel"


# ---------- 100% local SQLite FTS5 memory, rolling summary, auto-learning & privacy shield ----------

def test_memory_store_facts_dedup_and_update_contradictions(tmp_path):
    from vedant.memory_store import MemoryStore

    ms = MemoryStore(tmp_path / "memory.db")
    assert ms.add_fact("Favorite game is Valorant", category="preference", key_hint="fav:game") == "added"
    # Updating same key_hint replaces instead of duplicating contradiction
    assert ms.add_fact("Favorite game is Elden Ring", category="preference", key_hint="fav:game") == "updated"
    assert ms.all_facts() == ["Favorite game is Elden Ring"]
    # Fuzzy duplicate updates in place
    assert ms.add_fact("Favorite game is Elden Rings", category="preference") == "updated"
    assert len(ms.all_facts()) == 1
    assert ms.forget_facts("Elden") == 1
    assert ms.all_facts() == []


def test_extract_facts_auto_learns_profile_and_ignores_commands():
    from vedant.memory_store import extract_facts

    facts = extract_facts("My name is Sun. I live in Bangkok. My favorite game is Elden Ring.")
    texts = [f[2] for f in facts]
    assert not any("name is" in t for t in texts)  # names are fixed (master.py), never learned
    assert "Lives in Bangkok" in texts
    assert "Favorite game is Elden Ring" in texts

    # Questions and commands must not create bogus facts
    assert extract_facts("What is my favorite game?") == []
    assert extract_facts("open chrome and search for Bangkok") == []
    assert extract_facts("I hate this error right now") == []


def test_brain_rolling_summary_auto_recall_and_privacy_shield(tmp_path):
    from google.genai import types
    from vedant.brain import Brain
    from vedant.memory_store import MemoryStore, redact_secrets

    # Privacy shield masks secrets locally, leaves normal text intact
    masked = redact_secrets("my password is SuperSecret99 and key AIzaSyD1234567890abcdefghijk123456")
    assert "SuperSecret99" not in masked and "AIzaSyD" not in masked
    assert "[REDACTED_SECRET]" in masked and "[REDACTED_KEY]" in masked
    assert redact_secrets("meet me at 12345") == "meet me at 12345"

    ms = MemoryStore(tmp_path / "memory.db")
    ms.log_exchange("I want to build a horror roguelike in Godot", "Awesome idea for Godot!")

    seen_prompts = []
    seen_systems = []

    class CaptureModels:
        def generate_content(self, model, contents, config):
            seen_prompts.append(contents[-1].parts[0].text)
            seen_systems.append(config.system_instruction)
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="Got it.")]))],
                function_calls=[],
                text="Got it.",
            )

    # Small history_turns=2 to verify rolling summary kicks in on turn 3
    s = Settings(dict(DEFAULTS, history_turns=2))
    b = Brain(s, SimpleNamespace(models=CaptureModels()), memory_store=ms)

    # Turn 1: auto-learns profile fact + sends redacted prompt
    b.ask("I live in Chiang Mai and my password is MyPassword123")
    assert "MyPassword123" not in seen_prompts[-1]
    assert "[REDACTED_SECRET]" in seen_prompts[-1]
    assert "Lives in Chiang Mai" in ms.all_facts()

    # Turn 2 & Turn 3: Turn 1 rolls into session_summary!
    b.ask("Let's talk about Godot shaders")
    # Auto-recall pulled in the older Godot roguelike exchange from SQLite FTS5!
    assert "horror roguelike in Godot" in seen_prompts[-1]

    b.ask("Now tell me about audio buses")
    # Turn 4: system prompt now carries the rolled-off Turn 1 in session summary + auto-learned fact
    b.ask("What else?")
    assert "Earlier in this conversation" in seen_systems[-1]
    assert "Chiang Mai" in seen_systems[-1]


SECRETS = ("hunter2222", "tiger7777", "4821", "4111 1111 1111 1111", "AIzaSyD1234567890abcdefghijk123456")


def _spy_brain(tmp_path, replies=None, **settings):
    """A Brain whose fake model records everything that would leave the laptop."""
    from google.genai import types
    from vedant.brain import Brain
    from vedant.memory_store import MemoryStore

    sent, queue = [], list(replies or [])

    class Models:
        def generate_content(self, model, contents, config):
            sent.append(str(config.system_instruction) + "\n" + "\n".join(str(c) for c in contents))
            part = queue.pop(0) if queue else types.Part.from_text(text="Okay.")
            calls = [part.function_call] if part.function_call else []
            return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))],
                                   function_calls=calls, text=part.text)

    ms = MemoryStore(tmp_path / "memory.db")
    return Brain(Settings(dict(DEFAULTS, **settings)), SimpleNamespace(models=Models()), memory_store=ms), ms, sent


def _fill_with_secrets(ms):
    ms.add_fact("My wifi password is hunter2222")
    ms.add_fact("Password for Netflix is tiger7777")
    ms.add_fact("My bank PIN is 4821")
    ms.log_exchange("my card is 4111 1111 1111 1111 for the Netflix bill", "Saved the Netflix card.")
    # The key starts just before the 140-character cut: masking after the cut would leak half of it.
    ms.log_exchange("Netflix " + "x" * 110 + " AIzaSyD1234567890abcdefghijk123456", "ok")
    ms.append_session_summary("the api key is AIzaSyD1234567890abcdefghijk123456", "ok")


def test_saved_memories_are_masked_before_they_reach_the_ai(tmp_path, monkeypatch):
    monkeypatch.setattr("vedant.brain.load_notes", lambda: ["Passcode: hunter2222"])
    b, ms, sent = _spy_brain(tmp_path)
    _fill_with_secrets(ms)
    b.ask("what did I say about Netflix and my bank?")
    assert "Netflix" in sent[-1] and "Relevant local memory" in sent[-1]  # memory still reaches the model
    assert "[REDACTED_SECRET]" in sent[-1] and "[REDACTED_CARD]" in sent[-1]
    for secret in SECRETS + ("AIzaSyD",):
        assert secret not in sent[-1]
    # Nothing is lost on the laptop itself.
    assert "My bank PIN is 4821" in ms.all_facts()


def test_remembered_secret_stays_out_of_this_and_later_requests(tmp_path, monkeypatch):
    saved = []
    monkeypatch.setattr("vedant.brain.load_notes", lambda: [])
    monkeypatch.setattr("vedant.brain.run_tool", lambda name, args: saved.append(args["note"]) or f"I'll remember: {args['note']}")
    b, _, sent = _spy_brain(tmp_path)
    b.ask("remember that my wifi password is hunter2222")
    b.ask("thanks, tell me a joke")
    assert saved == ["My wifi password is hunter2222"]  # the real one is kept locally
    assert len(sent) == 2 and not any("hunter2222" in s for s in sent)


def test_memory_tool_answers_and_local_replies_are_masked(tmp_path, monkeypatch):
    from google.genai import types
    from vedant import quick

    monkeypatch.setattr("vedant.brain.load_notes", lambda: [])
    monkeypatch.setattr("vedant.brain.run_tool", lambda name, args: "user: my pin is 4821 | you: ok")
    call = types.Part.from_function_call(name="recall_conversation", args={"search": "pin"})
    b, _, sent = _spy_brain(tmp_path, replies=[call])
    b.ask("look up what I told you last week")
    assert len(sent) == 2 and "4821" not in sent[-1] and "[REDACTED_SECRET]" in sent[-1]
    # "What do you remember about me" is answered on the laptop, in full, but the answer joins the history.
    monkeypatch.setattr(quick.memory, "load_notes", lambda: ["My wifi password is hunter2222"])
    assert "hunter2222" in b.ask("what do you remember about me")
    b.ask("tell me a joke")
    assert "hunter2222" not in sent[-1]


def test_history_saved_before_masking_is_masked_when_loaded(tmp_path, monkeypatch):
    from vedant.brain import Brain

    monkeypatch.setattr("vedant.brain.load_notes", lambda: [])
    f = tmp_path / "history.json"
    f.write_text(json.dumps([{"t": "2026-12-20T10:00:00+07:00", "user": "my password is hunter2222",
                              "memo": "ok\n[tools used: remember('My bank PIN is 4821')]"}]), encoding="utf-8")
    spy, ms, sent = _spy_brain(tmp_path)
    b = Brain(spy.s, spy.client, history_file=f, memory_store=ms)
    b.ask("tell me a joke")
    assert "said earlier" in sent[-1] and "hunter2222" not in sent[-1] and "4821" not in sent[-1]


def test_recall_conversation_masks_before_cutting(tmp_path, monkeypatch):
    from vedant.memory_store import MemoryStore
    from vedant.tools import memory

    ms = MemoryStore(tmp_path / "memory.db")
    ms.log_exchange("Netflix " + "x" * 270 + " AIzaSyD1234567890abcdefghijk123456", "your pin is 4821")
    monkeypatch.setattr(memory, "DEFAULT_STORE", ms)
    monkeypatch.setattr(memory, "PATH", tmp_path / "memory.json")
    monkeypatch.setattr(ms, "migrate_legacy", lambda **kw: None)
    ctx.settings = Settings(dict(DEFAULTS))
    out = memory.recall_conversation("Netflix")
    assert "Netflix" in out and "AIza" not in out and "4821" not in out


def test_masking_can_be_turned_off_and_leaves_normal_text_alone(tmp_path, monkeypatch):
    from vedant.brain import system_prompt
    from vedant.memory_store import redact_secrets

    monkeypatch.setattr("vedant.brain.load_notes", lambda: [])
    b, ms, sent = _spy_brain(tmp_path, privacy_redact=False)
    ms.add_fact("My wifi password is hunter2222")
    b.ask("tell me a joke")
    assert "hunter2222" in sent[-1]
    for text in ("the pin is broken", "pin 3 tabs", "I forgot my password", "Lives in Bangkok",
                 "my order is 12345", "meet me at 4821 Sukhumvit", system_prompt(b.s)):
        assert redact_secrets(text) == text


def test_offline_memory_quick_command(monkeypatch):
    from vedant import quick

    monkeypatch.setattr(quick.memory, "load_notes", lambda: ["Lives in Bangkok", "Likes horror games"])
    out = quick.handle("what do you remember about me?")
    assert "Lives in Bangkok" in out and "Likes horror games" in out


# ---------- custom routines, daily briefing, proactive events & local neural voice ----------

def test_routines_run_save_list_and_quick(monkeypatch):
    from vedant import quick
    from vedant.tools import apps, routines

    did = []
    monkeypatch.setattr(routines.system, "set_volume", lambda v: did.append(("vol", v)))
    monkeypatch.setattr(routines.system, "set_brightness", lambda n: did.append(("bright", n)))
    monkeypatch.setattr(routines.web, "open_website", lambda u: did.append(("site", u)))
    monkeypatch.setattr(routines.reminders, "set_reminder", lambda m, w: did.append(("timer", w)) or "set for ...")

    class FakeApp(apps.App):
        def launch(self):
            did.append(("app", self.name))

    apps.INDEX.set([FakeApp("Visual Studio Code", "app", "v"), FakeApp("Spotify", "app", "s")])
    saved_cfg = {}
    ctx.settings = Settings(dict(DEFAULTS, my_sites={"portfolio": "https://me.dev"}))
    monkeypatch.setattr(ctx.settings, "save_user_value", lambda k, v: saved_cfg.update({k: v}) or ctx.settings.__setitem__(k, v))

    try:
        # Instant quick command
        out = quick.handle("coding mode")
        assert "Activated coding mode" in out
        assert ("vol", "25") in did and ("bright", 75) in did and ("app", "Visual Studio Code") in did

        # Save, list, run, delete custom routine
        did.clear()
        assert "Saved routine" in routines.save_routine("focus mode", apps_to_open=["Spotify"],
                                                       sites_to_open=["portfolio"], volume=15, timer="25 minutes")
        assert "focus mode" in routines.list_routines()
        assert "Activated focus mode" in quick.handle("start focus mode")
        assert ("app", "Spotify") in did and ("site", "https://me.dev") in did and ("timer", "in 25 minutes") in did
        assert "Removed" in routines.delete_routine("focus mode")
    finally:
        apps.INDEX.set([])


def test_daily_briefing_combines_weather_reminders_and_events(tmp_path, monkeypatch):
    from datetime import timedelta
    from vedant import quick
    from vedant.memory_store import MemoryStore
    from vedant.tools import briefing, reminders

    ms = MemoryStore(tmp_path / "memory.db")
    ms.add_fact("User's name is Sun", category="profile", key_hint="user_name")
    ms.add_fact("Lives in Bangkok", category="profile", key_hint="location")
    ms.add_fact("I have an exam on Friday", category="event", key_hint="event:exam")

    store = reminders.ReminderStore(tmp_path / "r.json")
    store.add("call mum", datetime.now() + timedelta(hours=2))

    monkeypatch.setattr(briefing, "DEFAULT_STORE", ms)
    monkeypatch.setattr(briefing.memory, "load_notes", lambda: ms.all_facts())
    monkeypatch.setattr(briefing.reminders, "STORE", store)
    monkeypatch.setattr(
        briefing.weather, "get_weather",
        lambda place, days=1: "Bangkok, Thailand now (2026-12-27 08:30 local): 30°C, feels like 32°C, clear, humidity 55%",
    )

    out = quick.handle("good morning")
    assert "Sun" in out
    assert "Bangkok" in out and "30 degrees" in out
    assert "call mum" in out
    assert "exam on Friday" in out


def test_proactive_event_detection_and_prompt_hint(tmp_path):
    from google.genai import types
    from vedant.brain import Brain
    from vedant.memory_store import MemoryStore, extract_events

    assert extract_events("I have an exam on Friday morning") == ["I have an exam on Friday morning"]
    assert extract_events("Do I have a meeting tomorrow?") == []

    ms = MemoryStore(tmp_path / "memory.db")
    seen_prompts = []

    class CaptureModels:
        def generate_content(self, model, contents, config):
            seen_prompts.append(contents[-1].parts[0].text)
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="Want a reminder?")]))],
                function_calls=[],
                text="Want a reminder?",
            )

    b = Brain(Settings(dict(DEFAULTS)), SimpleNamespace(models=CaptureModels()), memory_store=ms)
    b.ask("I have a big meeting tomorrow at 3pm")
    assert any("meeting tomorrow at 3pm" in e.lower() for e in ms.facts_by_category("event"))
    assert "Proactive note:" in seen_prompts[-1]


def test_voice_uses_local_piper_fallback_and_prefer_offline(monkeypatch):
    import numpy as np
    from vedant.voice import Voice

    played = []
    v = Voice(prefer_offline=False)
    monkeypatch.setattr(v, "synthesize", lambda text: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(v, "synthesize_offline", lambda text: (np.zeros(2205, dtype=np.float32), 22050))
    monkeypatch.setattr(v, "_play_pcm", lambda pcm, sr: played.append((pcm.size, sr)))
    monkeypatch.setattr(v, "_say_offline", lambda text: pytest.fail("should not fall back to SAPI when Piper succeeds"))

    v.say("Hello offline")
    assert played == [(2205, 22050)]

    # prefer_offline=True skips online synthesize altogether
    played.clear()
    v2 = Voice(prefer_offline=True)
    monkeypatch.setattr(v2, "synthesize", lambda text: pytest.fail("must not call online TTS when prefer_offline=True"))
    monkeypatch.setattr(v2, "synthesize_offline", lambda text: (np.zeros(1100, dtype=np.float32), 22050))
    monkeypatch.setattr(v2, "_play_pcm", lambda pcm, sr: played.append((pcm.size, sr)))
    v2.say("Instant local voice")
    assert played == [(1100, 22050)]


def test_voice_streams_multi_sentence_replies(monkeypatch):
    import numpy as np
    from vedant.voice import Voice, split_sentences

    long_text = (
        "I checked your system and everything looks healthy right now. "
        "Your battery is at eighty percent and charging steadily. "
        "You also have a reminder to call mum at six thirty."
    )
    parts = split_sentences(long_text)
    assert len(parts) == 3

    seen = []
    v = Voice(prefer_offline=True)
    monkeypatch.setattr(v, "synthesize_offline", lambda s: (seen.append(("synth", s)) or np.zeros(500, dtype=np.float32), 22050))
    monkeypatch.setattr(v, "_play_pcm", lambda pcm, sr: seen.append(("play", pcm.size)))
    v.say(long_text)
    assert sum(1 for k, _ in seen if k == "synth") == 3
    assert sum(1 for k, _ in seen if k == "play") == 3
    # First play starts before all 3 sentences finish synthesizing (pipelined!)
    play_idx = next(i for i, (k, _) in enumerate(seen) if k == "play")
    assert play_idx <= 2


def test_hud_pill_mode_starts_compact_and_respects_quiet_mode():
    import tkinter as tk
    from vedant.hud import HUD

    s = Settings(dict(DEFAULTS, hud_compact=True, hud_quiet=True))
    try:
        hud = HUD(s, on_text=lambda t: None, on_listen=lambda: None, on_stop=lambda: None,
                  on_quit=lambda: None, get_level=lambda: 0.0, on_mute=lambda m: None)
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    try:
        assert hud.expanded is False
        # Quiet mode keeps it as a compact pill even on replies
        hud._set_reply("Battery is 80 percent.")
        assert hud.expanded is False
        # Confirmations still expand so the user never misses a Yes/No
        hud._show_confirm("Delete file?", "a.txt", lambda ok: None)
        assert hud.expanded is True
        hud._hide_confirm()
        hud._apply_expanded(False)
        assert hud.expanded is False
        assert hud.pill_lbl.cget("text") != ""
    finally:
        hud.root.destroy()
