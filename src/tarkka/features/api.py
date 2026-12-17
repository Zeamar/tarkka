# SPDX-License-Identifier: GPL-3.0-or-later
"""The interface between Tarkka and its feature modules.

Everything beyond basic playback is a :class:`Feature`. Built-in features use
exactly this interface, the same that third-party plugins would use, so the
interface is exercised by real features from the start.

A feature gets a :class:`FeatureContext` when it is activated. Through it the
feature controls playback, reads subtitles, stores settings, adds menu
actions with keyboard shortcuts, adds panels (dock widgets), marks times and
ranges on the seek bar, draws lanes on the timeline strip (see
:class:`TimelineLane`), shows short messages on the video, puts small
indicators on the control bar, and works on the video area (mouse input,
overlays, cursor; see :class:`VideoSurface`). A
feature should not reach into the main window or other features by any other
route.
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Any, ClassVar

from PySide6.QtCore import QObject, QSettings, QSize, Qt

if TYPE_CHECKING:
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QAction, QColor, QPainter
    from PySide6.QtWidgets import QDockWidget, QWidget

    from tarkka.core.player import Player
    from tarkka.core.subtitles.store import SubtitleStore


class PanelArea(enum.Enum):
    """Where a panel is docked by default. The user can move it later."""

    RIGHT = "right"
    BOTTOM = "bottom"
    LEFT = "left"


class Corner(enum.Enum):
    """A corner of the video area, for overlays."""

    TOP_LEFT = "top-left"
    TOP_RIGHT = "top-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_RIGHT = "bottom-right"


class VideoSurface(ABC):
    """The area the video is drawn in, for features that work on the picture.

    Positions and sizes are Qt logical pixels with (0, 0) at the top-left
    corner. Multiply by :meth:`device_pixel_ratio` to get output pixels, the
    unit of :mod:`tarkka.core.view` and :meth:`Player.set_video_view`.
    """

    @abstractmethod
    def size(self) -> QSize:
        """Current size of the video area."""

    @abstractmethod
    def device_pixel_ratio(self) -> float:
        """Output (physical) pixels per logical pixel."""

    @abstractmethod
    def install_event_filter(self, event_filter: QObject) -> None:
        """Receive the video area's events through ``event_filter.eventFilter()``.

        These include mouse presses, moves and releases, double-clicks, wheel
        events and resizes; positions are relative to the video area. Return
        True from ``eventFilter`` to consume an event. Filters installed later
        see events first.
        """

    @abstractmethod
    def add_overlay(self, widget: QWidget, corner: Corner, *, margin: int = 12) -> None:
        """Show ``widget`` on top of the video, ``margin`` pixels from a corner.

        The widget keeps its own size and visibility and is moved back into
        its corner whenever it or the video area is resized. Mouse events on
        the widget go to the widget, not to the video.
        """

    @abstractmethod
    def set_cursor(self, shape: Qt.CursorShape | None) -> None:
        """Mouse cursor over the video; None restores the default.

        While the controls are hidden in fullscreen, the cursor stays hidden
        and this shape is used again once it reappears.
        """


#: Draws a timeline lane: ``paint(painter, rect, start, end)`` with the times
#: in seconds on the player's timeline.
LanePainter = Callable[["QPainter", "QRectF", float, float], None]


class TimelineLane(ABC):
    """A lane of the timeline strip, from :meth:`FeatureContext.add_timeline_lane` (ADR 0029)."""

    @abstractmethod
    def set_visible(self, visible: bool) -> None:
        """Show or hide the lane. The strip is shown while media is open and a lane is visible."""

    @abstractmethod
    def update(self) -> None:
        """Draw the lane again, because its content changed."""

    @abstractmethod
    def set_menu_actions(self, actions: Sequence[QAction]) -> None:
        """The actions a right-click on the strip shows while the lane is visible.

        Use it for choices about the lane's own drawing; commands that work
        without the strip belong in a menu (:meth:`FeatureContext.add_action`).
        """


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

    @property
    @abstractmethod
    def video(self) -> VideoSurface:
        """The video area: mouse input, overlays and cursor."""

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
        tabbed: bool = False,
    ) -> QDockWidget:
        """Add a dockable panel. Its layout is remembered; fullscreen hides it.

        A "show/hide" entry is added to the View menu, with ``shortcut`` if given.
        With ``tabbed`` the panel starts as a tab behind the first panel already
        docked in ``area`` (if any) instead of taking space of its own.
        """

    @abstractmethod
    def set_seekbar_markers(
        self,
        times: Iterable[float],
        *,
        group: str = "",
        color: QColor | None = None,
        labels: Sequence[str] | None = None,
    ) -> None:
        """Mark these times (seconds) on the seek bar, replacing this feature's earlier marks.

        A feature can keep several independent sets of marks with ``group``.
        ``color`` replaces the default orange. ``labels``, one per time, are
        shown under the time when the mouse is over a mark (bookmark notes,
        for example).
        """

    @abstractmethod
    def set_seekbar_range(
        self,
        start: float | None,
        end: float | None,
        *,
        group: str = "",
        color: QColor | None = None,
    ) -> None:
        """Shade the seek bar from ``start`` to ``end`` (seconds); None clears it.

        Each ``group`` has one range, replacing its earlier one.
        """

    @abstractmethod
    def add_timeline_lane(self, paint: LanePainter) -> TimelineLane:
        """Add a lane to the timeline strip between the picture and the control bar.

        ``paint(painter, rect, start, end)`` draws the lane's content for the
        times ``start`` to ``end`` (seconds on the player's timeline) into
        ``rect``. The strip draws the playhead, the seek bar's marks and
        ranges over it, and handles seeking and zoom. ``paint`` is called for
        the zoomed view and, while zoomed, for the strip's overview of the
        whole file. The lane starts hidden.

        When the media has no moving picture (an audio file, perhaps with
        cover art), the strip fills the picture area instead.
        """

    @abstractmethod
    def add_control_bar_widget(self, widget: QWidget) -> None:
        """Show a small widget on the control bar, to the right of the volume slider.

        For indicators such as a level meter. The widget keeps its size hint
        and is set not to take keyboard focus. It is visible whenever the
        controls are, also in fullscreen. Draw any text in the widget itself:
        tooltips over the control bar cover the cursor near the screen's
        bottom edge.
        """

    @abstractmethod
    def show_message(self, text: str, *, timeout_ms: int = 2000) -> None:
        """Show a short message on top of the video for a moment.

        Messages from all features share one place; a new one replaces the
        previous one. Also visible in fullscreen.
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
