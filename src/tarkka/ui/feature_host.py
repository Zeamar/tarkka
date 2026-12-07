# SPDX-License-Identifier: GPL-3.0-or-later
"""The main window's implementation of :class:`~tarkka.features.api.FeatureContext`."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QSize, Qt
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import QDockWidget, QWidget

from tarkka.core.player import Player
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.api import (
    Corner,
    Feature,
    FeatureContext,
    FeatureSettings,
    LanePainter,
    PanelArea,
    TimelineLane,
    VideoSurface,
)

if TYPE_CHECKING:
    from tarkka.ui.main_window import MainWindow
    from tarkka.ui.video_area import VideoArea


class WindowVideoSurface(VideoSurface):
    """The window's video area as features see it."""

    def __init__(self, area: VideoArea) -> None:
        self._area = area

    def size(self) -> QSize:
        return self._area.video_widget.size()

    def device_pixel_ratio(self) -> float:
        return self._area.video_widget.devicePixelRatioF()

    def install_event_filter(self, event_filter: QObject) -> None:
        self._area.video_widget.installEventFilter(event_filter)

    def add_overlay(self, widget: QWidget, corner: Corner, *, margin: int = 12) -> None:
        self._area.add_overlay(widget, corner, margin)

    def set_cursor(self, shape: Qt.CursorShape | None) -> None:
        self._area.set_cursor_shape(shape)


class WindowFeatureContext(FeatureContext):
    """Gives one feature access to the window, namespaced by the feature's id."""

    def __init__(self, window: MainWindow, feature: Feature) -> None:
        self._window = window
        self._feature_id = feature.id
        self._settings = FeatureSettings(window.settings, feature.id)
        self._video = WindowVideoSurface(window.video_area)

    @property
    def player(self) -> Player:
        return self._window.player

    @property
    def subtitles(self) -> SubtitleStore:
        return self._window.subtitles

    @property
    def settings(self) -> FeatureSettings:
        return self._settings

    @property
    def parent_widget(self) -> QWidget:
        return self._window

    @property
    def video(self) -> VideoSurface:
        return self._video

    def add_action(
        self,
        text: str,
        callback: Callable[[], object],
        *,
        menu: str,
        shortcuts: Sequence[str] = (),
        checkable: bool = False,
    ) -> QAction:
        return self._window.add_menu_action(
            menu, text, list(shortcuts), callback, checkable=checkable, section=self._feature_id
        )

    def add_panel(
        self,
        panel_id: str,
        widget: QWidget,
        title: str,
        area: PanelArea = PanelArea.RIGHT,
        *,
        shortcut: str = "",
        tabbed: bool = False,
    ) -> QDockWidget:
        return self._window.add_panel(
            f"{self._feature_id}.{panel_id}", widget, title, area, shortcut=shortcut, tabbed=tabbed
        )

    def set_seekbar_markers(
        self,
        times: Iterable[float],
        *,
        group: str = "",
        color: QColor | None = None,
        labels: Sequence[str] | None = None,
    ) -> None:
        source, times = f"{self._feature_id}:{group}", list(times)
        self._window.controls.set_markers(
            source, times, color, list(labels) if labels is not None else None
        )
        self._window.timeline.set_markers(source, times, color)

    def set_seekbar_range(
        self,
        start: float | None,
        end: float | None,
        *,
        group: str = "",
        color: QColor | None = None,
    ) -> None:
        source = f"{self._feature_id}:{group}"
        self._window.controls.set_range(source, start, end, color)
        self._window.timeline.set_range(source, start, end, color)

    def add_timeline_lane(self, paint: LanePainter) -> TimelineLane:
        return self._window.timeline.add_lane(paint)

    def add_control_bar_widget(self, widget: QWidget) -> None:
        self._window.controls.add_feature_widget(widget)

    def show_message(self, text: str, *, timeout_ms: int = 2000) -> None:
        self._window.video_area.show_message(text, timeout_ms)
