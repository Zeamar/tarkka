# SPDX-License-Identifier: GPL-3.0-or-later
"""The main window's implementation of :class:`~tarkka.features.api.FeatureContext`."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDockWidget, QWidget

from tarkka.core.player import Player
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.api import Feature, FeatureContext, FeatureSettings, PanelArea

if TYPE_CHECKING:
    from tarkka.ui.main_window import MainWindow


class WindowFeatureContext(FeatureContext):
    """Gives one feature access to the window, namespaced by the feature's id."""

    def __init__(self, window: MainWindow, feature: Feature) -> None:
        self._window = window
        self._feature_id = feature.id
        self._settings = FeatureSettings(window.settings, feature.id)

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
    ) -> QDockWidget:
        return self._window.add_panel(
            f"{self._feature_id}.{panel_id}", widget, title, area, shortcut=shortcut
        )

    def set_seekbar_markers(self, times: Iterable[float], *, group: str = "") -> None:
        self._window.controls.set_markers(f"{self._feature_id}:{group}", list(times))
