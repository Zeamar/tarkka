# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloading and deleting Tesseract's models in the background (ADR 0038).

:class:`TextModelManager` downloads one model at a time in a worker thread
and queues the others, so that a download asked for in the models window
and one that a recognition waits for never write the same file. Deleting is
quick and done at once.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal, Slot

from tarkka.core.downloads import DownloadError
from tarkka.core.ocr.models import TextModelStore
from tarkka.core.subtitles.ffmpeg import Cancelled, CancelToken

#: How long shutdown waits for a download to stop.
SHUTDOWN_WAIT_S = 5


class TextModelManager(QObject):
    """Tesseract's models for the user interface: what is installed, downloads, deleting."""

    #: Installed models, the downloads or their progress changed.
    changed = Signal()
    #: A download ended: the language, and a message for the user if it
    #: failed ("" when it succeeded or was cancelled).
    finished = Signal(str, str)
    #: Deleting failed; the argument is a message for the user.
    failed = Signal(str)

    #: Internal: (kind, language, payload) from the worker.
    _event = Signal(str, str, object)

    def __init__(self, store: TextModelStore | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store if store is not None else TextModelStore()
        self._queue: list[str] = []
        self._downloading = ""
        self._progress = (0, 0)
        self._token: CancelToken | None = None
        self._thread: threading.Thread | None = None
        self._event.connect(self._on_event, Qt.ConnectionType.QueuedConnection)

    @property
    def downloading(self) -> str:
        """The language being downloaded, or ""."""
        return self._downloading

    @property
    def queued(self) -> list[str]:
        """The languages waiting for their download, in order."""
        return list(self._queue)

    @property
    def progress(self) -> tuple[int, int]:
        """Bytes downloaded and the total of the running download."""
        return self._progress

    def installed(self) -> list[str]:
        return self.store.installed()

    def is_installed(self, code: str) -> bool:
        return self.store.is_installed(code)

    def is_pending(self, code: str) -> bool:
        """Whether the language is being downloaded or waits for it."""
        return code == self._downloading or code in self._queue

    def download(self, code: str) -> None:
        """Download a language's model after those asked for before it.

        Ignored when the model is installed or already asked for.
        """
        if self.store.is_installed(code) or self.is_pending(code):
            return
        self._queue.append(code)
        self._start_next()
        self.changed.emit()

    def cancel(self, code: str) -> None:
        """Stop downloading a language's model, or take it off the queue."""
        if code in self._queue:
            self._queue.remove(code)
            self.changed.emit()
            self.finished.emit(code, "")
        elif code == self._downloading and self._token is not None:
            self._token.cancel()

    def delete(self, code: str) -> None:
        if self.is_pending(code):
            return
        try:
            self.store.delete(code)
        except DownloadError as exc:
            self.failed.emit(str(exc))
        self.changed.emit()

    def shutdown(self) -> None:
        self._queue = []
        if self._token is not None:
            self._token.cancel()
        if self._thread is not None:
            self._thread.join(SHUTDOWN_WAIT_S)

    def _start_next(self) -> None:
        if self._downloading or not self._queue:
            return
        code = self._downloading = self._queue.pop(0)
        self._progress = (0, self.store.size(code))
        token = self._token = CancelToken()
        self._thread = threading.Thread(
            target=self._work, args=(code, token), daemon=True, name="tarkka-ocr-download"
        )
        self._thread.start()

    def _work(self, code: str, token: CancelToken) -> None:
        """Worker: download the model and report how it went."""

        def post(kind: str, payload: object) -> None:
            try:
                self._event.emit(kind, code, payload)
            except RuntimeError:  # the manager is being destroyed
                token.cancel()

        total = self.store.size(code)
        try:
            self.store.download(code, token, lambda done: post("progress", (done, total)))
        except Cancelled:
            post("finished", "")
        except DownloadError as exc:
            post("finished", str(exc))
        except Exception as exc:  # reported to the user, never lost
            post("finished", f"The download failed: {exc}")
        else:
            post("finished", "")

    @Slot(str, str, object)
    def _on_event(self, kind: str, code: str, payload: object) -> None:
        if code != self._downloading:
            return
        if kind == "progress":
            self._progress = payload  # type: ignore[assignment]
            self.changed.emit()
            return
        self._downloading = ""
        self._token = None
        self._progress = (0, 0)
        self._start_next()
        self.changed.emit()
        self.finished.emit(code, str(payload))
