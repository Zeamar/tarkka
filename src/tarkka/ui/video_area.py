# SPDX-License-Identifier: GPL-3.0-or-later
"""Container for the backend's video widget: hint text, overlays, messages, cursor, mouse."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent, QResizeEvent
from PySide6.QtWidgets import QApplication, QLabel, QStackedLayout, QWidget

from tarkka.features.api import Corner

HINT_TEXT = "Drop a video file here\nor press Ctrl+O to open one"
#: How long an on-screen message stays by default.
MESSAGE_TIMEOUT_MS = 2000
MESSAGE_STYLE = (
    "color: white; background: rgba(0, 0, 0, 170); border-radius: 6px;"
    " padding: 6px 10px; font-size: 13pt;"
)


class MessageLabel(QLabel):
    """A short message on top of the video, like a player's on-screen display."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet(MESSAGE_STYLE)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, timeout_ms: int) -> None:
        self.setText(text)
        self.adjustSize()
        self.show()
        self.raise_()
        self._timer.start(max(1, timeout_ms))


@dataclass
class _Overlay:
    widget: QWidget
    corner: Corner
    margin: int


class VideoArea(QWidget):
    """Holds the video widget and reports mouse activity on it.

    A left click is a press and release without moving further than the
    platform's drag distance; moving further is a drag (which pans a zoomed
    picture) and is not a click. A double-click reports its first click as
    ``clicked`` and then ``double_clicked``.

    The video widget comes from the backend, so this class only relies on it
    being a ``QWidget``. Features reach this class through the
    :class:`~tarkka.features.api.VideoSurface` the window gives them: they
    receive the video widget's events, place overlay widgets in its corners
    and set its cursor.
    """

    #: The video was clicked with the left button, without dragging.
    clicked = Signal()
    double_clicked = Signal()
    mouse_moved = Signal()

    def __init__(self, video_widget: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._video = video_widget
        self._video.setMouseTracking(True)
        # Clicking the video takes keyboard focus away from input fields in
        # panels, so that single-key shortcuts (Space, S, M, ...) work again.
        self._video.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._video.installEventFilter(self)
        self._overlays: list[_Overlay] = []
        #: A widget over the whole picture area (see set_cover()).
        self._cover: QWidget | None = None
        self._cursor_hidden = False
        self._cursor_shape: Qt.CursorShape | None = None
        #: Where the left button went down, while it may still become a click.
        self._press_position: QPointF | None = None

        self._hint = QLabel(HINT_TEXT)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._hint.setStyleSheet("color: #9a9a9a; font-size: 16pt; background: transparent;")

        layout = QStackedLayout(self)
        layout.setStackingMode(QStackedLayout.StackingMode.StackAll)
        layout.addWidget(self._video)
        layout.addWidget(self._hint)
        layout.setCurrentWidget(self._hint)  # raise the hint above the video

        # Top left: the zoom overview is top right, text subtitles at the bottom.
        self._message = MessageLabel()
        self.add_overlay(self._message, Corner.TOP_LEFT)

    @property
    def video_widget(self) -> QWidget:
        return self._video

    def set_hint_visible(self, visible: bool) -> None:
        self._hint.setVisible(visible)

    @property
    def message_label(self) -> MessageLabel:
        return self._message

    def show_message(self, text: str, timeout_ms: int = MESSAGE_TIMEOUT_MS) -> None:
        """Show ``text`` on top of the video for a moment, replacing any earlier message."""
        self._message.show_message(text, timeout_ms)

    def set_cover(self, widget: QWidget | None) -> None:
        """Show ``widget`` over the whole picture area, or remove the one shown.

        For media without a moving picture, whose waveform takes the picture's
        place (ADR 0029). The video widget stays underneath with its size, so
        its render context is kept. Overlays and messages stay on top. Mouse
        movement over the cover counts as movement over the video
        (:attr:`mouse_moved`), and the cursor hides over it as well. A
        removed widget is hidden and has no parent.
        """
        layout = self.layout()
        assert isinstance(layout, QStackedLayout)
        if self._cover is not None:
            self._cover.removeEventFilter(self)
            self._cover.unsetCursor()
            self._cover.hide()
            layout.removeWidget(self._cover)
            self._cover.setParent(None)  # type: ignore[call-overload]
            layout.setCurrentWidget(self._hint)
        self._cover = widget
        if widget is not None:
            layout.addWidget(widget)
            layout.setCurrentWidget(widget)  # raises it above the video and the hint
            widget.installEventFilter(self)
            for overlay in self._overlays:
                overlay.widget.raise_()
            self._apply_cursor()

    # -- cursor ------------------------------------------------------------------

    def set_cursor_hidden(self, hidden: bool) -> None:
        """Hide the cursor (fullscreen inactivity) or show it again."""
        self._cursor_hidden = hidden
        self._apply_cursor()

    def set_cursor_shape(self, shape: Qt.CursorShape | None) -> None:
        """The cursor shown over the video while it is not hidden; None is the default."""
        self._cursor_shape = shape
        self._apply_cursor()

    def _apply_cursor(self) -> None:
        if self._cover is not None:
            if self._cursor_hidden:
                self._cover.setCursor(Qt.CursorShape.BlankCursor)
            else:
                self._cover.unsetCursor()
        if self._cursor_hidden:
            self._video.setCursor(Qt.CursorShape.BlankCursor)
        elif self._cursor_shape is not None:
            self._video.setCursor(self._cursor_shape)
        else:
            self._video.unsetCursor()

    # -- overlays ----------------------------------------------------------------

    def add_overlay(self, widget: QWidget, corner: Corner, margin: int = 12) -> None:
        """Show ``widget`` above the video in a corner; it keeps its own size."""
        widget.setParent(self)
        self._overlays.append(_Overlay(widget, corner, margin))
        widget.installEventFilter(self)
        widget.raise_()
        self._place(self._overlays[-1])

    def _place(self, overlay: _Overlay) -> None:
        widget, margin = overlay.widget, overlay.margin
        left = overlay.corner in (Corner.TOP_LEFT, Corner.BOTTOM_LEFT)
        top = overlay.corner in (Corner.TOP_LEFT, Corner.TOP_RIGHT)
        x = margin if left else self.width() - widget.width() - margin
        y = margin if top else self.height() - widget.height() - margin
        widget.move(x, y)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        for overlay in self._overlays:
            self._place(overlay)

    # -- events --------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._video:
            kind = event.type()
            if kind == QEvent.Type.MouseButtonDblClick:
                assert isinstance(event, QMouseEvent)
                if event.button() == Qt.MouseButton.LeftButton:
                    # Its second press is no click of its own.
                    self._press_position = None
                    self.double_clicked.emit()
                    return True
            elif kind == QEvent.Type.MouseButtonPress:
                assert isinstance(event, QMouseEvent)
                if event.button() == Qt.MouseButton.LeftButton:
                    self._press_position = event.position()
            elif kind == QEvent.Type.MouseButtonRelease:
                assert isinstance(event, QMouseEvent)
                if event.button() == Qt.MouseButton.LeftButton and self._press_position is not None:
                    self._press_position = None
                    self.clicked.emit()
            elif kind == QEvent.Type.MouseMove:
                assert isinstance(event, QMouseEvent)
                if self._press_position is not None:
                    moved = (event.position() - self._press_position).manhattanLength()
                    if moved >= QApplication.startDragDistance():
                        self._press_position = None  # a drag, not a click
                self.mouse_moved.emit()
        elif watched is self._cover:
            if event.type() == QEvent.Type.MouseMove:
                self.mouse_moved.emit()
        elif event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            for overlay in self._overlays:
                if overlay.widget is watched:
                    self._place(overlay)
        return super().eventFilter(watched, event)
