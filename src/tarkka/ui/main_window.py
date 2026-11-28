# SPDX-License-Identifier: GPL-3.0-or-later
"""Main window: video, transport controls, menus, shortcuts, drag and drop, fullscreen."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QMimeData,
    QPoint,
    QSettings,
    QStandardPaths,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from tarkka import __version__
from tarkka.core.media import file_dialog_filter, is_subtitle_file, split_media_and_subtitles
from tarkka.core.player import Player
from tarkka.ui.control_bar import ControlBar
from tarkka.ui.video_area import VideoArea

APP_NAME = "Tarkka"

SEEK_SMALL = 1.0
SEEK_MEDIUM = 5.0
SEEK_LARGE = 30.0
VOLUME_STEP = 5.0
DEFAULT_VOLUME = 80
CONTROLS_HIDE_DELAY_MS = 2500
DEFAULT_SIZE = (1280, 760)

KEY_GEOMETRY = "window/geometry"
KEY_VOLUME = "audio/volume"
KEY_MUTED = "audio/muted"
KEY_LAST_DIR = "files/last_directory"
KEY_DIALOG_STATE = "files/dialog_state"
KEY_DIALOG_GEOMETRY = "files/dialog_geometry"


def local_paths(mime: QMimeData) -> list[Path]:
    """Local file paths carried by drag-and-drop data, in order."""
    if not mime.hasUrls():
        return []
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]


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


class MainWindow(QMainWindow):
    def __init__(self, player: Player, settings: QSettings | None = None) -> None:
        super().__init__()
        self._player = player
        self._settings = settings if settings is not None else QSettings()
        self._pending_subtitles: list[Path] = []
        self._was_maximized = False
        self._normal_geometry: QByteArray | None = None
        self._last_cursor_pos = QPoint()

        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.resize(*DEFAULT_SIZE)

        self._video_area = VideoArea(player.create_video_widget())
        self._controls = ControlBar()
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._video_area, 1)
        layout.addWidget(self._controls)
        self.setCentralWidget(central)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(CONTROLS_HIDE_DELAY_MS)
        self._hide_timer.timeout.connect(self._on_hide_timeout)

        self._create_actions()
        self._connect_signals()
        self._restore_settings()

    # -- public API ----------------------------------------------------------

    @property
    def controls(self) -> ControlBar:
        return self._controls

    @property
    def video_area(self) -> VideoArea:
        return self._video_area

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
        self._player.load(path)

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

    # -- setup ---------------------------------------------------------------

    def _create_actions(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&File")
        self._add_action(file_menu, "&Open…", [QKeySequence.StandardKey.Open], self._open_dialog)
        file_menu.addSeparator()
        self._add_action(file_menu, "&Quit", [QKeySequence.StandardKey.Quit], self.close)

        playback = menu_bar.addMenu("&Playback")
        self._add_action(playback, "&Play / Pause", ["Space"], self._player.toggle_pause)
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

        audio = menu_bar.addMenu("&Audio")
        self._add_action(audio, "Volume &up", ["Up"], lambda: self._change_volume(VOLUME_STEP))
        self._add_action(audio, "Volume &down", ["Down"], lambda: self._change_volume(-VOLUME_STEP))
        self._add_action(
            audio, "&Mute", ["M"], lambda: self._player.set_muted(not self._player.muted)
        )

        view = menu_bar.addMenu("&View")
        self._fullscreen_action = self._add_action(
            view, "&Fullscreen", ["F", "F11"], self.toggle_fullscreen
        )
        self._fullscreen_action.setCheckable(True)

        help_menu = menu_bar.addMenu("&Help")
        self._add_action(help_menu, "&About Tarkka", [], self._show_about)

        QShortcut(QKeySequence("Esc"), self, self.exit_fullscreen)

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
        player.error_occurred.connect(self._on_player_error)

        controls.play_pause_clicked.connect(player.toggle_pause)
        controls.stop_clicked.connect(player.stop)
        controls.seek_requested.connect(lambda s, exact: player.seek(s, precise=exact))
        controls.volume_changed.connect(player.set_volume)
        controls.mute_toggled.connect(player.set_muted)
        controls.fullscreen_clicked.connect(self.toggle_fullscreen)

        self._video_area.double_clicked.connect(self.toggle_fullscreen)
        self._video_area.mouse_moved.connect(self._on_user_activity)

    def _restore_settings(self) -> None:
        geometry = self._settings.value(KEY_GEOMETRY)
        if isinstance(geometry, QByteArray) and not geometry.isEmpty():
            self.restoreGeometry(geometry)
        volume = self._settings.value(KEY_VOLUME, DEFAULT_VOLUME, type=int)
        muted = self._settings.value(KEY_MUTED, False, type=bool)
        self._player.set_volume(volume)
        self._player.set_muted(muted)
        self._controls.set_volume(volume)
        self._controls.set_muted(muted)

    def _save_settings(self) -> None:
        geometry = self._normal_geometry if self.isFullScreen() else self.saveGeometry()
        if geometry is not None:
            self._settings.setValue(KEY_GEOMETRY, geometry)
        self._settings.setValue(KEY_VOLUME, round(self._player.volume))
        self._settings.setValue(KEY_MUTED, self._player.muted)
        self._settings.sync()

    # -- slots ---------------------------------------------------------------

    def create_open_dialog(self) -> QFileDialog:
        """The dialog behind File → Open, configured but not shown."""
        start = self._settings.value(KEY_LAST_DIR, str(Path.home()), type=str)
        if not Path(start).is_dir():
            start = str(Path.home())
        dialog = QFileDialog(self, "Open file", start, file_dialog_filter())
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        # Qt's own dialog rather than the platform one: on Cinnamon the
        # native GTK dialog could open hidden behind other windows while
        # blocking the program (see docs/decisions/0006).
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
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

    def _open_dialog(self) -> None:
        dialog = self.create_open_dialog()
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self._settings.setValue(KEY_DIALOG_STATE, dialog.saveState())
        self._settings.setValue(KEY_DIALOG_GEOMETRY, dialog.saveGeometry())
        files = dialog.selectedFiles()
        dialog.deleteLater()
        if accepted and files:
            self.open_path(Path(files[0]))

    def _on_file_loaded(self, path: str) -> None:
        self.setWindowTitle(f"{Path(path).name} — {APP_NAME}")
        self._video_area.set_hint_visible(False)
        self._controls.set_media_loaded(True)
        pending, self._pending_subtitles = self._pending_subtitles, []
        for subtitle in pending:
            self._player.add_subtitle_file(subtitle)

    def _on_player_error(self, message: str) -> None:
        self._pending_subtitles = []
        if not self._player.has_media:
            self.setWindowTitle(APP_NAME)
            self._video_area.set_hint_visible(True)
            self._controls.set_media_loaded(False)
        QMessageBox.warning(self, APP_NAME, message)

    def _change_volume(self, delta: float) -> None:
        self._player.set_volume(self._player.volume + delta)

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
        if self._controls.underMouse():
            self._hide_timer.start()
            return
        self._set_controls_hidden(True)

    def _set_controls_hidden(self, hidden: bool) -> None:
        self._controls.setVisible(not hidden)
        self._video_area.set_cursor_hidden(hidden)

    # -- Qt event handlers -----------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.WindowStateChange:
            fullscreen = self.isFullScreen()
            self.menuBar().setVisible(not fullscreen)
            self._fullscreen_action.setChecked(fullscreen)
            self._controls.set_fullscreen(fullscreen)
            if fullscreen:
                self._last_cursor_pos = QCursor.pos()
                self._hide_timer.start()
            else:
                self._hide_timer.stop()
                self._set_controls_hidden(False)
        super().changeEvent(event)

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
        self._player.shutdown()
        super().closeEvent(event)
