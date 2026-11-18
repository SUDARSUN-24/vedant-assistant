"""VEDANT entry point: python main.py"""
from __future__ import annotations

import sys

from core.bootstrap import ensure_dependencies

ensure_dependencies()  # started outside the virtual environment? restart inside it

from PySide6.QtWidgets import QApplication  # noqa: E402

from actions.apps import AppLauncher, load_allowlist, register_apps  # noqa: E402
from actions.productivity import register_productivity  # noqa: E402
from actions.registry import ActionRegistry  # noqa: E402
from ai.base import ProviderError  # noqa: E402
from ai.echo import EchoProvider  # noqa: E402
from ai.factory import create_provider  # noqa: E402
from core import signals as sig  # noqa: E402
from core.assistant import Assistant  # noqa: E402
from core.settings import APP_NAME, load_env, load_settings  # noqa: E402
from core.signals import AppSignals  # noqa: E402
from core.voice_io import VoiceIO  # noqa: E402
from memory.db import DatabaseError, connect  # noqa: E402
from memory.store import Store  # noqa: E402
from ui import theme  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from voice.stt import GoogleSpeechToText  # noqa: E402
from voice.tts import Pyttsx3Speaker  # noqa: E402


def build_window(app: QApplication) -> MainWindow:
    """Wire settings, provider, voice, assistant and window together."""
    env_warnings = load_env()
    settings = load_settings()
    signals = AppSignals(app)
    startup_notes: list[tuple[str, str]] = [(w, sig.WARN) for w in env_warnings + settings.warnings]

    try:
        provider = create_provider(settings)
    except ProviderError as exc:
        provider = EchoProvider()
        startup_notes.append((f"{exc} Falling back to the echo stub.", sig.ERROR))

    try:
        store = Store(connect(settings.db_path))
    except (DatabaseError, OSError) as exc:
        store = Store(connect(":memory:"))
        startup_notes.append(
            (f"{exc} Memory, reminders, notes and tasks will not be saved this session.", sig.ERROR)
        )
    app.aboutToQuit.connect(store.close)
    allowlist, app_warnings = load_allowlist(settings.config_dir / "apps.json")
    startup_notes.extend((w, sig.WARN) for w in app_warnings)
    launcher = AppLauncher(allowlist)
    registry = ActionRegistry()
    register_apps(registry, launcher)
    register_productivity(registry, store)

    voice = VoiceIO(
        GoogleSpeechToText(settings.stt_language, settings.max_listen_seconds),
        Pyttsx3Speaker(settings.tts_rate, settings.tts_voice_name),
        parent=app,
    )
    voice.level.connect(signals.mic_level)
    app.aboutToQuit.connect(voice.shutdown)

    assistant = Assistant(
        settings, provider, signals, voice, store, registry, is_app=launcher.is_allowed, parent=app
    )
    window = MainWindow(assistant, signals)

    name = settings.user_name
    window.chat.add_assistant(f"Online{', ' + name if name else ''}. How can I help?")
    for text, level in startup_notes:
        window.chat.add_system(text, level)
    voice.start()
    assistant.start()
    return window


def main() -> int:
    if "--selftest" in sys.argv[1:]:
        from core.selftest import run_selftest

        return run_selftest()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(theme.STYLESHEET)
    window = build_window(app)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
