"""VEDANT entry point: python main.py"""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from ai.base import ProviderError
from ai.echo import EchoProvider
from ai.factory import create_provider
from core import signals as sig
from core.assistant import Assistant
from core.settings import APP_NAME, load_env, load_settings
from core.signals import AppSignals
from core.voice_io import VoiceIO
from ui import theme
from ui.main_window import MainWindow
from voice.stt import GoogleSpeechToText
from voice.tts import Pyttsx3Speaker


def build_window(app: QApplication) -> MainWindow:
    """Wire settings, provider, voice, assistant and window together."""
    load_env()
    settings = load_settings()
    signals = AppSignals(app)
    startup_notes: list[tuple[str, str]] = [(w, sig.WARN) for w in settings.warnings]

    try:
        provider = create_provider(settings)
    except ProviderError as exc:
        provider = EchoProvider()
        startup_notes.append((f"{exc} Falling back to the echo stub.", sig.ERROR))

    voice = VoiceIO(
        GoogleSpeechToText(settings.stt_language, settings.max_listen_seconds),
        Pyttsx3Speaker(settings.tts_rate, settings.tts_voice_name),
        parent=app,
    )
    voice.level.connect(signals.mic_level)
    app.aboutToQuit.connect(voice.shutdown)

    assistant = Assistant(settings, provider, signals, voice, parent=app)
    window = MainWindow(assistant, signals)

    name = settings.user_name
    window.chat.add_assistant(f"Online{', ' + name if name else ''}. How can I help?")
    for text, level in startup_notes:
        window.chat.add_system(text, level)
    voice.start()
    assistant.check_provider()
    return window


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(theme.STYLESHEET)
    window = build_window(app)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
