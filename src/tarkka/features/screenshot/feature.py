# SPDX-License-Identifier: GPL-3.0-or-later
"""Screenshots: what is on screen (zoomed and adjusted), or the whole frame.

Files are PNGs named after the video and the moment, such as
``holiday_00-12-34.567.png``, in ``~/Pictures/Tarkka`` unless the user
chooses another folder. The player draws and writes them in the background
(:meth:`Player.save_screenshot`); this feature picks the name and reports
the result on screen.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QFileDialog

from tarkka.core.picture import ScreenshotKind
from tarkka.core.player import Player
from tarkka.features.api import Feature, FeatureContext

log = logging.getLogger(__name__)

KEY_FOLDER = "folder"
FOLDER_NAME = "Tarkka"
SUFFIXES = {ScreenshotKind.VIEW: "", ScreenshotKind.FRAME: "_frame"}
MESSAGE_TIMEOUT_MS = 3000


def default_folder() -> Path:
    """``~/Pictures/Tarkka`` (the platform's pictures folder)."""
    pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return Path(pictures or Path.home() / "Pictures") / FOLDER_NAME


def file_time(seconds: float) -> str:
    """A position for file names: ``00-12-34.567`` (no colons, which some systems forbid)."""
    total, millis = divmod(max(0, round(seconds * 1000)), 1000)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}-{minutes:02d}-{secs:02d}.{millis:03d}"


def screenshot_name(video: Path | None, seconds: float, kind: ScreenshotKind) -> str:
    stem = video.stem if video is not None and video.stem else "screenshot"
    return f"{stem}_{file_time(seconds)}{SUFFIXES[kind]}.png"


def unique_path(folder: Path, name: str, taken: set[Path]) -> Path:
    """``folder / name``, or with ``-2``, ``-3``, … before the suffix if that exists or is taken."""
    path = folder / name
    number = 2
    while path.exists() or path in taken:
        path = folder / f"{Path(name).stem}-{number}{Path(name).suffix}"
        number += 1
    return path


class ScreenshotFeature(Feature):
    id = "screenshot"
    title = "Screenshots"

    def __init__(self) -> None:
        self._context: FeatureContext | None = None
        self._video: Path | None = None
        #: Files requested but not written yet; their names are not free.
        self._pending: set[Path] = set()

    @property
    def player(self) -> Player:
        assert self._context is not None
        return self._context.player

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        menu = "Picture"
        context.add_action(
            "Save screenshot of the &view",
            lambda: self.take(ScreenshotKind.VIEW),
            menu=menu,
            shortcuts=["Ctrl+S"],
        )
        context.add_action(
            "Save screenshot of the whole f&rame",
            lambda: self.take(ScreenshotKind.FRAME),
            menu=menu,
            shortcuts=["Ctrl+Shift+S"],
        )
        context.add_action("Screenshot f&older…", self.choose_folder, menu=menu)
        context.add_action("Open screenshot fol&der", self.open_folder, menu=menu)
        player = context.player
        player.file_loaded.connect(self._on_file_loaded)
        player.media_closed.connect(lambda: self._on_file_loaded(""))
        player.screenshot_saved.connect(self._on_saved)
        player.screenshot_failed.connect(self._on_failed)

    # -- settings ----------------------------------------------------------------

    @property
    def folder(self) -> Path:
        assert self._context is not None
        saved = self._context.settings.value(KEY_FOLDER, "", str)
        return Path(saved) if saved else default_folder()

    def set_folder(self, folder: Path) -> None:
        assert self._context is not None
        self._context.settings.set_value(KEY_FOLDER, str(folder))

    # -- commands ----------------------------------------------------------------

    def take(self, kind: ScreenshotKind) -> Path | None:
        """Save a screenshot; returns the path it is being written to."""
        if not self.player.has_media:
            self._say("Open a video first")
            return None
        name = screenshot_name(self._video, self.player.position, kind)
        path = unique_path(self.folder, name, self._pending)
        self._pending.add(path)
        self.player.save_screenshot(path, kind)
        return path

    def create_folder_dialog(self) -> QFileDialog:
        assert self._context is not None
        dialog = QFileDialog(self._context.parent_widget, "Screenshot folder", str(self.folder))
        dialog.setFileMode(QFileDialog.FileMode.Directory)
        dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
        # Qt's own dialog, as for opening files (docs/decisions/0006).
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        if not self.folder.is_dir():
            dialog.setDirectory(
                str(self.folder.parent if self.folder.parent.is_dir() else Path.home())
            )
        return dialog

    def choose_folder(self) -> None:
        dialog = self.create_folder_dialog()
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        chosen = dialog.selectedFiles()
        dialog.deleteLater()
        if accepted and chosen:
            self.set_folder(Path(chosen[0]))
            self._say(f"Screenshots go to {chosen[0]}")

    def open_folder(self) -> None:
        folder = self.folder
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._say(f"Cannot create {folder}: {exc.strerror or exc}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # -- results -----------------------------------------------------------------

    def _on_file_loaded(self, path: str) -> None:
        self._video = Path(path) if path else None

    def _on_saved(self, path: str) -> None:
        self._pending.discard(Path(path))
        self._say(f"Screenshot saved: {Path(path).name}")

    def _on_failed(self, path: str, reason: str) -> None:
        self._pending.discard(Path(path))
        self._say(f"Screenshot failed: {reason}")

    def _say(self, text: str) -> None:
        assert self._context is not None
        self._context.show_message(text, timeout_ms=MESSAGE_TIMEOUT_MS)
