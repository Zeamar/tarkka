# SPDX-License-Identifier: GPL-3.0-or-later
"""Speech recognition of the current media, as a transcript track (ADR 0034).

:class:`SpeechService` runs one recognition at a time in a worker thread.
Its lines go into a generated track of the
:class:`~tarkka.core.subtitles.store.SubtitleStore` as they are recognised,
so the transcript can be read and searched while it grows. A finished
transcript is kept in the :class:`~tarkka.core.speech.cache.TranscriptCache`
and comes back when the file is opened again; a stopped one keeps its lines
until another file is opened.

Whisper can also translate the speech into English (ADR 0039). The
translation is a track of its own, beside the transcript in the spoken
language, and kept in the cache apart from it, so that neither replaces
the other.

A finished or stopped transcript can be edited (ADR 0041). The service
keeps the edited transcript in the data folder with an ``edits``
:class:`~tarkka.core.speech.cache.TranscriptCache`, and opens a file with
it rather than with the recognised one; recognising again deletes it.

Recognition can run on a graphics card (ADR 0037). :class:`GpuDevices`
finds the cards once, when first asked. A run that fails on the card is run
again on the processor: :attr:`SpeechService.fell_back` says so at once, and
:attr:`SpeechService.gpu_failed` once the processor has done the work, so
that a failure that has nothing to do with the card (a damaged file fails on
the processor too) does not turn the card off.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, Literal

from PySide6.QtCore import QObject, Qt, Signal, Slot

from tarkka.core.player import Player
from tarkka.core.speech.cache import Transcript, TranscriptCache
from tarkka.core.speech.languages import language_name
from tarkka.core.speech.models import ModelStore, SpeechModel
from tarkka.core.speech.recognition import (
    GpuDevice,
    GpuFailed,
    Line,
    RecognitionError,
    find_gpu_devices,
    has_whisper,
    recognise,
    vulkan_backend,
)
from tarkka.core.subtitles.cache import cache_key
from tarkka.core.subtitles.edits import OrderedWriter, content_key
from tarkka.core.subtitles.ffmpeg import Cancelled, CancelToken, FfmpegTools
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore

log = logging.getLogger(__name__)

#: Keys of the transcript tracks in the subtitle store: the speech in its
#: own language, and translated into English (ADR 0039).
TRACK_KEY = "speech"
TRANSLATION_KEY = "speech:en"
#: The translation's language tag.
TRANSLATION_LANGUAGE = "en"
ACTIVITY = "Recognising speech"
TRANSLATING = "Translating speech"
SHUTDOWN_WAIT_S = 5


class GpuDevices(QObject):
    """The graphics cards that recognition can use, found once in a worker (ADR 0037).

    Looking runs FFmpeg with ggml's Vulkan backend, so it happens only when
    asked (:meth:`find`): while the user has not chosen the graphics card,
    no Vulkan driver is touched.
    """

    #: The cards were found (:attr:`devices` is no longer None).
    found = Signal()

    _result = Signal(object)

    def __init__(self, tools: FfmpegTools | None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tools = tools
        self._supported = tools is not None and vulkan_backend(tools) is not None
        self._devices: list[GpuDevice] | None = None if self._supported else []
        self._thread: threading.Thread | None = None
        self._result.connect(self._on_result, Qt.ConnectionType.QueuedConnection)

    @property
    def supported(self) -> bool:
        """Whether the FFmpeg has ggml's Vulkan backend (the release packages' has)."""
        return self._supported

    @property
    def devices(self) -> list[GpuDevice] | None:
        """The cards, dedicated ones first; None until they are found."""
        return self._devices

    @property
    def searching(self) -> bool:
        return self._thread is not None and self._devices is None

    def find(self) -> None:
        """Look for the cards, unless that has been done or is under way."""
        if self._devices is not None or self._thread is not None:
            return
        assert self._tools is not None
        self._thread = threading.Thread(
            target=self._find, args=(self._tools,), daemon=True, name="tarkka-speech-gpus"
        )
        self._thread.start()

    def shutdown(self) -> None:
        if self._thread is not None:
            self._thread.join(SHUTDOWN_WAIT_S)

    def _find(self, tools: FfmpegTools) -> None:
        devices = find_gpu_devices(tools)
        with contextlib.suppress(RuntimeError):  # being destroyed
            self._result.emit(devices)

    @Slot(object)
    def _on_result(self, devices: list[GpuDevice]) -> None:
        self._devices = devices
        self.found.emit()


class SpeechService(QObject):
    """Recognising the speech of the current media into a transcript track."""

    #: Whether recognition is available or running changed.
    changed = Signal()
    #: Recognition failed; the argument is a message for the user.
    failed = Signal(str)
    #: A transcript was completed; the argument is how long it took, in seconds.
    finished = Signal(float)
    #: Recognition on the graphics card failed and starts again on the
    #: processor; the argument says why (ADR 0037).
    fell_back = Signal(str)
    #: The processor recognised what failed on the graphics card, so the card
    #: was at fault; the argument says why it failed.
    gpu_failed = Signal(str)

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
        edits: TranscriptCache | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._player = player
        self._subtitles = subtitles
        self._tools = FfmpegTools.find() if tools == "auto" else tools
        self._models = models if models is not None else ModelStore()
        self._cache = cache
        #: Where edited transcripts are kept; None keeps them only while the file is open.
        self._edits = edits
        self._writer = OrderedWriter("tarkka-speech-edits")
        #: What is kept with each finished track's edits (no cues): track key → transcript.
        self._kept: dict[str, Transcript] = {}
        self._available: bool | None = None if self._tools is not None else False
        self._generation = 0
        self._token: CancelToken | None = None
        self._threads: list[threading.Thread] = []
        self._lines: list[Line] = []
        self._job: dict[str, Any] = {}
        self._offset = 0.0
        self._started = 0.0
        self.gpu = GpuDevices(self._tools, self)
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
    def translating(self) -> bool:
        """Whether the recognition that runs, or ran last, translates into English."""
        return bool(self._job.get("translate"))

    @property
    def models(self) -> ModelStore:
        return self._models

    def track(self, translated: bool = False) -> SubtitleTrack | None:
        """The transcript track of the current media, or its translation; finished or not."""
        return self._subtitles.track(track_key(translated))

    def tracks(self) -> list[SubtitleTrack]:
        """The transcript and the translation of the current media, those there are."""
        return [track for track in (self.track(False), self.track(True)) if track is not None]

    def edited(self, translated: bool = False) -> bool:
        """Whether the transcript of the current media, or its translation, has been edited."""
        track = self.track(translated)
        return track is not None and track.edited

    def start(
        self,
        stream_index: int,
        language: str,
        model: SpeechModel,
        gpu: GpuDevice | None = None,
        *,
        translate: bool = False,
    ) -> None:
        """Recognise one audio stream of the current media with a downloaded model.

        ``language`` is a Whisper language code, or "" to detect it. ``gpu``
        is the graphics card to use, or None for the processor. With
        ``translate``, the lines are translated into English; the model must
        be one that :attr:`~SpeechModel.translates`. Replaces an earlier
        transcript of the media, or an earlier translation.
        """
        if translate and not model.translates:
            raise ValueError(f"the {model.title} model cannot translate")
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
        key = track_key(translate)
        # A new transcript replaces the edited one too (ADR 0041).
        self._kept.pop(key, None)
        if self._edits is not None:
            self._writer.submit(partial(_delete_edits, self._edits, path, translate))
        self._job = {
            "stream": stream_index, "language": language, "model": model.id,
            "model_title": model.title, "device": gpu.name if gpu is not None else None,
            "translate": translate, "key": key,
        }  # fmt: skip
        # Replaces an earlier transcript in its place, and asks for it to be
        # shown: it is what the user is waiting for, and the panel shows its
        # progress and Stop button.
        track = SubtitleTrack(
            key=key, kind=TrackKind.GENERATED, title=_title(language, translated=translate),
            language=TRANSLATION_LANGUAGE if translate else "", status=TrackStatus.READY,
            activity=TRANSLATING if translate else ACTIVITY, progress=0.0, stop=self.stop,
        )  # fmt: skip
        self._subtitles.add_track(track)
        self._subtitles.request_track(key)
        self._started = time.monotonic()
        log.info(
            "Recognising speech with the %s model on %s, language: %s%s",
            model.title, _device_text(self._job["device"]),
            language_name(language) if language else "detected",
            ", translated into English" if translate else "",
        )  # fmt: skip
        token = self._token = CancelToken()
        self._spawn(
            self._recognise, self._generation, token, self._tools, path, stream_index, language,
            self._models.path(model.file), model.beam_size, vad, self._player.duration, gpu,
            translate,
        )  # fmt: skip
        self.changed.emit()

    def stop(self) -> None:
        """Stop the recognition; the lines recognised so far stay."""
        if self._token is None:
            return
        self._cancel()
        self._generation += 1  # lines still on their way are dropped
        track = self._job_track()
        if track is not None:
            if track.cues:
                self._finish_track(track, stopped=True)
            else:
                self._subtitles.remove_track(track.key)
        self.changed.emit()

    def shutdown(self) -> None:
        self._cancel()
        for thread in self._threads:
            thread.join(SHUTDOWN_WAIT_S)
        self._threads = []
        self._writer.flush(SHUTDOWN_WAIT_S)
        self.gpu.shutdown()

    # -- player events -----------------------------------------------------------

    @Slot(str)
    def _on_file_loaded(self, path: str) -> None:
        was_running = self.running
        self._cancel()
        self._generation += 1
        self._kept = {}
        if self._cache is not None or self._edits is not None:
            self._spawn(self._load_cached, self._generation, Path(path))
        if was_running:
            self.changed.emit()

    @Slot()
    def _on_media_closed(self) -> None:
        was_running = self.running
        self._cancel()
        self._generation += 1
        self._kept = {}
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
        """Post the media's transcripts: edited ones (ADR 0041) before those in the cache."""
        cache, edits = self._cache, self._edits
        try:
            edited_key = content_key(path) if edits is not None else ""
            cached_key = cache_key(path) if cache is not None else ""
        except OSError:
            return
        for translated in (False, True):
            transcript = edits.load(edited_key, translated=translated) if edits else None
            if transcript is None and cache is not None:
                transcript = cache.load(cached_key, translated=translated)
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
        duration: float,
        gpu: GpuDevice | None,
        translate: bool,
    ) -> None:
        def post(kind: str, payload: object) -> None:
            if not token.cancelled:
                self._post(generation, kind, payload)

        def run(device: GpuDevice | None) -> None:
            recognise(
                tools, path, stream_index, lambda line: post("line", line),
                model=model, vad_model=vad, language=language, beam_size=beam_size,
                duration=duration, on_progress=lambda f: post("progress", f), gpu=device,
                translate=translate, token=token,
            )  # fmt: skip

        try:
            try:
                run(gpu)
            except GpuFailed as exc:
                # Every failure on the card is logged here, also one found
                # before FFmpeg starts (a missing Vulkan backend).
                card = gpu.name if gpu is not None else "the graphics card"
                log.warning("Speech recognition on %s failed: %s", card, exc)
                post("restart", str(exc))
                run(None)
                post("gpu_failed", str(exc))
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
        track = self._job_track()
        if track is None:
            return
        if kind == "line":
            self._add_line(track, payload)
        elif kind == "restart":
            # The lines so far came from the graphics card; the processor starts over.
            self._lines = []
            self._job["device"] = None
            track.set_cues([])
            # detected again
            track.title = _title(self._job["language"], translated=self._job["translate"])
            track.progress = 0.0
            self._subtitles.track_changed(track.key)
            self.fell_back.emit(str(payload))
        elif kind == "gpu_failed":
            self.gpu_failed.emit(str(payload))
        elif kind == "progress":
            if track.progress is None or round(payload * 1000) != round(track.progress * 1000):
                track.progress = payload
                self._subtitles.track_changed(track.key)
        elif kind == "failed":
            self._token = None
            if track.cues:
                self._finish_track(track, stopped=True)
            else:
                self._subtitles.remove_track(track.key)
            self.changed.emit()
            self.failed.emit(str(payload))
        elif kind == "done":
            self._token = None
            elapsed = time.monotonic() - self._started
            log.info(
                "Speech recognised in %.1f s with the %s model on %s",
                elapsed, self._job["model_title"], _device_text(self._job["device"]),
            )  # fmt: skip
            self._finish_track(track, stopped=False)
            path = self._subtitles.media_path
            if self._cache is not None and path is not None:
                cues = [Cue(line.start, line.end, line.text, line.text) for line in self._lines]
                language = self._job["language"] or self._detected_language()
                transcript = Transcript(
                    self._job["stream"], language, self._job["model"], cues,
                    translated=self._job["translate"],
                )  # fmt: skip
                self._spawn(self._save, path, transcript)
            self.changed.emit()
            self.finished.emit(elapsed)

    def _add_line(self, track: SubtitleTrack, line: Line) -> None:
        self._lines.append(line)
        start, end = line.start - self._offset, line.end - self._offset
        track.add_cues([Cue(start, end, line.text, line.text)])
        translated = self._job["translate"]
        if (
            not self._job["language"]
            and line.language
            and track.title == _title("", translated=translated)
        ):
            track.title = _title(line.language, translated=translated)
        self._subtitles.track_changed(track.key)

    def _add_cached(self, transcript: Transcript) -> None:
        key = track_key(transcript.translated)
        if self._subtitles.track(key) is not None or (self.running and self._job["key"] == key):
            return
        offset = self._player.start_time
        track = SubtitleTrack(
            key=key, kind=TrackKind.GENERATED,
            language=TRANSLATION_LANGUAGE if transcript.translated else "",
            status=TrackStatus.READY,
        )  # fmt: skip
        track.set_cues(cue.shifted(-offset) for cue in transcript.cues)
        recognised = transcript.recognised
        track.allow_editing(
            self._on_edit,
            None if recognised is None else (cue.shifted(-offset) for cue in recognised),
        )
        kept = self._kept[key] = replace(transcript, cues=[], recognised=None)
        track.title = _title(
            kept.language, _notes(kept.stopped, track.edited), translated=kept.translated
        )
        self._subtitles.add_track(track)

    def _job_track(self) -> SubtitleTrack | None:
        """The track of the recognition that runs or ran last."""
        return self._subtitles.track(self._job["key"]) if self._job else None

    def _finish_track(self, track: SubtitleTrack, *, stopped: bool) -> None:
        """The track is complete, or as complete as it gets: it can be edited now."""
        job = self._job
        language = job.get("language") or self._detected_language()
        track.title = _title(language, _notes(stopped, False), translated=job["translate"])
        track.activity = ""
        track.progress = None
        track.stop = None
        self._kept[track.key] = Transcript(
            job["stream"], language, job["model"], [], translated=job["translate"],
            stopped=stopped,
        )  # fmt: skip
        track.allow_editing(self._on_edit)
        self._subtitles.track_changed(track.key)

    def _on_edit(self, track: SubtitleTrack) -> None:
        """Name the edited track, and keep its edits, or forget them when none are left."""
        kept = self._kept.get(track.key)
        if kept is None:
            return
        edited = track.edited
        track.title = _title(
            kept.language, _notes(kept.stopped, edited), translated=kept.translated
        )
        path = self._subtitles.media_path
        if self._edits is None or path is None:
            return
        if edited:
            offset = self._player.start_time
            transcript = replace(
                kept,
                cues=[cue.shifted(offset) for cue in track.cues],
                recognised=[cue.shifted(offset) for cue in track.recognised],
            )
            self._writer.submit(partial(_save_edits, self._edits, path, transcript))
        else:
            self._writer.submit(partial(_delete_edits, self._edits, path, kept.translated))

    def _detected_language(self) -> str:
        return next((line.language for line in self._lines if line.language), "")

    def _cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()
            self._token = None


def _save_edits(edits: TranscriptCache, path: Path, transcript: Transcript) -> None:
    try:
        edits.save(content_key(path), transcript)
    except OSError as exc:
        log.warning("Could not save the edited transcript: %s", exc)


def _delete_edits(edits: TranscriptCache, path: Path, translated: bool) -> None:
    try:
        edits.delete(content_key(path), translated=translated)
    except OSError as exc:
        log.warning("Could not remove the edited transcript: %s", exc)


def _notes(stopped: bool, edited: bool) -> str:
    """The notes after a transcript's language: ", stopped", ", edited" or both."""
    return (", stopped" if stopped else "") + (", edited" if edited else "")


def _device_text(device: str | None) -> str:
    return device if device is not None else "the processor"


def track_key(translated: bool) -> str:
    """The key of the transcript track, or of the translation's."""
    return TRANSLATION_KEY if translated else TRACK_KEY


def _title(language: str, note: str = "", *, translated: bool = False) -> str:
    """ "Speech (Finnish)", "Speech (Finnish, stopped)" or "Speech".

    A translation: "Speech (Finnish → English)", or "Speech (translated into
    English)" while the spoken language is not known.
    """
    if translated:
        source = f"{language_name(language)} → English" if language else "translated into English"
        return f"Speech ({source}{note})"
    details = (language_name(language) if language else "") + note
    return f"Speech ({details.lstrip(', ')})" if details else "Speech"
