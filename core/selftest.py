"""`python main.py --selftest` (or `Vedant.exe --selftest`): check every subsystem without
opening the window, and write the result to selftest.txt next to the app. The windowed .exe
has no console, so the file is the way to see what a packaged build can and cannot do."""
from __future__ import annotations

import threading
from typing import Callable

from actions.apps import load_allowlist
from ai.factory import create_provider
from core.settings import APP_NAME, APP_VERSION, load_env, load_settings
from memory.db import connect, schema_version
from voice.stt import GoogleSpeechToText
from voice.tts import Pyttsx3Speaker


def _speech_engine() -> str:
    ready = threading.Event()
    outcome: list[tuple[bool, str]] = []
    speaker = Pyttsx3Speaker()
    speaker.on_ready = lambda ok, reason: (outcome.append((ok, reason)), ready.set())
    speaker.start()
    if not ready.wait(15):
        raise RuntimeError("the speech engine did not start within 15 seconds")
    speaker.shutdown()
    ok, reason = outcome[0]
    if not ok:
        raise RuntimeError(reason)
    return "SAPI5 voice ready"


def _flac_encoder() -> str:
    from speech_recognition.audio import get_flac_converter

    return get_flac_converter()


def run_selftest() -> int:
    """Returns 0 when every required part works. Optional parts are reported, not counted."""
    env_warnings = load_env()
    settings = load_settings()
    settings.warnings[:0] = env_warnings
    lines = [f"{APP_NAME} {APP_VERSION} self-test", f"root: {settings.root}"]
    failures = 0

    def check(label: str, probe: Callable[[], object], required: bool = True) -> None:
        nonlocal failures
        try:
            lines.append(f"[ ok ] {label}: {probe()}")
        except Exception as exc:  # noqa: BLE001 - the point is to report whatever goes wrong
            failures += required
            lines.append(f"[{'FAIL' if required else 'warn'}] {label}: {type(exc).__name__}: {exc}")

    def database() -> str:
        conn = connect(settings.db_path)
        try:
            return f"{settings.db_path.name}, schema version {schema_version(conn)}"
        finally:
            conn.close()

    def microphone() -> str:
        problem = GoogleSpeechToText().check()
        if problem:
            raise RuntimeError(problem)
        return "default input device found"

    def provider() -> str:
        backend = create_provider(settings)
        problem = backend.health()
        if problem:
            raise RuntimeError(problem)
        return f"{backend.describe()} is ready"

    check("settings", lambda: f"provider={settings.provider}, warnings={settings.warnings or 'none'}")
    check("app allowlist", lambda: ", ".join(sorted(load_allowlist(settings.config_dir / "apps.json")[0])))
    check("database", database)
    check("speech engine (pyttsx3)", _speech_engine)
    check("speech-to-text encoder (flac)", _flac_encoder)
    check("microphone", microphone, required=False)
    check("AI provider", provider, required=False)
    lines.append("RESULT: " + ("PASS" if failures == 0 else f"FAIL ({failures} required part(s) broken)"))

    report = "\n".join(lines) + "\n"
    try:
        (settings.root / "selftest.txt").write_text(report, encoding="utf-8")
    except OSError:
        pass
    try:
        print(report, end="")
    except Exception:  # noqa: BLE001 - a windowed .exe has no stdout
        pass
    return 1 if failures else 0
