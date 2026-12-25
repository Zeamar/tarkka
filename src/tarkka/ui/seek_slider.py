# SPDX-License-Identifier: GPL-3.0-or-later
"""Seek bar that jumps to the clicked point and shows the time under the cursor."""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QHideEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QStylePainter,
    QWidget,
)

from tarkka.core.timefmt import format_time, needs_hours

#: Default colour of time markers (search hits and the like); readable on light and dark themes.
MARKER_COLOUR = QColor(255, 160, 0)
MARKER_WIDTH = 2
#: Default colour of marked ranges; translucent, so the groove shows through.
RANGE_COLOUR = QColor(60, 190, 90, 110)
#: Where playback is: the seek bar's handle and the waveform's playhead. No
#: mark uses it, and edged in the background's colour it stands out from
#: marks of any colour, in light and dark themes alike (ADR 0029,
#: follow-ups 2026-12-21 and 2026-12-23).
PLAYHEAD_COLOUR = QColor(230, 30, 40)
#: Width of the edge round the handle, in the background's colour.
HANDLE_EDGE = 2.0
#: A rim of darker red between the handle's red and its edge gives it some
#: depth; it lies outside the red, which keeps its size.
HANDLE_RIM = 2.0
HANDLE_RIM_COLOUR = QColor(185, 39, 46)
#: How far the rim and the edge reach past the style's handle: the slider is
#: this much narrower than the bar at each end, so that they are not cut off.
HANDLE_INSET = math.ceil(HANDLE_RIM + HANDLE_EDGE)
#: A labelled marker this close to the cursor (pixels) shows its label.
LABEL_DISTANCE = 4
#: At most this many labels are listed under the hover time.
MAX_HOVER_LABELS = 3
#: The bar's height. The whole height takes clicks, not only the groove,
#: so it is easy to hit (the control bar gives it its full height).
MIN_HEIGHT = 30
#: Space between the hover time label and the top of the bar.
HOVER_LABEL_GAP = 4


@dataclass(frozen=True)
class _MarkerSet:
    times: list[float]
    colour: QColor
    #: Text per time (same order), or empty for unlabelled marks.
    labels: list[str]


@dataclass(frozen=True)
class _Range:
    start: float
    end: float
    colour: QColor


class HoverTimeLabel(QLabel):
    """The time under the cursor, shown above the seek bar.

    A child widget of the window rather than a tooltip: a tooltip is a
    separate window, which near the bottom of the screen Qt moved over the
    cursor, where it swallowed the next click. This label never takes mouse
    events and always stays above the bar.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setForegroundRole(QPalette.ColorRole.ToolTipText)
        self.setBackgroundRole(QPalette.ColorRole.ToolTipBase)
        self.setAutoFillBackground(True)
        self.setFrameShape(QFrame.Shape.Box)
        self.setMargin(3)
        self.hide()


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
        self.setMinimumHeight(MIN_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._show_hours = False
        self._markers: dict[str, _MarkerSet] = {}
        self._ranges: dict[str, _Range] = {}
        self._hover_label: HoverTimeLabel | None = None

    def set_duration(self, seconds: float) -> None:
        self._show_hours = needs_hours(seconds)
        self.setRange(0, max(0, round(seconds * 1000)))

    def set_position(self, seconds: float) -> None:
        """Move the handle, unless the user is dragging it."""
        if not self.isSliderDown():
            self.setValue(round(seconds * 1000))

    def set_markers(
        self,
        source: str,
        times: list[float],
        colour: QColor | None = None,
        labels: list[str] | None = None,
    ) -> None:
        """Mark times (seconds) on the bar. Each source's marks replace its earlier ones.

        ``labels``, one per time, are shown under the hover time when the
        cursor is at a mark.
        """
        if not times:
            self._markers.pop(source, None)
        else:
            texts = list(labels) if labels is not None else [""] * len(times)
            if len(texts) != len(times):
                raise ValueError("labels must match times one to one")
            pairs = sorted(zip(times, texts, strict=True), key=lambda pair: pair[0])
            self._markers[source] = _MarkerSet(
                [time for time, _text in pairs],
                QColor(colour) if colour is not None else MARKER_COLOUR,
                [text for _time, text in pairs],
            )
        self.update()

    def markers(self, source: str | None = None) -> list[float]:
        """Marked times, sorted: of one source, or of all."""
        sets = [self._markers[source]] if source in self._markers else []
        if source is None:
            sets = list(self._markers.values())
        return sorted(time for marker_set in sets for time in marker_set.times)

    def marker_colour(self, source: str) -> QColor | None:
        marker_set = self._markers.get(source)
        return QColor(marker_set.colour) if marker_set is not None else None

    def set_range(
        self, source: str, start: float | None, end: float | None, colour: QColor | None = None
    ) -> None:
        """Shade the part of the bar from ``start`` to ``end``; None clears this source's range."""
        if start is None or end is None:
            self._ranges.pop(source, None)
        else:
            low, high = sorted((start, end))
            self._ranges[source] = _Range(
                low, high, QColor(colour) if colour is not None else RANGE_COLOUR
            )
        self.update()

    def range(self, source: str) -> tuple[float, float] | None:
        marked = self._ranges.get(source)
        return (marked.start, marked.end) if marked is not None else None

    def _style_option(self) -> QStyleOptionSlider:
        """The style option the slider is drawn and measured with.

        The bar is taller than a slider so that it is easy to hit. Fusion
        centres the slider in it, but styles built on Qt's common style, such
        as Windows 11's, draw a slider without tick marks at the top. Then the
        option is moved down so that the groove is in the middle; the whole
        height still takes clicks.

        The handle's rim and edge reach past the style's handle, which a
        style puts at the very end of the bar at the start and the end. The
        slider is therefore drawn and measured that much narrower than the
        bar, so that the disc is never cut off; clicks beside it still count.
        """
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        option.rect.adjust(HANDLE_INSET, 0, -HANDLE_INSET, 0)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, self
        )
        shift = self.rect().center().y() - groove.center().y()
        if abs(shift) > 1:
            option.rect.translate(0, shift)
        return option

    def _geometry(self) -> tuple[QStyleOptionSlider, QRect, QRect]:
        option = self._style_option()
        style = self.style()
        groove = style.subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, self
        )
        handle = style.subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self
        )
        return option, groove, handle

    def x_for_value(self, value: int) -> int:
        """Horizontal widget coordinate of the centre of the handle at ``value``."""
        option, groove, handle = self._geometry()
        span = max(1, groove.width() - handle.width())
        offset = QStyle.sliderPositionFromValue(
            self.minimum(), self.maximum(), value, span, option.upsideDown
        )
        return groove.x() + offset + handle.width() // 2

    def value_at(self, x: float) -> int:
        """Slider value (milliseconds) at a horizontal widget coordinate."""
        option, groove, handle = self._geometry()
        span = groove.width() - handle.width()
        offset = round(x - groove.x() - handle.width() / 2)
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), offset, max(1, span), option.upsideDown
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        # As QSlider draws itself (no tick marks), with the centred option,
        # but the marks go between the groove and the handle: drawn over the
        # handle, hundreds of them hid it.
        option = self._style_option()
        painter = QStylePainter(self)
        option.subControls = QStyle.SubControl.SC_SliderGroove
        painter.drawComplexControl(QStyle.ComplexControl.CC_Slider, option)
        playing = self.isEnabled() and self.maximum() > self.minimum()
        if (self._markers or self._ranges) and playing:
            painter.save()
            self._paint_marks(painter)
            painter.restore()
        if playing:
            self._paint_handle(painter)
        else:  # nothing open: the style's own handle, greyed like the bar
            option.subControls = QStyle.SubControl.SC_SliderHandle
            painter.drawComplexControl(QStyle.ComplexControl.CC_Slider, option)
        painter.end()

    def _paint_handle(self, painter: QPainter) -> None:
        """The handle: a disc in the playhead's colour, with a darker rim and an edge.

        A style draws its handle in the button colour, dark in a dark theme,
        or with a dot of the accent colour (Windows 11), and either was hard
        to find among many marks (ADR 0029, follow-up 2026-12-23).
        """
        centre, radius = self._handle_circle()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().color(QPalette.ColorRole.Base), HANDLE_EDGE))
        painter.setBrush(HANDLE_RIM_COLOUR)
        painter.drawEllipse(centre, radius, radius)
        red = radius - HANDLE_EDGE / 2 - HANDLE_RIM
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(PLAYHEAD_COLOUR)
        painter.drawEllipse(centre, red, red)
        painter.restore()

    def _handle_circle(self) -> tuple[QPointF, float]:
        """The handle's centre and the radius of the middle of its edge.

        The red is as large as the style's handle; the rim and the edge lie
        outside it, unless the widget is too low for them.
        """
        _option, _groove, handle = self._geometry()
        centre = QRectF(handle).center()
        wanted = min(handle.width(), handle.height()) / 2 + HANDLE_EDGE / 2 + HANDLE_RIM
        room = min(centre.y(), self.height() - centre.y()) - HANDLE_EDGE / 2
        return centre, min(wanted, room)

    def _paint_marks(self, painter: QPainter) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        _option, groove, handle = self._geometry()
        # As tall as the handle: the widget itself is taller than it looks.
        height = min(self.height(), max(handle.height(), 8))
        top = max(0, groove.center().y() - height // 2)
        for marked in self._ranges.values():
            painter.setBrush(self._paint_colour(marked.colour))
            left = self.x_for_value(round(marked.start * 1000))
            right = self.x_for_value(round(marked.end * 1000))
            painter.drawRect(left, top, max(1, right - left), height)
        for marker_set in self._markers.values():
            painter.setBrush(self._paint_colour(marker_set.colour))
            drawn: set[int] = set()  # thousands of hits may share a pixel
            for seconds in marker_set.times:
                x = self.x_for_value(round(seconds * 1000))
                if x not in drawn:
                    drawn.add(x)
                    painter.drawRect(x - MARKER_WIDTH // 2, top, MARKER_WIDTH, height)

    def _paint_colour(self, colour: QColor) -> QColor:
        return colour if self.isEnabled() else colour.darker(160)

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
        self._show_hover_time(event.position().x(), value)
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

    # -- hover time ----------------------------------------------------------

    @property
    def hover_label(self) -> HoverTimeLabel | None:
        """The label showing the time under the cursor, once it has been created."""
        return self._hover_label

    def hover_text(self, value: int) -> str:
        """Text shown while the cursor is at ``value`` (milliseconds).

        The time under the cursor, then each labelled mark nearby with its own
        exact time (the cursor is rarely on the mark's millisecond).
        """
        lines = [format_time(value / 1000, show_hours=self._show_hours)]
        for time, text in self.labelled_marks_near(self.x_for_value(value))[:MAX_HOVER_LABELS]:
            stamp = format_time(time, show_hours=self._show_hours, milliseconds=True)
            lines.append(f"{stamp}  {text}")
        return "\n".join(lines)

    def labels_near(self, x: int) -> list[str]:
        """Labels of the marks drawn within :data:`LABEL_DISTANCE` pixels of ``x``."""
        return [text for _time, text in self.labelled_marks_near(x)]

    def labelled_marks_near(self, x: int) -> list[tuple[float, str]]:
        """(time, label) of the labelled marks near ``x``, by time."""
        if self.maximum() <= self.minimum():
            return []
        low = self.value_at(x - LABEL_DISTANCE) / 1000
        high = self.value_at(x + LABEL_DISTANCE) / 1000
        found: list[tuple[float, str]] = []
        for marker_set in self._markers.values():
            first = bisect.bisect_left(marker_set.times, low)
            last = bisect.bisect_right(marker_set.times, high)
            found.extend(
                (marker_set.times[i], marker_set.labels[i])
                for i in range(first, last)
                if marker_set.labels[i]
            )
        return sorted(found, key=lambda item: item[0])

    def _show_hover_time(self, x: float, value: int) -> None:
        window = self.window()
        label = self._hover_label
        if label is None or label.parentWidget() is not window:
            if label is not None:
                label.deleteLater()
            label = self._hover_label = HoverTimeLabel(window)
        label.setText(self.hover_text(value))
        label.adjustSize()
        anchor = self.mapTo(window, QPoint(round(x), 0))
        left = max(0, min(anchor.x() - label.width() // 2, window.width() - label.width()))
        top = anchor.y() - label.height() - HOVER_LABEL_GAP
        if top < 0:  # no room above (the bar is at the top of its window)
            top = anchor.y() + self.height() + HOVER_LABEL_GAP
        label.move(left, top)
        label.raise_()
        label.show()

    def _hide_hover_time(self) -> None:
        if self._hover_label is not None:
            self._hover_label.hide()

    def leaveEvent(self, event: QEvent) -> None:
        self._hide_hover_time()
        super().leaveEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        self._hide_hover_time()
        super().hideEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self._hide_hover_time()
        super().changeEvent(event)
