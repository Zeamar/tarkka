# SPDX-License-Identifier: GPL-3.0-or-later
"""The loudness of the audio track being played (ADR 0029).

The store follows the player: when a file is loaded or another audio track
is chosen, the track's levels are read from the cache or measured with
FFmpeg in a worker thread, while :meth:`LoudnessStore.set_enabled` says that
someone wants them. Measured blocks arrive in batches, so the levels fill in
from the start while the rest is still being measured.

Threading: workers never touch :attr:`LoudnessStore.levels`. They post
results through the internal ``_job_event`` signal, which is queued to the
GUI thread. Results that belong to an earlier file or track are recognised
by a generation number and dropped.
"""

from __future__ import annotations

import enum
import logging
import threading
import time
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QObject, Qt, Signal, Slot

from tarkka.core.loudness.cache import LoudnessCache
from tarkka.core.loudness.ffmpeg import measure
from tarkka.core.loudness.levels import Levels
from tarkka.core.player import Player
from tarkka.core.subtitles.cache import cache_key
from tarkka.core.subtitles.ffmpeg import Cancelled, CancelToken, ExtractionError, FfmpegTools

log = logging.getLogger(__name__)

FFMPEG_MISSING = "FFmpeg is not installed, so the waveform cannot be measured."
EXTERNAL_TRACK = "The waveform is measured only for audio inside the media file."
NO_AUDIO = "No audio track"
CANNOT_MEASURE = "The waveform cannot be measured"
SHUTDOWN_WAIT_S = 2.0

# Kinds of results posted by workers.
_CACHED = "cached"
_BLOCKS = "blocks"
_DONE = "done"
_FAILED = "failed"


class LoudnessStatus(enum.Enum):
    #: Nothing is open.
    IDLE = "idle"
    #: The media has no audio track to measure.
    NO_AUDIO = "no-audio"
    #: The track cannot be measured; :attr:`LoudnessStore.message` says why.
    UNAVAILABLE = "unavailable"
    #: Measuring is under way (or waits for :meth:`LoudnessStore.set_enabled`).
    MEASURING = "measuring"
    #: Every block has been measured.
    READY = "ready"
    #: FFmpeg failed; :attr:`LoudnessStore.message` says how.
    FAILED = "failed"


class LoudnessStore(QObject):
    """The levels of the audio track the player plays."""

    #: The levels grew, or the status changed.
    changed = Signal()

    #: Internal: (generation, kind, payload) from a worker to the GUI thread.
    _job_event = Signal(int, str, object)

    def __init__(
        self,
        player: Player,
        *,
        tools: FfmpegTools | Literal["auto"] | None = "auto",
        cache: LoudnessCache | Literal["auto"] | None = "auto",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._player = player
        self._tools = FfmpegTools.find() if tools == "auto" else tools
        self._cache = LoudnessCache() if cache == "auto" else cache
        self._enabled = False
        self._generation = 0
        self._path: Path | None = None
        #: The FFmpeg stream number whose levels are (being) measured.
        self._stream_index: int | None = None
        self._levels = Levels()
        self._status = LoudnessStatus.IDLE
        self._message = ""
        self._started = False
        self._tokens: list[CancelToken] = []
        self._threads: list[threading.Thread] = []
        self._shut_down = False

        self._job_event.connect(self._on_job_event, Qt.ConnectionType.QueuedConnection)
        player.file_loaded.connect(self._on_file_loaded)
        player.media_closed.connect(self._on_media_closed)
        player.media_info_changed.connect(self._on_media_info_changed)

    # -- public API ------------------------------------------------------------

    @property
    def levels(self) -> Levels:
        """The levels measured so far (empty when there are none)."""
        return self._levels

    @property
    def status(self) -> LoudnessStatus:
        return self._status

    @property
    def message(self) -> str:
        """Why there are no levels, for :attr:`LoudnessStatus.UNAVAILABLE` and FAILED."""
        return self._message

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        """Measure while enabled. Measuring that has started finishes either way."""
        self._enabled = enabled
        self._start_if_wanted()

    def shutdown(self) -> None:
        """Stop all workers. Called when the application closes."""
        self._shut_down = True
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
        self._path = Path(path)
        self._stream_index = None
        self._follow_audio_track(force=True)

    @Slot()
    def _on_media_closed(self) -> None:
        if self._shut_down:
            return
        self._path = None
        self._stream_index = None
        self._reset(LoudnessStatus.IDLE)

    @Slot()
    def _on_media_info_changed(self) -> None:
        if self._shut_down or self._path is None:
            return
        self._follow_audio_track(force=False)

    def _follow_audio_track(self, *, force: bool) -> None:
        """Measure the selected audio track, if it is not the one measured already."""
        info = self._player.media_info
        track = info.audio if info is not None else None
        index = track.stream_index if track is not None else None
        if not force and index == self._stream_index and self._status is not LoudnessStatus.IDLE:
            return
        self._stream_index = index
        if track is None:
            # No audio track is played. One may still be selected after the
            # file has loaded; its stream number then differs from None.
            self._reset(LoudnessStatus.NO_AUDIO, NO_AUDIO)
        elif index is None:
            self._reset(LoudnessStatus.UNAVAILABLE, EXTERNAL_TRACK)
        elif self._tools is None:
            self._reset(LoudnessStatus.UNAVAILABLE, FFMPEG_MISSING)
        else:
            self._reset(LoudnessStatus.MEASURING)
            self._start_if_wanted()

    # -- jobs ----------------------------------------------------------------------

    def _reset(self, status: LoudnessStatus, message: str = "") -> None:
        self._cancel_jobs()
        self._generation += 1  # results still on their way are dropped
        self._levels = Levels()
        self._status = status
        self._message = message
        self._started = False
        self.changed.emit()

    def _start_if_wanted(self) -> None:
        if (
            not self._enabled
            or self._started
            or self._status is not LoudnessStatus.MEASURING
            or self._path is None
            or self._stream_index is None
            or self._tools is None
        ):
            return
        self._started = True
        token = CancelToken()
        self._tokens.append(token)
        self._threads = [thread for thread in self._threads if thread.is_alive()]
        thread = threading.Thread(
            target=self._job,
            args=(self._generation, token, self._tools, self._path, self._stream_index,
                  self._player.start_time),
            daemon=True,
            name="tarkka-loudness",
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

    def _job(
        self,
        generation: int,
        token: CancelToken,
        tools: FfmpegTools,
        path: Path,
        stream_index: int,
        start_time: float,
    ) -> None:
        """Read or measure the levels. Runs in a worker thread."""

        def post(kind: str, payload: object) -> None:
            self._post(generation, token, kind, payload)

        try:
            key = cache_key(path)
            cached = self._cache.load(key, stream_index) if self._cache is not None else None
            if cached is not None:
                post(_CACHED, cached)
                return
            levels = Levels()

            def on_blocks(first: int, peak: bytes, rms: bytes) -> None:
                levels.put(first, peak, rms)
                post(_BLOCKS, (first, peak, rms))

            measure(tools, path, stream_index, on_blocks, start_time=start_time, token=token)
            levels.complete = True
            if self._cache is not None:
                self._cache.save(key, stream_index, levels)
            post(_DONE, None)
        except Cancelled:
            return
        except ExtractionError as exc:
            log.warning("Measuring the loudness of %s failed: %s", path.name, exc)
            post(_FAILED, f"{CANNOT_MEASURE}: {exc}.")
        except OSError as exc:
            post(_FAILED, f"{CANNOT_MEASURE}: cannot read {path.name}: {exc.strerror or exc}.")
        except Exception:
            log.exception("Measuring the loudness of %s failed", path)
            post(_FAILED, f"{CANNOT_MEASURE}.")

    @Slot(int, str, object)
    def _on_job_event(self, generation: int, kind: str, payload: object) -> None:
        if generation != self._generation or self._shut_down:
            return
        if kind == _BLOCKS:
            first, peak, rms = payload  # type: ignore[misc]
            self._levels.put(first, peak, rms)
        elif kind == _CACHED:
            assert isinstance(payload, Levels)
            self._levels = payload
            self._status = LoudnessStatus.READY
        elif kind == _DONE:
            self._levels.complete = True
            self._status = LoudnessStatus.READY
        elif kind == _FAILED:
            self._status = LoudnessStatus.FAILED
            self._message = str(payload)
        self.changed.emit()
