"""The conversation transcript: a read-only, auto-scrolling log of who said what."""
from __future__ import annotations

import html
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QTextBrowser, QWidget

from core import signals as sig
from core.settings import APP_NAME
from ui import theme

_LEVEL_COLORS = {sig.INFO: theme.MUTED, sig.WARN: theme.WARN, sig.ERROR: theme.ERROR}
_LEVEL_LABELS = {sig.INFO: "SYSTEM", sig.WARN: "NOTICE", sig.ERROR: "ERROR"}


class ChatView(QTextBrowser):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setOpenLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.document().setDocumentMargin(4)

    def add_user(self, text: str) -> None:
        self._add("YOU", theme.MUTED, text, theme.TEXT)

    def add_assistant(self, text: str) -> None:
        self._add(APP_NAME, theme.ACCENT, text, theme.TEXT)

    def add_system(self, text: str, level: str = sig.INFO) -> None:
        color = _LEVEL_COLORS.get(level, theme.MUTED)
        self._add(_LEVEL_LABELS.get(level, "SYSTEM"), color, text, color)

    def _add(self, label: str, label_color: str, text: str, text_color: str) -> None:
        stamp = datetime.now().strftime("%H:%M")
        body = html.escape(text).replace("\n", "<br>")
        block = (
            f'<p style="margin:12px 6px 0 6px;">'
            f'<span style="color:{label_color}; font-size:10px; font-weight:600;">{label}</span>'
            f'<span style="color:{theme.FAINT}; font-size:10px;">&nbsp;&nbsp;{stamp}</span><br>'
            f'<span style="color:{text_color}; font-size:14px;">{body}</span></p>'
        )
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.document().isEmpty():
            cursor.insertBlock()
        cursor.insertHtml(block)
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())
