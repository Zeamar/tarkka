# SPDX-License-Identifier: GPL-3.0-or-later
"""Seek bar that jumps to the clicked point and shows the time under the cursor."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider, QToolTip, QWidget

from tarkka.core.timefmt import format_time, needs_hours


class SeekSlider(QSlider):
    """Horizontal slider whose value is the playback position in milliseconds.

    A plain ``QSlider`` moves one page towards the cursor on click. This one
    moves the handle straight to the clicked point and keeps following the
    cursor until the button is released, so click-to-jump and drag-to-scrub
    both work. ``sliderMoved`` is emitted on the click and while dragging,
    ``sliderReleased`` at the end.

    Mouse handling is done here rather than in ``QSlider`` so it does not
    depend on whether a particular style reports the handle under the cursor.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setRange(0, 0)
        self._show_hours = False

    def set_duration(self, seconds: float) -> None:
        self._show_hours = needs_hours(seconds)
        self.setRange(0, max(0, round(seconds * 1000)))

    def set_position(self, seconds: float) -> None:
        """Move the handle, unless the user is dragging it."""
        if not self.isSliderDown():
            self.setValue(round(seconds * 1000))

    def value_at(self, x: float) -> int:
        """Slider value (milliseconds) at a horizontal widget coordinate."""
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, self
        )
        handle = style.subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self
        )
        span = groove.width() - handle.width()
        offset = round(x - groove.x() - handle.width() / 2)
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), offset, max(1, span), option.upsideDown
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self.maximum() <= self.minimum():
            event.ignore()
            return
        self.setSliderDown(True)  # emits sliderPressed
        # While the slider is down, setSliderPosition() emits sliderMoved.
        self.setSliderPosition(self.value_at(event.position().x()))
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.maximum() <= self.minimum():
            event.ignore()
            return
        value = self.value_at(event.position().x())
        if self.isSliderDown():
            self.setSliderPosition(value)
        QToolTip.showText(
            event.globalPosition().toPoint(),
            format_time(value / 1000, show_hours=self._show_hours),
            self,
        )
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderDown(False)  # emits sliderReleased
            event.accept()
            return
        event.ignore()

    def wheelEvent(self, event: QWheelEvent) -> None:
        # Scrolling over the seek bar must not move the playback position by accident.
        event.ignore()
