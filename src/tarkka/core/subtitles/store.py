# SPDX-License-Identifier: GPL-3.0-or-later
"""All subtitle tracks of the current media, with their text.

The store follows the player: when a file is loaded, the embedded tracks are
read from the cache or extracted with FFmpeg in a worker thread; external
subtitle files that the engine picks up (same base name, or dropped onto the
window) are loaded as they appear in the engine's track list. When the media
is closed the store is empty, as before the first file. Features can
add tracks of their own (for example from speech recognition) with
:meth:`SubtitleStore.add_track`.

Back-to-back cues with the same text in embedded tracks and subtitle files
become one line (:func:`~tarkka.core.subtitles.model.merge_repeats`). Tracks
that features make keep their cues as made: a speech transcript can repeat a
line because it was said twice.

Threading: workers never touch the tracks. They post results through the
internal ``_job_event`` signal, which is queued to the GUI thread, where the
tracks are updated and the public signals emitted. Results that belong to a
previously opened file are recognised by a generation number and dropped.

Editing (ADR 0041): tracks that their feature allows to be edited are
changed with :meth:`SubtitleStore.edit_track`, which reports the change as
any other and keeps the edit for :meth:`~SubtitleStore.undo` and
:meth:`~SubtitleStore.redo` until another file is opened.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Literal

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from tarkka.core.player import Player, SubtitleTrackInfo
from tarkka.core.subtitles.cache import CachedStream, SubtitleCache, cache_key
from tarkka.core.subtitles.edits import EditHistory, EditStep
from tarkka.core.subtitles.ffmpeg import (
    Cancelled,
    CancelToken,
    ExtractionError,
    FfmpegTools,
    StreamInfo,
)
from tarkka.core.subtitles.model import (
    Cue,
    SubtitleTrack,
    TrackAction,
    TrackKind,
    TrackStatus,
    merge_repeats,
    tidy_cues,
)
from tarkka.core.subtitles.srt import decode_subtitle_bytes, format_srt, parse_srt

log = logging.getLogger(__name__)

FFMPEG_MISSING = "FFmpeg is not installed, so subtitles inside the video cannot be read."
IMAGE_MESSAGE = "Image-based subtitles: shown on screen, but there is no text to list or search."
UNSUPPORTED_MESSAGE = "This subtitle format cannot be read as text."
#: Minimum time between progress reports from a worker.
PROGRESS_INTERVAL_S = 0.2
SHUTDOWN_WAIT_S = 2.0
#: How often the player gets the cues of a generated track that is still growing.
SCREEN_UPDATE_MS = 3000

# Kinds of results posted by workers.
_PROBED = "probed"
_EXTRACTED = "extracted"
_PROGRESS = "progress"
_FAILED = "failed"
_PROBLEM = "problem"
_EXTERNAL = "external"


class SubtitleStore(QObject):
    """Subtitle tracks of the current media.

    ``tools`` are the FFmpeg programs; ``"auto"`` looks for them on ``PATH``,
    None means FFmpeg is not available. ``cache`` None disables caching.
    """

    #: Tracks were added or removed, or the media changed.
    tracks_changed = Signal()
    #: The status, progress or cues of one track changed. Argument: track key.
    track_updated = Signal(str)
    #: A feature asks for a track to be shown, such as one it has just started
    #: making; the transcript panel switches to it. Argument: track key.
    track_requested = Signal(str)
    #: What Undo and Redo would do changed (ADR 0041).
    history_changed = Signal()

    #: Internal: (generation, kind, payload) posted by worker threads.
    _job_event = Signal(int, str, object)

    def __init__(
        self,
        player: Player,
        *,
        cache: SubtitleCache | None = None,
        tools: FfmpegTools | Literal["auto"] | None = "auto",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._player = player
        self._cache = cache
        self._tools = FfmpegTools.find() if tools == "auto" else tools
        self._generation = 0
        self._media_path: Path | None = None
        self._time_offset = 0.0
        self._tracks: dict[str, SubtitleTrack] = {}
        self._engine_tracks: list[SubtitleTrackInfo] = []
        self._problem = ""
        #: The embedded tracks of the current media are still being read.
        self._reading_embedded = False
        self._tokens: list[CancelToken] = []
        self._threads: list[threading.Thread] = []
        self._shut_down = False
        self._actions: list[TrackAction] = []
        self._history = EditHistory()
        #: Generated tracks given to the player: key → (title, SRT text).
        self._on_screen: dict[str, tuple[str, str]] = {}
        #: Generated tracks that were shown on screen when their cues were
        #: cleared, to be shown again when they have cues.
        self._show_again: set[str] = set()
        self._screen_timer = QTimer(self)
        self._screen_timer.setSingleShot(True)
        self._screen_timer.timeout.connect(self._update_screen_tracks)

        self._job_event.connect(self._on_job_event, Qt.ConnectionType.QueuedConnection)
        player.file_loaded.connect(self._on_file_loaded)
        player.media_closed.connect(self._on_media_closed)
        player.subtitle_tracks_changed.connect(self._on_engine_tracks)
        player.subtitle_track_changed.connect(self._on_engine_selection)

    # -- public API ------------------------------------------------------------

    @property
    def media_path(self) -> Path | None:
        return self._media_path

    @property
    def tracks(self) -> list[SubtitleTrack]:
        """Embedded tracks in stream order, then external and generated ones."""
        embedded = [t for t in self._tracks.values() if t.kind is TrackKind.EMBEDDED]
        others = [t for t in self._tracks.values() if t.kind is not TrackKind.EMBEDDED]
        embedded.sort(key=lambda track: track.stream_index or 0)
        return embedded + others

    def track(self, key: str) -> SubtitleTrack | None:
        return self._tracks.get(key)

    def track_for_engine_id(self, engine_id: int | None) -> SubtitleTrack | None:
        if engine_id is None:
            return None
        for track in self._tracks.values():
            if track.engine_id == engine_id:
                return track
        return None

    @property
    def loading(self) -> bool:
        """True while the media's own tracks (embedded, subtitle files) are still being read.

        Generated tracks do not count: they grow while a feature makes them.
        """
        if self._reading_embedded:
            return True
        return any(
            track.status is TrackStatus.LOADING and track.kind is not TrackKind.GENERATED
            for track in self._tracks.values()
        )

    @property
    def problem(self) -> str:
        """Why subtitles of the current media could not be read at all, or ""."""
        return self._problem

    @property
    def ffmpeg_available(self) -> bool:
        return self._tools is not None

    def add_track(self, track: SubtitleTrack) -> None:
        """Add a track to the current media (for features that create subtitles).

        A generated track with cues is also given to the player, which lists
        it for showing on screen. A track with the key of an earlier one
        replaces it in its place, so a panel that shows it goes on showing it.
        If the earlier one was on screen, the new one is shown there once it
        has cues, unless another track is chosen meanwhile.
        """
        replaced = self._tracks.get(track.key)
        self._tracks[track.key] = track
        if replaced is not None and replaced is not track:
            self._forget_edits(replaced)
        self._link_engine_ids()
        self.tracks_changed.emit()
        if track.kind is TrackKind.GENERATED:
            self._schedule_screen_update(now=True)

    def track_changed(self, key: str) -> None:
        """Report a change a feature made to a track it created (cues, progress, activity).

        While the track has an activity (it is still growing), the player
        gets its cues every few seconds; afterwards at once.
        """
        track = self._tracks.get(key)
        if track is not None:
            self.track_updated.emit(key)
            if track.kind is TrackKind.GENERATED:
                self._schedule_screen_update(now=not track.activity)

    def request_track(self, key: str) -> None:
        """Ask for a track that has been added to be shown in the transcript panel."""
        if key in self._tracks:
            self.track_requested.emit(key)

    def remove_track(self, key: str) -> None:
        """Remove a track a feature created."""
        removed = self._tracks.pop(key, None)
        if removed is not None:
            self._forget_edits(removed)
            self.tracks_changed.emit()
            self._schedule_screen_update(now=True)

    # -- editing (ADR 0041) --------------------------------------------------------

    def edit_track(self, key: str, cues: Iterable[Cue], label: str) -> bool:
        """Give an editable track new cues, as an edit that can be undone.

        ``label`` says what the edit did ("Edit line"). False when the track
        cannot be edited now or nothing changed.
        """
        track = self._tracks.get(key)
        if track is None or not track.editable:
            return False
        before = track.cues
        after = tidy_cues(cues)
        if after == before:
            return False
        self._history.push(EditStep(track, label, before, after))
        self._set_edited_cues(track, after)
        return True

    @property
    def can_undo(self) -> bool:
        return self._history.can_undo

    @property
    def can_redo(self) -> bool:
        return self._history.can_redo

    @property
    def undo_label(self) -> str:
        """What Undo would take back ("Edit line"), or ""."""
        return self._history.undo_label

    @property
    def redo_label(self) -> str:
        """What Redo would make again, or ""."""
        return self._history.redo_label

    def undo(self) -> None:
        """Take back the last edit, of whichever track."""
        step = self._history.undo()
        if step is not None:
            self._set_edited_cues(step.track, step.before)

    def redo(self) -> None:
        """Make the last edit taken back again."""
        step = self._history.redo()
        if step is not None:
            self._set_edited_cues(step.track, step.after)

    def _set_edited_cues(self, track: SubtitleTrack, cues: list[Cue]) -> None:
        track.set_cues(cues)
        if track.on_edit is not None:
            track.on_edit(track)  # the feature keeps the edits and names the track
        self.track_changed(track.key)
        self.history_changed.emit()

    def _forget_edits(self, track: SubtitleTrack) -> None:
        if self._history.forget(track):
            self.history_changed.emit()

    def _clear_edits(self) -> None:
        if self._history.clear():
            self.history_changed.emit()

    def set_track_cues(
        self, key: str, cues: Iterable[Cue], status: TrackStatus = TrackStatus.READY
    ) -> None:
        """Replace the cues of a track and report the change."""
        track = self._tracks.get(key)
        if track is None:
            return
        track.set_cues(cues)
        track.status = status
        track.progress = None
        self.track_changed(key)

    def add_track_action(self, action: TrackAction) -> None:
        """Offer an action for the tracks it applies to (see :class:`TrackAction`)."""
        self._actions.append(action)

    def track_actions(self, track: SubtitleTrack) -> list[TrackAction]:
        """The actions offered for a track, in the order they were added."""
        return [action for action in self._actions if action.applies(track)]

    def shutdown(self) -> None:
        """Stop all workers. Called when the application closes."""
        self._shut_down = True
        self._screen_timer.stop()
        self._cancel_jobs()
        deadline = time.monotonic() + SHUTDOWN_WAIT_S
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        self._threads = []

    # -- player events -----------------------------------------------------------

    @Slot(str)
    def _on_file_loaded(self, path: str) -> None:
        if self._shut_down:
            return
        self._forget_screen_tracks()
        self._cancel_jobs()
        self._generation += 1
        self._media_path = Path(path)
        self._time_offset = self._player.start_time
        self._tracks = {}
        self._clear_edits()
        self._problem = ""
        self._engine_tracks = self._player.subtitle_tracks
        self._start_embedded_job()
        self._add_external_tracks(self._engine_tracks)
        self._link_engine_ids()
        self.tracks_changed.emit()

    @Slot()
    def _on_media_closed(self) -> None:
        if self._shut_down:
            return
        self._forget_screen_tracks()
        self._cancel_jobs()
        self._generation += 1  # results still on their way are dropped
        self._reading_embedded = False
        self._media_path = None
        self._time_offset = 0.0
        self._tracks = {}
        self._clear_edits()
        self._problem = ""
        self._engine_tracks = []
        self.tracks_changed.emit()

    @Slot(list)
    def _on_engine_tracks(self, infos: list[SubtitleTrackInfo]) -> None:
        # Between load() and file_loaded the list may still describe the old
        # file; the new file's list is read again when it has loaded.
        if self._shut_down or self._media_path is None or not self._player.has_media:
            return
        self._engine_tracks = list(infos)
        self._add_external_tracks(self._engine_tracks)
        self._link_engine_ids()
        self.tracks_changed.emit()
        for key in list(self._show_again):
            track = self._tracks.get(key)
            if track is None:
                self._show_again.discard(key)
            elif key in self._on_screen and track.engine_id is not None:
                self._show_again.discard(key)
                self._player.select_subtitle_track(track.engine_id)

    @Slot(object)
    def _on_engine_selection(self, track_id: int | None) -> None:
        # Taking a track off the screen selects none; choosing another track
        # means the user no longer wants the cleared one back.
        if track_id is not None and self._show_again:
            chosen = self.track_for_engine_id(track_id)
            if chosen is None or chosen.key not in self._show_again:
                self._show_again.clear()

    # -- jobs ----------------------------------------------------------------------

    def _start_job(self, target: Callable[..., None], *args: Any) -> None:
        token = CancelToken()
        self._tokens.append(token)
        self._threads = [thread for thread in self._threads if thread.is_alive()]
        thread = threading.Thread(
            target=target, args=(self._generation, token, *args), daemon=True,
            name="tarkka-subtitles",
        )  # fmt: skip
        self._threads.append(thread)
        thread.start()

    def _cancel_jobs(self) -> None:
        for token in self._tokens:
            token.cancel()
        self._tokens = []

    def _post(self, generation: int, token: CancelToken, kind: str, payload: object) -> None:
        """Hand a result to the GUI thread. Runs in a worker."""
        if token.cancelled:
            return
        try:
            self._job_event.emit(generation, kind, payload)
        except RuntimeError:  # the store is being destroyed
            token.cancel()

    def _start_embedded_job(self) -> None:
        assert self._media_path is not None
        self._reading_embedded = True
        self._start_job(self._embedded_job, self._media_path)

    def _embedded_job(self, generation: int, token: CancelToken, path: Path) -> None:
        """Worker: cached or freshly extracted text of all embedded tracks."""
        post = lambda kind, payload: self._post(generation, token, kind, payload)  # noqa: E731
        try:
            key = cache_key(path) if self._cache is not None else ""
            if self._cache is not None:
                cached = self._cache.load(key)
                if cached is not None:
                    post(_EXTRACTED, (cached, {}))
                    return
            if self._tools is None:
                post(_PROBLEM, FFMPEG_MISSING)
                return
            probe = self._tools.probe(path, token)
            post(_PROBED, probe.streams)
            text_streams = [stream for stream in probe.streams if stream.is_text]
            cues, errors = self._extract(path, text_streams, token, probe.duration, post)
            result = [
                CachedStream(stream, cues.get(stream.index) if stream.is_text else None)
                for stream in probe.streams
            ]
            if self._cache is not None and text_streams and not errors:
                self._cache.save(key, result)
            post(_EXTRACTED, (result, errors))
        except Cancelled:
            return
        except ExtractionError as exc:
            post(_FAILED, str(exc))
        except OSError as exc:
            post(_FAILED, f"Cannot read the file: {exc.strerror or exc}")
        except Exception:
            log.exception("Subtitle extraction failed")
            post(_FAILED, "Subtitle extraction failed unexpectedly; see the log file.")

    def _extract(
        self,
        path: Path,
        streams: list[StreamInfo],
        token: CancelToken,
        duration: float,
        post: Callable[[str, object], None],
    ) -> tuple[dict[int, list[Cue]], dict[int, str]]:
        """All streams in one pass; if that fails, each stream on its own.

        One bad stream makes FFmpeg fail the whole run, so the fallback keeps
        the other streams usable and reports the bad one.
        """
        assert self._tools is not None
        last_report = 0.0

        def progress(fraction: float) -> None:
            nonlocal last_report
            now = time.monotonic()
            if now - last_report >= PROGRESS_INTERVAL_S:
                last_report = now
                post(_PROGRESS, fraction)

        try:
            return self._tools.extract(
                path, streams, token, duration=duration, progress=progress
            ), {}
        except ExtractionError as exc:
            if len(streams) <= 1:
                raise
            log.info("Extracting all subtitle streams at once failed (%s); trying one by one", exc)
        cues: dict[int, list[Cue]] = {}
        errors: dict[int, str] = {}
        for stream in streams:
            try:
                cues.update(self._tools.extract(path, [stream], token, duration=duration))
            except ExtractionError as exc:
                errors[stream.index] = str(exc)
        return cues, errors

    def _add_external_tracks(self, infos: list[SubtitleTrackInfo]) -> None:
        for info in infos:
            if not info.external or info.path is None:
                continue
            key = f"file:{info.path}"
            if key in self._tracks:
                continue
            track = SubtitleTrack(
                key=key,
                kind=TrackKind.EXTERNAL,
                title=info.title if info.title and info.title != info.path.name else "",
                language=info.language,
                codec=info.codec,
                path=info.path,
                default=info.default,
                forced=info.forced,
            )
            self._tracks[key] = track
            if info.image_based:
                track.status = TrackStatus.IMAGE
                track.message = IMAGE_MESSAGE
            else:
                self._start_job(self._external_job, key, info.path)

    def _external_job(self, generation: int, token: CancelToken, key: str, path: Path) -> None:
        """Worker: text of an external subtitle file."""
        try:
            if path.suffix.lower() == ".srt":
                cues = parse_srt(decode_subtitle_bytes(path.read_bytes()))
            elif self._tools is None:
                raise ExtractionError("FFmpeg is needed to read this subtitle format.")
            else:
                cues = self._tools.convert_file(path, token)
            self._post(generation, token, _EXTERNAL, (key, cues, ""))
        except Cancelled:
            return
        except ExtractionError as exc:
            self._post(generation, token, _EXTERNAL, (key, None, str(exc)))
        except OSError as exc:
            message = f"Cannot read {path.name}: {exc.strerror or exc}"
            self._post(generation, token, _EXTERNAL, (key, None, message))
        except Exception:
            log.exception("Reading subtitle file %s failed", path)
            message = "Reading the file failed unexpectedly; see the log file."
            self._post(generation, token, _EXTERNAL, (key, None, message))

    # -- results (GUI thread) ------------------------------------------------------

    @Slot(int, str, object)
    def _on_job_event(self, generation: int, kind: str, payload: Any) -> None:
        if self._shut_down or generation != self._generation:
            return
        if kind in (_EXTRACTED, _FAILED, _PROBLEM):
            self._reading_embedded = False  # each embedded job ends with one of these
        if kind == _PROBED:
            self._on_probed(payload)
        elif kind == _EXTRACTED:
            self._on_extracted(*payload)
        elif kind == _PROGRESS:
            self._on_progress(payload)
        elif kind == _FAILED:
            self._on_failed(payload)
        elif kind == _PROBLEM:
            self._problem = payload
            self.tracks_changed.emit()
        elif kind == _EXTERNAL:
            self._on_external(*payload)

    def _embedded_track(self, info: StreamInfo) -> SubtitleTrack:
        key = f"stream:{info.index}"
        track = self._tracks.get(key)
        if track is None:
            track = SubtitleTrack(key=key, kind=TrackKind.EMBEDDED, stream_index=info.index)
            self._tracks[key] = track
        track.codec = info.codec
        track.language = info.language
        track.title = info.title
        track.default = info.default
        track.forced = info.forced
        if info.is_image:
            track.status = TrackStatus.IMAGE
            track.message = IMAGE_MESSAGE
        elif not info.is_text:
            track.status = TrackStatus.UNSUPPORTED
            track.message = f"{UNSUPPORTED_MESSAGE} ({info.codec})"
        return track

    def _on_probed(self, streams: list[StreamInfo]) -> None:
        for info in streams:
            self._embedded_track(info)
        self._link_engine_ids()
        self.tracks_changed.emit()

    def _on_extracted(self, streams: list[CachedStream], errors: dict[int, str]) -> None:
        for stream in streams:
            track = self._embedded_track(stream.info)
            if not stream.info.is_text:
                continue
            if stream.cues is None:
                track.status = TrackStatus.FAILED
                track.message = errors.get(stream.info.index, "No text could be read.")
                track.set_cues([])
            else:
                offset = self._time_offset
                track.set_cues(merge_repeats(cue.shifted(-offset) for cue in stream.cues))
                track.status = TrackStatus.READY
                track.message = ""
            track.progress = None
        self._link_engine_ids()
        self.tracks_changed.emit()

    def _on_progress(self, fraction: float) -> None:
        for track in self._tracks.values():
            if track.kind is TrackKind.EMBEDDED and track.status is TrackStatus.LOADING:
                track.progress = fraction
                self.track_updated.emit(track.key)

    def _on_failed(self, message: str) -> None:
        failed = False
        for track in self._tracks.values():
            if track.kind is TrackKind.EMBEDDED and track.status is TrackStatus.LOADING:
                track.status = TrackStatus.FAILED
                track.message = message
                track.progress = None
                failed = True
        if not failed:
            self._problem = message
        self.tracks_changed.emit()

    def _on_external(self, key: str, cues: list[Cue] | None, message: str) -> None:
        track = self._tracks.get(key)
        if track is None:
            return
        if cues is None:
            track.status = TrackStatus.FAILED
            track.message = message
        else:
            track.set_cues(merge_repeats(cues))
            track.status = TrackStatus.READY
            track.message = ""
        self.track_updated.emit(key)

    # -- generated tracks on screen ------------------------------------------------

    def _schedule_screen_update(self, *, now: bool) -> None:
        if now:
            self._screen_timer.start(0)
        elif not self._screen_timer.isActive():
            self._screen_timer.start(SCREEN_UPDATE_MS)

    def _forget_screen_tracks(self) -> None:
        """The player drops the tracks with the media."""
        self._screen_timer.stop()
        self._on_screen = {}
        self._show_again = set()

    @Slot()
    def _update_screen_tracks(self) -> None:
        """Give the player the generated tracks that have cues, and take back removed ones."""
        if self._shut_down or not self._player.has_media:
            return
        wanted = {
            key: (track.title, format_srt(track.cues), track.language)
            for key, track in self._tracks.items()
            if track.kind is TrackKind.GENERATED
            and track.status is TrackStatus.READY
            and track.cues
        }
        selected = self._player.subtitle_track_id
        for key in [key for key in self._on_screen if key not in wanted]:
            del self._on_screen[key]
            shown = next((i.id for i in self._engine_tracks if i.generated_key == key), None)
            if key in self._tracks and shown is not None and shown == selected:
                self._show_again.add(key)  # cleared, not removed: show it when it has cues
            self._player.remove_generated_subtitles(key)
        for key, value in wanted.items():
            if self._on_screen.get(key) != value:
                self._on_screen[key] = value
                self._player.set_generated_subtitles(key, *value)

    def _link_engine_ids(self) -> None:
        for track in self._tracks.values():
            track.engine_id = next(
                (info.id for info in self._engine_tracks if _same_track(track, info)), None
            )


def _same_track(track: SubtitleTrack, info: SubtitleTrackInfo) -> bool:
    if track.kind is TrackKind.GENERATED:
        return info.generated_key == track.key
    if track.kind is TrackKind.EMBEDDED:
        return not info.external and info.stream_index == track.stream_index
    if track.kind is TrackKind.EXTERNAL:
        return info.external and info.path == track.path
    return False
