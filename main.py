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
from ui import theme
from ui.main_window import MainWindow


def build_window(app: QApplication) -> MainWindow:
    """Wire settings, provider, assistant and window together."""
    load_env()
    settings = load_settings()
    signals = AppSignals(app)
    startup_notes: list[tuple[str, str]] = [(w, sig.WARN) for w in settings.warnings]

    try:
        provider = create_provider(settings)
    except ProviderError as exc:
        provider = EchoProvider()
        startup_notes.append((f"{exc} Falling back to the echo stub.", sig.ERROR))

    assistant = Assistant(settings, provider, signals, parent=app)
    window = MainWindow(assistant, signals)

    name = settings.user_name
    window.chat.add_assistant(f"Online{', ' + name if name else ''}. How can I help?")
    for text, level in startup_notes:
        window.chat.add_system(text, level)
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
