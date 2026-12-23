# SPDX-License-Identifier: GPL-3.0-or-later
"""The timeline strip between the picture and the control bar (ADR 0029).

Features draw lanes on it (:meth:`~tarkka.features.api.FeatureContext.add_timeline_lane`);
the strip draws the seek bar's marks and ranges and the playhead over them,
seeks where it is clicked and zooms like the picture: the mouse wheel zooms
towards the cursor, dragging pans, a double-click shows the whole file
again. While zoomed, a thin overview of the whole file at the top frames the
zoomed range; a click or drag there moves the view. When the strip fills the
picture area, a slider at its right edge sets how much of the height the
lanes take. A right-click shows the visible lanes' menu actions and Follow
playback.

Following playback (off by default), a zoomed view turns a page whenever
playback runs off its right edge, and shows the place of a seek. Moving or
zooming the view by hand pauses following until the playhead is in view
again, the user seeks or playback starts, so the view never pulls away from
where the user is looking.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QContextMenuEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QApplication, QMenu, QSizePolicy, QSlider, QWidget

from tarkka.core.timefmt import format_time, needs_hours
from tarkka.features.api import LanePainter, TimelineLane
from tarkka.ui.seek_slider import MARKER_COLOUR, MARKER_WIDTH, PLAYHEAD_COLOUR, RANGE_COLOUR

#: Height of the strip under a video, until the user drags it.
STRIP_HEIGHT = 96
#: The lowest the strip can be dragged under a video.
MIN_STRIP_HEIGHT = 40
#: Width of the lane height slider's column at the right edge (filling the area).
HEIGHT_SLIDER_ZONE = 28
#: The lowest lane height the slider sets, in percent of the strip's height.
MIN_LANE_HEIGHT = 10
#: Height of the overview of the whole file shown while zoomed.
OVERVIEW_HEIGHT = 16
#: Space between the overview and the zoomed view.
OVERVIEW_GAP = 4
#: The shortest time range the strip zooms in to, in seconds.
MIN_SPAN = 2.0
#: Zoom factor for one notch of the mouse wheel (120 eighths of a degree).
ZOOM_PER_NOTCH = 2**0.5
#: Following playback, when the playhead runs off the right edge of a zoomed
#: view, the view turns a page: it moves on so that the playhead is this
#: fraction of the width from the left edge.
FOLLOW_MARGIN = 0.1
#: A jump of the position longer than this (seconds, times the playback
#: speed when faster) is a seek, not playback.
SEEK_JUMP = 1.0
#: The playhead is a line of PLAYHEAD_COLOUR, which no mark uses and the seek
#: bar's handle shares, edged on both sides in the background's colour, so
#: that it stands out from the waveform and from marks of any colour; in the
#: main view a triangle at each end makes it easy to find among many marks
#: (ADR 0029, follow-up 2026-12-21).
PLAYHEAD_WIDTH = 2
#: Width of the edge on each side of the playhead's line.
PLAYHEAD_EDGE = 1
#: The triangles at the ends of the playhead: their width and height.
PLAYHEAD_HEAD_WIDTH = 12
PLAYHEAD_HEAD_HEIGHT = 7
#: Width of the triangles' outline, in the background's colour.
PLAYHEAD_HEAD_OUTLINE = 1.5


@dataclass(frozen=True)
class _Markers:
    times: tuple[float, ...]
    colour: QColor


@dataclass(frozen=True)
class _Range:
    start: float
    end: float
    colour: QColor


class _Lane(TimelineLane):
    """A feature's lane: its painter and whether it is shown."""

    def __init__(self, strip: TimelineStrip, paint: LanePainter) -> None:
        self._strip = strip
        self.paint = paint
        self.visible = False
        self.menu_actions: tuple[QAction, ...] = ()

    def set_visible(self, visible: bool) -> None:
        if visible != self.visible:
            self.visible = visible
            self._strip.lanes_changed.emit()
            self._strip.lanes_updated()

    def update(self) -> None:
        self._strip.lanes_updated()

    def set_menu_actions(self, actions: Sequence[QAction]) -> None:
        self.menu_actions = tuple(actions)


class TimelineStrip(QWidget):
    """The lanes on a time axis, with marks, playhead, seeking and zoom."""

    #: The user clicked a time (seconds) to play from.
    seek_requested = Signal(float)
    #: A lane was shown or hidden; the window decides whether to show the strip.
    lanes_changed = Signal()
    #: The lane height slider moved (percent of the height, filling the area).
    lane_height_changed = Signal(int)
    #: Follow playback was turned on or off.
    follow_changed = Signal(bool)
    #: A mouse button went down on the strip or its height slider; the window
    #: then gives the keys back to the player.
    pressed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setAutoFillBackground(False)
        self._lanes: list[_Lane] = []
        self._duration = 0.0
        self._position = 0.0
        self._show_hours = False
        #: The zoomed view: its start and length in seconds; 0 shows the whole file.
        self._view_start = 0.0
        self._span = 0.0
        self._markers: dict[str, _Markers] = {}
        self._ranges: dict[str, _Range] = {}
        #: Where the left button went down, the view's start then, and
        #: whether it went down in the overview; None when not pressed.
        self._press: tuple[QPointF, float, bool] | None = None
        self._dragged = False
        #: The release after a double-click is no click of its own.
        self._ignore_release = False
        #: The cursor's position while it is over the strip.
        self._hover_x: float | None = None
        self._hover_y = 0.0
        #: Drawn lanes by place ("main", "overview"): the drawing's key and
        #: picture. Moving the playhead redraws only the marks over them.
        self._lane_pictures: dict[str, tuple[tuple, QPixmap]] = {}
        #: Bumped whenever a lane's content changes, which invalidates the pictures.
        self._lanes_version = 0
        #: Follow playback: the user's choice, and whether the user has moved
        #: the view away from the playhead since (which pauses following).
        self._follow = False
        self._follow_paused = False
        #: The A–B loop, whose jump back to its start is playback, not a seek.
        self._loop: tuple[float, float] | None = None
        #: The playback speed: faster playback moves further between positions.
        self._speed = 1.0
        self.follow_action = QAction("Follow playback", self)
        self.follow_action.setCheckable(True)
        self.follow_action.toggled.connect(self.set_follow)
        self._fills = False
        self._height_slider = QSlider(Qt.Orientation.Vertical, self)
        self._height_slider.setRange(MIN_LANE_HEIGHT, 100)
        self._height_slider.setValue(100)
        self._height_slider.setPageStep(10)
        self._height_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._height_slider.setToolTip("Waveform height")
        self._height_slider.valueChanged.connect(self._on_lane_height)
        self._height_slider.hide()
        self.installEventFilter(self)
        self._height_slider.installEventFilter(self)
        self.set_fills_area(False)

    # -- lanes -------------------------------------------------------------------

    def add_lane(self, paint: LanePainter) -> TimelineLane:
        lane = _Lane(self, paint)
        self._lanes.append(lane)
        return lane

    def lanes_updated(self) -> None:
        """A lane's content changed: draw the lanes again."""
        self._lanes_version += 1
        self.update()

    @property
    def has_visible_lanes(self) -> bool:
        return any(lane.visible for lane in self._lanes)

    def set_fills_area(self, fills: bool) -> None:
        """Take all the height offered (in the picture area), or be a strip under a video.

        Filling the area, the strip shows the lane height slider. Under a
        video its height is set by the window (a splitter the user drags).
        """
        self._fills = fills
        self.setMaximumHeight(16777215)
        if fills:
            self.setMinimumHeight(OVERVIEW_HEIGHT + OVERVIEW_GAP + 24)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        else:
            self.setMinimumHeight(MIN_STRIP_HEIGHT)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._height_slider.setVisible(fills)
        self._place_slider()
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(320, STRIP_HEIGHT)

    @property
    def lane_height(self) -> int:
        """How much of the height the lanes take when filling the area, in percent."""
        return self._height_slider.value()

    def set_lane_height(self, percent: int) -> None:
        self._height_slider.setValue(percent)  # the slider keeps it in its range

    def _on_lane_height(self, percent: int) -> None:
        self.update()
        self.lane_height_changed.emit(percent)

    def _place_slider(self) -> None:
        margin = 8
        width = self._height_slider.sizeHint().width()
        self._height_slider.setGeometry(
            self.width() - HEIGHT_SLIDER_ZONE + (HEIGHT_SLIDER_ZONE - width) // 2,
            margin,
            width,
            max(0, self.height() - 2 * margin),
        )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._place_slider()

    # -- time axis -----------------------------------------------------------------

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def position(self) -> float:
        return self._position

    def set_duration(self, seconds: float) -> None:
        self._duration = max(0.0, seconds)
        self._show_hours = needs_hours(seconds)
        if self._span >= self._duration:
            self._span = 0.0
        self._set_view_start(self._view_start)
        self.update()

    def set_position(self, seconds: float) -> None:
        previous, self._position = self._position, seconds
        if self._follow and self.zoomed and self._press is None:
            self._follow_playback(previous, seconds)
        self.update()

    def clear(self) -> None:
        """Forget the media: no duration, no position, the whole file shown."""
        self._duration = self._position = 0.0
        self._span = self._view_start = 0.0
        self._follow_paused = False
        self.update()

    @property
    def zoomed(self) -> bool:
        return 0 < self._span < self._duration

    def visible_range(self) -> tuple[float, float]:
        """The times (seconds) at the left and right edge of the main view."""
        if not self.zoomed:
            return (0.0, self._duration)
        return (self._view_start, self._view_start + self._span)

    def zoom(self, factor: float, anchor: float | None = None) -> None:
        """Show ``factor`` times as much time (below 1 zooms in), keeping ``anchor`` in place."""
        if self._duration <= 0:
            return
        start, end = self.visible_range()
        span = end - start
        anchor = (start + end) / 2 if anchor is None else anchor
        fraction = (anchor - start) / span if span > 0 else 0.5
        new_span = min(self._duration, max(min(MIN_SPAN, self._duration), span * factor))
        self._span = 0.0 if new_span >= self._duration else new_span
        self._set_view_start(anchor - fraction * new_span)
        self.update()

    def reset_zoom(self) -> None:
        self._span = 0.0
        self._view_start = 0.0
        self._follow_paused = False
        self.update()

    def _set_view_start(self, start: float) -> None:
        self._view_start = min(max(0.0, start), max(0.0, self._duration - self._span))

    # -- following playback ------------------------------------------------------------

    @property
    def follows(self) -> bool:
        """Whether a zoomed view moves along with playback (Follow playback)."""
        return self._follow

    def set_follow(self, follow: bool) -> None:
        """Move a zoomed view along with playback, or leave it where the user puts it.

        Turned on, it brings the playhead into view at once.
        """
        if follow == self._follow:
            return
        self._follow = follow
        self.follow_action.setChecked(follow)
        self._follow_paused = False
        if follow:
            self._show_playhead()
        self.follow_changed.emit(follow)

    def resume_following(self) -> None:
        """Follow playback again after the user moved the view away (playback started)."""
        self._follow_paused = False
        if self._follow:
            self._show_playhead()

    def set_loop(self, start: float | None, end: float | None) -> None:
        """The A–B loop: its jump from the end back to the start is playback, not a seek."""
        self._loop = (start, end) if start is not None and end is not None else None

    def set_speed(self, speed: float) -> None:
        """The playback speed, which tells playback from seeks."""
        self._speed = speed

    def _pause_following(self) -> None:
        """The user moves or zooms the view by hand: following waits until they meet again."""
        self._follow_paused = True

    def _show_playhead(self) -> None:
        if self.zoomed and self._press is None:
            start, end = self.visible_range()
            if not start <= self._position <= end:
                self._centre_on(self._position)

    def _follow_playback(self, previous: float, seconds: float) -> None:
        """Keep the playhead in view: turn a page when playback runs off the right edge."""
        start, end = self.visible_range()
        if start <= seconds <= end:
            self._follow_paused = False  # the playhead is back in view
            return
        jump = SEEK_JUMP * max(1.0, self._speed)
        if abs(seconds - previous) > jump and not self._loop_wrapped(previous, seconds, jump):
            self._follow_paused = False  # a seek
        if self._follow_paused:
            return
        if end < seconds < end + jump:
            self._set_view_start(seconds - FOLLOW_MARGIN * self._span)
        else:
            self._set_view_start(seconds - self._span / 2)

    def _loop_wrapped(self, previous: float, seconds: float, jump: float) -> bool:
        """Whether the A–B loop jumped from its end back to its start."""
        if self._loop is None:
            return False
        loop_start, loop_end = self._loop
        return previous >= loop_end - jump and abs(seconds - loop_start) <= jump

    # -- marks -----------------------------------------------------------------------

    def set_markers(self, source: str, times: list[float], colour: QColor | None = None) -> None:
        """Mark times as the seek bar does; each source's marks replace its earlier ones."""
        if times:
            self._markers[source] = _Markers(tuple(times), QColor(colour or MARKER_COLOUR))
        else:
            self._markers.pop(source, None)
        self.update()

    def set_range(
        self, source: str, start: float | None, end: float | None, colour: QColor | None = None
    ) -> None:
        """Shade a range as the seek bar does; None clears the source's range."""
        if start is None or end is None or end <= start:
            self._ranges.pop(source, None)
        else:
            self._ranges[source] = _Range(start, end, QColor(colour or RANGE_COLOUR))
        self.update()

    # -- geometry ------------------------------------------------------------------------

    def content_width(self) -> int:
        """The width of the time axis: all but the lane height slider's column."""
        slider = HEIGHT_SLIDER_ZONE if self._fills else 0
        return max(0, self.width() - slider)

    def overview_rect(self) -> QRectF:
        return QRectF(0, 0, self.content_width(), OVERVIEW_HEIGHT)

    def main_rect(self) -> QRectF:
        top = OVERVIEW_HEIGHT + OVERVIEW_GAP if self.zoomed else 0
        return QRectF(0, top, self.content_width(), max(0, self.height() - top))

    def lanes_rect(self) -> QRectF:
        """Where the lanes are drawn in the main view: its middle, as high as the slider says."""
        main = self.main_rect()
        if not self._fills or self.lane_height >= 100:
            return main
        height = main.height() * self.lane_height / 100
        return QRectF(main.left(), main.center().y() - height / 2, main.width(), height)

    def time_at(self, x: float) -> float:
        """The time under ``x`` in the main view."""
        start, end = self.visible_range()
        return _time_at(x, self.content_width(), start, end)

    def x_for_time(self, seconds: float) -> float:
        start, end = self.visible_range()
        return _x_for(seconds, self.content_width(), start, end)

    # -- painting ------------------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.color(QPalette.ColorRole.Base))
        if self._duration <= 0:
            return
        start, end = self.visible_range()
        main = self.main_rect()
        self._paint_lanes(painter, "main", self.lanes_rect(), start, end)
        self._paint_marks(painter, main, start, end)
        self._paint_playhead(painter, main, start, end, heads=True)
        if self.zoomed:
            overview = self.overview_rect()
            self._paint_lanes(painter, "overview", overview, 0.0, self._duration)
            self._paint_marks(painter, overview, 0.0, self._duration)
            self._paint_playhead(painter, overview, 0.0, self._duration, heads=False)
            frame = QRectF(
                _x_for(start, overview.width(), 0.0, self._duration),
                overview.top(),
                max(3.0, self._span / self._duration * overview.width()),
                overview.height(),
            ).adjusted(0.75, 0.75, -0.75, -0.75)
            painter.setPen(QPen(palette.color(QPalette.ColorRole.Highlight), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(frame)
            painter.fillRect(
                QRectF(0, OVERVIEW_HEIGHT + OVERVIEW_GAP / 2, self.content_width(), 1),
                palette.color(QPalette.ColorRole.Mid),
            )
        if self._hover_x is not None and self._press is None:
            self._paint_hover(painter, main)

    def _paint_lanes(
        self, painter: QPainter, place: str, rect: QRectF, start: float, end: float
    ) -> None:
        lanes = [lane for lane in self._lanes if lane.visible]
        if not lanes or rect.width() < 1 or rect.height() < 1:
            return
        ratio = self.devicePixelRatioF()
        key = (rect.getRect(), start, end, self._lanes_version, ratio, self.palette().cacheKey())
        cached = self._lane_pictures.get(place)
        if cached is None or cached[0] != key:
            picture = QPixmap(round(rect.width() * ratio), round(rect.height() * ratio))
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            lane_painter = QPainter(picture)
            lane_painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            height = rect.height() / len(lanes)
            for number, lane in enumerate(lanes):
                area = QRectF(0, number * height, rect.width(), height)
                lane_painter.save()
                lane_painter.setClipRect(area)
                lane.paint(lane_painter, area, start, end)
                lane_painter.restore()
            lane_painter.end()
            cached = (key, picture)
            self._lane_pictures[place] = cached
        painter.drawPixmap(rect.topLeft(), cached[1])

    def _paint_marks(self, painter: QPainter, rect: QRectF, start: float, end: float) -> None:
        width = rect.width()
        for shaded in self._ranges.values():
            left = _x_for(shaded.start, width, start, end)
            right = _x_for(shaded.end, width, start, end)
            if right >= 0 and left <= width:
                painter.fillRect(
                    QRectF(left, rect.top(), max(2.0, right - left), rect.height()), shaded.colour
                )
        for markers in self._markers.values():
            for time in markers.times:
                if start <= time <= end:
                    x = _x_for(time, width, start, end)
                    painter.fillRect(
                        QRectF(x - MARKER_WIDTH / 2, rect.top(), MARKER_WIDTH, rect.height()),
                        markers.colour,
                    )

    def _paint_playhead(
        self, painter: QPainter, rect: QRectF, start: float, end: float, *, heads: bool
    ) -> None:
        """The playhead over the marks, with a triangle at each end if ``heads``."""
        if not start <= self._position <= end:
            return
        x = round(_x_for(self._position, rect.width(), start, end))
        edge = self.palette().color(QPalette.ColorRole.Base)
        left = x - PLAYHEAD_WIDTH / 2
        painter.fillRect(
            QRectF(
                left - PLAYHEAD_EDGE, rect.top(), PLAYHEAD_WIDTH + 2 * PLAYHEAD_EDGE, rect.height()
            ),
            edge,
        )
        painter.fillRect(QRectF(left, rect.top(), PLAYHEAD_WIDTH, rect.height()), PLAYHEAD_COLOUR)
        if not heads or rect.height() < 3 * PLAYHEAD_HEAD_HEIGHT:
            return  # triangles would cover most of a view this low
        half = PLAYHEAD_HEAD_WIDTH / 2
        inset = PLAYHEAD_HEAD_OUTLINE / 2  # the outline stays inside the view
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(edge, PLAYHEAD_HEAD_OUTLINE))
        painter.setBrush(PLAYHEAD_COLOUR)
        for base, tip in (
            (rect.top() + inset, rect.top() + inset + PLAYHEAD_HEAD_HEIGHT),
            (rect.bottom() - inset, rect.bottom() - inset - PLAYHEAD_HEAD_HEIGHT),
        ):
            painter.drawPolygon(
                QPolygonF([QPointF(x - half, base), QPointF(x + half, base), QPointF(x, tip)])
            )
        painter.restore()

    def _paint_hover(self, painter: QPainter, main: QRectF) -> None:
        assert self._hover_x is not None
        if not main.top() <= self._hover_y <= main.bottom():
            return
        palette = self.palette()
        text_colour = palette.color(QPalette.ColorRole.Text)
        line = QColor(text_colour)
        line.setAlpha(110)
        painter.fillRect(QRectF(self._hover_x, main.top(), 1, main.height()), line)
        text = format_time(self.time_at(self._hover_x), show_hours=self._show_hours)
        metrics = painter.fontMetrics()
        box = QRectF(metrics.boundingRect(text)).adjusted(-4, -2, 4, 2)
        x = self._hover_x + 6
        if x + box.width() > self.content_width():
            x = self._hover_x - 6 - box.width()
        box.moveTo(x, main.top() + 2)
        painter.fillRect(box, palette.color(QPalette.ColorRole.ToolTipBase))
        painter.setPen(palette.color(QPalette.ColorRole.ToolTipText))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    # -- mouse -------------------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress:
            self.pressed.emit()
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._duration <= 0:
            super().mousePressEvent(event)
            return
        position = event.position()
        if position.x() >= self.content_width():  # beside the lane height slider
            super().mousePressEvent(event)
            return
        in_overview = self.zoomed and position.y() < OVERVIEW_HEIGHT + OVERVIEW_GAP
        self._press = (position, self._view_start, in_overview)
        self._dragged = False
        if in_overview:
            self._pause_following()
            self._centre_on(self._overview_time(position.x()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        self._hover_x, self._hover_y = position.x(), position.y()
        if self._press is not None:
            pressed_at, start, in_overview = self._press
            if (position - pressed_at).manhattanLength() >= QApplication.startDragDistance():
                self._dragged = True
            if in_overview:
                self._centre_on(self._overview_time(position.x()))
            elif self._dragged and self.zoomed and self.content_width() > 0:
                self._pause_following()
                moved = (position.x() - pressed_at.x()) * self._span / self.content_width()
                self._set_view_start(start - moved)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            super().mouseReleaseEvent(event)
            return
        _pressed_at, _start, in_overview = self._press
        self._press = None
        if self._ignore_release:
            self._ignore_release = False
        elif not self._dragged and not in_overview:
            self.seek_requested.emit(self.time_at(event.position().x()))
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._ignore_release = True
            self._press = (event.position(), self._view_start, True)
            self.reset_zoom()
        else:
            super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        notches = event.angleDelta().y() / 120
        if not notches or self._duration <= 0:
            super().wheelEvent(event)
            return
        self._pause_following()
        self.zoom(ZOOM_PER_NOTCH ** (-notches), self.time_at(event.position().x()))
        event.accept()

    def leaveEvent(self, event: object) -> None:
        self._hover_x = None
        self.update()

    def menu_actions(self) -> list[QAction]:
        """The visible lanes' actions, in order; a right-click shows them above Follow playback."""
        return [action for lane in self._lanes if lane.visible for action in lane.menu_actions]

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if not self.has_visible_lanes:
            event.ignore()
            return
        menu = QMenu(self)
        actions = self.menu_actions()
        if actions:
            menu.addActions(actions)
            menu.addSeparator()
        menu.addAction(self.follow_action)
        self._show_menu(menu, event.globalPos())
        menu.deleteLater()

    def _show_menu(self, menu: QMenu, position: QPoint) -> None:
        """Show ``menu`` at ``position`` until it closes (replaced in tests)."""
        menu.exec(position)

    def _overview_time(self, x: float) -> float:
        return _time_at(x, self.content_width(), 0.0, self._duration)

    def _centre_on(self, seconds: float) -> None:
        self._set_view_start(seconds - self._span / 2)
        self.update()


def _time_at(x: float, width: float, start: float, end: float) -> float:
    if width <= 0:
        return start
    return start + min(max(x, 0.0), width) / width * (end - start)


def _x_for(seconds: float, width: float, start: float, end: float) -> float:
    if end <= start:
        return 0.0
    return (seconds - start) / (end - start) * width
