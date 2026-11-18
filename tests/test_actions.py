"""The action registry, the app allowlist, and parsing of AI replies into action requests."""
from __future__ import annotations

import json

import pytest

from actions.apps import DEFAULT_APPS, AppLauncher, load_allowlist, register_apps
from actions.registry import MAX_TEXT, ActionError, ActionRegistry, ActionRequest, ActionSpec, Param
from ai.parsing import parse_reply
from ai.prompts import build_system_prompt
from core.commands import parse_command


# --- registry ----------------------------------------------------------------------


@pytest.fixture()
def registry():
    reg = ActionRegistry()
    reg.calls = []
    reg.register(
        ActionSpec(
            "greet",
            "Say hello.",
            lambda name, times=1: reg.calls.append((name, times)) or f"hello {name} x{times}",
            (Param("name"), Param("times", int, required=False)),
        )
    )
    reg.register(ActionSpec("ping", "No arguments.", lambda: "pong", confirm=False))
    return reg


def test_run_validates_then_calls_the_handler(registry):
    assert registry.run(ActionRequest("greet", {"name": "  Sam ", "times": "3"})) == "hello Sam x3"
    assert registry.calls == [("Sam", 3)]
    assert registry.run(ActionRequest("ping")) == "pong"


def test_optional_arguments_may_be_omitted_or_blank(registry):
    assert registry.run(ActionRequest("greet", {"name": "Sam", "times": None})) == "hello Sam x1"
    assert registry.run(ActionRequest("greet", {"name": "Sam", "times": " "})) == "hello Sam x1"


@pytest.mark.parametrize(
    ("request_", "message"),
    [
        (ActionRequest("format_disk", {}), "not an action"),
        (ActionRequest("", {}), "not an action"),
        (ActionRequest(None, {}), "not an action"),
        (ActionRequest("greet", {}), 'needs a value for "name"'),
        (ActionRequest("greet", {"name": "   "}), 'needs a value for "name"'),
        (ActionRequest("greet", {"name": "Sam", "shell": "rm -rf /"}), "does not accept: shell"),
        (ActionRequest("greet", {"name": ["Sam"]}), "must be text"),
        (ActionRequest("greet", {"name": 7}), "must be text"),
        (ActionRequest("greet", {"name": "Sam", "times": "many"}), "whole number"),
        (ActionRequest("greet", {"name": "Sam", "times": True}), "whole number"),
        (ActionRequest("greet", {"name": "x" * (MAX_TEXT + 1)}), "too long"),
        (ActionRequest("greet", ["Sam"]), "must be an object"),
        (ActionRequest("ping", {"extra": 1}), "does not accept: extra"),
    ],
)
def test_bad_requests_are_rejected_before_anything_runs(registry, request_, message):
    with pytest.raises(ActionError, match=message):
        registry.run(request_)
    assert registry.calls == []


def test_specs_carry_the_confirmation_policy(registry):
    assert registry.get("greet").confirm is True   # the default: ask first
    assert registry.get("ping").confirm is False
    assert registry.get("nope") is None


def test_duplicate_registration_is_an_error(registry):
    with pytest.raises(ValueError):
        registry.register(ActionSpec("ping", "again", lambda: "x"))


def test_describe_lists_every_action_for_the_prompt(registry):
    text = registry.describe()
    assert '- greet: Say hello. Args: "name", "times" (optional).' in text
    assert "- ping: No arguments. Args: none." in text
    assert text in build_system_prompt(actions=text)


# --- app allowlist -----------------------------------------------------------------


@pytest.fixture()
def launcher(tmp_path):
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"")
    started: list[str] = []
    apps = {"Notepad": "notepad.exe", "My Tool": str(exe), "ghost": "no-such-program-vedant.exe"}
    app_launcher = AppLauncher(apps, launch=started.append)
    app_launcher.started = started
    return app_launcher


def test_open_allowlisted_app_through_the_registry(launcher):
    registry = ActionRegistry()
    register_apps(registry, launcher)
    assert registry.get("open_app").confirm is False
    assert registry.run(ActionRequest("open_app", {"name": "Notepad"})) == "Opening notepad."
    assert len(launcher.started) == 1
    assert launcher.started[0].lower().endswith("notepad.exe")


def test_app_names_are_matched_loosely_but_only_against_the_allowlist(launcher):
    assert launcher.open_app("the NOTEPAD app") == "Opening notepad."
    assert launcher.open_app("my tool") == "Opening my tool."
    assert launcher.is_allowed("Notepad.") and not launcher.is_allowed("regedit")


@pytest.mark.parametrize(
    "name",
    ["regedit", "cmd.exe", r"C:\Windows\System32\cmd.exe", "notepad & calc", "notepad.exe /c del x", "powershell -c x", ""],
)
def test_anything_not_on_the_allowlist_is_refused(launcher, name):
    registry = ActionRegistry()
    register_apps(registry, launcher)
    with pytest.raises(ActionError):
        registry.run(ActionRequest("open_app", {"name": name}))
    assert launcher.started == []


def test_the_ai_cannot_pass_a_path_or_arguments(launcher):
    registry = ActionRegistry()
    register_apps(registry, launcher)
    for args in ({"name": "notepad", "args": "/c calc"}, {"name": "notepad", "path": "cmd.exe"}, {"executable": "cmd.exe"}):
        with pytest.raises(ActionError):
            registry.run(ActionRequest("open_app", args))
    assert launcher.started == []


def test_allowlisted_app_missing_from_this_pc_fails_cleanly(launcher):
    with pytest.raises(ActionError, match="could not find"):
        launcher.open_app("ghost")
    assert launcher.started == []


def test_launch_failure_becomes_an_action_error(tmp_path):
    def refuse(_path):
        raise OSError("access denied")

    with pytest.raises(ActionError, match="access denied"):
        AppLauncher({"notepad": "notepad.exe"}, launch=refuse).open_app("notepad")


def test_load_allowlist(tmp_path):
    path = tmp_path / "config" / "apps.json"
    apps, warnings = load_allowlist(path)  # missing -> defaults are written
    assert apps == DEFAULT_APPS and warnings == []
    assert json.loads(path.read_text()) == DEFAULT_APPS

    path.write_text(json.dumps({"VS Code": "code.exe", "bad": 5, "": "x.exe"}))
    apps, warnings = load_allowlist(path)
    assert apps == {"vs code": "code.exe"}
    assert len(warnings) == 2

    path.write_text("[1, 2")
    apps, warnings = load_allowlist(path)
    assert apps == {} and "invalid" in warnings[0]

    path.write_text(json.dumps({"notepad": "notepad.exe"}), encoding="utf-8-sig")  # saved with a BOM
    assert load_allowlist(path) == ({"notepad": "notepad.exe"}, [])


def test_open_command_is_only_local_for_allowlisted_apps(launcher):
    assert parse_command("open notepad", launcher.is_allowed) == ActionRequest("open_app", {"name": "notepad"})
    assert parse_command("Vedant, launch the Notepad app.", launcher.is_allowed) == ActionRequest(
        "open_app", {"name": "the Notepad app"}
    )
    assert parse_command("open the pod bay doors", launcher.is_allowed) is None
    assert parse_command("open notepad") is None  # no allowlist given


# --- parsing AI replies ------------------------------------------------------------


def test_plain_text_is_not_an_action():
    parsed = parse_reply("  Good evening. All systems are nominal.  ")
    assert parsed.action is None
    assert parsed.text == "Good evening. All systems are nominal."


@pytest.mark.parametrize(
    "reply",
    [
        '{"action": "open_app", "args": {"name": "notepad"}}',
        '```json\n{"action": "open_app", "args": {"name": "notepad"}}\n```',
        'Certainly.\n{"action": "open_app", "args": {"name": "notepad"}}\nAnything else?',
        '  {"action":"open_app","args":{"name":"notepad"},"say":"Opening it."}  ',
    ],
)
def test_action_json_is_found_however_the_model_wraps_it(reply):
    assert parse_reply(reply).action == ActionRequest("open_app", {"name": "notepad"})


def test_action_without_args_gets_empty_args():
    assert parse_reply('{"action": "list_tasks"}').action == ActionRequest("list_tasks", {})
    assert parse_reply('{"action": "list_tasks", "args": null}').action == ActionRequest("list_tasks", {})


@pytest.mark.parametrize(
    "reply",
    [
        '{"action": "open_app", "args": {"name": "notepad"}',   # truncated JSON
        '{"name": "notepad"}',                                    # no action key
        '{"action": 5}',
        '{"action": "  "}',
        "Use {braces} like this.",
        '["action", "open_app"]',
    ],
)
def test_malformed_or_irrelevant_json_is_treated_as_text(reply):
    parsed = parse_reply(reply)
    assert parsed.action is None and parsed.text


def test_parsed_request_still_has_to_pass_the_registry(registry):
    hostile = parse_reply('{"action": "run_shell", "args": {"command": "del /s /q C:\\\\"}}').action
    assert hostile is not None
    with pytest.raises(ActionError, match="not an action"):
        registry.run(hostile)
    odd_args = parse_reply('{"action": "greet", "args": "Sam"}').action
    with pytest.raises(ActionError, match="must be an object"):
        registry.run(odd_args)
    assert registry.calls == []
