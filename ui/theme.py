"""Colors, fonts and the application stylesheet: near-black with a cyan accent."""
from __future__ import annotations

import sys

from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QIcon
from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import QWidget

BG = "#05070b"
PANEL = "#0a1018"
BORDER = "#14232f"
TEXT = "#d7e3ee"
MUTED = "#5d7183"
FAINT = "#34495a"
ACCENT = "#00d8ff"
ACCENT_DIM = "#0b5a6b"
WARN = "#ffb454"
ERROR = "#ff5c6c"

BODY_FONT = "Segoe UI"
DISPLAY_FONT = "Bahnschrift"  # ships with Windows 10+; Qt falls back to the body font otherwise

STYLESHEET = f"""
QWidget {{
    background: {BG};
    color: {TEXT};
    font-family: "{BODY_FONT}";
    font-size: 14px;
}}
QLabel {{ background: transparent; }}
#Title {{ color: {ACCENT}; }}
#Chip {{
    color: {MUTED};
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
}}
#StateLabel {{ color: {MUTED}; font-size: 11px; }}
QLineEdit {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 19px;
    padding: 9px 16px;
    selection-background-color: {ACCENT_DIM};
}}
QLineEdit:focus {{ border: 1px solid {ACCENT_DIM}; }}
QPushButton {{
    background: transparent;
    color: {ACCENT};
    border: 1px solid {ACCENT_DIM};
    border-radius: 19px;
    padding: 9px 18px;
    font-weight: 600;
}}
QPushButton:hover {{ background: rgba(0, 216, 255, 0.10); border-color: {ACCENT}; }}
QPushButton:pressed, QPushButton:checked {{ background: rgba(0, 216, 255, 0.24); border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {MUTED}; border-color: {BORDER}; }}
#Toggle {{
    color: {MUTED};
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 400;
    background: transparent;
}}
#Toggle:checked {{ color: {ACCENT}; border-color: {ACCENT_DIM}; background: transparent; }}
#Toggle:hover {{ border-color: {ACCENT}; }}
#Toggle:disabled {{ color: {FAINT}; border-color: {BORDER}; }}
QTextBrowser {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: {ACCENT_DIM}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {ACCENT_DIM}; padding: 4px 8px; }}
QMessageBox, QDialog {{ background: {PANEL}; }}
QMessageBox QLabel {{ color: {TEXT}; }}
"""


def display_font(size: int, spacing: float = 0.0, bold: bool = False) -> QFont:
    font = QFont(DISPLAY_FONT, size)
    font.setStyleHint(QFont.StyleHint.SansSerif)
    font.setBold(bold)
    if spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return font


def app_icon() -> QIcon:
    """The VEDANT mark, drawn in code so no image assets are needed."""
    pixmap = QPixmap(256, 256)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(BG))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QRectF(8, 8, 240, 240))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(ACCENT), 14))
    painter.drawEllipse(QRectF(44, 44, 168, 168))
    pen = QPen(QColor(ACCENT), 10)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawArc(QRectF(20, 20, 216, 216), 30 * 16, 80 * 16)
    painter.drawArc(QRectF(20, 20, 216, 216), 210 * 16, 80 * 16)
    painter.setBrush(QColor(ACCENT))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QRectF(104, 104, 48, 48))
    painter.end()
    return QIcon(pixmap)


def use_dark_title_bar(window: QWidget) -> None:
    """Ask Windows to draw the native title bar dark. Harmless no-op if unsupported."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        value = ctypes.c_int(1)
        dwmwa_use_immersive_dark_mode = 20
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            int(window.winId()), dwmwa_use_immersive_dark_mode, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:  # noqa: BLE001 - purely cosmetic
        pass
