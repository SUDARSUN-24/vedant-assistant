"""The circular AI visualizer. One widget, four moods: idle, listening, thinking, speaking."""
from __future__ import annotations

import math

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

from core import signals as sig

# Per-state targets. The widget eases toward them, so state changes never snap.
#   amp:  how far the radial bars reach      spin: ring rotation speed
#   glow: brightness of the halo and core    color: accent tint
_STATES: dict[str, dict[str, object]] = {
    sig.IDLE: {"amp": 0.10, "spin": 0.12, "glow": 0.45, "color": QColor("#00d8ff")},
    sig.LISTENING: {"amp": 0.30, "spin": 0.45, "glow": 0.80, "color": QColor("#7af4ff")},
    sig.THINKING: {"amp": 0.16, "spin": 1.90, "glow": 0.62, "color": QColor("#4d8dff")},
    sig.SPEAKING: {"amp": 0.78, "spin": 0.35, "glow": 1.00, "color": QColor("#00e5ff")},
}
_BARS = 72
_TICKS = 60


def _lerp(a: float, b: float, k: float) -> float:
    return a + (b - a) * k


class Visualizer(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(220, 220)
        self._state = sig.IDLE
        target = _STATES[sig.IDLE]
        self._amp = float(target["amp"])
        self._spin = float(target["spin"])
        self._glow = float(target["glow"])
        self._color = QColor(target["color"])
        self._angle = 0.0   # ring rotation, degrees
        self._time = 0.0    # seconds of animation
        self._level = 0.0   # live input level 0..1 (microphone), eased
        self._level_target = 0.0
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def sizeHint(self) -> QSize:
        return QSize(320, 320)

    def state(self) -> str:
        return self._state

    def set_state(self, state: str) -> None:
        if state in _STATES:
            self._state = state
            if state != sig.LISTENING:
                self._level_target = 0.0

    def set_level(self, level: float) -> None:
        """Feed a live audio level (0..1) so the bars follow the user's voice."""
        self._level_target = max(0.0, min(1.0, level))

    # --- animation -----------------------------------------------------------------

    def _tick(self) -> None:
        dt = min(self._clock.restart() / 1000.0, 0.1)
        target = _STATES[self._state]
        k = 1.0 - math.exp(-dt * 5.0)
        self._amp = _lerp(self._amp, float(target["amp"]), k)
        self._spin = _lerp(self._spin, float(target["spin"]), k)
        self._glow = _lerp(self._glow, float(target["glow"]), k)
        goal: QColor = target["color"]  # type: ignore[assignment]
        self._color = QColor(
            round(_lerp(self._color.red(), goal.red(), k)),
            round(_lerp(self._color.green(), goal.green(), k)),
            round(_lerp(self._color.blue(), goal.blue(), k)),
        )
        self._level = _lerp(self._level, self._level_target, 1.0 - math.exp(-dt * 14.0))
        self._time += dt
        self._angle = (self._angle + self._spin * 90.0 * dt) % 360.0
        self.update()

    def _bar_value(self, index: int) -> float:
        """0..1 height of one radial bar: layered sine waves, shaped by the current state."""
        t = self._time
        wave = 0.55 * abs(math.sin(index * 0.21 + t * 2.3)) + 0.45 * abs(math.sin(index * 0.53 - t * 3.7))
        if self._state == sig.SPEAKING:
            wave *= 0.55 + 0.45 * abs(math.sin(t * 7.0) * math.sin(t * 2.6 + 1.0))
        elif self._state == sig.LISTENING:
            wave *= 0.25 + 1.6 * self._level
        elif self._state == sig.THINKING:
            # a single crest chasing around the ring
            phase = (index / _BARS * math.tau - t * 4.0) % math.tau
            wave = 0.25 * wave + 0.75 * max(0.0, math.cos(phase)) ** 6
        return max(0.0, min(1.0, wave))

    # --- painting ------------------------------------------------------------------

    def _tint(self, alpha: float) -> QColor:
        color = QColor(self._color)
        color.setAlphaF(max(0.0, min(1.0, alpha)))
        return color

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        radius = min(self.width(), self.height()) * 0.265
        breath = 1.0 + 0.035 * math.sin(self._time * 1.5)

        self._paint_glow(painter, center, radius)
        self._paint_core(painter, center, radius * breath)
        self._paint_rings(painter, center, radius)
        self._paint_bars(painter, center, radius)
        self._paint_ticks(painter, center, radius)
        painter.end()

    def _paint_glow(self, painter: QPainter, center: QPointF, radius: float) -> None:
        halo = QRadialGradient(center, radius * 1.85)
        halo.setColorAt(0.0, self._tint(0.30 * self._glow))
        halo.setColorAt(0.55, self._tint(0.09 * self._glow))
        halo.setColorAt(1.0, self._tint(0.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, radius * 1.85, radius * 1.85)

    def _paint_core(self, painter: QPainter, center: QPointF, radius: float) -> None:
        size = radius * (0.50 + 0.10 * self._amp)
        core = QRadialGradient(center, size)
        white = QColor(255, 255, 255)
        white.setAlphaF(min(1.0, 0.55 + 0.4 * self._glow))
        core.setColorAt(0.0, white)
        core.setColorAt(0.28, self._tint(0.85 * self._glow))
        core.setColorAt(1.0, self._tint(0.0))
        painter.setBrush(core)
        painter.drawEllipse(center, size, size)

    def _paint_rings(self, painter: QPainter, center: QPointF, radius: float) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # main ring
        painter.setPen(QPen(self._tint(0.85), 2.0))
        painter.drawEllipse(center, radius, radius)
        # inner dashed ring, counter-rotating
        inner = radius * 0.80
        pen = QPen(self._tint(0.35), 1.2)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        rect = QRectF(center.x() - inner, center.y() - inner, inner * 2, inner * 2)
        for i in range(12):
            start = -self._angle * 0.6 + i * 30.0
            painter.drawArc(rect, int(start * 16), int(18 * 16))
        # outer arc segments, rotating with the state's spin
        outer = radius * 1.12
        pen = QPen(self._tint(0.95), 3.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        rect = QRectF(center.x() - outer, center.y() - outer, outer * 2, outer * 2)
        for i in range(3):
            start = self._angle + i * 120.0
            painter.drawArc(rect, int(start * 16), int(64 * 16))

    def _paint_bars(self, painter: QPainter, center: QPointF, radius: float) -> None:
        base = radius * 1.24
        reach = radius * 0.62
        pen = QPen(self._tint(0.9), max(1.5, radius * 0.022))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        for i in range(_BARS):
            value = self._bar_value(i)
            length = radius * 0.03 + reach * self._amp * value
            theta = i / _BARS * math.tau - math.pi / 2
            cos_t, sin_t = math.cos(theta), math.sin(theta)
            pen.setColor(self._tint(0.35 + 0.6 * value))
            painter.setPen(pen)
            painter.drawLine(
                QPointF(center.x() + cos_t * base, center.y() + sin_t * base),
                QPointF(center.x() + cos_t * (base + length), center.y() + sin_t * (base + length)),
            )

    def _paint_ticks(self, painter: QPainter, center: QPointF, radius: float) -> None:
        ring = radius * 1.80
        painter.setPen(QPen(self._tint(0.22), 1.0))
        for i in range(_TICKS):
            theta = i / _TICKS * math.tau
            length = radius * (0.05 if i % 5 == 0 else 0.022)
            cos_t, sin_t = math.cos(theta), math.sin(theta)
            painter.drawLine(
                QPointF(center.x() + cos_t * ring, center.y() + sin_t * ring),
                QPointF(center.x() + cos_t * (ring + length), center.y() + sin_t * (ring + length)),
            )
