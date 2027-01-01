"""Settings: defaults merged with config.json, plus the Gemini key from .env."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from dotenv import load_dotenv

from .master import MASTER, NAME

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CONFIG_FILE = ROOT / "config.json"

DEFAULTS: dict = {
    "assistant_name": NAME,  # fixed, and so is the next one: see master.py
    "user_name": MASTER,
    "city": "",  # optional default city for daily briefings & weather (else learned from memory)
    # Tried in order; each model has its own free daily quota (some only 20 requests a day),
    # so a long chain lasts all day. Measured 2026-11-29 with a tool call: 3-flash-preview
    # 1.9 s, flash-lite-latest 1.0 s, 3.1-flash-lite-preview 2.5 s, 4-hydrogen 4.5 s.
    # 2.5 Flash goes last: it's the only one with free Google Search, so save it for that.
    # gemini-flash-latest (3.8) was overloaded and timing out, so it's left out.
    # Measured again 2026-12-28: the lite models answer in 1.6-3 s, while 3.5-flash and
    # 4-hydrogen were overloaded (503) all day, so the lite ones go first.
    "models": ["gemini-3-flash-preview", "gemini-flash-lite-latest", "gemini-3.1-flash-lite",
               "gemini-3.1-flash-lite-preview", "gemini-3.5-flash-lite", "gemini-3.5-flash",
               "gemini-4-hydrogen", "gemini-2.5-flash"],
    "search_model": "gemini-2.5-flash",
    # Extra 100% free cloud providers (zero local RAM/CPU weight). Each activates automatically
    # when its key is added to .env (GROQ_API_KEY, OPENROUTER_API_KEY, CEREBRAS_API_KEY).
    # Fast text models (Groq/Cerebras) run first for chat/tools to save Gemini's daily quota for
    # vision, browser/desktop agents, and Google Search.
    # Free Groq takes about 7,000-8,000 tokens a minute per model, so it gets a small request (light.py).
    "groq_models": ["groq:openai/gpt-oss-120b", "groq:openai/gpt-oss-20b", "groq:qwen/qwen3.8-27b"],
    "cerebras_models": ["cerebras:gpt-oss-120b", "cerebras:qwen-3.8-27b"],
    "openrouter_models": ["openrouter:openrouter/free"],
    "custom_providers": {},  # e.g. {"ollama": {"url": "http://localhost:11434/v1/chat/completions", "no_key": true}}
    "custom_models": [],     # e.g. ["ollama:qwen2.5:7b"]
    # Say "Hey Vedant" (or just "Vedant"). A small Whisper model listens for the name while
    # someone is talking; base.en heard it best in testing (see audio.py).
    "wake_model": "base.en",
    "wake_threads": 4,
    "hotkey": "ctrl+alt+j",
    "stop_hotkey": "ctrl+alt+x",
    # "parakeet" = NVIDIA's Parakeet: on real Hindi speakers 5% of words wrong and 0.4 s a sentence, Whisper small 18% and
    # 2 s (30 Dec 2026). English only; "whisper" = always Whisper, which is also what other languages use.
    "hearing": "parakeet",
    "whisper_model": "small",
    # "en" is ~2x faster than auto-detect, and auto-detect heard Thai-accented English as Thai.
    # Set "th" to speak Thai, or None to auto-detect (slower).
    "whisper_language": "en",
    "whisper_threads": 8,  # fastest on the i9-13900H in testing (default 4.7 s, 8 = 3.4 s)
    "whisper_beam_size": 2,  # ~2x faster transcription than beam_size=5 with hotwords
    "voice": "en-GB-RyanNeural",
    "offline_voice": "en_GB-alan-medium",  # lightweight local Piper neural voice (~60 MB)
    "prefer_offline_voice": True,  # ~70 ms local neural voice instead of 1-2 s Bing wait; falls back to Edge-TTS
    "speech_rate": "+8%",
    "follow_up": "question",  # "question" | "always" | "never"
    "follow_up_seconds": 6,
    "conversation_seconds": 60,  # after an answer the master can go on without "Hey Vedant" for this long; 0 = always say it
    "silence_seconds": 0.65,
    "start_timeout_seconds": 6,
    "max_listen_seconds": 25,
    # "send" = the final step of a browser or desktop task: sending a message, posting, buying,
    # deleting. The steps before it (clicking around, typing a draft) don't ask.
    # Deleting, switching off, quitting and commands always ask, by voice, whatever this says (context.py).
    "confirm": {"delete": True, "power": True, "input": True, "commands": True, "projects": True, "send": True},
    "stay_awake_on_charger": True,  # keep the laptop awake while Vedant runs and it's plugged in
    "start_with_windows": True,  # a Startup-folder shortcut, so Vedant is back after a restart
    "search_folders": [
        "~/Desktop", "~/Documents", "~/Downloads", "~/Pictures", "~/Videos", "~/Music",
        "C:/Projects",
    ],
    "history_turns": 30,  # recent exchanges kept verbatim; older ones roll into a local summary + FTS5 recall
    "privacy_redact": True,  # mask API keys, passwords & card numbers locally before sending to cloud AI
    "pilot": True,  # find buttons and links by name through Windows before using a screenshot
    "other_sound_while_listening": 20,  # % other apps' sound drops to while Vedant listens; 0 = leave it
    "voice_id": True,  # fixed: only the master's voice is listened to (voiceid.py)
    "ask_second_model": True,  # a slow AI model? ask the next one too and take the first answer
    "full_screen": True,  # Vedant's own screen, where sites, videos and PDFs open; false = your browser
    "camera": True,  # may take one photo when you ask it to look at something; false = never
    "chrome_profile": "",  # which Chrome profile "open Chrome" uses; empty = the last one you used
    "my_sites": {},  # name -> URL of your own websites, e.g. {"portfolio": "https://..."}
    "project_folders": ["C:/Projects"],  # project names here are taught to speech recognition
    "extra_hotwords": [],  # more words it should expect to hear (names, places, jargon)
    # Custom 1-command routines (instant, offline, editable via config.json or save_routine tool)
    "routines": {
        "coding mode": {"apps": ["Visual Studio Code"], "volume": 25, "brightness": 75},
        "study mode": {"volume": 20, "brightness": 70, "timer": "25 minutes"},
        "gaming mode": {"apps": ["Discord"], "volume": 60, "brightness": 90},
        "chill mode": {"apps": ["Spotify"], "volume": 35, "brightness": 50},
    },
    "phone_enabled": True,  # control Vedant from a phone on the same Wi-Fi
    "phone_port": 8765,
    "phone_remote_touch": True,  # tap, scroll and type on the laptop from the phone's screen view
    "hud_position": None,  # [x, y]; None = use hud_anchor (default top-center pill)
    "hud_anchor": "top-center",  # "top-center" | "bottom-right" | "top-right"
    "hud_compact": True,  # stay as a tiny ambient pill and auto-collapse after replies
    "hud_quiet": False,  # true = never expand on replies (only glow softly + speak)
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


# What config.json can't change: Vedant has one name and one master, and only listens to that voice.
FIXED = {"assistant_name": NAME, "user_name": MASTER, "voice_id": True}


class Settings(dict):
    """A dict with attribute access: settings.model == settings["model"]."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as e:
            raise AttributeError(name) from e

    @property
    def api_key(self) -> str:
        return os.environ.get("GEMINI_API_KEY", "").strip()

    @property
    def groq_api_key(self) -> str:
        return os.environ.get("GROQ_API_KEY", "").strip()

    @property
    def openrouter_api_key(self) -> str:
        return os.environ.get("OPENROUTER_API_KEY", "").strip()

    @property
    def cerebras_api_key(self) -> str:
        return os.environ.get("CEREBRAS_API_KEY", "").strip()

    def save_user_value(self, key: str, value) -> None:
        """Persist one value into config.json (e.g. the HUD position)."""
        if key in FIXED:
            return
        self[key] = value
        current = {}
        if CONFIG_FILE.exists():
            try:
                current = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                current = {}
        current[key] = value
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(current, indent=2), encoding="utf-8")
        tmp.replace(CONFIG_FILE)


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    DATA.mkdir(exist_ok=True)
    user = {}
    if CONFIG_FILE.exists():
        try:
            user = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except ValueError as e:
            raise SystemExit(f"config.json is not valid JSON: {e}") from e
    return Settings(_merge(DEFAULTS, user) | FIXED)
