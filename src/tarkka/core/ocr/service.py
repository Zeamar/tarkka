# SPDX-License-Identifier: GPL-3.0-or-later
"""Text recognition of the current media's image subtitles, as text tracks (ADR 0038).

:class:`TextRecognitionService` recognises one image subtitle track at a
time in a worker thread. Its subtitles go into a generated track of the
:class:`~tarkka.core.subtitles.store.SubtitleStore` as they are recognised,
keyed by the image track (``text:stream:3``), so the text can be read and
searched while it grows and each image track has its own. A missing model
is downloaded first, through the :class:`TextModelManager`, and the track
shows that download as its activity. A finished track is kept in the
:class:`~tarkka.core.ocr.cache.RecognisedTextCache` and comes back when the
file is opened again; a stopped one keeps its subtitles until another file
is opened.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from PySide6.QtCore import QObject, Qt, Signal, Slot

from tarkka.core.ocr.cache import RecognisedTextCache, RecognisedTrack
from tarkka.core.ocr.languages import language_name
from tarkka.core.ocr.manager import TextModelManager
from tarkka.core.ocr.recognition import RecognitionError, canvas_size, has_ocr, recognise
from tarkka.core.player import Player
from tarkka.core.subtitles.cache import cache_key
from tarkka.core.subtitles.ffmpeg import Cancelled, CancelToken, FfmpegTools
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore

log = logging.getLogger(__name__)

#: Keys of recognised tracks: this followed by the image track's key.
KEY_PREFIX = "text:"
ACTIVITY = "Recognising text"
SHUTDOWN_WAIT_S = 5
#: How often the worker hands recognised subtitles to the GUI thread.
POST_INTERVAL_S = 0.3


def recognised_key(image_key: str) -> str:
    """The key of the track recognised from an image track (``text:stream:3``)."""
    return KEY_PREFIX + image_key


def recognised_title(image_title: str, note: str = "") -> str:
    """ "Recognised text", "Recognised text: Suomi" or "Recognised text, stopped"."""
    title = f"Recognised text: {image_title}" if image_title.strip() else "Recognised text"
    return title + note


def recognised_language(tag: str, model: str) -> str:
    """The language of recognised text: the image track's tag, or the model's ("chi" of "chi_sim").

    A track without a tag gets the language the user chose for it, so that
    the menus can tell two recognised tracks apart.
    """
    return tag.strip() or model.partition("_")[0]


def can_recognise(track: SubtitleTrack) -> bool:
    """Whether a track's text can be recognised: an image track inside the media file."""
    return (
        track.status is TrackStatus.IMAGE
        and track.kind is TrackKind.EMBEDDED
        and track.stream_index is not None
    )


@dataclass
class _Job:
    image_key: str
    stream_index: int
    codec: str
    #: The image track's language tag and title, which the recognised track takes.
    tag: str
    title: str
    #: The Tesseract model's language.
    language: str
    #: Waiting for the model's download.
    waiting: bool = False
    #: The subtitles so far, in the file's timestamps.
    cues: list[Cue] = field(default_factory=list)

    @property
    def key(self) -> str:
        return recognised_key(self.image_key)


class TextRecognitionService(QObject):
    """Recognising the text of the current media's image subtitle tracks."""

    #: Whether recognition is available or running changed.
    changed = Signal()
    #: Recognition failed; the argument is a message for the user.
    failed = Signal(str)
    #: A track's text was recognised: how long it took, in seconds, and the
    #: number of subtitles. A track with none is removed.
    finished = Signal(float, int)

    #: Internal: (generation, kind, payload) from workers.
    _event = Signal(int, str, object)

    def __init__(
        self,
        player: Player,
        subtitles: SubtitleStore,
        manager: TextModelManager,
        *,
        tools: FfmpegTools | Literal["auto"] | None = "auto",
        cache: RecognisedTextCache | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._player = player
        self._subtitles = subtitles
        self._manager = manager
        self._tools = FfmpegTools.find() if tools == "auto" else tools
        self._cache = cache
        self._available: bool | None = None if self._tools is not None else False
        self._generation = 0
        self._token: CancelToken | None = None
        self._threads: list[threading.Thread] = []
        self._job: _Job | None = None
        self._offset = 0.0
        self._started = 0.0
        self._event.connect(self._on_event, Qt.ConnectionType.QueuedConnection)
        manager.changed.connect(self._on_download_progress)
        manager.finished.connect(self._on_download_finished)
        player.file_loaded.connect(self._on_file_loaded)
        player.media_closed.connect(self._on_media_closed)
        if self._tools is not None:
            self._spawn(self._check_available, self._tools)

    # -- public API ------------------------------------------------------------

    @property
    def available(self) -> bool | None:
        """Whether FFmpeg has the ocr filter; None until that is known."""
        return self._available

    @property
    def running(self) -> bool:
        """Whether a track is being recognised, or waits for its model."""
        return self._job is not None

    @property
    def language(self) -> str:
        """The model the running recognition uses, or ""."""
        return self._job.language if self._job is not None else ""

    @property
    def manager(self) -> TextModelManager:
        return self._manager

    def image_tracks(self) -> list[SubtitleTrack]:
        """The current media's image tracks whose text can be recognised."""
        return [track for track in self._subtitles.tracks if can_recognise(track)]

    def start(self, image_key: str, language: str) -> None:
        """Recognise an image track with a language's model, downloading it if missing.

        Replaces text recognised earlier from the same track.
        """
        image = self._subtitles.track(image_key)
        path = self._subtitles.media_path
        if self._tools is None or path is None or image is None or not can_recognise(image):
            return
        assert image.stream_index is not None
        self._cancel()
        self._generation += 1
        job = self._job = _Job(
            image_key, image.stream_index, image.codec, image.language, image.title, language,
            waiting=not self._manager.is_installed(language),
        )  # fmt: skip
        self._offset = self._player.start_time
        self._started = time.monotonic()
        # Replaces earlier text in its place, and asks for it to be shown:
        # it is what the user is waiting for, and the panel shows its
        # progress and Stop button.
        track = SubtitleTrack(
            key=job.key, kind=TrackKind.GENERATED, title=recognised_title(job.title),
            language=recognised_language(job.tag, job.language), status=TrackStatus.READY,
            activity=self._activity(job),
            progress=0.0, stop=self.stop,
        )  # fmt: skip
        self._subtitles.add_track(track)
        self._subtitles.request_track(job.key)
        if job.waiting:
            self._manager.download(language)
        else:
            self._run(job)
        self.changed.emit()

    def stop(self) -> None:
        """Stop the recognition; the subtitles recognised so far stay."""
        job = self._job
        if job is None:
            return
        if job.waiting:
            self._manager.cancel(job.language)
        self._cancel()
        self._generation += 1  # subtitles still on their way are dropped
        self._job = None
        track = self._subtitles.track(job.key)
        if track is not None:
            if track.cues:
                self._finish_track(track, job, ", stopped")
            else:
                self._subtitles.remove_track(job.key)
        self.changed.emit()

    def shutdown(self) -> None:
        self._cancel()
        for thread in self._threads:
            thread.join(SHUTDOWN_WAIT_S)
        self._threads = []

    # -- player events -----------------------------------------------------------

    @Slot(str)
    def _on_file_loaded(self, path: str) -> None:
        self._forget_job()
        if self._cache is not None:
            self._spawn(self._load_cached, self._generation, Path(path))

    @Slot()
    def _on_media_closed(self) -> None:
        self._forget_job()

    def _forget_job(self) -> None:
        """The media changed: its tracks are gone, and so is the job."""
        job = self._job
        if job is not None and job.waiting:
            self._manager.cancel(job.language)
        self._cancel()
        self._generation += 1
        self._job = None
        if job is not None:
            self.changed.emit()

    # -- the model's download ------------------------------------------------------

    @Slot()
    def _on_download_progress(self) -> None:
        job = self._job
        if job is None or not job.waiting or self._manager.downloading != job.language:
            return
        done, total = self._manager.progress
        self._set_progress(job, done / total if total else 0.0)

    @Slot(str, str)
    def _on_download_finished(self, language: str, _error: str) -> None:
        job = self._job
        if job is None or not job.waiting or language != job.language:
            return
        if not self._manager.is_installed(language):
            # Failed (the feature shows why) or cancelled.
            self._job = None
            self._subtitles.remove_track(job.key)
            self.changed.emit()
            return
        job.waiting = False
        track = self._subtitles.track(job.key)
        if track is not None:
            track.activity = self._activity(job)
            track.progress = 0.0
            self._subtitles.track_changed(job.key)
        self._run(job)

    # -- workers -------------------------------------------------------------------

    def _run(self, job: _Job) -> None:
        assert self._tools is not None and self._subtitles.media_path is not None
        log.info(
            "Recognising the text of subtitle stream %d with the %s model",
            job.stream_index, language_name(job.language),
        )  # fmt: skip
        token = self._token = CancelToken()
        self._spawn(
            self._recognise, self._generation, token, self._tools, self._subtitles.media_path,
            job.stream_index, job.codec, job.language, self._offset, self._player.duration,
        )  # fmt: skip

    def _spawn(self, target: Any, *args: Any) -> None:
        self._threads = [thread for thread in self._threads if thread.is_alive()]
        thread = threading.Thread(target=target, args=args, daemon=True, name="tarkka-ocr")
        self._threads.append(thread)
        thread.start()

    def _post(self, generation: int, kind: str, payload: object) -> None:
        with contextlib.suppress(RuntimeError):  # the service is being destroyed
            self._event.emit(generation, kind, payload)

    def _check_available(self, tools: FfmpegTools) -> None:
        self._post(-1, "available", has_ocr(tools))

    def _load_cached(self, generation: int, path: Path) -> None:
        assert self._cache is not None
        try:
            tracks = self._cache.load(cache_key(path))
        except OSError:
            return
        if tracks:
            self._post(generation, "cached", tracks)

    def _recognise(
        self,
        generation: int,
        token: CancelToken,
        tools: FfmpegTools,
        path: Path,
        stream_index: int,
        codec: str,
        language: str,
        offset: float,
        duration: float,
    ) -> None:
        pending: list[Cue] = []
        last_post = time.monotonic()
        shown = -1

        def post(kind: str, payload: object) -> None:
            if not token.cancelled:
                self._post(generation, kind, payload)

        def flush() -> None:
            nonlocal last_post
            if pending:
                post("cues", list(pending))
                pending.clear()
            last_post = time.monotonic()

        def on_cue(cue: Cue) -> None:
            pending.append(cue)
            if time.monotonic() - last_post >= POST_INTERVAL_S:
                flush()

        def on_time(seconds: float) -> None:
            nonlocal shown
            if duration <= 0:
                return
            permille = round(min(0.99, max(0.0, (seconds - offset) / duration)) * 1000)
            if permille != shown:
                shown = permille
                post("progress", permille / 1000)

        try:
            canvas = canvas_size(tools, path, stream_index, codec, token)
            recognise(
                tools, path, stream_index, on_cue, datapath=self._manager.store.directory,
                language=language, canvas=canvas, on_time=on_time, token=token,
            )  # fmt: skip
            flush()
        except Cancelled:
            return
        except RecognitionError as exc:
            flush()
            post("failed", str(exc))
            return
        except Exception as exc:  # reported to the user, never lost
            log.exception("Text recognition failed")
            flush()
            post("failed", f"Text recognition failed: {exc}")
            return
        post("done", None)

    def _save(self, path: Path, track: RecognisedTrack) -> None:
        assert self._cache is not None
        try:
            self._cache.save(cache_key(path), track)
        except OSError as exc:
            log.warning("Could not save the recognised text: %s", exc)

    # -- results -------------------------------------------------------------------

    @Slot(int, str, object)
    def _on_event(self, generation: int, kind: str, payload: Any) -> None:
        if kind == "available":
            self._available = bool(payload)
            self.changed.emit()
            return
        if generation != self._generation:
            return
        if kind == "cached":
            self._add_cached(payload)
            return
        job = self._job
        track = self._subtitles.track(job.key) if job is not None else None
        if job is None or track is None:
            return
        if kind == "cues":
            job.cues.extend(payload)
            track.add_cues(cue.shifted(-self._offset) for cue in payload)
            self._subtitles.track_changed(job.key)
        elif kind == "progress":
            self._set_progress(job, payload)
        elif kind == "failed":
            self._token = None
            self._job = None
            if track.cues:
                self._finish_track(track, job, ", stopped")
            else:
                self._subtitles.remove_track(job.key)
            self.changed.emit()
            self.failed.emit(str(payload))
        elif kind == "done":
            self._token = None
            self._job = None
            elapsed = time.monotonic() - self._started
            log.info(
                "Text of subtitle stream %d recognised in %.1f s: %d subtitles",
                job.stream_index, elapsed, len(job.cues),
            )  # fmt: skip
            if not job.cues:
                # Nothing to list or keep: an empty track would only stand
                # in the menus (some tracks have no pictures at all).
                self._subtitles.remove_track(job.key)
                self.changed.emit()
                self.finished.emit(elapsed, 0)
                return
            self._finish_track(track, job, "")
            path = self._subtitles.media_path
            if self._cache is not None and path is not None:
                recognised = RecognisedTrack(
                    job.stream_index, job.language, job.cues, tag=job.tag, title=job.title
                )
                self._spawn(self._save, path, recognised)
            self.changed.emit()
            self.finished.emit(elapsed, len(job.cues))

    def _add_cached(self, tracks: list[RecognisedTrack]) -> None:
        offset = self._player.start_time
        for cached in tracks:
            key = recognised_key(f"stream:{cached.stream_index}")
            if self._subtitles.track(key) is not None:
                continue
            track = SubtitleTrack(
                key=key, kind=TrackKind.GENERATED, title=recognised_title(cached.title),
                language=recognised_language(cached.tag, cached.language),
                status=TrackStatus.READY,
            )  # fmt: skip
            track.set_cues(cue.shifted(-offset) for cue in cached.cues)
            self._subtitles.add_track(track)

    def _set_progress(self, job: _Job, fraction: float) -> None:
        track = self._subtitles.track(job.key)
        if track is None:
            return
        if track.progress is None or round(fraction * 1000) != round(track.progress * 1000):
            track.progress = fraction
            self._subtitles.track_changed(job.key)

    def _activity(self, job: _Job) -> str:
        if job.waiting:
            return f"Downloading the {language_name(job.language)} model"
        return ACTIVITY

    def _finish_track(self, track: SubtitleTrack, job: _Job, note: str) -> None:
        track.title = recognised_title(job.title, note)
        track.activity = ""
        track.progress = None
        track.stop = None
        self._subtitles.track_changed(job.key)

    def _cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()
            self._token = None
