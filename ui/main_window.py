"""The VEDANT window: header, visualizer, transcript and input row."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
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
TALK_KEY = Qt.Key.Key_F2
_TALK_TIP = "Hold to talk, release to send (or hold F2)"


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
        self._build_tray()
        self._connect()
        theme.use_dark_title_bar(self)
        QApplication.instance().installEventFilter(self)

    # --- layout --------------------------------------------------------------------

    def _build(self) -> None:
        root = QWidget(self)
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(22, 16, 22, 18)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel(APP_NAME)
        title.setObjectName("Title")
        title.setFont(theme.display_font(20, spacing=7.0))
        version = QLabel(f"v{APP_VERSION}")
        version.setObjectName("StateLabel")
        self.voice_toggle = QPushButton()
        self.voice_toggle.setObjectName("Toggle")
        self.voice_toggle.setCheckable(True)
        self.voice_toggle.setEnabled(False)  # until the speech engine reports ready
        self.voice_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._set_voice_toggle(self.assistant.speak_replies)
        self.provider_chip = QLabel(self.assistant.provider.describe().upper())
        self.provider_chip.setObjectName("Chip")
        self.provider_chip.setToolTip("AI provider (set in config/settings.json)")
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(version)
        header.addWidget(self.voice_toggle)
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
        self.input.setPlaceholderText("Type a message, or hold F2 to talk")
        self.talk_button = QPushButton("TALK")
        self.talk_button.setEnabled(False)  # until the microphone check passes
        self.talk_button.setToolTip("Checking the microphone...")
        self.talk_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.talk_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.send_button = QPushButton("SEND")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(self.input, stretch=1)
        row.addWidget(self.talk_button)
        row.addWidget(self.send_button)
        layout.addLayout(row)
        self.input.setFocus()

    def _connect(self) -> None:
        self.input.returnPressed.connect(self._submit)
        self.send_button.clicked.connect(self._submit)
        self.talk_button.pressed.connect(self.assistant.start_listening)
        self.talk_button.released.connect(self.assistant.stop_listening)
        self.voice_toggle.toggled.connect(self._on_voice_toggled)
        self.signals.state_changed.connect(self._on_state)
        self.signals.busy_changed.connect(self._on_busy)
        self.signals.user_message.connect(self.chat.add_user)
        self.signals.assistant_message.connect(self.chat.add_assistant)
        self.signals.system_message.connect(self.chat.add_system)
        self.signals.mic_level.connect(self.visualizer.set_level)
        self.signals.reminder_fired.connect(self._on_reminder)
        self.signals.confirm_requested.connect(self._on_confirm_requested)
        voice = self.assistant.voice
        voice.mic_status.connect(self._on_mic_status)
        voice.tts_status.connect(self._on_tts_status)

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
        self.talk_button.setDown(state == sig.LISTENING)

    def _on_busy(self, busy: bool) -> None:
        self.send_button.setEnabled(not busy)

    # --- notifications -------------------------------------------------------------

    def _build_tray(self) -> None:
        """A tray icon, used to raise Windows notifications when a reminder fires."""
        self.tray: QSystemTrayIcon | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip(APP_NAME)
            self.tray.activated.connect(lambda _reason: self._bring_to_front())
            self.tray.messageClicked.connect(self._bring_to_front)
            self.tray.show()

    def _bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_confirm_requested(self, summary: str) -> None:
        """The AI wants to do something beyond opening an approved app: ask first."""
        box = QMessageBox(self)
        box.setWindowTitle(f"{APP_NAME} - confirm action")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("The AI wants to perform an action:")
        box.setInformativeText(f"{summary}\n\nAllow it?")
        allow = box.addButton("Allow", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.finished.connect(lambda _code: self.assistant.resolve_confirmation(box.clickedButton() is allow))
        box.finished.connect(box.deleteLater)
        self.confirm_box = box
        self._bring_to_front()
        box.open()  # window-modal and non-blocking: the event loop keeps running

    def _on_reminder(self, text: str) -> None:
        if self.tray is not None:
            self.tray.showMessage(f"{APP_NAME} reminder", text, self.windowIcon(), 10000)
        QApplication.alert(self)  # flash the taskbar button if the window is in the background

    # --- voice ---------------------------------------------------------------------

    def _on_mic_status(self, ok: bool, reason: str) -> None:
        self.talk_button.setEnabled(ok)
        self.talk_button.setToolTip(_TALK_TIP if ok else f"Voice input is off: {reason}")
        if not ok:
            self.input.setPlaceholderText("Type a message and press Enter")
            self.chat.add_system(f"Voice input is off: {reason}. Text chat still works.", sig.WARN)

    def _on_tts_status(self, ok: bool, reason: str) -> None:
        self.voice_toggle.setEnabled(ok)
        if not ok:
            self._set_voice_toggle(False)
            self.voice_toggle.setToolTip(f"Spoken replies are off: {reason}")
            self.chat.add_system(f"Spoken replies are off: {reason}. Replies still appear here.", sig.WARN)

    def _on_voice_toggled(self, enabled: bool) -> None:
        self._set_voice_toggle(enabled)
        self.assistant.set_speak_replies(enabled)

    def _set_voice_toggle(self, enabled: bool) -> None:
        self.voice_toggle.blockSignals(True)
        self.voice_toggle.setChecked(enabled)
        self.voice_toggle.blockSignals(False)
        self.voice_toggle.setText("VOICE ON" if enabled else "VOICE OFF")
        self.voice_toggle.setToolTip("Speak replies aloud (click to toggle)")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt naming
        """Hold-F2-to-talk, from anywhere in the window."""
        kind = event.type()
        if kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and event.key() == TALK_KEY:
            if not event.isAutoRepeat() and self.isActiveWindow():
                if kind == QEvent.Type.KeyPress:
                    self.assistant.start_listening()
                else:
                    self.assistant.stop_listening()
            return True
        if kind == QEvent.Type.WindowDeactivate and watched is self:
            self.assistant.stop_listening()  # never leave the microphone open in the background
        return super().eventFilter(watched, event)
