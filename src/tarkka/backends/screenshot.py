# SPDX-License-Identifier: GPL-3.0-or-later
"""Writing screenshots to PNG files in a worker thread, for any backend."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSaveFile, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage

log = logging.getLogger(__name__)


class _Signals(QObject):
    #: Path, and an error message ("" on success). Emitted in the worker thread.
    finished = Signal(str, str)


class _WriteTask(QRunnable):
    def __init__(self, image: QImage, path: Path, signals: _Signals) -> None:
        super().__init__()
        self._image = image
        self._path = path
        self._signals = signals

    def run(self) -> None:
        error = ""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # QSaveFile writes to a temporary file and renames it on commit, so
            # a half-written PNG never appears under the final name.
            file = QSaveFile(str(self._path))
            if not file.open(QSaveFile.OpenModeFlag.WriteOnly):
                error = file.errorString()
            elif not self._image.save(file, "PNG"):
                file.cancelWriting()  # discarded, nothing is renamed
                error = "the image could not be encoded"
            elif not file.commit():
                error = file.errorString()
        except OSError as exc:
            error = exc.strerror or str(exc)
        self._signals.finished.emit(str(self._path), error)


class ScreenshotWriter(QObject):
    """Saves images as PNG files without blocking the GUI thread.

    Results arrive in the GUI thread through :attr:`saved` and :attr:`failed`.
    Files are written one at a time, in the order requested.
    """

    saved = Signal(str)
    #: Path, human-readable reason.
    failed = Signal(str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._signals = _Signals()
        self._signals.finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

    def write(self, image: QImage, path: Path) -> None:
        # An opaque image: PNGs of video need no alpha channel.
        opaque = image.convertToFormat(QImage.Format.Format_RGB888)
        self._pool.start(_WriteTask(opaque, path, self._signals))

    def wait(self, msecs: int = 10_000) -> bool:
        """Block until all pending files are written; False on timeout."""
        return self._pool.waitForDone(msecs)

    @Slot(str, str)
    def _on_finished(self, path: str, error: str) -> None:
        if error:
            log.warning("Could not write screenshot %s: %s", path, error)
            self.failed.emit(path, error)
        else:
            log.info("Screenshot written: %s", path)
            self.saved.emit(path)
