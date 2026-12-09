# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloading and deleting models in the background (ADR 0034).

:class:`ModelManager` runs one download at a time in a worker thread and
reports progress to the GUI thread. Deleting is quick and done at once.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal, Slot

from tarkka.core.speech.models import DownloadError, ModelStore, SpeechModel
from tarkka.core.subtitles.ffmpeg import Cancelled, CancelToken

#: How long shutdown waits for a download to stop.
SHUTDOWN_WAIT_S = 5


class ModelManager(QObject):
    """The models folder for the user interface: what is installed, downloads, deleting."""

    #: Installed models, the download or its progress changed.
    changed = Signal()
    #: A download or a deletion failed; the argument is a message for the user.
    failed = Signal(str)

    #: Internal: (kind, payload) from the worker.
    _event = Signal(str, object)

    def __init__(self, store: ModelStore | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store if store is not None else ModelStore()
        self._downloading: SpeechModel | None = None
        self._progress = (0, 0)
        self._token: CancelToken | None = None
        self._thread: threading.Thread | None = None
        self._event.connect(self._on_event, Qt.ConnectionType.QueuedConnection)

    @property
    def downloading(self) -> SpeechModel | None:
        return self._downloading

    @property
    def progress(self) -> tuple[int, int]:
        """Bytes downloaded and the total of the running download."""
        return self._progress

    def installed(self) -> list[SpeechModel]:
        return self.store.installed()

    def is_installed(self, model: SpeechModel) -> bool:
        return self.store.is_installed(model)

    def download(self, model: SpeechModel) -> None:
        """Start downloading a model; ignored while another download runs."""
        if self._downloading is not None or self.store.is_installed(model):
            return
        self._downloading = model
        self._progress = (0, model.file.size)
        token = self._token = CancelToken()
        self._thread = threading.Thread(
            target=self._work, args=(model, token), daemon=True, name="tarkka-model-download"
        )
        self._thread.start()
        self.changed.emit()

    def cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()

    def delete(self, model: SpeechModel) -> None:
        if model is self._downloading:
            return
        try:
            self.store.delete(model)
        except DownloadError as exc:
            self.failed.emit(str(exc))
        self.changed.emit()

    def shutdown(self) -> None:
        self.cancel()
        if self._thread is not None:
            self._thread.join(SHUTDOWN_WAIT_S)

    def _work(self, model: SpeechModel, token: CancelToken) -> None:
        """Worker: download the model and report how it went."""

        def post(kind: str, payload: object) -> None:
            try:
                self._event.emit(kind, payload)
            except RuntimeError:  # the manager is being destroyed
                token.cancel()

        try:
            self.store.download(model, token, lambda done, total: post("progress", (done, total)))
        except Cancelled:
            post("finished", "")
        except DownloadError as exc:
            post("finished", str(exc))
        except Exception as exc:  # reported to the user, never lost
            post("finished", f"The download failed: {exc}")
        else:
            post("finished", "")

    @Slot(str, object)
    def _on_event(self, kind: str, payload: object) -> None:
        if kind == "progress":
            self._progress = payload  # type: ignore[assignment]
            self.changed.emit()
            return
        self._downloading = None
        self._token = None
        self._progress = (0, 0)
        self.changed.emit()
        if payload:
            self.failed.emit(str(payload))
