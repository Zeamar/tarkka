# SPDX-License-Identifier: GPL-3.0-or-later
"""The interface between Tarkka and its feature modules.

Everything beyond basic playback is a :class:`Feature`. Built-in features use
exactly this interface, the same that third-party plugins would use, so the
interface is exercised by real features from the start.

A feature gets a :class:`FeatureContext` when it is activated. Through it the
feature controls playback, reads subtitles, stores settings, adds menu
actions with keyboard shortcuts, adds panels (dock widgets) and marks times on
the seek bar. A feature should not reach into the main window or other
features by any other route.
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Any, ClassVar

from PySide6.QtCore import QSettings

if TYPE_CHECKING:
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QDockWidget, QWidget

    from tarkka.core.player import Player
    from tarkka.core.subtitles.store import SubtitleStore


class PanelArea(enum.Enum):
    """Where a panel is docked by default. The user can move it later."""

    RIGHT = "right"
    BOTTOM = "bottom"
    LEFT = "left"


class FeatureSettings:
    """Persistent settings of one feature, kept under ``features/<id>/``."""

    def __init__(self, settings: QSettings, feature_id: str) -> None:
        self._settings = settings
        self._prefix = f"features/{feature_id}/"

    def value(self, key: str, default: Any = None, value_type: type | None = None) -> Any:
        """A stored value, or ``default``. ``value_type`` converts it (bool, int, float, str)."""
        full_key = self._prefix + key
        if not self._settings.contains(full_key):
            return default
        if value_type is None:
            return self._settings.value(full_key, default)
        try:
            return self._settings.value(full_key, default, type=value_type)
        except (TypeError, ValueError):
            return default

    def set_value(self, key: str, value: Any) -> None:
        self._settings.setValue(self._prefix + key, value)


class FeatureContext(ABC):
    """What a feature can use. Implemented by the main window."""

    @property
    @abstractmethod
    def player(self) -> Player:
        """Playback control and events."""

    @property
    @abstractmethod
    def subtitles(self) -> SubtitleStore:
        """All subtitle tracks of the current media, with their text."""

    @property
    @abstractmethod
    def settings(self) -> FeatureSettings:
        """This feature's persistent settings."""

    @property
    @abstractmethod
    def parent_widget(self) -> QWidget:
        """Parent for dialogs and message boxes."""

    @abstractmethod
    def add_action(
        self,
        text: str,
        callback: Callable[[], object],
        *,
        menu: str,
        shortcuts: Sequence[str] = (),
        checkable: bool = False,
    ) -> QAction:
        """Add a command to a top-level menu (created if needed) with optional shortcuts.

        ``menu`` is the menu's title without the ``&`` mnemonic, for example
        ``"Subtitles"`` or ``"View"``. The shortcuts work in the whole window,
        also while the menu bar is hidden in fullscreen.
        """

    @abstractmethod
    def add_panel(
        self,
        panel_id: str,
        widget: QWidget,
        title: str,
        area: PanelArea = PanelArea.RIGHT,
        *,
        shortcut: str = "",
    ) -> QDockWidget:
        """Add a dockable panel. Its layout is remembered; fullscreen hides it.

        A "show/hide" entry is added to the View menu, with ``shortcut`` if given.
        """

    @abstractmethod
    def set_seekbar_markers(self, times: Iterable[float], *, group: str = "") -> None:
        """Mark these times (seconds) on the seek bar, replacing this feature's earlier marks.

        A feature can keep several independent sets of marks with ``group``.
        """


class Feature(ABC):
    """A feature module.

    Subclasses set :attr:`id` (stable, used for settings and saved layout)
    and :attr:`title`. :meth:`activate` is called once after the main window
    has been built, :meth:`deactivate` when the window closes, before the
    player shuts down.
    """

    id: ClassVar[str]
    title: ClassVar[str]

    @abstractmethod
    def activate(self, context: FeatureContext) -> None: ...

    def deactivate(self) -> None:  # noqa: B027 - optional hook
        """Stop timers and release resources. Widgets are deleted by the window."""
