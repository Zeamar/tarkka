# SPDX-License-Identifier: GPL-3.0-or-later
"""libmpv implementation of the :class:`~tarkka.core.player.Player` interface.

Threading: property observers and event callbacks run on python-mpv's event
thread. They do nothing but forward the raw value through the internal
``_backend_event`` signal, which is queued to the GUI thread. All state
changes and all public signals happen in the GUI thread, so receivers (also
plain Python callables, e.g. in future plugins) never run on an mpv thread.

The GUI thread is also mpv's render thread. Renderer options (image
adjustments, the scaler) are therefore changed without waiting for mpv, and
no synchronous call is made while such a change is under way
(docs/decisions/0021, :mod:`tarkka.backends.mpv.async_setter`).
"""

from __future__ import annotations

import logging
import re
import time
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import mpv
from PySide6.QtCore import Qt, QTimer, Signal, Slot

from tarkka.backends.mpv import cleanup as cleanup_filters
from tarkka.backends.mpv import equalizer
from tarkka.backends.mpv.async_setter import AsyncPropertySetter
from tarkka.backends.mpv.layout import FIT_LAYOUT, RenderLayout, render_layout
from tarkka.backends.mpv.library import BUILTIN_SCRIPT_OPTIONS, supported_options
from tarkka.backends.mpv.media_info import (
    audio_levels_from_metadata,
    decoder_codecs,
    media_info_from_properties,
)
from tarkka.backends.screenshot import ScreenshotWriter
from tarkka.core.audio_cleanup import CLEANUP_OFF, AudioCleanup, NoiseReduction
from tarkka.core.equalizer import FLAT, clamp_gains, is_flat
from tarkka.core.media_info import AudioLevels, MediaInfo
from tarkka.core.picture import (
    ADJUSTMENT_NEUTRAL,
    Adjustment,
    ScalingMode,
    ScreenshotKind,
    clamp_adjustment,
)
from tarkka.core.player import Player, SubtitleTrackInfo
from tarkka.core.speed import NORMAL_SPEED, clamp_speed
from tarkka.core.subtitles.ffmpeg import IMAGE_CODECS
from tarkka.core.view import FIT, VideoView

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QWidget

    from tarkka.backends.mpv.video_widget import MpvVideoWidget

log = logging.getLogger(__name__)

# libmpv error codes (client.h) that can end a file load, in user-facing words.
_LOAD_ERRORS: dict[int, str] = {
    -13: "loading failed",
    -14: "the audio output could not be initialised",
    -15: "the video output could not be initialised",
    -16: "the file contains no audio or video",
    -17: "the file format is not recognised or the file is damaged",
    -18: "system requirements are not met",
}

_LOG_LEVELS: dict[str, int] = {
    "fatal": logging.CRITICAL,
    "error": logging.ERROR,
    "warn": logging.WARNING,
    "info": logging.INFO,
}

#: Messages that mpv reports as errors but that are routine, logged at debug
#: level: (component, start of the message).
_ROUTINE_MESSAGES: tuple[tuple[str, str], ...] = (
    # FFmpeg's H.264 decoder, when a seek starts decoding at a keyframe that
    # refers to frames before it (open GOP); the next frames are whole again.
    ("ffmpeg/video", "h264: mmco: unref short failure"),
)

MAX_VOLUME = 100.0

#: Latency (ms) asked of PipeWire for the audio stream (mpv's
#: ``pipewire-buffer``). With a video track, every A–B loop round lets the
#: audio output run dry (mpv plays the old audio to the end before it starts
#: the new), and the silence lasts until PipeWire next asks for audio: two
#: 1024-sample periods (43 ms) at PipeWire's default. 20 ms makes the period
#: 512 samples and the gap 11 ms (ADR 0026). Only libmpv builds with PipeWire
#: output know the option; others leave it out.
PIPEWIRE_BUFFER_MS = 20

#: Chroma scaler used whenever hardware decoding is enabled (ADR 0010).
HARDWARE_DECODING_CHROMA_SCALER = "bilinear"

#: The style of text subtitles, in mpv's scaled pixels (1/720 of the fitted
#: picture's height). mpv's own defaults changed after 0.37 (size 55 to 38,
#: outline 3 to 1.65, bottom margin 22 to 34, side margin 25 to 19), so the
#: bundled libmpv 0.42 drew subtitles a third smaller than the system's 0.37;
#: Tarkka sets a style between the two (ADR 0011, follow-up 2026-12-23).
#: ``sub-border-size`` is the name in 0.37 and an alias in later versions.
SUBTITLE_STYLE = {
    "sub_font_size": 46,
    "sub_border_size": 2.3,
    "sub_margin_y": 28,
    "sub_margin_x": 22,
}

#: Upscaler for ScalingMode.SHARP. Only ``scale`` changes between the modes:
#: ``cscale`` follows it with software decoding and stays bilinear with
#: hardware decoding (ADR 0010).
SHARP_SCALER = "nearest"

#: ``scale`` for ScalingMode.SMOOTH and ``dscale`` where mpv's weight-table
#: scalers would draw garbage (see :func:`needs_lut_free_scalers`). Bilinear
#: uses the texture's own filtering and no weight table; so does SHARP_SCALER.
LUT_FREE_SCALER = "bilinear"
#: First libmpv version whose scaler weight table has no uninitialised padding.
SCALER_LUT_FIXED_IN = (0, 42)
#: GL_RENDERER of software rasterizers: mpv's own list (``is_software_gl`` in
#: video/out/opengl/common.c), and Windows' WARP. Exact names, then parts.
SOFTWARE_RENDERER_NAMES = ("Software Rasterizer", "Mesa X11", "Apple Software Renderer")
SOFTWARE_RENDERER_PARTS = ("llvmpipe", "softpipe", "Microsoft Basic Render Driver")

# Names of forwarded mpv events (property changes use the property name).
EVENT_FILE_LOADED = "event:file-loaded"
EVENT_LOAD_ERROR = "event:load-error"
EVENT_PLAYBACK_RESTART = "event:playback-restart"
EVENT_AUDIO_OUTPUT_FAILED = "event:audio-output-failed"
#: mpv (re)built the audio chain: a new file or audio track (ADR 0025).
EVENT_AUDIO_RECONFIG = "event:audio-reconfig"

OBSERVED_PROPERTIES = (
    "time-pos",
    "duration",
    "pause",
    "volume",
    "mute",
    "eof-reached",
    "track-list",
    "sid",
    "video-out-params",
    "speed",
    "ab-loop-a",
    "ab-loop-b",
    *(kind.value for kind in Adjustment),
    # Only to notice that the media information changed; it is read afresh.
    "video-params",
    "audio-params",
    "aid",
    "vid",
    "current-ao",
)
#: Properties whose change only means the media information must be read again.
MEDIA_INFO_PROPERTIES = ("video-params", "audio-params", "aid", "vid", "current-ao")
#: What mpv reports about the open file. After unload() these are ignored
#: until the next load(): reports still on their way describe the closed file.
FILE_EVENTS = frozenset(
    {
        "time-pos",
        "duration",
        "eof-reached",
        "track-list",
        "sid",
        "video-out-params",
        *MEDIA_INFO_PROPERTIES,
        EVENT_FILE_LOADED,
        EVENT_LOAD_ERROR,
        EVENT_PLAYBACK_RESTART,
        EVENT_AUDIO_OUTPUT_FAILED,
    }
)

#: Label of the audio filter that measures levels (docs/decisions/0017).
LEVEL_FILTER_LABEL = "tarkka-level"
#: FFmpeg's astats, statistics per audio frame (reset=1), only peak and RMS
#: per channel. It sits at the end of the user filter chain, after the
#: equalizer and before mpv's volume and mute, and passes the audio through
#: unchanged.
LEVEL_FILTER = (
    f"@{LEVEL_FILTER_LABEL}:lavfi=[astats=metadata=1:reset=1"
    ":measure_perchannel=Peak_level+RMS_level:measure_overall=none]"
)
LEVEL_PROPERTY = f"af-metadata/{LEVEL_FILTER_LABEL}"
#: How often the level filter's latest result is read while audio plays.
#: Only the latest audio frame's result can be read, and audio frames pass
#: the filter every 20-25 ms with a typical output, so slower reading skips
#: frames and with them short sounds (ADR 0017).
LEVEL_POLL_MS = 10
#: Used when mpv's ``audio-buffer`` cannot be read.
DEFAULT_LEVEL_DELAY = 0.2

#: How long closing waits for screenshots still being written.
SCREENSHOT_WRITE_TIMEOUT_MS = 10_000
#: How long a file waits for the video widget's render context before it is
#: opened anyway (without video output), e.g. when the widget is never shown.
RENDER_CONTEXT_WAIT_MS = 3000
#: A forward frame step not reported finished by then no longer blocks the next.
FRAME_STEP_TIMEOUT_MS = 1000

# Keys of work that waits while a renderer option change is under way; a
# newer request with the same key replaces the waiting one.
_IDLE_VIDEO_VIEW = "video-view"
_IDLE_MEDIA_INFO = "media-info"
_IDLE_LEVELS = "levels"
_IDLE_VIDEO_OUT_PARAMS = "video-out-params"
_IDLE_UNLOAD = "unload"
_IDLE_AUDIO_FILTERS = "audio-filters"
_IDLE_NOISE_STRENGTH = "noise-strength"


def is_software_renderer(renderer: str | None) -> bool:
    """Whether an OpenGL renderer (its GL_RENDERER string) draws on the CPU.

    An unknown renderer counts as software, as in mpv.
    """
    if not renderer:
        return True
    return renderer in SOFTWARE_RENDERER_NAMES or any(
        part in renderer for part in SOFTWARE_RENDERER_PARTS
    )


def libmpv_version(mpv_version: str) -> tuple[int, int]:
    """(major, minor) from mpv's ``mpv-version``; (0, 0) when it cannot be read.

    Releases read "mpv 0.37.0" or "mpv v0.42.0", builds from Git
    "mpv v0.41.0-305-g72d43dc9c9" (the release they build on).
    """
    match = re.search(r"(\d+)\.(\d+)", mpv_version)
    return (int(match[1]), int(match[2])) if match else (0, 0)


def needs_lut_free_scalers(renderer: str | None, mpv_version: str) -> bool:
    """Whether mpv's weight-table scalers would draw garbage (docs/decisions/0019).

    Separable scalers such as ``lanczos`` (mpv's ``scale``) and ``hermite``
    (``dscale``) read their weights from a table texture with RGBA texels.
    Before libmpv 0.42 the padding of a row of 6 weights (two texels) is left
    uninitialised. The shader never uses it, but with a software rasterizer
    such as Mesa's llvmpipe a NaN or Inf there spoils the weights the shader
    does use: rows and columns of the picture, or all of it, come out black,
    differently on each run. A GPU draws correctly whatever the padding holds.
    """
    return is_software_renderer(renderer) and libmpv_version(mpv_version) < SCALER_LUT_FIXED_IN


#: Subtitle tracks Tarkka makes are given to mpv as text in this address.
MEMORY_URL = "memory://"


def _shorten(arg: Any) -> Any:
    """A command argument for the log: not the whole text of a memory:// address."""
    if isinstance(arg, str) and arg.startswith(MEMORY_URL) and len(arg) > 60:
        return f"{arg[:40]}… ({len(arg)} characters)"
    return arg


def subtitle_tracks_from_track_list(
    track_list: Any, generated: Mapping[str, str] | None = None
) -> list[SubtitleTrackInfo]:
    """Convert mpv's ``track-list`` property into engine-neutral subtitle track infos.

    ``generated`` maps the ``memory://`` addresses of the tracks Tarkka made
    to their keys.
    """
    tracks: list[SubtitleTrackInfo] = []
    for entry in track_list or []:
        if not isinstance(entry, dict) or entry.get("type") != "sub":
            continue
        external = bool(entry.get("external"))
        filename = entry.get("external-filename")
        generated_key = ""
        if isinstance(filename, str) and filename.startswith(MEMORY_URL):
            generated_key = (generated or {}).get(filename, "")
            filename = None  # the address holds the whole text
        ff_index = entry.get("ff-index")
        codec = str(entry.get("codec") or "")
        tracks.append(
            SubtitleTrackInfo(
                id=int(entry["id"]),
                title=str(entry.get("title") or ""),
                language=str(entry.get("lang") or ""),
                codec=codec,
                external=external,
                path=Path(filename).absolute() if external and filename else None,
                # mpv reports FFmpeg's stream numbering; external files have
                # their own numbering, which means nothing for the media file.
                stream_index=int(ff_index) if not external and ff_index is not None else None,
                # By codec: mpv's "image" flag marks single-picture video
                # tracks (cover art), never image-based subtitles.
                image_based=codec in IMAGE_CODECS,
                default=bool(entry.get("default")),
                forced=bool(entry.get("forced")),
                generated_key=generated_key,
            )
        )
    return tracks


def loop_point_from_property(value: Any) -> float | None:
    """An ``ab-loop-a``/``ab-loop-b`` value in seconds; mpv reports ``"no"`` when unset."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def display_size_from_video_params(params: Any) -> tuple[int, int] | None:
    """The size a frame is shown at 1:1, from mpv's ``video-out-params``.

    ``dw``/``dh`` include aspect ratio correction. A rotation by 90 or 270
    degrees is reported separately when the video output rotates the picture
    itself (as the render API does), so width and height are swapped here.
    """
    if not isinstance(params, dict):
        return None
    width, height = params.get("dw"), params.get("dh")
    if not width or not height:
        return None
    if int(params.get("rotate") or 0) % 180 == 90:
        width, height = height, width
    return int(width), int(height)


class MpvPlayer(Player):
    """Player backed by libmpv.

    ``video_output`` and ``audio_output`` exist for tests, which run with
    ``"null"`` outputs. The application uses the defaults: ``"libmpv"`` video
    output (drawn by :class:`MpvVideoWidget`) and mpv's automatic audio output.

    ``hardware_decoding`` is passed to mpv's ``hwdec`` option. It defaults to
    software decoding because correct frames matter more than CPU load in an
    inspection tool (see docs/decisions/0005). With hardware decoding on,
    chroma is scaled bilinearly (docs/decisions/0010).

    Zoom and pan map to ``video-unscaled``, ``video-zoom`` and
    ``video-pan-x/y`` (docs/decisions/0011), laid out for the video widget's
    size so that the scale is exact (docs/decisions/0020). Screenshots are
    drawn through the render API by the video widget (docs/decisions/0014).
    With a software OpenGL renderer and libmpv before 0.42 the scalers are
    bilinear (docs/decisions/0019).

    Image adjustments and the scaler are set asynchronously: the setters
    return before mpv has applied the value, and quick successive values
    are merged (docs/decisions/0021). The new values are reported through
    ``adjustment_changed`` as before.

    ``unload()`` reports the closed state at once and stops mpv (``stop``,
    after pausing) once no renderer option change is under way. The video
    widget keeps its render context, so the next file opens without waiting.
    """

    #: Internal: (name, value) forwarded from mpv's threads to the GUI thread.
    _backend_event = Signal(str, object)

    def __init__(
        self,
        *,
        video_output: str = "libmpv",
        audio_output: str | None = None,
        hardware_decoding: str = "no",
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        options: dict[str, Any] = {
            "vo": video_output,
            "hwdec": hardware_decoding,
            # Keep the last frame at the end instead of unloading the file,
            # so the user can still seek back and inspect.
            "keep_open": "yes",
            "idle": "yes",
            "input_default_bindings": False,
            "input_vo_keyboard": False,
            # No user scripts, and none of mpv's built-in ones (ADR 0018). A
            # libmpv without Lua and JavaScript has none of these options,
            # not even load-scripts (ADR 0024).
            **dict.fromkeys(supported_options(("load-scripts", *BUILTIN_SCRIPT_OPTIONS)), False),
            # A shorter audio dropout where the A–B loop jumps back (ADR 0026).
            **dict.fromkeys(
                supported_options(("pipewire-buffer",), str(PIPEWIRE_BUFFER_MS)),
                PIPEWIRE_BUFFER_MS,
            ),
            # Show subtitle files next to the video with the same base name.
            "sub_auto": "exact",
            # Size text subtitles relative to the fitted picture. mpv's default
            # (relative to the window) shrinks them to a few pixels while the
            # picture is zoomed in (ADR 0011).
            "sub_scale_with_window": False,
            # The same text subtitles with every libmpv.
            **SUBTITLE_STYLE,
        }
        if audio_output is not None:
            options["ao"] = audio_output
        if hardware_decoding != "no":
            # mpv's default chroma scaler corrupted hardware-decoded (NV12)
            # frames after seeks in Qt's OpenGL context; bilinear chroma
            # scaling gave frames identical to software decoding (ADR 0010).
            options["cscale"] = HARDWARE_DECODING_CHROMA_SCALER

        self._has_media = False
        #: mpv's last report of a selected video track ("vid"). Not reset when
        #: a file is opened: mpv reports only changes, and the next video file
        #: may have the same track id.
        self._video_selected = False
        self._current_path: Path | None = None
        #: unload() closed the media; reports about a file are ignored until load().
        self._closed = False
        self._uses_render_api = video_output == "libmpv"
        #: A file waiting for the video widget's render context (see load()).
        self._pending_load: Path | None = None
        self._duration = 0.0
        self._position = 0.0
        self._start_time = 0.0
        self._subtitle_tracks: list[SubtitleTrackInfo] = []
        self._subtitle_track_id: int | None = None
        #: Tracks Tarkka made: key → the memory:// address of their text; the
        #: keys mpv has not yet reported the last change of, with the id of
        #: the track being removed; and the change to make next, (title, SRT
        #: text) or None to remove.
        self._generated: dict[str, str] = {}
        self._generated_busy: dict[str, int | None] = {}
        self._generated_next: dict[str, tuple[str, str, str] | None] = {}
        self._video_size: tuple[int, int] | None = None
        self._video_view = FIT
        self._scaling_mode = ScalingMode.SMOOTH
        #: Bilinear instead of weight-table scalers (see needs_lut_free_scalers).
        self._lut_free_scalers = False
        self._adjustments = dict.fromkeys(Adjustment, ADJUSTMENT_NEUTRAL)
        self._speed = NORMAL_SPEED
        self._ab_loop: tuple[float | None, float | None] = (None, None)
        self._paused = False
        #: Position when a forward frame step was sent; None when no step is under
        #: way. Further steps are dropped until the position moves on.
        self._step_from: float | None = None
        self._eof = False
        self._volume = MAX_VOLUME
        self._muted = False
        self._video_widget: MpvVideoWidget | None = None
        self._shut_down = False
        self._media_info: MediaInfo | None = None
        #: Codecs mpv can decode; read once, when first needed.
        self._decoders: frozenset[str] | None = None
        self._audio_output_failed = False
        self._metering = False
        self._equalizer = FLAT
        self._cleanup = CLEANUP_OFF
        #: The noise reduction strength in the ``af`` text of the noise
        #: filter; None while it is not in the chain. Changing the strength
        #: keeps that text, so that mpv keeps the filter and the noise it has
        #: learnt, and sets the strength with ``af-command`` (ADR 0027).
        self._noise_in_text: NoiseReduction | None = None
        #: Level readings waiting until the audio they measure is heard: (time, levels).
        self._level_queue: deque[tuple[float, AudioLevels]] = deque()
        #: The filter's last raw result; it stays the same while no audio is filtered.
        self._last_level_raw: Any = None
        self._handlers: dict[str, Any] = {
            "time-pos": self._on_time_pos,
            "duration": self._on_duration,
            "pause": self._on_pause,
            "volume": self._on_volume,
            "mute": self._on_mute,
            "eof-reached": self._on_eof_reached,
            "track-list": self._on_track_list,
            "sid": self._on_sid,
            "video-out-params": self._on_video_out_params,
            "speed": self._on_speed,
            "ab-loop-a": lambda value: self._on_ab_loop_point(0, value),
            "ab-loop-b": lambda value: self._on_ab_loop_point(1, value),
            EVENT_FILE_LOADED: self._on_file_loaded,
            EVENT_LOAD_ERROR: self._on_load_error,
            EVENT_PLAYBACK_RESTART: self._on_playback_restart,
            EVENT_AUDIO_OUTPUT_FAILED: self._on_audio_output_failed,
            EVENT_AUDIO_RECONFIG: self._on_audio_reconfig,
        }
        for name in MEDIA_INFO_PROPERTIES:
            self._handlers[name] = self._schedule_media_info_update
        self._handlers["vid"] = self._on_vid
        for kind in Adjustment:
            self._handlers[kind.value] = lambda value, kind=kind: self._on_adjustment(kind, value)
        self._backend_event.connect(
            self._dispatch_backend_event, Qt.ConnectionType.QueuedConnection
        )
        self._screenshot_writer = ScreenshotWriter(self)
        self._screenshot_writer.saved.connect(self.screenshot_saved)
        self._screenshot_writer.failed.connect(self.screenshot_failed)
        self._render_context_timer = QTimer(self)
        self._render_context_timer.setSingleShot(True)
        self._render_context_timer.timeout.connect(self._on_render_context_timeout)
        self._step_timer = QTimer(self)
        self._step_timer.setSingleShot(True)
        self._step_timer.setInterval(FRAME_STEP_TIMEOUT_MS)
        self._step_timer.timeout.connect(self._end_frame_step)
        # Several properties change together when a file opens; read once.
        self._media_info_timer = QTimer(self)
        self._media_info_timer.setSingleShot(True)
        self._media_info_timer.setInterval(0)
        self._media_info_timer.timeout.connect(self._request_media_info_update)
        self._level_timer = QTimer(self)
        self._level_timer.setInterval(LEVEL_POLL_MS)
        self._level_timer.timeout.connect(self._poll_levels)
        #: Renderer options: changed asynchronously, one at a time (ADR 0021).
        self._render_options = AsyncPropertySetter(self._send_property_async, self)

        self._mpv = mpv.MPV(log_handler=self._on_log, loglevel="warn", **options)
        # ScalingMode.SMOOTH restores mpv's own default upscaler.
        self._smooth_scaler = str(self._get_property("scale", "lanczos"))
        # The level filter sees audio this long before it is heard: mpv
        # filters ahead to fill the audio output's buffer (docs/decisions/0017).
        try:
            self._level_delay = float(self._get_property("audio_buffer", DEFAULT_LEVEL_DELAY))
        except (TypeError, ValueError):
            self._level_delay = DEFAULT_LEVEL_DELAY
        for name in OBSERVED_PROPERTIES:
            self._mpv.observe_property(name, self._forward_property)
        self._mpv.register_event_callback(self._forward_event)

    # -- Player interface: media -------------------------------------------

    def load(self, path: Path) -> None:
        if self._closed:
            # unload() paused; the next file plays, as after start-up.
            self._closed = False
            self._set_property("pause", False)
        self._current_path = path
        self._has_media = False
        self._eof = False
        self._start_time = 0.0
        self._audio_output_failed = False
        self._update_media_info()
        self._update_level_timer()
        # Tracks of the previous file must not be mistaken for the new file's,
        # and the empty list must be reported: a new file without subtitles
        # then reports no change, and the old tracks would stay in the menus.
        self._forget_generated_subtitles()
        self._set_subtitle_tracks([])
        # Nor its size: the new size is then reported even when it is the same.
        self._on_video_out_params(None)
        # mpv keeps the loop points (they are options) across files.
        self.set_ab_loop(None, None)
        self._end_frame_step()
        widget = self._video_widget
        if self._uses_render_api and widget is not None and not widget.has_render_context:
            # Without a render context mpv opens the file without video output
            # (a file without audio then fails). The widget creates it when it
            # is first shown, and again when Qt recreates its OpenGL context
            # during the first show; a file opened right away waits for that.
            log.debug("Waiting for the render context before opening %s", path)
            self._pending_load = path
            self._render_context_timer.start(RENDER_CONTEXT_WAIT_MS)
            return
        self._pending_load = None
        self._render_context_timer.stop()
        self._command("loadfile", str(path), "replace")

    def unload(self) -> None:
        if self._shut_down or self._closed:
            return
        self._closed = True
        self._current_path = None
        self._forget_file()
        # mpv is told once no renderer option change is under way (ADR 0021).
        self._render_options.when_idle(self._stop_engine, _IDLE_UNLOAD)
        self.media_closed.emit()

    def _stop_engine(self) -> None:
        if not self._closed:
            return  # a file opened since replaces the closed one
        # Pause first, as in shutdown(): audio still playing while mpv tears
        # down the video output runs dry ("Audio device underrun detected").
        self._set_property("pause", True)
        # mpv keeps the loop points (they are options).
        self.set_ab_loop(None, None)
        # Unloads the file and clears the playlist; with idle=yes mpv waits
        # for the next loadfile.
        self._command("stop")

    def _forget_file(self) -> None:
        """Nothing is loaded any more: clear and report what belonged to the file."""
        self._pending_load = None
        self._render_context_timer.stop()
        self._media_info_timer.stop()
        self._has_media = False
        self._eof = False
        self._start_time = 0.0
        self._position = 0.0
        self._audio_output_failed = False
        self._end_frame_step()
        self._update_level_timer()
        if self._duration != 0.0:
            self._duration = 0.0
            self.duration_changed.emit(0.0)
        self._forget_generated_subtitles()
        self._set_subtitle_tracks([])
        self._on_sid(None)
        self._on_video_out_params(None)
        if self._ab_loop != (None, None):
            self._ab_loop = (None, None)
            self.ab_loop_changed.emit(None, None)
        self._update_media_info()
        # mpv may not ask for another repaint after letting go of the last
        # frame, which would then stay in the widget.
        self._set_video_blank(True)

    def _set_video_blank(self, blank: bool) -> None:
        if self._video_widget is not None:
            self._video_widget.set_blank(blank)

    def add_subtitle_file(self, path: Path) -> None:
        if not self._has_media:
            log.debug("Ignoring subtitle file %s: no media loaded", path)
            return
        self._command("sub-add", str(path), "select")

    def set_generated_subtitles(self, key: str, title: str, srt: str, language: str = "") -> None:
        if not self._has_media:
            return
        if key in self._generated_busy:
            self._generated_next[key] = (title, srt, language)
            return
        url = MEMORY_URL + srt
        old = self._generated_track(key)
        if (
            self._generated.get(key) == url
            and old is not None
            and (old.title, old.language) == (title, language)
        ):
            return
        self._generated[key] = url
        self._generated_busy[key] = old.id if old is not None else None
        # mpv may report the track list before the selection, so ask it.
        if old is not None and self._get_property("sid") == old.id:
            # The new text first: the screen, and the transcript panel that
            # follows it, never see a moment without subtitles.
            added = self._command("sub-add", url, "select", title, language)
            self._command("sub-remove", old.id)
        else:
            if old is not None:
                self._command("sub-remove", old.id)
            # "auto": added, not shown
            added = self._command("sub-add", url, "auto", title, language)
        if not added:
            log.warning("mpv could not add the subtitle track %r", title)
            self._generated.pop(key, None)
            self._settle_generated_subtitles()

    def remove_generated_subtitles(self, key: str) -> None:
        if key in self._generated_busy:
            self._generated_next[key] = None
            return
        if self._generated.pop(key, None) is None:
            return
        old = self._generated_track(key)
        if old is not None:
            self._generated_busy[key] = old.id
            self._command("sub-remove", old.id)

    def _generated_track(self, key: str) -> SubtitleTrackInfo | None:
        return next((info for info in self._subtitle_tracks if info.generated_key == key), None)

    def _settle_generated_subtitles(self) -> None:
        """Make the next change to a track Tarkka made once mpv has reported the last one.

        A change is reported when the track with the new text is listed (its
        key comes from its address) and the old one is gone; mpv may give the
        new track the old one's id.
        """
        for key, old_id in list(self._generated_busy.items()):
            added = key not in self._generated or self._generated_track(key) is not None
            old_gone = not any(
                info.id == old_id and info.generated_key != key for info in self._subtitle_tracks
            )
            if not (added and old_gone):
                continue
            del self._generated_busy[key]
            if key in self._generated_next:
                change = self._generated_next.pop(key)
                if change is None:
                    self.remove_generated_subtitles(key)
                else:
                    self.set_generated_subtitles(key, *change)

    def _forget_generated_subtitles(self) -> None:
        """The tracks Tarkka made went with the media."""
        self._generated.clear()
        self._generated_busy.clear()
        self._generated_next.clear()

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

    # -- Player interface: picture -----------------------------------------

    @property
    def video_view(self) -> VideoView:
        return self._video_view

    def set_video_view(self, view: VideoView) -> None:
        self._video_view = view
        # Synchronous, so that no frame is drawn half-way, and therefore not
        # while a renderer option change is under way (ADR 0021). Only the
        # latest view waits.
        self._render_options.when_idle(self._apply_current_video_view, _IDLE_VIDEO_VIEW)

    def _apply_current_video_view(self) -> None:
        self._apply_video_view(self._video_view)

    def _apply_video_view(self, view: VideoView) -> None:
        """Lay the view out for the video widget's current size (ADR 0020)."""
        widget = self._video_widget
        output_size = widget.output_size() if widget is not None else None
        layout = render_layout(view, self._video_size, output_size)
        self._set_layout_options(layout)
        if widget is not None:
            widget.set_render_target(layout.target)

    def _set_layout_options(self, layout: RenderLayout) -> None:
        # mpv only draws when the video widget asks it to, in the GUI thread,
        # so no frame is drawn with some of these set and others not.
        # Unscaled is one video pixel per output pixel; zoom multiplies it.
        self._set_property("video_unscaled", layout.unscaled)
        self._set_property("video_zoom", layout.zoom)
        self._set_property("video_pan_x", layout.pan_x)
        self._set_property("video_pan_y", layout.pan_y)
        self._set_property("sub_scale", layout.subtitle_scale)
        self._set_property("sub_pos", layout.subtitle_position)

    @property
    def scaling_mode(self) -> ScalingMode:
        return self._scaling_mode

    def set_scaling_mode(self, mode: ScalingMode) -> None:
        self._scaling_mode = mode
        scaler = SHARP_SCALER if mode is ScalingMode.SHARP else self._smooth_scaler
        self._render_options.set("scale", scaler)

    def adjustment(self, kind: Adjustment) -> float:
        return self._adjustments[kind]

    def set_adjustment(self, kind: Adjustment, value: float) -> None:
        self._render_options.set(kind.value, clamp_adjustment(value))

    def save_screenshot(self, path: Path, kind: ScreenshotKind) -> None:
        # Drawn once the adjustments and the view set before have been applied.
        self._render_options.when_idle(lambda: self._save_screenshot_now(path, kind))

    def _save_screenshot_now(self, path: Path, kind: ScreenshotKind) -> None:
        image, reason = self._draw_screenshot(kind)
        if image is None:
            log.warning("Screenshot %s failed: %s", path, reason)
            self.screenshot_failed.emit(str(path), reason)
            return
        self._screenshot_writer.write(image, path)

    def _draw_screenshot(self, kind: ScreenshotKind) -> tuple[QImage | None, str]:
        widget = self._video_widget
        if widget is None or not self._has_media or self._video_size is None:
            return None, "there is no video picture"
        if kind is ScreenshotKind.VIEW:
            image = widget.grab_view()
        else:
            # A fitted view drawn into a target of the video's own size shows
            # every video pixel once. The settings change only for this one
            # offscreen drawing: the widget is not repainted in between.
            view = self._video_view
            subtitles_visible = bool(self._get_property("sub_visibility", True))
            self._set_layout_options(FIT_LAYOUT)
            self._set_property("sub_visibility", False)
            try:
                image = widget.render_offscreen(*self._video_size)
            finally:
                self._apply_video_view(view)
                self._set_property("sub_visibility", subtitles_visible)
        if image is None or image.isNull():
            return None, "the picture could not be read from the graphics card"
        return image, ""

    # -- Player interface: subtitles ---------------------------------------

    @property
    def subtitle_tracks(self) -> list[SubtitleTrackInfo]:
        return list(self._subtitle_tracks)

    @property
    def subtitle_track_id(self) -> int | None:
        return self._subtitle_track_id

    def select_subtitle_track(self, track_id: int | None) -> None:
        self._set_property("sid", "no" if track_id is None else int(track_id))

    # -- Player interface: transport ---------------------------------------

    def play(self) -> None:
        if self._has_media and self._eof:
            self.seek(0.0)
        self._set_property("pause", False)

    def pause(self) -> None:
        self._set_property("pause", True)

    def stop(self) -> None:
        self._set_property("pause", True)
        if self._has_media:
            self.seek(0.0)

    @property
    def paused(self) -> bool:
        return self._paused

    def seek(self, seconds: float, *, precise: bool = True) -> None:
        if not self._has_media:
            return
        self._command("seek", max(0.0, seconds), "absolute", "exact" if precise else "keyframes")

    def seek_relative(self, seconds: float) -> None:
        if not self._has_media:
            return
        self._command("seek", seconds, "relative", "exact")

    def step_frame(self, forward: bool = True) -> None:
        if not self._has_media:
            return
        if not forward:
            # An exact seek from the previous keyframe; mpv merges queued
            # seeks, so a held key goes back as fast as decoding allows.
            self._command("frame-back-step")
            return
        # mpv counts frame-step commands and plays until it has shown that
        # many frames. A held key repeats faster than most videos' frame rate,
        # so the count would grow and playback would go on for seconds after
        # the key is released. Steps are therefore sent one at a time: presses
        # while a step is under way are dropped.
        # The step has ended when the position moves to the next frame (mpv
        # merges the quick unpause and pause, so the pause state is no signal).
        if self._step_from is not None:
            return
        self._step_from = self._position
        self._step_timer.start()
        self._command("frame-step")

    def _end_frame_step(self) -> None:
        self._step_from = None
        self._step_timer.stop()

    @property
    def speed(self) -> float:
        return self._speed

    def set_speed(self, speed: float) -> None:
        self._set_property("speed", clamp_speed(speed))

    @property
    def ab_loop(self) -> tuple[float | None, float | None]:
        return self._ab_loop

    def set_ab_loop(self, start: float | None, end: float | None) -> None:
        self._set_property("ab_loop_a", "no" if start is None else max(0.0, float(start)))
        self._set_property("ab_loop_b", "no" if end is None else max(0.0, float(end)))

    # -- Player interface: audio -------------------------------------------

    @property
    def volume(self) -> float:
        return self._volume

    def set_volume(self, percent: float) -> None:
        self._set_property("volume", max(0.0, min(MAX_VOLUME, float(percent))))

    @property
    def muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        self._set_property("mute", bool(muted))

    @property
    def audio_metering(self) -> bool:
        return self._metering

    def set_audio_metering(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._metering or self._shut_down:
            return
        self._metering = enabled
        self._render_options.when_idle(self._set_audio_filters, _IDLE_AUDIO_FILTERS)
        self._update_level_timer()

    @property
    def equalizer_gains(self) -> tuple[float, ...]:
        return self._equalizer

    def set_equalizer_gains(self, gains: Sequence[float]) -> None:
        gains = clamp_gains(gains)
        if gains == self._equalizer or self._shut_down:
            return
        self._equalizer = gains
        self.equalizer_changed.emit(gains)
        # Synchronous calls: not while a renderer option change is under way.
        self._render_options.when_idle(self._set_audio_filters, _IDLE_AUDIO_FILTERS)

    @property
    def audio_cleanup(self) -> AudioCleanup:
        return self._cleanup

    def set_audio_cleanup(self, cleanup: AudioCleanup) -> None:
        if cleanup == self._cleanup or self._shut_down:
            return
        self._cleanup = cleanup
        self.audio_cleanup_changed.emit(cleanup)
        self._render_options.when_idle(self._set_audio_filters, _IDLE_AUDIO_FILTERS)

    # -- Player interface: lifecycle ---------------------------------------

    def create_video_widget(self, parent: QWidget | None = None) -> QWidget:
        if self._video_widget is not None:
            raise RuntimeError("The video widget has already been created")
        from tarkka.backends.mpv.video_widget import MpvVideoWidget

        self._video_widget = MpvVideoWidget(self._mpv, parent)
        # Direct: choose the scalers before mpv draws anything.
        self._video_widget.render_context_ready.connect(self._check_renderer)
        # Queued: open the file after initializeGL has returned.
        self._video_widget.render_context_ready.connect(
            self._open_pending_file, Qt.ConnectionType.QueuedConnection
        )
        # Direct: the widget is drawn right after with the new layout.
        self._video_widget.output_size_changed.connect(self._relayout_video_view)
        return self._video_widget

    def shutdown(self) -> None:
        if self._shut_down:
            return
        # Changes not sent yet no longer matter.
        self._render_options.close()
        # Pause first: tearing down the renderer stalls the playback loop for
        # a moment, and audio still playing then runs dry ("Audio device
        # underrun detected"). Setting the property returns once mpv applied it.
        self._set_property("pause", True)
        self._render_context_timer.stop()
        self._media_info_timer.stop()
        self._level_timer.stop()
        self._pending_load = None
        self._end_frame_step()
        if not self._screenshot_writer.wait(SCREENSHOT_WRITE_TIMEOUT_MS):
            log.warning("Closing before all screenshots were written")
        self._shut_down = True
        # The render context must be freed before the core is terminated.
        if self._video_widget is not None:
            self._video_widget.release_render_context()
        self._mpv.terminate()

    # -- internals ---------------------------------------------------------

    # After shutdown the mpv handle is gone; using it would crash the process,
    # so every call into mpv goes through these two guarded helpers.

    def _command(self, name: str, *args: Any) -> bool:
        """Run an mpv command; False if it failed."""
        if self._shut_down:
            return False
        try:
            self._mpv.command(name, *args)
        except (SystemError, RuntimeError, ValueError) as exc:
            # Commands can fail in harmless ways, e.g. seeking while a file
            # is still opening. Log instead of crashing the UI.
            shown = tuple(_shorten(arg) for arg in args)
            log.debug("mpv command %s%r failed: %s", name, shown, exc)
            return False
        return True

    def _set_property(self, name: str, value: Any) -> None:
        if self._shut_down:
            return
        try:
            setattr(self._mpv, name, value)
        except (SystemError, RuntimeError, ValueError, TypeError) as exc:
            log.debug("Setting mpv property %s=%r failed: %s", name, value, exc)

    def _send_property_async(self, name: str, value: Any, done: Callable[[], None]) -> bool:
        """Start setting a property without waiting; ``done()`` follows from mpv's thread."""
        if self._shut_down:
            return False

        # Runs on mpv's event thread.
        def finished(error: BaseException | None, _result: Any) -> None:
            if error is not None:
                log.debug("Setting mpv property %s=%r failed: %s", name, value, error)
            done()

        try:
            # The "set" command is the same as mpv_set_property_async(); both
            # are safe on the render thread. python-mpv offers only commands.
            self._mpv.command_async("set", name, value, callback=finished)
        except (SystemError, RuntimeError, ValueError, TypeError) as exc:
            log.debug("Setting mpv property %s=%r failed: %s", name, value, exc)
            return False
        return True

    def _get_property(self, name: str, default: Any = None) -> Any:
        if self._shut_down:
            return default
        try:
            value = getattr(self._mpv, name)
        except (AttributeError, SystemError, RuntimeError, ValueError) as exc:
            log.debug("Reading mpv property %s failed: %s", name, exc)
            return default
        return default if value is None else value

    @Slot()
    def _check_renderer(self) -> None:
        widget = self._video_widget
        if widget is None or self._lut_free_scalers:
            return
        version = str(self._get_property("mpv_version", ""))
        if needs_lut_free_scalers(widget.renderer, version):
            log.info(
                "%s with the software OpenGL renderer %r: scaling bilinearly (docs/decisions/0019)",
                version or "libmpv",
                widget.renderer,
            )
            self._use_lut_free_scalers()

    def _use_lut_free_scalers(self) -> None:
        # Set synchronously, not through _render_options (docs/decisions/0021):
        # this runs when the render context first appears, before a file is
        # opened, so no video output is active that mpv's core could wait for.
        self._lut_free_scalers = True
        self._smooth_scaler = LUT_FREE_SCALER
        self._set_property("dscale", LUT_FREE_SCALER)
        if self._scaling_mode is ScalingMode.SMOOTH:
            self._set_property("scale", LUT_FREE_SCALER)
        # cscale follows scale (nearest or bilinear) or is bilinear (ADR 0010).

    @Slot()
    def _open_pending_file(self) -> None:
        widget = self._video_widget
        if widget is not None and not widget.has_render_context:
            # A late notice: the context it announced has been released since
            # (Qt recreated the OpenGL context). Wait for the next one.
            return
        self._load_pending_file()

    def _on_render_context_timeout(self) -> None:
        if self._pending_load is not None:
            log.warning(
                "The video widget has no render context yet; opening %s without video output",
                self._pending_load,
            )
            self._load_pending_file()

    def _load_pending_file(self) -> None:
        path, self._pending_load = self._pending_load, None
        self._render_context_timer.stop()
        if path is not None and not self._shut_down:
            self._command("loadfile", str(path), "replace")

    # Runs on mpv's event thread: forward only, touch no state.

    def _forward_property(self, name: str, value: Any) -> None:
        self._backend_event.emit(name, value)

    def _forward_event(self, event: mpv.MpvEvent) -> None:
        event_id = event.event_id.value
        if event_id == mpv.MpvEventID.FILE_LOADED:
            self._backend_event.emit(EVENT_FILE_LOADED, None)
        elif event_id == mpv.MpvEventID.PLAYBACK_RESTART:
            self._backend_event.emit(EVENT_PLAYBACK_RESTART, None)
        elif event_id == mpv.MpvEventID.AUDIO_RECONFIG:
            self._backend_event.emit(EVENT_AUDIO_RECONFIG, None)
        elif event_id == mpv.MpvEventID.END_FILE:
            data = event.data
            if data is not None and data.reason == mpv.MpvEventEndFile.ERROR:
                self._backend_event.emit(EVENT_LOAD_ERROR, int(data.error))

    # Runs on the GUI thread.

    @Slot(str, object)
    def _dispatch_backend_event(self, name: str, value: Any) -> None:
        if self._shut_down or (self._closed and name in FILE_EVENTS):
            return
        handler = self._handlers.get(name)
        if handler is not None:
            handler(value)

    def _on_time_pos(self, value: float | None) -> None:
        if value is None:
            return
        self._position = float(value)
        if self._step_from is not None and self._position != self._step_from:
            self._end_frame_step()
        self.position_changed.emit(self._position)

    def _on_duration(self, value: float | None) -> None:
        self._duration = float(value) if value is not None else 0.0
        self.duration_changed.emit(self._duration)

    def _on_pause(self, value: bool | None) -> None:
        self._paused = bool(value)
        self._update_level_timer()
        self.paused_changed.emit(self._paused)

    def _on_volume(self, value: float | None) -> None:
        if value is None:
            return
        self._volume = float(value)
        self.volume_changed.emit(self._volume)

    def _on_mute(self, value: bool | None) -> None:
        self._muted = bool(value)
        self.muted_changed.emit(self._muted)

    def _on_eof_reached(self, value: bool | None) -> None:
        reached = bool(value)
        if reached and not self._eof:
            self._eof = True
            self.end_reached.emit()
        else:
            self._eof = reached

    def _on_track_list(self, value: Any) -> None:
        self._set_subtitle_tracks(subtitle_tracks_from_track_list(value, self._generated_urls()))
        self._schedule_media_info_update()
        self._settle_generated_subtitles()

    def _generated_urls(self) -> dict[str, str]:
        return {url: key for key, url in self._generated.items()}

    def _set_subtitle_tracks(self, tracks: list[SubtitleTrackInfo]) -> None:
        if tracks != self._subtitle_tracks:
            self._subtitle_tracks = tracks
            self.subtitle_tracks_changed.emit(list(tracks))

    def _on_sid(self, value: Any) -> None:
        # mpv reports False (or "no") when subtitles are off.
        track_id = value if isinstance(value, int) and not isinstance(value, bool) else None
        if track_id != self._subtitle_track_id:
            self._subtitle_track_id = track_id
            self.subtitle_track_changed.emit(track_id)

    def _on_vid(self, value: Any) -> None:
        self._schedule_media_info_update()
        # An id while a track plays, False ("no") without one, and the option's
        # value ("auto") while a file is opening, which says nothing yet.
        if value is False:
            self._video_selected = False
            # mpv does not ask for a repaint once it has no video, so the
            # previous file's last frame would stay until the next resize.
            self._set_video_blank(True)
        elif isinstance(value, int):
            self._video_selected = True
            if self._has_media:
                self._set_video_blank(False)

    def _on_video_out_params(self, value: Any) -> None:
        size = display_size_from_video_params(value)
        if size != self._video_size:
            self._video_size = size
            self._relayout_video_view()
            self.video_size_changed.emit(size)

    def _relayout_video_view(self) -> None:
        """Lay the current view out again after the video or widget size changed.

        Like :meth:`set_video_view`, this waits while a renderer option change
        is under way (ADR 0021). Called from ``paintGL``, the frame being drawn
        then still has the previous layout; the next one has the new.
        """
        if self._video_view.scale is not None:
            self._render_options.when_idle(self._apply_current_video_view, _IDLE_VIDEO_VIEW)

    def _on_speed(self, value: Any) -> None:
        if value is None:
            return
        speed = float(value)
        if speed != self._speed:
            self._speed = speed
            self.speed_changed.emit(speed)

    def _on_ab_loop_point(self, index: int, value: Any) -> None:
        points = list(self._ab_loop)
        points[index] = loop_point_from_property(value)
        loop = (points[0], points[1])
        if loop != self._ab_loop:
            self._ab_loop = loop
            self.ab_loop_changed.emit(*loop)

    def _on_playback_restart(self, _value: None) -> None:
        # mpv does not report video-out-params again when a newly opened file
        # has the same parameters as the previous one; by the time playback
        # (re)starts they are set, so read them here too.
        self._render_options.when_idle(self._read_video_out_params, _IDLE_VIDEO_OUT_PARAMS)
        # Levels measured before a seek are not going to be heard.
        self._level_queue.clear()
        # mpv recreated the audio filters from the af text.
        self._render_options.when_idle(self._sync_noise_strength, _IDLE_NOISE_STRENGTH)

    def _read_video_out_params(self) -> None:
        self._on_video_out_params(self._get_property("video_out_params"))

    def _on_adjustment(self, kind: Adjustment, value: Any) -> None:
        if value is None:
            return
        value = float(value)
        if value != self._adjustments[kind]:
            self._adjustments[kind] = value
            self.adjustment_changed.emit(kind, value)

    def _on_file_loaded(self, _value: None) -> None:
        self._set_video_blank(not self._video_selected)
        self._has_media = True
        self._eof = False
        self._start_time = self._read_start_time()
        self._request_media_info_update()
        self._update_level_timer()
        self.file_loaded.emit(str(self._current_path or ""))

    def _on_audio_output_failed(self, _value: None) -> None:
        self._audio_output_failed = True
        self._schedule_media_info_update()

    # -- audio filters: clean-up and equalizer (ADR 0025, 0027) -----------------

    def _on_audio_reconfig(self, _value: None) -> None:
        # A new file or audio track rebuilt the filters from the af text.
        self._render_options.when_idle(self._sync_noise_strength, _IDLE_NOISE_STRENGTH)

    def _set_audio_filters(self) -> None:
        """Set mpv's user filter chain: clean-up, equalizer bands (unless flat), level meter.

        One ``af set`` for the whole chain (mpv deprecates several filters in
        one ``af pre``). mpv rebuilds the chain in place, recreating only the
        entries whose text has changed, and the audio does not stop. The
        text always holds the current gains: mpv also recreates the filters
        from it after every seek, which loses values set by ``af-command``.
        """
        if self._shut_down:
            return
        cleanup = self._cleanup
        entries = cleanup_filters.filter_entries(replace(cleanup, noise=NoiseReduction.OFF))
        if cleanup.noise is NoiseReduction.OFF:
            self._noise_in_text = None
        else:
            if self._noise_in_text is None:
                self._noise_in_text = cleanup.noise
            entries.append(cleanup_filters.noise_entry(self._noise_in_text))
        if not is_flat(self._equalizer):
            entries.append(equalizer.filter_chain(self._equalizer))
        if self._metering:
            entries.append(LEVEL_FILTER)
        self._command("af", "set", ",".join(entries))
        self._sync_noise_strength()

    def _sync_noise_strength(self) -> None:
        """Give the noise filter the current strength if its af text has another one.

        Needed after the text was made and whenever mpv recreates the filter
        from it: a seek, a new file, another audio track.
        """
        noise = self._cleanup.noise
        if self._noise_in_text is not None and noise is not self._noise_in_text:
            self._command(*cleanup_filters.strength_command(noise))

    # -- media information and levels ----------------------------------------

    def _schedule_media_info_update(self, _value: Any = None) -> None:
        if self._has_media:
            self._media_info_timer.start()

    def _request_media_info_update(self) -> None:
        self._render_options.when_idle(self._update_media_info, _IDLE_MEDIA_INFO)

    def _update_media_info(self) -> None:
        """Read the media information afresh; report it when it changed."""
        info = None
        if self._has_media and not self._shut_down:
            if self._decoders is None:
                self._decoders = decoder_codecs(self._get_property("decoder_list"))
            track_list = self._get_property("track_list")
            path = self._current_path
            info = media_info_from_properties(
                path=path.absolute() if path is not None else None,
                file_format=self._get_property("file_format"),
                file_size=self._get_property("file_size"),
                duration=self._get_property("duration"),
                track_list=track_list,
                video_params=self._get_property("video_params"),
                audio_params=self._get_property("audio_params"),
                decoders=self._decoders,
                subtitle_tracks=subtitle_tracks_from_track_list(track_list, self._generated_urls()),
                audio_output=self._get_property("current_ao"),
                audio_output_failed=self._audio_output_failed,
            )
        if info != self._media_info:
            self._media_info = info
            self.media_info_changed.emit()

    def _update_level_timer(self) -> None:
        playing = self._has_media and not self._paused and not self._shut_down
        if self._metering and playing:
            if not self._level_timer.isActive():
                self._level_timer.start()
        else:
            self._level_timer.stop()
            # Paused audio is heard only after playback resumes, if at all.
            self._level_queue.clear()

    def _poll_levels_if_metering(self) -> None:
        if self._level_timer.isActive():
            self._poll_levels()

    def _poll_levels(self) -> None:
        if self._render_options.busy:
            # Read when the change has finished, if still metering: a level
            # reading is not worth a stall, and a long drag must not stop the meter.
            self._render_options.when_idle(self._poll_levels_if_metering, _IDLE_LEVELS)
            return
        now = time.monotonic()
        raw = self._get_property(LEVEL_PROPERTY)
        # The result stays the same while no new audio passes the filter
        # (between audio frames, at the end, after a seek until new audio).
        if raw is not None and raw != self._last_level_raw:
            self._last_level_raw = raw
            levels = audio_levels_from_metadata(raw)
            if levels is not None:
                self._level_queue.append((now, levels))
        # Pass on every reading that is due, not only the latest: a late
        # timer must not drop the frame with a short sound in it.
        while self._level_queue and self._level_queue[0][0] <= now - self._level_delay:
            self.audio_levels_changed.emit(self._level_queue.popleft()[1])

    def _on_load_error(self, error_code: int) -> None:
        reason = _LOAD_ERRORS.get(error_code, f"mpv error {error_code}")
        name = self._current_path.name if self._current_path else "the file"
        # mpv has ended the file it replaced, or the one that was playing.
        self._forget_file()
        self.media_closed.emit()
        self.error_occurred.emit(f"Could not play {name}: {reason}.")

    def _read_start_time(self) -> float:
        """mpv's timeline starts at the demuxer's start time (``rebase-start-time``)."""
        if self._shut_down:
            return 0.0
        try:
            value = self._mpv.demuxer_start_time
        except (AttributeError, SystemError, RuntimeError, ValueError) as exc:
            log.debug("Could not read demuxer-start-time: %s", exc)
            return 0.0
        return float(value) if value is not None else 0.0

    # Runs on mpv's threads.
    def _on_log(self, level: str, component: str, message: str) -> None:
        # At its verbose level mpv logs the whole text of a memory:// track it
        # opens, line by line (ADR 0035): thousands of messages for each update
        # of a long transcript, which crowd the GUI thread out of the GIL.
        if component == "memory" and level in ("v", "debug", "trace"):
            return
        severity = _LOG_LEVELS.get(level, logging.DEBUG)
        if any(component == c and message.startswith(m) for c, m in _ROUTINE_MESSAGES):
            severity = logging.DEBUG
        log.log(severity, "mpv/%s: %s", component, message.rstrip())
        # mpv gives up on the audio device with this message and deselects
        # the audio track, just as when the audio cannot be decoded.
        if component == "cplayer" and "audio device" in message and level in ("error", "fatal"):
            self._backend_event.emit(EVENT_AUDIO_OUTPUT_FAILED, None)
