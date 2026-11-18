"""Starting VEDANT with a Python that lacks the dependencies (venv not activated)."""
from __future__ import annotations

import pytest

from core import bootstrap


def _fake_venv(root):
    python = bootstrap.venv_python(root)
    python.parent.mkdir(parents=True)
    python.write_bytes(b"")
    return python


def test_nothing_happens_when_the_dependencies_are_importable(tmp_path):
    calls: list = []
    bootstrap.ensure_dependencies(tmp_path, [], available=lambda: True, run=calls.append)
    assert calls == []


def test_restarts_under_the_project_venv_and_passes_arguments_on(tmp_path, monkeypatch):
    monkeypatch.delenv(bootstrap.RELAUNCH_GUARD, raising=False)
    python = _fake_venv(tmp_path)
    calls: list = []

    def run(command, env):
        calls.append((command, env.get(bootstrap.RELAUNCH_GUARD)))
        return 7

    with pytest.raises(SystemExit) as exit_info:
        bootstrap.ensure_dependencies(tmp_path, ["--selftest"], available=lambda: False, run=run)
    assert exit_info.value.code == 7  # the restarted app's exit code is passed through
    assert calls == [([str(python), str(tmp_path / "main.py"), "--selftest"], "1")]


def test_a_venv_without_the_packages_explains_instead_of_looping(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(bootstrap.RELAUNCH_GUARD, "1")  # we are already the restarted process
    _fake_venv(tmp_path)
    calls: list = []
    with pytest.raises(SystemExit) as exit_info:
        bootstrap.ensure_dependencies(tmp_path, [], available=lambda: False, run=calls.append)
    message = capsys.readouterr().err
    assert exit_info.value.code == 1 and calls == []
    assert "pip install -r requirements.txt" in message and "python -m venv" not in message


def test_no_venv_at_all_prints_the_full_setup(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(bootstrap.RELAUNCH_GUARD, raising=False)
    with pytest.raises(SystemExit) as exit_info:
        bootstrap.ensure_dependencies(tmp_path, [], available=lambda: False)
    message = capsys.readouterr().err
    assert exit_info.value.code == 1
    assert "python -m venv .venv" in message and "pip install -r requirements.txt" in message
