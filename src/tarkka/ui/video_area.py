# SPDX-License-Identifier: GPL-3.0-or-later
"""Container for the backend's video widget, with a hint shown when nothing is loaded."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QLabel, QStackedLayout, QWidget

HINT_TEXT = "Drop a video file here\nor press Ctrl+O to open one"


class VideoArea(QWidget):
    """Holds the video widget and reports mouse activity on it.

    The video widget comes from the backend, so this class only relies on it
    being a ``QWidget``.
    """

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

        self._hint = QLabel(HINT_TEXT)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._hint.setStyleSheet("color: #9a9a9a; font-size: 16pt; background: transparent;")

        layout = QStackedLayout(self)
        layout.setStackingMode(QStackedLayout.StackingMode.StackAll)
        layout.addWidget(self._video)
        layout.addWidget(self._hint)
        layout.setCurrentWidget(self._hint)  # raise the hint above the video

    @property
    def video_widget(self) -> QWidget:
        return self._video

    def set_hint_visible(self, visible: bool) -> None:
        self._hint.setVisible(visible)

    def set_cursor_hidden(self, hidden: bool) -> None:
        if hidden:
            self._video.setCursor(Qt.CursorShape.BlankCursor)
        else:
            self._video.unsetCursor()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._video:
            if event.type() == QEvent.Type.MouseButtonDblClick:
                assert isinstance(event, QMouseEvent)
                if event.button() == Qt.MouseButton.LeftButton:
                    self.double_clicked.emit()
                    return True
            elif event.type() == QEvent.Type.MouseMove:
                self.mouse_moved.emit()
        return super().eventFilter(watched, event)
