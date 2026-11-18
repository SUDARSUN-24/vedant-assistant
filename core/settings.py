"""Settings loader: config/settings.json merged over built-in defaults."""
from __future__ import annotations

import copy
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "VEDANT"
APP_VERSION = "1.0.1"

DEFAULTS: dict[str, Any] = {
    "user_name": "",
    "provider": "ollama",
    "ollama": {"host": "http://localhost:11434", "model": "llama3.2"},
    "gemini": {"model": "gemini-3.5-flash-lite"},
    "history_turns": 12,
    "request_timeout_seconds": 120,
    "voice": {
        "speak_replies": True,
        "rate": 185,
        "voice_name": "",
        "language": "en-US",
        "max_listen_seconds": 30,
    },
    "memory": {"max_injected": 5},
}


def app_root() -> Path:
    """Folder holding config/ and data/: the repo root, or the .exe folder when frozen."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def read_config_text(path: Path) -> str:
    """Text of a small hand-edited file (settings.json, apps.json, .env).

    Windows editors and shells do not agree on an encoding: Notepad may add a UTF-8 BOM, and
    Windows PowerShell 5.1's `>` and `Out-File` write UTF-16. Both are accepted here.
    Raises OSError or ValueError (UnicodeDecodeError is a ValueError).
    """
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively overlay `override` on `base`, ignoring keys with the wrong shape."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(merged.get(key), dict):
            if isinstance(value, dict):
                merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


@dataclass
class Settings:
    """Typed view over the merged settings dictionary."""

    data: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULTS))
    root: Path = field(default_factory=app_root)
    warnings: list[str] = field(default_factory=list)

    @property
    def user_name(self) -> str:
        return str(self.data.get("user_name") or "").strip()

    @property
    def provider(self) -> str:
        return str(self.data.get("provider") or "").strip().lower()

    @property
    def ollama_host(self) -> str:
        return str(self.data["ollama"].get("host") or DEFAULTS["ollama"]["host"])

    @property
    def ollama_model(self) -> str:
        return str(self.data["ollama"].get("model") or DEFAULTS["ollama"]["model"])

    @property
    def gemini_model(self) -> str:
        return str(self.data["gemini"].get("model") or DEFAULTS["gemini"]["model"])

    @property
    def history_turns(self) -> int:
        return self._number("history_turns", minimum=1)

    @property
    def request_timeout(self) -> float:
        return float(self._number("request_timeout_seconds", minimum=5))

    @property
    def speak_replies(self) -> bool:
        return bool(self.data["voice"].get("speak_replies", True))

    @property
    def tts_rate(self) -> int:
        return self._number("rate", minimum=80, section="voice")

    @property
    def tts_voice_name(self) -> str:
        return str(self.data["voice"].get("voice_name") or "")

    @property
    def stt_language(self) -> str:
        return str(self.data["voice"].get("language") or DEFAULTS["voice"]["language"])

    @property
    def max_listen_seconds(self) -> int:
        return self._number("max_listen_seconds", minimum=2, section="voice")

    @property
    def max_injected_memories(self) -> int:
        return self._number("max_injected", minimum=0, section="memory")

    @property
    def db_path(self) -> Path:
        return self.root / "data" / "vedant.db"

    def _number(self, key: str, minimum: int, section: str | None = None) -> int:
        source = self.data[section] if section else self.data
        default = DEFAULTS[section][key] if section else DEFAULTS[key]
        try:
            return max(minimum, int(source.get(key)))
        except (TypeError, ValueError, OverflowError):  # OverflowError: 1e999 in the JSON
            return int(default)

    @property
    def config_dir(self) -> Path:
        return self.root / "config"


def load_settings(root: Path | None = None) -> Settings:
    """Read config/settings.json. Missing file -> write defaults. Bad file -> defaults + warning."""
    root = root or app_root()
    path = root / "config" / "settings.json"
    settings = Settings(root=root)
    if not path.exists():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(DEFAULTS, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            settings.warnings.append(f"Could not write default settings to {path}: {exc}")
        return settings
    try:
        loaded = json.loads(read_config_text(path))
        if not isinstance(loaded, dict):
            raise ValueError("top level must be a JSON object")
    except (OSError, ValueError) as exc:
        settings.warnings.append(f"config/settings.json is invalid ({exc}). Using defaults.")
        return settings
    settings.data = _merge(DEFAULTS, loaded)
    return settings


def load_env(path: Path | None = None) -> list[str]:
    """Minimal .env reader: KEY=VALUE lines. Real environment variables win.
    Returns warnings for the chat; an unreadable file must not stop the app from starting."""
    path = path or app_root() / ".env"
    if not path.is_file():
        return []
    try:
        text = read_config_text(path)
    except (OSError, ValueError) as exc:
        return [f"The .env file could not be read ({exc}). Save it as plain UTF-8 text."]
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value
    return []
