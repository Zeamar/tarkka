# SPDX-License-Identifier: GPL-3.0-or-later
"""Speech recognition of the current media, as a transcript track (ADR 0034).

:class:`SpeechService` runs one recognition at a time in a worker thread.
Its lines go into a generated track of the
:class:`~tarkka.core.subtitles.store.SubtitleStore` as they are recognised,
so the transcript can be read and searched while it grows. A finished
transcript is kept in the :class:`~tarkka.core.speech.cache.TranscriptCache`
and comes back when the file is opened again; a stopped one keeps its lines
until another file is opened.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from pathlib import Path
from typing import Any, Literal

from PySide6.QtCore import QObject, Qt, Signal, Slot

from tarkka.core.player import Player
from tarkka.core.speech.cache import Transcript, TranscriptCache
from tarkka.core.speech.languages import language_name
from tarkka.core.speech.models import ModelStore, SpeechModel
from tarkka.core.speech.recognition import Line, RecognitionError, has_whisper, recognise
from tarkka.core.subtitles.cache import cache_key
from tarkka.core.subtitles.ffmpeg import Cancelled, CancelToken, FfmpegTools
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore

log = logging.getLogger(__name__)

#: Key of the transcript track in the subtitle store.
TRACK_KEY = "speech"
ACTIVITY = "Recognising speech"
SHUTDOWN_WAIT_S = 5


class SpeechService(QObject):
    """Recognising the speech of the current media into a transcript track."""

    #: Whether recognition is available or running changed.
    changed = Signal()
    #: Recognition failed; the argument is a message for the user.
    failed = Signal(str)
    #: A transcript was completed.
    finished = Signal()

    #: Internal: (generation, kind, payload) from workers.
    _event = Signal(int, str, object)

    def __init__(
        self,
        player: Player,
        subtitles: SubtitleStore,
        *,
        tools: FfmpegTools | Literal["auto"] | None = "auto",
        models: ModelStore | None = None,
        cache: TranscriptCache | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._player = player
        self._subtitles = subtitles
        self._tools = FfmpegTools.find() if tools == "auto" else tools
        self._models = models if models is not None else ModelStore()
        self._cache = cache
        self._available: bool | None = None if self._tools is not None else False
        self._generation = 0
        self._token: CancelToken | None = None
        self._threads: list[threading.Thread] = []
        self._lines: list[Line] = []
        self._job: dict[str, Any] = {}
        self._offset = 0.0
        self._event.connect(self._on_event, Qt.ConnectionType.QueuedConnection)
        player.file_loaded.connect(self._on_file_loaded)
        player.media_closed.connect(self._on_media_closed)
        if self._tools is not None:
            self._spawn(self._check_available, self._tools)

    # -- public API ------------------------------------------------------------

    @property
    def available(self) -> bool | None:
        """Whether FFmpeg has the whisper filter; None until that is known."""
        return self._available

    @property
    def running(self) -> bool:
        return self._token is not None

    @property
    def models(self) -> ModelStore:
        return self._models

    def track(self) -> SubtitleTrack | None:
        """The transcript track of the current media, finished or not."""
        return self._subtitles.track(TRACK_KEY)

    def start(self, stream_index: int, language: str, model: SpeechModel) -> None:
        """Recognise one audio stream of the current media with a downloaded model.

        ``language`` is a Whisper language code, or "" to detect it. Replaces
        an earlier transcript of the media.
        """
        path = self._subtitles.media_path
        vad = self._models.vad_path
        if self._tools is None or path is None or vad is None:
            return
        if not self._models.is_installed(model):
            return
        self._cancel()
        self._generation += 1
        self._offset = self._player.start_time
        self._lines = []
        self._job = {"stream": stream_index, "language": language, "model": model.id}
        self._subtitles.remove_track(TRACK_KEY)
        track = SubtitleTrack(
            key=TRACK_KEY, kind=TrackKind.GENERATED, title=_title(language),
            status=TrackStatus.READY, activity=ACTIVITY, progress=0.0, stop=self.stop,
        )  # fmt: skip
        self._subtitles.add_track(track)
        token = self._token = CancelToken()
        self._spawn(
            self._recognise, self._generation, token, self._tools, path, stream_index, language,
            self._models.path(model.file), model.beam_size, vad, self._offset,
            self._player.duration,
        )  # fmt: skip
        self.changed.emit()

    def stop(self) -> None:
        """Stop the recognition; the lines recognised so far stay."""
        if self._token is None:
            return
        self._cancel()
        self._generation += 1  # lines still on their way are dropped
        track = self.track()
        if track is not None:
            if track.cues:
                self._finish_track(track, ", stopped")
            else:
                self._subtitles.remove_track(TRACK_KEY)
        self.changed.emit()

    def shutdown(self) -> None:
        self._cancel()
        for thread in self._threads:
            thread.join(SHUTDOWN_WAIT_S)
        self._threads = []

    # -- player events -----------------------------------------------------------

    @Slot(str)
    def _on_file_loaded(self, path: str) -> None:
        was_running = self.running
        self._cancel()
        self._generation += 1
        if self._cache is not None:
            self._spawn(self._load_cached, self._generation, Path(path))
        if was_running:
            self.changed.emit()

    @Slot()
    def _on_media_closed(self) -> None:
        was_running = self.running
        self._cancel()
        self._generation += 1
        if was_running:
            self.changed.emit()

    # -- workers -------------------------------------------------------------------

    def _spawn(self, target: Any, *args: Any) -> None:
        self._threads = [thread for thread in self._threads if thread.is_alive()]
        thread = threading.Thread(target=target, args=args, daemon=True, name="tarkka-speech")
        self._threads.append(thread)
        thread.start()

    def _post(self, generation: int, kind: str, payload: object) -> None:
        with contextlib.suppress(RuntimeError):  # the service is being destroyed
            self._event.emit(generation, kind, payload)

    def _check_available(self, tools: FfmpegTools) -> None:
        self._post(-1, "available", has_whisper(tools))

    def _load_cached(self, generation: int, path: Path) -> None:
        assert self._cache is not None
        try:
            transcript = self._cache.load(cache_key(path))
        except OSError:
            return
        if transcript is not None:
            self._post(generation, "cached", transcript)

    def _recognise(
        self,
        generation: int,
        token: CancelToken,
        tools: FfmpegTools,
        path: Path,
        stream_index: int,
        language: str,
        model: Path,
        beam_size: int,
        vad: Path,
        start_time: float,
        duration: float,
    ) -> None:
        def post(kind: str, payload: object) -> None:
            if not token.cancelled:
                self._post(generation, kind, payload)

        try:
            recognise(
                tools, path, stream_index, lambda line: post("line", line),
                model=model, vad_model=vad, language=language, beam_size=beam_size,
                start_time=start_time, duration=duration,
                on_progress=lambda f: post("progress", f), token=token,
            )  # fmt: skip
        except Cancelled:
            return
        except RecognitionError as exc:
            post("failed", str(exc))
            return
        except Exception as exc:  # reported to the user, never lost
            log.exception("Speech recognition failed")
            post("failed", f"Speech recognition failed: {exc}")
            return
        post("done", None)

    def _save(self, path: Path, transcript: Transcript) -> None:
        assert self._cache is not None
        try:
            self._cache.save(cache_key(path), transcript)
        except OSError as exc:
            log.warning("Could not save the transcript: %s", exc)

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
        track = self.track()
        if track is None:
            return
        if kind == "line":
            self._add_line(track, payload)
        elif kind == "progress":
            if track.progress is None or round(payload * 1000) != round(track.progress * 1000):
                track.progress = payload
                self._subtitles.track_changed(TRACK_KEY)
        elif kind == "failed":
            self._token = None
            if track.cues:
                self._finish_track(track, ", stopped")
            else:
                self._subtitles.remove_track(TRACK_KEY)
            self.changed.emit()
            self.failed.emit(str(payload))
        elif kind == "done":
            self._token = None
            self._finish_track(track, "")
            path = self._subtitles.media_path
            if self._cache is not None and path is not None:
                cues = [Cue(line.start, line.end, line.text, line.text) for line in self._lines]
                language = self._job["language"] or self._detected_language()
                transcript = Transcript(self._job["stream"], language, self._job["model"], cues)
                self._spawn(self._save, path, transcript)
            self.changed.emit()
            self.finished.emit()

    def _add_line(self, track: SubtitleTrack, line: Line) -> None:
        self._lines.append(line)
        start, end = line.start - self._offset, line.end - self._offset
        track.add_cues([Cue(start, end, line.text, line.text)])
        if not self._job["language"] and line.language and track.title == _title(""):
            track.title = _title(line.language)
        self._subtitles.track_changed(TRACK_KEY)

    def _add_cached(self, transcript: Transcript) -> None:
        if self.track() is not None or self.running:
            return
        offset = self._player.start_time
        track = SubtitleTrack(
            key=TRACK_KEY, kind=TrackKind.GENERATED, title=_title(transcript.language),
            status=TrackStatus.READY,
        )  # fmt: skip
        track.set_cues(cue.shifted(-offset) for cue in transcript.cues)
        self._subtitles.add_track(track)

    def _finish_track(self, track: SubtitleTrack, note: str) -> None:
        language = self._job.get("language") or self._detected_language()
        track.title = _title(language, note)
        track.activity = ""
        track.progress = None
        track.stop = None
        self._subtitles.track_changed(TRACK_KEY)

    def _detected_language(self) -> str:
        return next((line.language for line in self._lines if line.language), "")

    def _cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()
            self._token = None


def _title(language: str, note: str = "") -> str:
    """ "Speech (Finnish)", "Speech (Finnish, stopped)" or "Speech"."""
    details = (language_name(language) if language else "") + note
    return f"Speech ({details.lstrip(', ')})" if details else "Speech"
