# SPDX-License-Identifier: GPL-3.0-or-later
"""Main window: video, transport controls, menus, shortcuts, drag and drop, fullscreen."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TypeVar

from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QMimeData,
    QPoint,
    QSettings,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QKeySequence,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QDialog,
    QDockWidget,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from tarkka import __version__
from tarkka.core.media import (
    file_dialog_filter,
    is_subtitle_file,
    split_media_and_subtitles,
    subtitle_dialog_filter,
)
from tarkka.core.player import Player, SubtitleTrackInfo
from tarkka.core.speed import NORMAL_SPEED, faster, format_speed, slower
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.api import Feature, PanelArea
from tarkka.ui.control_bar import ControlBar
from tarkka.ui.feature_host import WindowFeatureContext
from tarkka.ui.shortcuts_window import ShortcutGroup, ShortcutsWindow, shortcut_groups
from tarkka.ui.system_info_window import SystemInfoWindow
from tarkka.ui.timeline_strip import MIN_STRIP_HEIGHT, STRIP_HEIGHT, TimelineStrip
from tarkka.ui.video_area import VideoArea

log = logging.getLogger(__name__)

_W = TypeVar("_W", bound=QWidget)

APP_NAME = "Tarkka"

SEEK_SMALL = 1.0
SEEK_MEDIUM = 5.0
SEEK_LARGE = 30.0
VOLUME_STEP = 5.0
DEFAULT_VOLUME = 80
CONTROLS_HIDE_DELAY_MS = 2500
DEFAULT_SIZE = (1280, 760)
DEFAULT_PANEL_WIDTH = 380
DEFAULT_PANEL_HEIGHT = 240

KEY_GEOMETRY = "window/geometry"
KEY_WINDOW_STATE = "window/state"
KEY_VOLUME = "audio/volume"
KEY_MUTED = "audio/muted"
KEY_LAST_DIR = "files/last_directory"
KEY_DIALOG_STATE = "files/dialog_state"
KEY_DIALOG_GEOMETRY = "files/dialog_geometry"
KEY_RESIZE_TO_VIDEO = "window/resize_to_video"
KEY_CLICK_TO_PAUSE = "video/click_to_pause"
#: Object names of the panels that the saved dock layout (KEY_WINDOW_STATE) knows.
KEY_PANELS = "window/panels"
#: The timeline strip's height under videos, and its lanes' height in percent
#: when it fills the picture area (ADR 0029).
KEY_TIMELINE_HEIGHT = "timeline/height"
KEY_LANE_HEIGHT = "timeline/lane_height"
#: Whether a zoomed timeline strip follows playback (ADR 0029).
KEY_TIMELINE_FOLLOW = "timeline/follow"
#: The picture keeps at least this height when the strip under it is dragged up.
MIN_VIDEO_HEIGHT = 80


def local_paths(mime: QMimeData) -> list[Path]:
    """Local file paths carried by drag-and-drop data, in order."""
    if not mime.hasUrls():
        return []
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]


def onscreen_track_label(info: SubtitleTrackInfo) -> str:
    """Menu text for a subtitle track the engine can show."""
    name = info.title or (info.path.name if info.path is not None else "") or f"Track {info.id}"
    if info.language and info.language.lower() not in name.lower():
        name = f"{name} ({info.language})"
    notes = [note for flag, note in ((info.forced, "forced"), (info.image_based, "image")) if flag]
    if notes:
        name = f"{name} [{', '.join(notes)}]"
    return name.replace("&", "&&")  # a single & would mark a mnemonic


def sidebar_urls(extra_dir: str) -> list[QUrl]:
    """Places for the file dialog's sidebar: the computer, common folders and ``extra_dir``."""
    locations = (
        QStandardPaths.StandardLocation.HomeLocation,
        QStandardPaths.StandardLocation.MoviesLocation,
        QStandardPaths.StandardLocation.DownloadLocation,
        QStandardPaths.StandardLocation.DesktopLocation,
    )
    candidates = [QStandardPaths.writableLocation(location) for location in locations]
    candidates.append(extra_dir)
    urls = [QUrl("file:")]  # "Computer": file systems and drives
    seen: set[str] = set()
    for candidate in candidates:
        if candidate and candidate not in seen and Path(candidate).is_dir():
            seen.add(candidate)
            urls.append(QUrl.fromLocalFile(candidate))
    return urls


class _PanelDock(QDockWidget):
    """A panel's dock widget that says when the panel is opened or closed.

    ``open_changed`` follows ``not isHidden()``: it is sent for every
    ``show()``, ``hide()``, ``close()`` and ``restoreState()``, also before
    the window is first shown. The dock's ``toggleViewAction()`` cannot
    stand in for it: it follows whether the dock is on screen, so it starts
    unchecked and never changes for a panel that the saved layout closes
    before the window first appears.
    """

    open_changed = Signal(bool)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent):
            self.open_changed.emit(not self.isHidden())
        return super().event(event)


class MainWindow(QMainWindow):
    """The main window.

    ``subtitles`` is the subtitle store shared with the features; without one
    the window creates a store that does not cache. ``features`` are activated
    once the window is built.
    """

    def __init__(
        self,
        player: Player,
        settings: QSettings | None = None,
        *,
        subtitles: SubtitleStore | None = None,
        features: Iterable[Feature] = (),
        system_report: Callable[[], str] | None = None,
        log_folder: Path | None = None,
    ) -> None:
        super().__init__()
        self._player = player
        #: Returns the ``--system-info`` report for Help → System information
        #: (no such menu item without it). Called in a worker thread.
        self._system_report = system_report
        #: Opened by Open log folder in Help → System information.
        self._log_folder = log_folder
        self._settings = settings if settings is not None else QSettings()
        self._subtitles = subtitles if subtitles is not None else SubtitleStore(player, parent=self)
        self._pending_subtitles: list[Path] = []
        self._was_maximized = False
        self._normal_geometry: QByteArray | None = None
        self._last_cursor_pos = QPoint()
        self._menus: dict[str, QMenu] = {}
        self._menu_sections: dict[str, str] = {}
        self._docks: list[QDockWidget] = []
        #: Panels added as tabs, and the panel each one is a tab of by default.
        self._tab_partners: dict[QDockWidget, QDockWidget] = {}
        #: Each panel's action in the View menu (see toggle_panel()).
        self._panel_actions: dict[QDockWidget, QAction] = {}
        self._docks_hidden_for_fullscreen: list[QDockWidget] | None = None
        self._state_before_fullscreen: QByteArray | None = None
        self._layout_restored = False
        self._default_layout_applied = False
        self._subtitle_track_actions: list[QAction] = []
        self._features: list[Feature] = []
        #: Whether the player was paused before the last click on the video
        #: played or paused it; None when that click did not.
        self._paused_before_click: bool | None = None
        self._resize_to_video_pending = False
        #: Windows the window keeps one of (see _single_window()), by class.
        self._single_windows: dict[type[QWidget], QWidget] = {}

        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.resize(*DEFAULT_SIZE)

        self._video_area = VideoArea(player.create_video_widget())
        self._controls = ControlBar()
        # Under the picture, its height dragged with a splitter, or over the
        # picture for media without a moving picture (ADR 0029); hidden while
        # no lane is shown.
        self._timeline = TimelineStrip()
        self._timeline.hide()
        self._timeline_covers = False
        self._timeline_under = False
        self._controls_hidden = False
        self._splitter = QSplitter(Qt.Orientation.Vertical)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.addWidget(self._video_area)
        self._splitter.addWidget(self._timeline)
        self._splitter.setStretchFactor(0, 1)
        self._splitter.setStretchFactor(1, 0)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._splitter, 1)
        layout.addWidget(self._controls)
        self.setCentralWidget(central)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(CONTROLS_HIDE_DELAY_MS)
        self._hide_timer.timeout.connect(self._on_hide_timeout)

        self._create_actions()
        self._connect_signals()
        self._activate_features(features)
        self._restore_settings()

    # -- public API ----------------------------------------------------------

    @property
    def controls(self) -> ControlBar:
        return self._controls

    @property
    def player(self) -> Player:
        return self._player

    @property
    def settings(self) -> QSettings:
        return self._settings

    @property
    def subtitles(self) -> SubtitleStore:
        return self._subtitles

    @property
    def features(self) -> list[Feature]:
        return list(self._features)

    @property
    def panels(self) -> list[QDockWidget]:
        return list(self._docks)

    def panel_action(self, dock: QDockWidget) -> QAction:
        """The View menu action that shows, brings forward or closes ``dock``."""
        return self._panel_actions[dock]

    @property
    def video_area(self) -> VideoArea:
        return self._video_area

    @property
    def timeline(self) -> TimelineStrip:
        return self._timeline

    def open_path(self, path: Path) -> None:
        """Open a media file, or add a subtitle file to the current media."""
        if not path.is_file():
            QMessageBox.warning(self, APP_NAME, f"File not found:\n{path}")
            return
        if is_subtitle_file(path):
            if self._player.has_media:
                self._player.add_subtitle_file(path)
            else:
                QMessageBox.information(
                    self, APP_NAME, "Open a video first, then add subtitle files to it."
                )
            return
        self._settings.setValue(KEY_LAST_DIR, str(path.parent))
        self._resize_to_video_pending = self._resize_to_video_action.isChecked()
        self._close_action.setEnabled(True)
        # Slow motion or fast playback is for the video at hand.
        self._player.set_speed(NORMAL_SPEED)
        self._player.load(path)

    def close_media(self) -> None:
        """Close the current file (File → Close): the window shows no file, as after start-up."""
        self._player.unload()

    def open_paths(self, paths: list[Path]) -> None:
        """Open dropped files: the first media file, plus any subtitle files."""
        media, subtitles = split_media_and_subtitles(paths)
        if media is None:
            for subtitle in subtitles:
                self.open_path(subtitle)
            return
        # Subtitles can only be added once the media has finished loading.
        self._pending_subtitles = subtitles
        self.open_path(media)

    def shortcut_groups(self) -> list[ShortcutGroup]:
        """The shortcuts of the menu bar's menus, in menu order, then the window's other keys."""
        menus = [action.menu() for action in self.menuBar().actions()]
        return shortcut_groups([m for m in menus if isinstance(m, QMenu)], self.actions())

    def show_shortcuts(self) -> ShortcutsWindow:
        """Help → Keyboard shortcuts: the list, read from the actions each time it is shown."""
        window = self._single_window(ShortcutsWindow)
        window.show_groups(self.shortcut_groups())
        window.show()
        window.raise_()
        return window

    def show_system_info(self) -> SystemInfoWindow:
        """Help → System information: the ``--system-info`` report, collected when first shown."""
        assert self._system_report is not None
        report, folder = self._system_report, self._log_folder
        window = self._single_window(
            SystemInfoWindow, lambda: SystemInfoWindow(report, self, log_folder=folder)
        )
        window.collect()
        window.show()
        window.raise_()
        return window

    def set_speed(self, speed: float) -> None:
        """Change the playback speed at the user's request and say so on screen."""
        if not self._player.has_media:
            return
        self._player.set_speed(speed)
        self._video_area.show_message(f"Speed {format_speed(speed)}")

    def _on_video_clicked(self) -> None:
        self._paused_before_click = None
        if not self._click_to_pause_action.isChecked() or not self._player.has_media:
            return
        self._paused_before_click = self._player.paused
        self._player.toggle_pause()

    def _on_video_double_clicked(self) -> None:
        # Its first click has already played or paused: undo that, so that a
        # double-click only toggles fullscreen.
        paused, self._paused_before_click = self._paused_before_click, None
        if paused is True:
            self._player.pause()
        elif paused is False:
            self._player.play()
        self.toggle_fullscreen()

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.exit_fullscreen()
        else:
            self.enter_fullscreen()

    def enter_fullscreen(self) -> None:
        if self.isFullScreen():
            return
        self._was_maximized = self.isMaximized()
        self._normal_geometry = self.saveGeometry()
        self.showFullScreen()

    def exit_fullscreen(self) -> None:
        if not self.isFullScreen():
            return
        if self._was_maximized:
            self.showMaximized()
        else:
            self.showNormal()

    # -- extension points used by features (see feature_host.py) -------------

    def menu(self, title: str) -> QMenu:
        """The top-level menu with this title (without ``&``), created before Help if needed."""
        key = title.replace("&", "").casefold()
        existing = self._menus.get(key)
        if existing is not None:
            return existing
        menu = QMenu(title, self)
        help_menu = self._menus.get("help")
        if help_menu is not None:
            self.menuBar().insertMenu(help_menu.menuAction(), menu)
        else:
            self.menuBar().addMenu(menu)
        self._menus[key] = menu
        return menu

    def add_menu_action(
        self,
        menu_title: str,
        text: str,
        shortcuts: list[str],
        callback: Callable[[], object],
        *,
        checkable: bool = False,
        section: str = "",
    ) -> QAction:
        """Add an action to a menu; actions of different sections are separated."""
        menu = self.menu(menu_title)
        key = menu_title.replace("&", "").casefold()
        if menu.actions() and self._menu_sections.get(key) != section:
            menu.addSeparator()
        self._menu_sections[key] = section
        action = self._add_action(menu, text, shortcuts, callback)
        action.setCheckable(checkable)
        return action

    def add_panel(
        self,
        name: str,
        widget: QWidget,
        title: str,
        area: PanelArea = PanelArea.RIGHT,
        *,
        shortcut: str = "",
        tabbed: bool = False,
    ) -> QDockWidget:
        """Add a dock widget. ``name`` identifies it in the saved layout.

        With ``tabbed`` it becomes a tab behind the first dock in the same area.
        """
        dock = _PanelDock(title, self)
        dock.setObjectName(f"panel:{name}")
        dock.setWidget(widget)
        dock_area = {
            PanelArea.RIGHT: Qt.DockWidgetArea.RightDockWidgetArea,
            PanelArea.BOTTOM: Qt.DockWidgetArea.BottomDockWidgetArea,
            PanelArea.LEFT: Qt.DockWidgetArea.LeftDockWidgetArea,
        }[area]
        self.addDockWidget(dock_area, dock)
        if tabbed:
            first = next((d for d in self._docks if self.dockWidgetArea(d) == dock_area), None)
            if first is not None:
                self._tab_partners[dock] = first
                self._tabify(first, dock)
        # Not the dock's own toggleViewAction(): it only shows or hides the
        # dock, so a panel shown again could open behind another tab.
        toggle = QAction(f"{title} panel", self)
        toggle.setCheckable(True)
        toggle.setChecked(not dock.isHidden())
        if shortcut:
            toggle.setShortcut(QKeySequence(shortcut))
        toggle.triggered.connect(lambda _checked=False, dock=dock: self.toggle_panel(dock))
        # Also closed with the dock's own button, shown by a feature, or
        # closed by the saved layout before the window is shown.
        dock.open_changed.connect(toggle.setChecked)
        self._panel_actions[dock] = toggle
        view = self.menu("View")
        if self._menu_sections.get("view") != "panels":
            view.addSeparator()
            self._menu_sections["view"] = "panels"
        view.addAction(toggle)
        self.addAction(toggle)  # shortcut also works while the menu bar is hidden
        self._docks.append(dock)
        return dock

    def toggle_panel(self, dock: QDockWidget) -> None:
        """Show a panel in front of its tabs, bring it forward, or close it.

        A panel behind another tab is open but cannot be seen; its key brings
        it to the front first and closes it on the next press. A closed tab
        hands the front to the panel it is a tab of by default (Bookmarks and
        Audio to the Transcript), not to whichever tab Qt picks.
        """
        if dock.isHidden():
            dock.show()
            dock.raise_()
        elif self._is_behind_another_tab(dock):
            dock.raise_()
        else:
            partner = self._tab_partners.get(dock)
            if partner not in self.tabifiedDockWidgets(dock):
                partner = None  # moved away by the user, or no partner
            dock.close()
            if partner is not None:
                partner.raise_()
        self._panel_actions[dock].setChecked(not dock.isHidden())

    def _is_behind_another_tab(self, dock: QDockWidget) -> bool:
        return bool(self.tabifiedDockWidgets(dock)) and dock.visibleRegion().isEmpty()

    def _tabify(self, first: QDockWidget, dock: QDockWidget) -> None:
        self.tabifyDockWidget(first, dock)
        first.raise_()  # the earlier panel stays in front

    # -- setup ---------------------------------------------------------------

    def _create_actions(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&File")
        self._menus["file"] = file_menu
        self._add_action(file_menu, "&Open…", [QKeySequence.StandardKey.Open], self._open_dialog)
        # Ctrl+W written out: the platform's standard Close key is Ctrl+F4 alone
        # on some desktops.
        self._close_action = self._add_action(file_menu, "&Close", ["Ctrl+W"], self.close_media)
        self._close_action.setEnabled(False)
        file_menu.addSeparator()
        # Ctrl+Q written out: Qt defines no standard Quit key on Windows.
        self._add_action(file_menu, "&Quit", ["Ctrl+Q"], self.close)

        playback = menu_bar.addMenu("&Playback")
        self._menus["playback"] = playback
        self._add_action(playback, "&Play / Pause", ["Space"], self._player.toggle_pause)
        self._click_to_pause_action = self._add_action(
            playback, "Play / pause with a &click on the video", [], lambda: None
        )
        self._click_to_pause_action.setCheckable(True)
        self._click_to_pause_action.setChecked(True)
        self._click_to_pause_action.setToolTip(
            "A click on the video plays or pauses. Dragging still pans a zoomed picture, "
            "and a double-click toggles fullscreen."
        )
        self._add_action(playback, "&Stop", ["S"], self._player.stop)
        playback.addSeparator()
        for label, keys, step in (
            ("Forward 5 s", ["Right"], SEEK_MEDIUM),
            ("Back 5 s", ["Left"], -SEEK_MEDIUM),
            ("Forward 1 s", ["Shift+Right"], SEEK_SMALL),
            ("Back 1 s", ["Shift+Left"], -SEEK_SMALL),
            ("Forward 30 s", ["Ctrl+Right"], SEEK_LARGE),
            ("Back 30 s", ["Ctrl+Left"], -SEEK_LARGE),
        ):
            self._add_action(playback, label, keys, lambda s=step: self._player.seek_relative(s))
        playback.addSeparator()
        self._add_action(playback, "Next &frame", ["."], lambda: self._player.step_frame(True))
        self._add_action(playback, "Pre&vious frame", [","], lambda: self._player.step_frame(False))
        playback.addSeparator()
        self._add_action(
            playback, "F&aster", ["C"], lambda: self.set_speed(faster(self._player.speed))
        )
        self._add_action(
            playback, "Slo&wer", ["X"], lambda: self.set_speed(slower(self._player.speed))
        )
        self._add_action(
            playback, "&Normal speed", ["Z", "Backspace"], lambda: self.set_speed(NORMAL_SPEED)
        )

        audio = menu_bar.addMenu("&Audio")
        self._menus["audio"] = audio
        self._add_action(audio, "Volume &up", ["Up"], lambda: self._change_volume(VOLUME_STEP))
        self._add_action(audio, "Volume &down", ["Down"], lambda: self._change_volume(-VOLUME_STEP))
        self._add_action(
            audio, "&Mute", ["M"], lambda: self._player.set_muted(not self._player.muted)
        )

        subtitles = menu_bar.addMenu("&Subtitles")
        self._menus["subtitles"] = subtitles
        self._subtitle_tracks_group = QActionGroup(self)
        self._subtitle_tracks_group.setExclusive(True)
        self._subtitle_tracks_group.triggered.connect(
            lambda action: self._player.select_subtitle_track(action.data())
        )
        self._subtitles_off_action = self._track_action("Off", None)
        self._subtitles_end = QAction(self)
        self._subtitles_end.setSeparator(True)
        self._add_subtitle_file_action = QAction("Add subtitle &file…", self)
        self._add_subtitle_file_action.triggered.connect(
            lambda _checked=False: self._open_dialog(subtitles_only=True)
        )
        # The same track actions appear in the menu bar and behind the
        # control bar's subtitles button (the menu bar is hidden in fullscreen).
        self._onscreen_menu = QMenu("Subtitles on screen", self)
        for menu in (subtitles, self._onscreen_menu):
            menu.addAction(self._subtitles_off_action)
            menu.addAction(self._subtitles_end)
            menu.addAction(self._add_subtitle_file_action)
        self._menu_sections["subtitles"] = "tracks"
        self._controls.set_subtitle_menu(self._onscreen_menu)
        self._update_subtitle_menu([])

        view = menu_bar.addMenu("&View")
        self._menus["view"] = view
        self._fullscreen_action = self._add_action(
            view, "&Fullscreen", ["F", "F11"], self.toggle_fullscreen
        )
        self._fullscreen_action.setCheckable(True)
        self._resize_to_video_action = self._add_action(
            view, "&Resize window to video when opening", [], lambda: None
        )
        self._resize_to_video_action.setCheckable(True)
        self._resize_to_video_action.setToolTip(
            "Size the window so that a newly opened video is shown at 1:1, as far as the "
            "screen allows. Off: the window keeps the size you gave it."
        )

        help_menu = menu_bar.addMenu("&Help")
        self._menus["help"] = help_menu
        self._add_action(help_menu, "&Keyboard shortcuts", ["F1"], self.show_shortcuts)
        if self._system_report is not None:
            self._add_action(help_menu, "&System information…", [], self.show_system_info)
        help_menu.addSeparator()
        self._add_action(help_menu, "&About Tarkka", [], self._show_about)

        # Esc only leaves fullscreen (F and F11 toggle it). An action rather
        # than a QShortcut, so that the keyboard shortcuts window lists it;
        # in no menu, since the menu bar is hidden in fullscreen.
        leave_fullscreen = QAction("Leave fullscreen", self)
        leave_fullscreen.setShortcut(QKeySequence("Esc"))
        leave_fullscreen.triggered.connect(lambda _checked=False: self.exit_fullscreen())
        self.addAction(leave_fullscreen)

    def _add_action(
        self, menu: QMenu, text: str, keys: list, slot: Callable[[], object]
    ) -> QAction:
        action = QAction(text, self)
        action.setShortcuts([QKeySequence(key) for key in keys])
        action.triggered.connect(lambda _checked=False: slot())
        menu.addAction(action)
        # Also add to the window, so shortcuts work while the menu bar is hidden.
        self.addAction(action)
        return action

    def _connect_signals(self) -> None:
        player, controls = self._player, self._controls
        player.position_changed.connect(controls.set_position)
        player.duration_changed.connect(controls.set_duration)
        player.paused_changed.connect(controls.set_paused)
        player.volume_changed.connect(controls.set_volume)
        player.muted_changed.connect(controls.set_muted)
        player.file_loaded.connect(self._on_file_loaded)
        player.media_closed.connect(self._on_media_closed)
        player.error_occurred.connect(self._on_player_error)
        player.subtitle_tracks_changed.connect(self._update_subtitle_menu)
        player.subtitle_track_changed.connect(self._check_subtitle_track)
        player.video_size_changed.connect(self._on_video_size_changed)
        player.speed_changed.connect(controls.set_speed)
        player.position_changed.connect(self._timeline.set_position)
        player.duration_changed.connect(self._timeline.set_duration)
        player.paused_changed.connect(self._on_paused_changed)
        player.ab_loop_changed.connect(self._timeline.set_loop)
        player.speed_changed.connect(self._timeline.set_speed)
        player.media_info_changed.connect(self._place_timeline)
        self._timeline.seek_requested.connect(lambda seconds: player.seek(seconds))
        self._timeline.lanes_changed.connect(self._place_timeline)
        self._timeline.lane_height_changed.connect(
            lambda percent: self._settings.setValue(KEY_LANE_HEIGHT, percent)
        )
        self._timeline.follow_changed.connect(
            lambda follow: self._settings.setValue(KEY_TIMELINE_FOLLOW, follow)
        )
        self._splitter.splitterMoved.connect(self._on_timeline_dragged)
        # A click on the player's controls, like one on the video, takes the
        # keys from a panel's text field.
        self._timeline.pressed.connect(self._give_keys_to_player)
        controls.pressed.connect(self._give_keys_to_player)

        controls.play_pause_clicked.connect(player.toggle_pause)
        controls.stop_clicked.connect(player.stop)
        controls.seek_requested.connect(lambda s, exact: player.seek(s, precise=exact))
        controls.volume_changed.connect(player.set_volume)
        controls.mute_toggled.connect(player.set_muted)
        controls.fullscreen_clicked.connect(self.toggle_fullscreen)
        controls.speed_requested.connect(self.set_speed)

        self._video_area.clicked.connect(self._on_video_clicked)
        self._video_area.double_clicked.connect(self._on_video_double_clicked)
        self._video_area.mouse_moved.connect(self._on_user_activity)

    def _activate_features(self, features: Iterable[Feature]) -> None:
        for feature in features:
            try:
                feature.activate(WindowFeatureContext(self, feature))
            except Exception:
                # A broken feature (or later, plugin) must not take the player down.
                log.exception("Feature %r failed to start and is disabled", feature.id)
                continue
            self._features.append(feature)

    def _deactivate_features(self) -> None:
        for feature in reversed(self._features):
            try:
                feature.deactivate()
            except Exception:
                log.exception("Feature %r failed to stop cleanly", feature.id)
        self._features = []

    def _restore_settings(self) -> None:
        geometry = self._settings.value(KEY_GEOMETRY)
        if isinstance(geometry, QByteArray) and not geometry.isEmpty():
            self.restoreGeometry(geometry)
        state = self._settings.value(KEY_WINDOW_STATE)
        if isinstance(state, QByteArray) and not state.isEmpty():
            self._layout_restored = self.restoreState(state)
            if self._layout_restored:
                self._place_new_tabbed_panels()
        self._resize_to_video_action.setChecked(
            self._settings.value(KEY_RESIZE_TO_VIDEO, False, type=bool)
        )
        self._click_to_pause_action.setChecked(
            self._settings.value(KEY_CLICK_TO_PAUSE, True, type=bool)
        )
        self._timeline.set_lane_height(self._settings.value(KEY_LANE_HEIGHT, 100, type=int))
        self._timeline.set_follow(self._settings.value(KEY_TIMELINE_FOLLOW, False, type=bool))
        volume = self._settings.value(KEY_VOLUME, DEFAULT_VOLUME, type=int)
        muted = self._settings.value(KEY_MUTED, False, type=bool)
        self._player.set_volume(volume)
        self._player.set_muted(muted)
        self._controls.set_volume(volume)
        self._controls.set_muted(muted)

    def _place_new_tabbed_panels(self) -> None:
        """Put panels that the saved layout does not know back into their default tabs.

        Restoring a layout saved before a panel existed leaves that panel
        where Qt happens to put it, not in the tab it was added to. Layouts
        saved without the list of panels predate tabbed panels altogether.
        """
        known = self._settings.value(KEY_PANELS)
        if isinstance(known, str):
            known = [known]  # QSettings returns a one-item list as a plain string
        names = set(known) if isinstance(known, list) else set()
        for dock, first in self._tab_partners.items():
            if dock.objectName() not in names:
                self._tabify(first, dock)

    def _save_settings(self) -> None:
        geometry = self._normal_geometry if self.isFullScreen() else self.saveGeometry()
        if geometry is not None:
            self._settings.setValue(KEY_GEOMETRY, geometry)
        state = self._state_before_fullscreen if self.isFullScreen() else self.saveState()
        if state is not None:
            self._settings.setValue(KEY_WINDOW_STATE, state)
            self._settings.setValue(KEY_PANELS, [dock.objectName() for dock in self._docks])
        self._settings.setValue(KEY_VOLUME, round(self._player.volume))
        self._settings.setValue(KEY_MUTED, self._player.muted)
        self._settings.setValue(KEY_RESIZE_TO_VIDEO, self._resize_to_video_action.isChecked())
        self._settings.setValue(KEY_CLICK_TO_PAUSE, self._click_to_pause_action.isChecked())
        self._settings.sync()

    # -- slots ---------------------------------------------------------------

    def create_open_dialog(self, *, subtitles_only: bool = False) -> QFileDialog:
        """The dialog behind File → Open (or Add subtitle file), configured but not shown."""
        start = self._settings.value(KEY_LAST_DIR, str(Path.home()), type=str)
        if not Path(start).is_dir():
            start = str(Path.home())
        title = "Add subtitle file" if subtitles_only else "Open file"
        dialog = QFileDialog(self, title, start)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        # Qt's own dialog rather than the platform one: on Cinnamon the
        # native GTK dialog could open hidden behind other windows while
        # blocking the program (see docs/decisions/0006).
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        # The file types by name only: with every extension listed, the
        # type box made the dialog at least as wide as the longest list, the
        # width of a Full HD screen. Set before the filters, which the box
        # takes its texts from when they are set.
        dialog.setOption(QFileDialog.Option.HideNameFilterDetails, True)
        dialog.setNameFilter(subtitle_dialog_filter() if subtitles_only else file_dialog_filter())
        state = self._settings.value(KEY_DIALOG_STATE)
        if isinstance(state, QByteArray):
            dialog.restoreState(state)
        geometry = self._settings.value(KEY_DIALOG_GEOMETRY)
        if isinstance(geometry, QByteArray):
            dialog.restoreGeometry(geometry)
        # After restoreState, which would otherwise bring back an old sidebar.
        dialog.setSidebarUrls(sidebar_urls(start))
        dialog.setDirectory(start)
        return dialog

    def _open_dialog(self, *, subtitles_only: bool = False) -> None:
        if subtitles_only and not self._player.has_media:
            QMessageBox.information(
                self, APP_NAME, "Open a video first, then add subtitle files to it."
            )
            return
        dialog = self.create_open_dialog(subtitles_only=subtitles_only)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self._settings.setValue(KEY_DIALOG_STATE, dialog.saveState())
        self._settings.setValue(KEY_DIALOG_GEOMETRY, dialog.saveGeometry())
        files = dialog.selectedFiles()
        dialog.deleteLater()
        if accepted and files:
            self.open_path(Path(files[0]))

    def _on_file_loaded(self, path: str) -> None:
        self.setWindowTitle(f"{Path(path).name} — {APP_NAME}")
        self._timeline.reset_zoom()
        self._place_timeline()
        self._video_area.set_hint_visible(False)
        self._controls.set_media_loaded(True)
        self._close_action.setEnabled(True)
        pending, self._pending_subtitles = self._pending_subtitles, []
        for subtitle in pending:
            self._player.add_subtitle_file(subtitle)

    def _on_video_size_changed(self, size: object) -> None:
        if size is None or not self._resize_to_video_pending:
            return
        self._resize_to_video_pending = False
        assert isinstance(size, tuple)
        self.resize_to_video(size)

    def resize_to_video(self, size: tuple[int, int]) -> None:
        """Resize the window so the video area shows ``size`` video pixels at 1:1.

        The window stays within the screen's available area (the picture is
        then fitted, smaller than 1:1) and is moved back onto the screen if
        it would stick out. A maximized or fullscreen window is left alone.
        """
        if self.isFullScreen() or self.isMaximized():
            return
        ratio = self._video_area.video_widget.devicePixelRatioF()
        area = self._video_area.size()
        width = self.width() + round(size[0] / ratio) - area.width()
        height = self.height() + round(size[1] / ratio) - area.height()
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(width, height)
            return
        available = screen.availableGeometry()
        frame = self.frameGeometry()
        extra_w, extra_h = frame.width() - self.width(), frame.height() - self.height()
        width = min(width, available.width() - extra_w)
        height = min(height, available.height() - extra_h)
        self.resize(width, height)
        x = min(max(frame.x(), available.left()), available.right() + 1 - width - extra_w)
        y = min(max(frame.y(), available.top()), available.bottom() + 1 - height - extra_h)
        if (x, y) != (frame.x(), frame.y()):
            self.move(x, y)

    def _on_media_closed(self) -> None:
        """Back to the no-file state (File → Close, or a file that could not be played).

        Features reset themselves on the same signal; the player has already
        reported the cleared tracks, size, loop and media information.
        """
        self._resize_to_video_pending = False
        self._pending_subtitles = []
        self.setWindowTitle(APP_NAME)
        self._timeline.clear()
        self._place_timeline()
        self._video_area.set_hint_visible(True)
        self._controls.set_media_loaded(False)
        self._close_action.setEnabled(False)
        # Slow motion or fast playback was for that file (see open_path()).
        self._player.set_speed(NORMAL_SPEED)

    def _on_player_error(self, message: str) -> None:
        # A file that failed has been closed already (media_closed).
        self._resize_to_video_pending = False
        self._pending_subtitles = []
        QMessageBox.warning(self, APP_NAME, message)

    def _track_action(self, text: str, track_id: int | None) -> QAction:
        action = QAction(text, self)
        action.setCheckable(True)
        action.setActionGroup(self._subtitle_tracks_group)
        action.setData(track_id)
        return action

    def _update_subtitle_menu(self, tracks: list[SubtitleTrackInfo]) -> None:
        """Update the on-screen track choices from the engine's track list.

        The actions are reused, so an open menu does not flicker when a track
        that grows (speech recognition) is replaced every few seconds.
        """
        actions = self._subtitle_track_actions
        for action in actions[len(tracks) :]:
            for menu in (self.menu("Subtitles"), self._onscreen_menu):
                menu.removeAction(action)
            self._subtitle_tracks_group.removeAction(action)
            action.deleteLater()
        del actions[len(tracks) :]
        for action, info in zip(actions, tracks, strict=False):
            action.setText(onscreen_track_label(info))
            action.setData(info.id)
        added = [
            self._track_action(onscreen_track_label(info), info.id)
            for info in tracks[len(actions) :]
        ]
        actions.extend(added)
        for menu in (self.menu("Subtitles"), self._onscreen_menu):
            menu.insertActions(self._subtitles_end, added)
        self._subtitles_off_action.setEnabled(bool(tracks))
        self._check_subtitle_track(self._player.subtitle_track_id if tracks else None)

    def _check_subtitle_track(self, track_id: object) -> None:
        for action in (self._subtitles_off_action, *self._subtitle_track_actions):
            action.setChecked(action.data() == track_id)

    def _hide_panels_for_fullscreen(self) -> None:
        if self._docks_hidden_for_fullscreen is not None:
            return
        self._state_before_fullscreen = self.saveState()
        self._docks_hidden_for_fullscreen = [d for d in self._docks if not d.isHidden()]
        for dock in self._docks_hidden_for_fullscreen:
            dock.hide()

    def _restore_panels_after_fullscreen(self) -> None:
        docks, self._docks_hidden_for_fullscreen = self._docks_hidden_for_fullscreen, None
        self._state_before_fullscreen = None
        for dock in docks or []:
            dock.show()

    def _change_volume(self, delta: float) -> None:
        self._player.set_volume(self._player.volume + delta)

    def _single_window(self, window_class: type[_W], create: Callable[[], _W] | None = None) -> _W:
        """The window's one ``window_class`` window (a Help window, say), created when first asked.

        ``create`` makes it; by default ``window_class(self)``. Closing such a
        window only hides it, so it is shown again where the user left it.
        """
        window = self._single_windows.get(window_class)
        if window is None:
            window = create() if create is not None else window_class(self)
            self._single_windows[window_class] = window
        assert isinstance(window, window_class)
        return window

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<h3>{APP_NAME} {__version__}</h3>"
            "<p>A video player for close inspection: subtitle search, "
            "synced transcript, zoom and live image adjustments.</p>"
            "<p>Licensed under the GNU General Public License, version 3 or later.</p>"
            "<p>Playback by <a href='https://mpv.io'>mpv</a>.</p>",
        )

    def _on_user_activity(self) -> None:
        if not self.isFullScreen():
            return
        # Layout changes can produce mouse-move events without real movement;
        # only react when the cursor actually moved.
        pos = QCursor.pos()
        if pos == self._last_cursor_pos:
            return
        self._last_cursor_pos = pos
        self._set_controls_hidden(False)
        self._hide_timer.start()

    def _on_hide_timeout(self) -> None:
        if not self.isFullScreen():
            return
        strip = self._timeline
        if self._controls.underMouse() or (
            strip.isVisible() and not self._timeline_covers and strip.underMouse()
        ):
            self._hide_timer.start()
            return
        self._set_controls_hidden(True)

    def _set_controls_hidden(self, hidden: bool) -> None:
        self._controls_hidden = hidden
        self._controls.setVisible(not hidden)
        self._video_area.set_cursor_hidden(hidden)
        self._place_timeline()

    def _place_timeline(self) -> None:
        """Show the timeline strip under the picture, over it, or not at all (ADR 0029).

        It is shown while media is open and a lane is visible. Media without
        a moving picture (an audio file, perhaps with cover art) gets the
        strip in the picture area; under a video it hides with the controls
        in fullscreen.
        """
        info = self._player.media_info
        shown = self._player.has_media and self._timeline.has_visible_lanes
        covers = shown and info is not None and not info.has_moving_picture
        if covers != self._timeline_covers:
            self._timeline_covers = covers
            self._timeline.set_fills_area(covers)
            if covers:
                self._video_area.set_cover(self._timeline)  # takes it out of the splitter
            else:
                self._video_area.set_cover(None)
                self._splitter.addWidget(self._timeline)
                self._splitter.setStretchFactor(1, 0)
        visible = shown and (covers or not self._controls_hidden)
        self._timeline.setVisible(visible)
        self._splitter.refresh()  # shows or hides the handle with the strip
        under = visible and not covers
        if under and not self._timeline_under:
            self._apply_timeline_height()
        self._timeline_under = under

    def _apply_timeline_height(self) -> None:
        """Give the strip under the picture the height it was last dragged to."""
        total = sum(self._splitter.sizes())
        if total <= 0:
            return
        saved = self._settings.value(KEY_TIMELINE_HEIGHT, STRIP_HEIGHT, type=int)
        height = max(MIN_STRIP_HEIGHT, min(saved, total - MIN_VIDEO_HEIGHT))
        self._splitter.setSizes([total - height, height])

    def _on_paused_changed(self, paused: bool) -> None:
        if not paused:
            # Playing again brings a zoomed strip that follows playback back to the playhead.
            self._timeline.resume_following()

    def _on_timeline_dragged(self, _position: int, _index: int) -> None:
        self._settings.setValue(KEY_TIMELINE_HEIGHT, self._timeline.height())

    # -- Qt event handlers -----------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.WindowStateChange:
            fullscreen = self.isFullScreen()
            self.menuBar().setVisible(not fullscreen)
            self._fullscreen_action.setChecked(fullscreen)
            self._controls.set_fullscreen(fullscreen)
            if fullscreen:
                self._hide_panels_for_fullscreen()
                self._last_cursor_pos = QCursor.pos()
                self._hide_timer.start()
            else:
                self._restore_panels_after_fullscreen()
                self._hide_timer.stop()
                self._set_controls_hidden(False)
        super().changeEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._layout_restored and not self._default_layout_applied:
            self._default_layout_applied = True
            self._apply_default_panel_sizes()
        self._give_keys_to_player()  # so that Space and the other keys work from the start

    def _give_keys_to_player(self) -> None:
        """Put the keyboard focus on the video, out of a panel's text field.

        Single-key shortcuts such as Space then reach the player rather than
        typing into the search field.
        """
        video = self.video_area.video_widget
        if self.focusWidget() is not video:
            video.setFocus(Qt.FocusReason.OtherFocusReason)

    def _apply_default_panel_sizes(self) -> None:
        horizontal_areas = (
            Qt.DockWidgetArea.TopDockWidgetArea,
            Qt.DockWidgetArea.BottomDockWidgetArea,
        )
        by_orientation: dict[Qt.Orientation, list[QDockWidget]] = {}
        for dock in self._docks:
            if self.dockWidgetArea(dock) in horizontal_areas:
                by_orientation.setdefault(Qt.Orientation.Vertical, []).append(dock)
            else:
                by_orientation.setdefault(Qt.Orientation.Horizontal, []).append(dock)
        for orientation, docks in by_orientation.items():
            size = (
                DEFAULT_PANEL_WIDTH
                if orientation is Qt.Orientation.Horizontal
                else DEFAULT_PANEL_HEIGHT
            )
            self.resizeDocks(docks, [size] * len(docks), orientation)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if local_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.activateWindow()
        # Open after the drop has finished, so a message box cannot block the drag source.
        QTimer.singleShot(0, lambda: self.open_paths(paths))

    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_settings()
        self._hide_timer.stop()
        self._deactivate_features()
        self._subtitles.shutdown()
        self._player.shutdown()
        super().closeEvent(event)
