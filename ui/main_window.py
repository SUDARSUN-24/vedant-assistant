"""The VEDANT window: header, visualizer, transcript and input row."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import signals as sig
from core.assistant import Assistant
from core.settings import APP_NAME, APP_VERSION
from core.signals import AppSignals
from ui import theme
from ui.chat_view import ChatView
from ui.visualizer import Visualizer

_STATE_TEXT = {
    sig.IDLE: "STANDBY",
    sig.LISTENING: "LISTENING",
    sig.THINKING: "THINKING",
    sig.SPEAKING: "SPEAKING",
}


class MainWindow(QMainWindow):
    def __init__(self, assistant: Assistant, signals: AppSignals) -> None:
        super().__init__()
        self.assistant = assistant
        self.signals = signals
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(theme.app_icon())
        self.resize(540, 820)
        self.setMinimumSize(420, 620)
        self._build()
        self._connect()
        theme.use_dark_title_bar(self)

    # --- layout --------------------------------------------------------------------

    def _build(self) -> None:
        root = QWidget(self)
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(22, 16, 22, 18)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel(APP_NAME)
        title.setObjectName("Title")
        title.setFont(theme.display_font(20, spacing=7.0))
        self.provider_chip = QLabel(self.assistant.provider.describe().upper())
        self.provider_chip.setObjectName("Chip")
        self.provider_chip.setToolTip("AI provider (set in config/settings.json)")
        version = QLabel(f"v{APP_VERSION}")
        version.setObjectName("StateLabel")
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(version)
        header.addWidget(self.provider_chip)
        layout.addLayout(header)

        self.visualizer = Visualizer()
        layout.addWidget(self.visualizer, stretch=5)

        self.state_label = QLabel(_STATE_TEXT[sig.IDLE])
        self.state_label.setObjectName("StateLabel")
        self.state_label.setFont(theme.display_font(9, spacing=4.0))
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.state_label)

        self.chat = ChatView()
        layout.addWidget(self.chat, stretch=4)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Type a message and press Enter")
        self.send_button = QPushButton("SEND")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(self.input, stretch=1)
        row.addWidget(self.send_button)
        layout.addLayout(row)
        self.input.setFocus()

    def _connect(self) -> None:
        self.input.returnPressed.connect(self._submit)
        self.send_button.clicked.connect(self._submit)
        self.signals.state_changed.connect(self._on_state)
        self.signals.busy_changed.connect(self._on_busy)
        self.signals.user_message.connect(self.chat.add_user)
        self.signals.assistant_message.connect(self.chat.add_assistant)
        self.signals.system_message.connect(self.chat.add_system)

    # --- behaviour -----------------------------------------------------------------

    def _submit(self) -> None:
        text = self.input.text().strip()
        if not text or self.assistant.busy:
            return
        self.input.clear()
        self.assistant.handle_text(text)

    def _on_state(self, state: str) -> None:
        self.visualizer.set_state(state)
        self.state_label.setText(_STATE_TEXT.get(state, state.upper()))

    def _on_busy(self, busy: bool) -> None:
        self.send_button.setEnabled(not busy)
