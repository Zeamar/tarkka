# SPDX-License-Identifier: GPL-3.0-or-later
"""The level meter widget: a thin bar per channel, or a short status text."""

from __future__ import annotations

import time

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from tarkka.core.media_info import AudioLevels
from tarkka.features.audio_meter.ballistics import FLOOR_DB, ChannelMeter, MeterBallistics

METER_WIDTH = 72
#: Repaint interval while the bars move.
FRAME_MS = 33
#: Space between the bars and the widget's edges, and between bars.
PADDING = 5
GAP = 1

#: Dark in any theme, so the colours and the status text read the same everywhere.
BACKGROUND = QColor(38, 38, 38)
GREEN = QColor(80, 200, 90)
AMBER = QColor(230, 180, 40)
RED = QColor(230, 70, 60)
PEAK = QColor(240, 240, 240)
TEXT = QColor(215, 215, 215)
#: How much of a zone colour the peak bar keeps; the rest is the background.
PEAK_BAR_STRENGTH = 0.45
#: Upper limits of the colour zones, in dBFS.
GREEN_UNTIL_DB = -12.0
AMBER_UNTIL_DB = -3.0


def fraction(level_db: float) -> float:
    """Position of a level on the bar, 0 (floor) to 1 (full scale)."""
    return max(0.0, min(1.0, (level_db - FLOOR_DB) / -FLOOR_DB))


def dimmed(colour: QColor, strength: float = PEAK_BAR_STRENGTH) -> QColor:
    """``colour`` blended into the background, for the peak bar."""
    return QColor(
        round(BACKGROUND.red() + (colour.red() - BACKGROUND.red()) * strength),
        round(BACKGROUND.green() + (colour.green() - BACKGROUND.green()) * strength),
        round(BACKGROUND.blue() + (colour.blue() - BACKGROUND.blue()) * strength),
    )


#: Upper limit of each colour zone (as a fraction of the bar) and its colours
#: for the RMS bar and the peak bar.
ZONES = tuple(
    (limit, colour, dimmed(colour))
    for limit, colour in (
        (fraction(GREEN_UNTIL_DB), GREEN),
        (fraction(AMBER_UNTIL_DB), AMBER),
        (1.0, RED),
    )
)


class LevelMeter(QWidget):
    """Shows :class:`AudioLevels` with :class:`MeterBallistics`, or a status text.

    RMS (the average level, close to how loud it sounds) is the bright bar:
    green, then amber from -12 dBFS, red from -3. The peak (the highest
    sample) continues it as a dim bar, and a white mark stays at the highest
    peak for a moment. The scale runs from -60 dBFS to full scale. Clicking
    emits :attr:`clicked`; the meter itself has no tooltip.
    """

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._ballistics = MeterBallistics()
        self._status = ""
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)

    @property
    def status(self) -> str:
        return self._status

    @property
    def channels(self) -> list[ChannelMeter]:
        return self._ballistics.channels

    @property
    def animating(self) -> bool:
        return self._timer.isActive()

    def sizeHint(self) -> QSize:
        return QSize(METER_WIDTH, 24)

    def minimumSizeHint(self) -> QSize:
        return QSize(METER_WIDTH, 12)

    def set_status(self, text: str) -> None:
        """Show ``text`` instead of the bars ("no audio"); "" shows the bars again."""
        if text != self._status:
            self._status = text
            if text:
                self.clear()
            self.update()

    def clear(self) -> None:
        """Remove the bars (nothing loaded, or another file)."""
        self._ballistics.clear()
        self._timer.stop()
        self.update()

    def show_levels(self, levels: AudioLevels, now: float | None = None) -> None:
        self._ballistics.feed(levels, time.monotonic() if now is None else now)
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def advance(self, now: float) -> None:
        """Move the bars on to ``now``; stops repainting once nothing moves."""
        self._ballistics.advance(now)
        if self._ballistics.idle:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self.advance(time.monotonic())

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        area = QRectF(self.rect()).adjusted(0, PADDING - 1, 0, -(PADDING - 1))
        painter.fillRect(area, BACKGROUND)
        if self._status:
            font = QFont(self.font())
            font.setPointSizeF(max(6.0, font.pointSizeF() * 0.85))
            painter.setFont(font)
            painter.setPen(TEXT)
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, self._status)
            return
        channels = self._ballistics.channels
        if not channels:
            return
        inner = area.adjusted(2, 1, -2, -1)
        count = len(channels)
        # Whole pixels, so that every bar is equally thick (six bars of 2.5
        # pixels would alternate between 3 and 2); the rest is split above
        # and below.
        bar_height = max(1, int((inner.height() - GAP * (count - 1)) // count))
        used = count * bar_height + GAP * (count - 1)
        first_top = inner.top() + max(0, round((inner.height() - used) / 2))
        for index, meter in enumerate(channels):
            top = first_top + index * (bar_height + GAP)
            if top >= inner.bottom():
                break
            self._paint_bar(painter, QRectF(inner.left(), top, inner.width(), bar_height), meter)

    @staticmethod
    def _paint_bar(painter: QPainter, rect: QRectF, meter: ChannelMeter) -> None:
        width = rect.width()
        LevelMeter._paint_zones(painter, rect, fraction(meter.peak_db) * width, dim=True)
        LevelMeter._paint_zones(painter, rect, fraction(meter.rms_db) * width, dim=False)
        if meter.hold_db > FLOOR_DB:
            # The mark ends where the peak bar reached, so the two touch.
            x = rect.left() + fraction(meter.hold_db) * width
            left = max(rect.left(), min(x, rect.right()) - 2)
            painter.fillRect(QRectF(left, rect.top(), 2, rect.height()), PEAK)

    @staticmethod
    def _paint_zones(painter: QPainter, rect: QRectF, level: float, *, dim: bool) -> None:
        """Fill ``level`` pixels of ``rect``; each part keeps the colour of its zone."""
        width = rect.width()
        start = 0.0
        for limit, bright, dimmed_colour in ZONES:
            end = min(level, limit * width)
            if end > start:
                part = QRectF(rect.left() + start, rect.top(), end - start, rect.height())
                painter.fillRect(part, dimmed_colour if dim else bright)
            start = max(start, limit * width)
