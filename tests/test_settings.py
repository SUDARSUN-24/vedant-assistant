"""Settings loading: defaults, overrides, bad files, and the .env reader."""
from __future__ import annotations

import json
import os

from core.settings import DEFAULTS, load_env, load_settings


def test_missing_file_is_created_with_defaults(tmp_path):
    settings = load_settings(tmp_path)
    assert settings.provider == DEFAULTS["provider"]
    assert json.loads((tmp_path / "config" / "settings.json").read_text()) == DEFAULTS
    assert settings.warnings == []


def test_overrides_merge_over_defaults(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.json").write_text(
        json.dumps({"user_name": " Sam ", "provider": "Gemini", "ollama": {"model": "phi3"}})
    )
    settings = load_settings(tmp_path)
    assert settings.user_name == "Sam"
    assert settings.provider == "gemini"
    assert settings.ollama_model == "phi3"
    assert settings.ollama_host == DEFAULTS["ollama"]["host"]  # untouched nested default survives


def test_invalid_file_falls_back_with_a_warning(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.json").write_text("{ not json")
    settings = load_settings(tmp_path)
    assert settings.provider == DEFAULTS["provider"]
    assert settings.warnings and "invalid" in settings.warnings[0]


def test_bad_numbers_fall_back(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.json").write_text(json.dumps({"history_turns": "lots"}))
    assert load_settings(tmp_path).history_turns == DEFAULTS["history_turns"]


def test_load_env_sets_missing_keys_only(tmp_path, monkeypatch):
    monkeypatch.delenv("VEDANT_TEST_A", raising=False)
    monkeypatch.setenv("VEDANT_TEST_B", "from-environment")
    env = tmp_path / ".env"
    env.write_text('# comment\nVEDANT_TEST_A="from-file"\nVEDANT_TEST_B=from-file\nEMPTY=\n')
    load_env(env)
    assert os.environ["VEDANT_TEST_A"] == "from-file"
    assert os.environ["VEDANT_TEST_B"] == "from-environment"
    monkeypatch.delenv("VEDANT_TEST_A")
