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
APP_VERSION = "0.1"

DEFAULTS: dict[str, Any] = {
    "user_name": "",
    "provider": "echo",
}


def app_root() -> Path:
    """Folder holding config/ and data/: the repo root, or the .exe folder when frozen."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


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
        return str(self.data.get("provider") or "echo").strip().lower()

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
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("top level must be a JSON object")
    except (OSError, ValueError) as exc:
        settings.warnings.append(f"config/settings.json is invalid ({exc}). Using defaults.")
        return settings
    settings.data = _merge(DEFAULTS, loaded)
    return settings


def load_env(path: Path | None = None) -> None:
    """Minimal .env reader: KEY=VALUE lines. Real environment variables win."""
    path = path or app_root() / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value
