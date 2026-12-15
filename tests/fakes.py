# SPDX-License-Identifier: GPL-3.0-or-later
"""A stand-in for the playback engine, for testing UI and features without libmpv."""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget

from tarkka.core.audio_cleanup import CLEANUP_OFF, AudioCleanup
from tarkka.core.equalizer import FLAT, clamp_gains
from tarkka.core.media_info import AudioLevels, AudioTrackInfo, MediaInfo, VideoTrackInfo
from tarkka.core.picture import (
    ADJUSTMENT_NEUTRAL,
    Adjustment,
    ScalingMode,
    ScreenshotKind,
    clamp_adjustment,
)
from tarkka.core.player import Player, SubtitleTrackInfo
from tarkka.core.speech.recognition import VULKAN_FOLDER, VULKAN_LIBRARY
from tarkka.core.speed import NORMAL_SPEED, clamp_speed
from tarkka.core.subtitles.ffmpeg import FfmpegTools
from tarkka.core.view import FIT, VideoView

#: Video size reported by :meth:`FakePlayer.finish_loading` unless told otherwise.
DEFAULT_VIDEO_SIZE = (1280, 720)
#: Duration of one frame for :meth:`FakePlayer.step_frame` (25 frames per second).
FRAME_SECONDS = 0.04
#: Audio track reported by :meth:`FakePlayer.finish_loading` unless told otherwise.
DEFAULT_AUDIO_TRACK = AudioTrackInfo(
    id=1, codec="aac", channels=2, channel_layout="stereo", sample_rate=48000, selected=True
)


def default_media_info(
    path: Path | None,
    duration: float,
    video_size: tuple[int, int] | None,
    tracks: list[SubtitleTrackInfo],
) -> MediaInfo:
    """What :meth:`FakePlayer.finish_loading` reports: square pixels, one AAC track."""
    video = ()
    if video_size is not None:
        width, height = video_size
        video = (VideoTrackInfo(id=1, codec="h264", width=width, height=height, selected=True),)
    return MediaInfo(
        path=path,
        container="Matroska",
        duration=duration,
        video_tracks=video,
        audio_tracks=(DEFAULT_AUDIO_TRACK,),
        subtitle_tracks=tuple(tracks),
        audio_output="null",
    )


class FakePlayer(Player):
    """Records requests and reports state changes at once (synchronously).

    ``load()`` only starts loading; call :meth:`finish_loading` to complete it,
    the way an engine reports ``file_loaded`` a moment later.
    """

    def __init__(self) -> None:
        super().__init__()
        self._path: Path | None = None
        self._has_media = False
        self._duration = 0.0
        self._position = 0.0
        self._start_time = 0.0
        self._paused = True
        self._volume = 100.0
        self._muted = False
        self._tracks: list[SubtitleTrackInfo] = []
        #: The text of the tracks Tarkka made, by key (set_generated_subtitles).
        self.generated_srt: dict[str, str] = {}
        self._sid: int | None = None
        self._video_size: tuple[int, int] | None = None
        self._video_view = FIT
        self._scaling_mode = ScalingMode.SMOOTH
        self._adjustments = dict.fromkeys(Adjustment, ADJUSTMENT_NEUTRAL)
        self._speed = NORMAL_SPEED
        self._ab_loop: tuple[float | None, float | None] = (None, None)
        self.seeks: list[tuple[float, bool]] = []
        self.frame_steps: list[bool] = []
        self.screenshots: list[tuple[Path, ScreenshotKind]] = []
        #: When set, screenshots fail with this reason.
        self.screenshot_error: str | None = None
        self.views: list[VideoView] = []
        self.scaling_modes: list[ScalingMode] = []
        self._media_info: MediaInfo | None = None
        self._metering = False
        self._equalizer = FLAT
        self._cleanup = CLEANUP_OFF
        self.shut_down = False

    # -- test helpers ------------------------------------------------------------

    def finish_loading(
        self,
        path: Path | None = None,
        *,
        duration: float = 600.0,
        tracks: list[SubtitleTrackInfo] | None = None,
        start_time: float = 0.0,
        video_size: tuple[int, int] | None = DEFAULT_VIDEO_SIZE,
        media_info: MediaInfo | None = None,
    ) -> None:
        """Complete loading. ``media_info`` defaults to :func:`default_media_info`."""
        if path is not None:
            self._path = path
        self._has_media = True
        self.report_video_size(video_size)
        self._start_time = start_time
        self._tracks = list(tracks or [])
        self.generated_srt = {}
        if media_info is None:
            media_info = default_media_info(self._path, duration, video_size, self._tracks)
        self.report_media_info(media_info)
        self.subtitle_tracks_changed.emit(list(self._tracks))
        self.file_loaded.emit(str(self._path))
        self._duration = duration
        self.duration_changed.emit(duration)

    def fail_loading(self, message: str = "Could not play the file.") -> None:
        """As if the file being opened (or played) had failed: nothing is loaded."""
        self._forget_file()
        self.media_closed.emit()
        self.error_occurred.emit(message)

    def set_tracks(self, tracks: list[SubtitleTrackInfo]) -> None:
        self._tracks = list(tracks)
        self.subtitle_tracks_changed.emit(list(self._tracks))

    def report_video_size(self, size: tuple[int, int] | None) -> None:
        if size != self._video_size:
            self._video_size = size
            self.video_size_changed.emit(size)

    def report_media_info(self, info: MediaInfo | None) -> None:
        if info != self._media_info:
            self._media_info = info
            self.media_info_changed.emit()

    def report_audio_levels(self, levels: AudioLevels) -> None:
        """As if the engine had measured these levels (only while metering is on)."""
        if self._metering:
            self.audio_levels_changed.emit(levels)

    def report_position(self, seconds: float) -> None:
        """As if playback had reached this position."""
        self._position = seconds
        self.position_changed.emit(seconds)

    # -- Player interface ----------------------------------------------------------

    def load(self, path: Path) -> None:
        self._path = path
        self._has_media = False
        self.generated_srt = {}
        if self._tracks:
            self.set_tracks([])
        self.report_video_size(None)
        self.report_media_info(None)
        self.set_ab_loop(None, None)

    def unload(self) -> None:
        """Closes at once: pauses, clears and reports the file's state, then ``media_closed``."""
        if self._has_media or self._path is not None:
            self.pause()
        self._path = None
        self._forget_file()
        self.media_closed.emit()

    def _forget_file(self) -> None:
        self._has_media = False
        self._position = 0.0
        if self._duration != 0.0:
            self._duration = 0.0
            self.duration_changed.emit(0.0)
        self.generated_srt = {}
        if self._tracks:
            self.set_tracks([])
        if self._sid is not None:
            self.select_subtitle_track(None)
        self.report_video_size(None)
        self.set_ab_loop(None, None)
        self.report_media_info(None)

    def add_subtitle_file(self, path: Path) -> None:
        if not self._has_media:
            return
        track_id = max((track.id for track in self._tracks), default=0) + 1
        info = SubtitleTrackInfo(
            id=track_id, title=path.name, codec="subrip", external=True, path=path
        )
        self.set_tracks([*self._tracks, info])
        self.select_subtitle_track(track_id)

    def set_generated_subtitles(self, key: str, title: str, srt: str, language: str = "") -> None:
        if not self._has_media:
            return
        self.generated_srt[key] = srt
        old = next((info for info in self._tracks if info.generated_key == key), None)
        track_id = old.id if old else max((info.id for info in self._tracks), default=0) + 1
        info = SubtitleTrackInfo(
            id=track_id, title=title, language=language, codec="subrip", external=True,
            generated_key=key,
        )  # fmt: skip
        self.set_tracks([*(t for t in self._tracks if t is not old), info])

    def remove_generated_subtitles(self, key: str) -> None:
        self.generated_srt.pop(key, None)
        old = next((info for info in self._tracks if info.generated_key == key), None)
        if old is not None:
            if self._sid == old.id:
                self.select_subtitle_track(None)
            self.set_tracks([t for t in self._tracks if t is not old])

    @property
    def has_media(self) -> bool:
        return self._has_media

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def position(self) -> float:
        return self._position

    @property
    def start_time(self) -> float:
        return self._start_time

    @property
    def video_size(self) -> tuple[int, int] | None:
        return self._video_size

    @property
    def media_info(self) -> MediaInfo | None:
        return self._media_info

    @property
    def video_view(self) -> VideoView:
        return self._video_view

    def set_video_view(self, view: VideoView) -> None:
        self._video_view = view
        self.views.append(view)

    @property
    def scaling_mode(self) -> ScalingMode:
        return self._scaling_mode

    def set_scaling_mode(self, mode: ScalingMode) -> None:
        self._scaling_mode = mode
        self.scaling_modes.append(mode)

    def adjustment(self, kind: Adjustment) -> float:
        return self._adjustments[kind]

    def set_adjustment(self, kind: Adjustment, value: float) -> None:
        value = clamp_adjustment(value)
        if value != self._adjustments[kind]:
            self._adjustments[kind] = value
            self.adjustment_changed.emit(kind, value)

    def save_screenshot(self, path: Path, kind: ScreenshotKind) -> None:
        """Writes a small solid PNG at once (or fails with :attr:`screenshot_error`)."""
        self.screenshots.append((path, kind))
        if self.screenshot_error is not None:
            self.screenshot_failed.emit(str(path), self.screenshot_error)
            return
        image = QImage(4, 4, QImage.Format.Format_RGB888)
        image.fill(QColor(200, 100, 50))
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(str(path), "PNG")
        self.screenshot_saved.emit(str(path))

    @property
    def subtitle_tracks(self) -> list[SubtitleTrackInfo]:
        return list(self._tracks)

    @property
    def subtitle_track_id(self) -> int | None:
        return self._sid

    def select_subtitle_track(self, track_id: int | None) -> None:
        self._sid = track_id
        self.subtitle_track_changed.emit(track_id)

    def play(self) -> None:
        self._paused = False
        self.paused_changed.emit(False)

    def pause(self) -> None:
        self._paused = True
        self.paused_changed.emit(True)

    def stop(self) -> None:
        self.pause()
        self.seek(0.0)

    @property
    def paused(self) -> bool:
        return self._paused

    def seek(self, seconds: float, *, precise: bool = True) -> None:
        self.seeks.append((seconds, precise))
        self.report_position(max(0.0, seconds))

    def seek_relative(self, seconds: float) -> None:
        self.seek(self._position + seconds)

    def step_frame(self, forward: bool = True) -> None:
        self.frame_steps.append(forward)
        if self._has_media:
            self.pause()
            step = FRAME_SECONDS if forward else -FRAME_SECONDS
            self.report_position(max(0.0, self._position + step))

    @property
    def speed(self) -> float:
        return self._speed

    def set_speed(self, speed: float) -> None:
        speed = clamp_speed(speed)
        if speed != self._speed:
            self._speed = speed
            self.speed_changed.emit(speed)

    @property
    def ab_loop(self) -> tuple[float | None, float | None]:
        return self._ab_loop

    def set_ab_loop(self, start: float | None, end: float | None) -> None:
        loop = (start, end)
        if loop != self._ab_loop:
            self._ab_loop = loop
            self.ab_loop_changed.emit(start, end)

    @property
    def volume(self) -> float:
        return self._volume

    def set_volume(self, percent: float) -> None:
        self._volume = max(0.0, min(100.0, float(percent)))
        self.volume_changed.emit(self._volume)

    @property
    def muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self.muted_changed.emit(self._muted)

    @property
    def audio_metering(self) -> bool:
        return self._metering

    def set_audio_metering(self, enabled: bool) -> None:
        self._metering = bool(enabled)

    @property
    def equalizer_gains(self) -> tuple[float, ...]:
        return self._equalizer

    def set_equalizer_gains(self, gains: Sequence[float]) -> None:
        gains = clamp_gains(gains)
        if gains != self._equalizer:
            self._equalizer = gains
            self.equalizer_changed.emit(gains)

    @property
    def audio_cleanup(self) -> AudioCleanup:
        return self._cleanup

    def set_audio_cleanup(self, cleanup: AudioCleanup) -> None:
        if cleanup != self._cleanup:
            self._cleanup = cleanup
            self.audio_cleanup_changed.emit(cleanup)

    def create_video_widget(self, parent: QWidget | None = None) -> QWidget:
        widget = QWidget(parent)
        widget.setMinimumSize(160, 90)
        return widget

    def shutdown(self) -> None:
        self.shut_down = True


#: For tests that run :func:`fake_whisper_ffmpeg`, a script that Windows cannot start.
runs_fake_ffmpeg = pytest.mark.skipif(
    os.name == "nt", reason="the fake ffmpeg is a script started by its #! line"
)


def fake_whisper_ffmpeg(
    tmp_path: Path,
    stdout: list[str],
    *,
    stderr: str = "",
    code: int = 0,
    delay: float = 0,
    beam_search: bool = True,
    vulkan: bool = False,
    devices: tuple[str, ...] = ("0 = Fake Card (fake) | uma: 0 | fp16: 1",),
    gpu_fails: str = "",
) -> FfmpegTools:
    """An "ffmpeg" that prints the given lines and records how it was run.

    Its whisper filter has the bundled FFmpeg's ``beam_size`` option if
    ``beam_search`` is set. Each run is recorded in ``record.json`` (the
    last) and ``runs.jsonl`` (all).

    With ``vulkan``, a ggml Vulkan backend lies next to it (ADR 0037). When
    ``GGML_BACKEND_PATH`` is set, it writes ggml's start-up lines with
    ``devices`` (``ggml_vulkan: <device>``), as ggml does even without a
    model. ``gpu_fails`` makes the card fail: "load" (the backend does not
    load), "init" (whisper.cpp cannot set up the card and goes on without
    it) or "crash" (FFmpeg ends with an error after the lines).
    """
    options = "whisper AVOptions:\n  model     <string>  ..F.A...... Path to the model\n"
    if beam_search:
        options += "  beam_size <int>     ..F.A...... Beam search width (1: greedy)\n"
    script = tmp_path / "bin" / "ffmpeg"
    script.parent.mkdir(parents=True, exist_ok=True)
    if vulkan:
        backend = script.parent / VULKAN_FOLDER / VULKAN_LIBRARY
        backend.parent.mkdir(exist_ok=True)
        backend.write_bytes(b"")
    record = tmp_path / "record.json"
    runs = tmp_path / "runs.jsonl"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        "args = sys.argv[1:]\n"
        "ggml = os.environ.get('GGML_BACKEND_PATH')\n"
        "run = {'args': args, 'cwd': os.getcwd(), 'ggml': ggml}\n"
        f"json.dump(run, open({str(record)!r}, 'w'))\n"
        f"open({str(runs)!r}, 'a').write(json.dumps(run) + '\\n')\n"
        "if '-h' in args:\n"
        f"    print('Filter whisper\\n  Transcribe audio using whisper.cpp.\\n' + {options!r})\n"
        "    sys.exit(0)\n"
        "graph = args[args.index('-af') + 1] if '-af' in args else ''\n"
        "gpu = ':use_gpu=true:' in graph\n"
        "if ggml:\n"
        "    # ggml takes a relative path from the current folder, as dlopen does.\n"
        f"    if {gpu_fails!r} == 'load' or not os.path.isfile(ggml):\n"
        "        sys.stderr.write(f'load_backend: failed to load {ggml}: no Vulkan driver\\n')\n"
        "    else:\n"
        f"        sys.stderr.write('ggml_vulkan: Found {len(devices)} Vulkan devices:\\n')\n"
        f"        for device in {list(devices)!r}:\n"
        "            sys.stderr.write('ggml_vulkan: ' + device + '\\n')\n"
        "        sys.stderr.write(f'load_backend: loaded Vulkan backend from {ggml}\\n')\n"
        "if graph == 'whisper':\n"
        "    sys.stderr.write('[Parsed_whisper_0 @ 0x1] No whisper model path specified\\n')\n"
        "    sys.exit(1)\n"
        f"if gpu and {gpu_fails!r} == 'init':\n"
        "    sys.stderr.write('[Parsed_whisper_0 @ 0x1] whisper_backend_init_gpu: '\n"
        "                     'failed to initialize Vulkan backend\\n')\n"
        f"sys.stderr.write({stderr!r}); sys.stderr.flush()\n"
        f"for line in {stdout!r}:\n"
        "    print(line, flush=True)\n"
        f"    time.sleep({delay})\n"
        f"if gpu and {gpu_fails!r} == 'crash':\n"
        "    sys.stderr.write('[Parsed_whisper_0 @ 0x1] vk::DeviceLostError\\n')\n"
        "    sys.exit(134)\n"
        f"sys.exit({code})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return FfmpegTools(str(script), str(script))


def fake_ocr_ffmpeg(
    tmp_path: Path,
    frames: Sequence[tuple[float, str]] = (),
    *,
    stderr: str = "",
    code: int = 0,
    delay: float = 0,
    display: bytes = b"",
    has_filter: bool = True,
) -> FfmpegTools:
    """An "ffmpeg" with an ``ocr`` filter that prints the given frames, recording its runs.

    ``frames`` are (time in seconds, text), printed as the ``metadata``
    filter prints them (ADR 0038). A run that copies a stream to the data
    muxer (reading a DVB track's size) gets ``display`` as the packets.
    Each run is recorded in ``record.json`` (the last) and ``runs.jsonl``
    (all).
    """
    lines = []
    for number, (seconds, text) in enumerate(frames):
        lines.append(f"frame:{number:<4} pts:{round(seconds * 1e6):<7} pts_time:{seconds:g}")
        lines.append(f"lavfi.ocr.text={text}")
        lines.append("")
    script = tmp_path / "bin" / "ffmpeg"
    script.parent.mkdir(parents=True, exist_ok=True)
    record = tmp_path / "record.json"
    runs = tmp_path / "runs.jsonl"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys, time\n"
        "args = sys.argv[1:]\n"
        "run = {'args': args}\n"
        f"open({str(runs)!r}, 'a').write(json.dumps(run) + '\\n')\n"
        "if '-h' in args:\n"
        f"    print('Filter ocr\\n  Optical Character Recognition.' if {has_filter!r} "
        "else \"Unknown filter 'ocr'.\")\n"
        "    sys.exit(0)\n"
        "if 'data' in args:\n"
        f"    sys.stdout.buffer.write(bytes.fromhex({display.hex()!r})); sys.exit(0)\n"
        f"json.dump(run, open({str(record)!r}, 'w'))\n"
        f"sys.stderr.write({stderr!r}); sys.stderr.flush()\n"
        f"for line in {lines!r}:\n"
        "    print(line, flush=True)\n"
        f"    if line.startswith('lavfi'): time.sleep({delay})\n"
        f"sys.exit({code})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return FfmpegTools(str(script), str(script))
