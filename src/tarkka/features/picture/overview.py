# SPDX-License-Identifier: GPL-3.0-or-later
"""Overview inset: which part of the frame is visible while zoomed in."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

#: Longest side of the inset's frame outline, in logical pixels.
OVERVIEW_SIZE = 180
PADDING = 6
BACKGROUND = QColor(0, 0, 0, 150)
FRAME_COLOUR = QColor(255, 255, 255, 140)
REGION_FILL = QColor(255, 255, 255, 60)
REGION_COLOUR = QColor(255, 255, 255, 230)


def format_scale(scale: float) -> str:
    """Magnification as a percentage of 1:1 (one video pixel per screen pixel)."""
    return f"{scale * 100:.0f}%"


class OverviewInset(QWidget):
    """The frame's outline with the visible part marked, and the magnification.

    Shown only while part of the frame is outside the view. Clicking or
    dragging inside it moves the view there. The frame is drawn as an outline;
    painting a thumbnail of the picture behind it would be a later addition.
    """

    #: The user clicked or dragged here. Arguments: frame x, frame y (0..1).
    navigate_requested = Signal(float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._region = (0.0, 0.0, 1.0, 1.0)
        self._label = ""
        self._frame = QRectF()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click or drag to move the view")
        self.hide()

    @property
    def region(self) -> tuple[float, float, float, float]:
        return self._region

    @property
    def label(self) -> str:
        return self._label

    def show_state(
        self,
        video_size: tuple[int, int] | None,
        region: tuple[float, float, float, float],
        scale: float,
        cropped: bool,
    ) -> None:
        """Update from the current view; hidden unless ``cropped``."""
        if video_size is None or not cropped:
            self.hide()
            return
        width, height = video_size
        if width >= height:
            frame_w, frame_h = OVERVIEW_SIZE, max(1, round(OVERVIEW_SIZE * height / width))
        else:
            frame_w, frame_h = max(1, round(OVERVIEW_SIZE * width / height)), OVERVIEW_SIZE
        text_h = self.fontMetrics().height()
        self._frame = QRectF(PADDING, PADDING, frame_w, frame_h)
        self._region = region
        self._label = format_scale(scale)
        self.setFixedSize(frame_w + 2 * PADDING, frame_h + 3 * PADDING + text_h)
        self.show()
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(BACKGROUND)
        painter.drawRoundedRect(QRectF(self.rect()), 4, 4)

        frame = self._frame
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(FRAME_COLOUR, 1))
        painter.drawRect(frame)

        x, y, w, h = self._region
        region = QRectF(
            frame.x() + x * frame.width(),
            frame.y() + y * frame.height(),
            max(2.0, w * frame.width()),
            max(2.0, h * frame.height()),
        )
        painter.setBrush(REGION_FILL)
        painter.setPen(QPen(REGION_COLOUR, 1.5))
        painter.drawRect(region)

        painter.setPen(REGION_COLOUR)
        text_top = frame.bottom() + PADDING
        painter.drawText(
            QRectF(frame.x(), text_top, frame.width(), self.height() - text_top),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            self._label,
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._navigate(event.position())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._navigate(event.position())

    def _navigate(self, position: QPointF) -> None:
        frame = self._frame
        if frame.isEmpty():
            return
        frame_x = (position.x() - frame.x()) / frame.width()
        frame_y = (position.y() - frame.y()) / frame.height()
        self.navigate_requested.emit(min(1.0, max(0.0, frame_x)), min(1.0, max(0.0, frame_y)))
