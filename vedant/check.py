"""`python -m vedant --check`: tests each part and prints PASS / FAIL with a fix."""
from __future__ import annotations

import sys
import time
import traceback

import numpy as np

results: list[tuple[bool, str, str]] = []


def step(name: str):
    def wrap(fn):
        def run(*a):
            t = time.time()
            try:
                info = fn(*a) or ""
                results.append((True, name, f"{info} ({time.time() - t:.1f}s)"))
                print(f"  PASS  {name}: {info}")
                return True
            except Exception as e:
                results.append((False, name, str(e)))
                print(f"  FAIL  {name}: {e}")
                if "--debug" in __import__("sys").argv:
                    traceback.print_exc()
                return False
        return run
    return wrap


def to_16k(pcm24: np.ndarray) -> np.ndarray:
    from scipy.signal import resample_poly

    return resample_poly(pcm24.astype(np.float32) / 32768.0, 2, 3).astype(np.float32)


def run_check(settings) -> int:
    from .audio import hearing
    from .context import ctx
    from .voice import Voice

    results.clear()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a letter the window can't show is no reason to fail
    print("Vedant self-check\n")
    ctx.settings = settings
    state: dict = {}

    @step("AI providers")
    def gemini():
        from .gemini import Gemini
        from .main import make_client
        from .providers import configured_providers, split_model

        active = configured_providers(settings)
        if not active:
            raise RuntimeError("no AI API key in .env. Run setup.ps1 (free keys: Gemini, Groq, or OpenRouter)")
        client = make_client(settings)
        ctx.genai_client = client
        router = Gemini(settings, client)
        out = []
        for spec in router.models:
            t = time.time()
            try:
                router._call_one(spec, "Reply with just: OK", None)
                out.append(f"{spec} ok {time.time() - t:.1f}s")
            except Exception as e:
                code = getattr(e, "code", "")
                low = str(e).lower()
                why = ("daily free limit used up" if ("perday" in low or "daily" in low or "rpd" in low) else
                       "busy, try later" if code in (429, 502, 503, 504) else str(e)[:60])
                out.append(f"{spec} {why}")
        if not any(" ok " in o for o in out):
            raise RuntimeError("; ".join(out))
        return "\n          " + "\n          ".join(out)

    @step("Microphone")
    def mic():
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        rec = sd.rec(int(1.5 * 16000), samplerate=16000, channels=1, dtype="int16")
        sd.wait()
        rms = float(np.sqrt(np.mean(rec.astype(np.float32) ** 2)))
        note = " (very quiet: check the mic isn't muted)" if rms < 5 else ""
        return f"{dev['name']}, background level {rms:.0f}{note}"

    @step("Voice (text to speech)")
    def tts():
        v = Voice(settings.voice, settings.speech_rate)
        pcm = v.synthesize("Hey Vedant. Open Chrome and search for the weather in Bangkok.")
        state["pcm"] = pcm
        return f"{settings.voice}, {pcm.size / 24000:.1f}s of audio"

    @step("Hearing (speech to text)")
    def stt():
        if "pcm" not in state:
            raise RuntimeError("skipped: needs the voice step")
        tr = hearing(settings)
        text = tr.transcribe(to_16k(state["pcm"]))
        if "chrome" not in text.lower():
            raise RuntimeError(f"heard {text!r}")
        return f"{tr.ears}, heard {text!r}"

    @step("Wake word")
    def wake():
        if "pcm" not in state:
            raise RuntimeError("skipped: needs the voice step")
        from .audio import WakeSpotter

        spotter = WakeSpotter(settings.get("wake_model", "base.en"), settings.get("wake_threads", 4))
        audio = to_16k(state["pcm"])[: 16000 * 3]  # "Hey Vedant. Open Chrome..."
        found, heard = spotter.heard_name(audio)
        if not found:
            raise RuntimeError(f"didn't hear the name, heard {heard!r}")
        return f"heard 'Vedant' with Whisper {spotter.model_name}: {heard!r}"

    @step("Apps and games")
    def apps():
        from .tools.apps import INDEX

        items = INDEX.build()
        games = [a.name for a in items if a.kind in ("steam", "epic")]
        return f"{len(items)} apps, {len(games)} games" + (f" ({', '.join(games[:5])})" if games else "")

    @step("Screen capture")
    def screen():
        from .tools.screen import screenshot

        img, geo = screenshot()
        return f"{geo['width']}x{geo['height']}, {len(img) // 1024} KB"

    @step("Web search (no key needed)")
    def search():
        from .tools.web import _ddg_search

        out = _ddg_search("today's date")
        return f"{out.count(chr(10))} results"

    for fn in (gemini, mic, tts, stt, wake, apps, screen, search):
        fn()
    failed = [r for r in results if not r[0]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed.")
    return 1 if failed else 0
