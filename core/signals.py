"""Application-wide Qt signals: the only channel between the assistant core and the UI."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

# Visualizer / assistant states.
IDLE = "idle"
LISTENING = "listening"
THINKING = "thinking"
SPEAKING = "speaking"

# Levels for system messages shown in the chat.
INFO = "info"
WARN = "warn"
ERROR = "error"


class AppSignals(QObject):
    state_changed = Signal(str)        # one of IDLE / LISTENING / THINKING / SPEAKING
    busy_changed = Signal(bool)        # True while a reply is being produced
    user_message = Signal(str)         # something the user typed or said
    assistant_message = Signal(str)    # a reply from VEDANT
    system_message = Signal(str, str)  # (text, level) notices and errors
    mic_level = Signal(float)          # live microphone level 0..1 while listening
    reminder_fired = Signal(str)       # reminder text, for the desktop notification
    confirm_requested = Signal(str)    # the AI wants to run an action; the UI must ask the user
