# SPDX-License-Identifier: GPL-3.0-or-later
"""libmpv implementation of the :class:`~tarkka.core.player.Player` interface.

Threading: property observers and event callbacks run on python-mpv's event
thread. They do nothing but forward the raw value through the internal
``_backend_event`` signal, which is queued to the GUI thread. All state
changes and all public signals happen in the GUI thread, so receivers (also
plain Python callables, e.g. in future plugins) never run on an mpv thread.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

import mpv
from PySide6.QtCore import Qt, Signal, Slot

from tarkka.core.picture import ADJUSTMENT_NEUTRAL, Adjustment, ScalingMode, clamp_adjustment
from tarkka.core.player import Player, SubtitleTrackInfo
from tarkka.core.view import FIT, VideoView

if TYPE_CHECKING:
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

MAX_VOLUME = 100.0

#: Chroma scaler used whenever hardware decoding is enabled (ADR 0010).
HARDWARE_DECODING_CHROMA_SCALER = "bilinear"

#: Upscaler for ScalingMode.SHARP. Only ``scale`` changes between the modes:
#: ``cscale`` follows it with software decoding and stays bilinear with
#: hardware decoding (ADR 0010).
SHARP_SCALER = "nearest"

#: Added to ``video-zoom`` (a power of two). mpv multiplies the video size by
#: 2**zoom in single precision and truncates to whole pixels, so a scale such
#: as 3:1 could come out one pixel short. Widths measured at 1.1 to 3 times
#: were exact without it; it is a safeguard, far below one pixel even for 8K.
ZOOM_EPSILON = 1e-5

# Names of forwarded mpv events (property changes use the property name).
EVENT_FILE_LOADED = "event:file-loaded"
EVENT_LOAD_ERROR = "event:load-error"
EVENT_PLAYBACK_RESTART = "event:playback-restart"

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
    *(kind.value for kind in Adjustment),
)


def subtitle_tracks_from_track_list(track_list: Any) -> list[SubtitleTrackInfo]:
    """Convert mpv's ``track-list`` property into engine-neutral subtitle track infos."""
    tracks: list[SubtitleTrackInfo] = []
    for entry in track_list or []:
        if not isinstance(entry, dict) or entry.get("type") != "sub":
            continue
        external = bool(entry.get("external"))
        filename = entry.get("external-filename")
        ff_index = entry.get("ff-index")
        tracks.append(
            SubtitleTrackInfo(
                id=int(entry["id"]),
                title=str(entry.get("title") or ""),
                language=str(entry.get("lang") or ""),
                codec=str(entry.get("codec") or ""),
                external=external,
                path=Path(filename).absolute() if external and filename else None,
                # mpv reports FFmpeg's stream numbering; external files have
                # their own numbering, which means nothing for the media file.
                stream_index=int(ff_index) if not external and ff_index is not None else None,
                image_based=bool(entry.get("image")),
                default=bool(entry.get("default")),
                forced=bool(entry.get("forced")),
            )
        )
    return tracks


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
    ``video-pan-x/y`` (docs/decisions/0011).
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
            "osc": False,
            "ytdl": False,
            # Show subtitle files next to the video with the same base name.
            "sub_auto": "exact",
            # Size text subtitles relative to the fitted picture. mpv's default
            # (relative to the window) shrinks them to a few pixels while the
            # picture is zoomed in (ADR 0011).
            "sub_scale_with_window": False,
        }
        if audio_output is not None:
            options["ao"] = audio_output
        if hardware_decoding != "no":
            # mpv's default chroma scaler corrupted hardware-decoded (NV12)
            # frames after seeks in Qt's OpenGL context; bilinear chroma
            # scaling gave frames identical to software decoding (ADR 0010).
            options["cscale"] = HARDWARE_DECODING_CHROMA_SCALER

        self._has_media = False
        self._current_path: Path | None = None
        self._duration = 0.0
        self._position = 0.0
        self._start_time = 0.0
        self._subtitle_tracks: list[SubtitleTrackInfo] = []
        self._subtitle_track_id: int | None = None
        self._video_size: tuple[int, int] | None = None
        self._video_view = FIT
        self._scaling_mode = ScalingMode.SMOOTH
        self._adjustments = dict.fromkeys(Adjustment, ADJUSTMENT_NEUTRAL)
        self._paused = False
        self._eof = False
        self._volume = MAX_VOLUME
        self._muted = False
        self._video_widget: MpvVideoWidget | None = None
        self._shut_down = False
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
            EVENT_FILE_LOADED: self._on_file_loaded,
            EVENT_LOAD_ERROR: self._on_load_error,
            EVENT_PLAYBACK_RESTART: self._on_playback_restart,
        }
        for kind in Adjustment:
            self._handlers[kind.value] = lambda value, kind=kind: self._on_adjustment(kind, value)
        self._backend_event.connect(
            self._dispatch_backend_event, Qt.ConnectionType.QueuedConnection
        )

        self._mpv = mpv.MPV(log_handler=self._on_log, loglevel="warn", **options)
        # ScalingMode.SMOOTH restores mpv's own default upscaler.
        self._smooth_scaler = str(self._get_property("scale", "lanczos"))
        for name in OBSERVED_PROPERTIES:
            self._mpv.observe_property(name, self._forward_property)
        self._mpv.register_event_callback(self._forward_event)

    # -- Player interface: media -------------------------------------------

    def load(self, path: Path) -> None:
        self._current_path = path
        self._has_media = False
        self._eof = False
        self._start_time = 0.0
        # Tracks of the previous file must not be mistaken for the new file's.
        self._subtitle_tracks = []
        # Nor its size: the new size is then reported even when it is the same.
        self._on_video_out_params(None)
        self._command("loadfile", str(path), "replace")

    def add_subtitle_file(self, path: Path) -> None:
        if not self._has_media:
            log.debug("Ignoring subtitle file %s: no media loaded", path)
            return
        self._command("sub-add", str(path), "select")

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

    # -- Player interface: picture -----------------------------------------

    @property
    def video_view(self) -> VideoView:
        return self._video_view

    def set_video_view(self, view: VideoView) -> None:
        self._video_view = view
        # mpv only draws when the video widget asks it to, in the GUI thread,
        # so no frame is drawn with some of these set and others not.
        if view.scale is None:
            # mpv's own fit, exact to the pixel.
            self._set_property("video_unscaled", False)
            self._set_property("video_zoom", 0.0)
            self._set_property("video_pan_x", 0.0)
            self._set_property("video_pan_y", 0.0)
        else:
            # Unscaled is one video pixel per output pixel; zoom multiplies it.
            self._set_property("video_unscaled", True)
            self._set_property("video_zoom", math.log2(view.scale) + ZOOM_EPSILON)
            # mpv's pan moves the picture's centre away from the view's
            # centre, in units of the magnified picture's size.
            self._set_property("video_pan_x", 0.5 - view.center_x)
            self._set_property("video_pan_y", 0.5 - view.center_y)

    @property
    def scaling_mode(self) -> ScalingMode:
        return self._scaling_mode

    def set_scaling_mode(self, mode: ScalingMode) -> None:
        self._scaling_mode = mode
        scaler = SHARP_SCALER if mode is ScalingMode.SHARP else self._smooth_scaler
        self._set_property("scale", scaler)

    def adjustment(self, kind: Adjustment) -> float:
        return self._adjustments[kind]

    def set_adjustment(self, kind: Adjustment, value: float) -> None:
        self._set_property(kind.value, clamp_adjustment(value))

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

    # -- Player interface: lifecycle ---------------------------------------

    def create_video_widget(self, parent: QWidget | None = None) -> QWidget:
        if self._video_widget is not None:
            raise RuntimeError("The video widget has already been created")
        from tarkka.backends.mpv.video_widget import MpvVideoWidget

        self._video_widget = MpvVideoWidget(self._mpv, parent)
        return self._video_widget

    def shutdown(self) -> None:
        if self._shut_down:
            return
        # Pause first: tearing down the renderer stalls the playback loop for
        # a moment, and audio still playing then runs dry ("Audio device
        # underrun detected"). Setting the property returns once mpv applied it.
        self._set_property("pause", True)
        self._shut_down = True
        # The render context must be freed before the core is terminated.
        if self._video_widget is not None:
            self._video_widget.release_render_context()
        self._mpv.terminate()

    # -- internals ---------------------------------------------------------

    # After shutdown the mpv handle is gone; using it would crash the process,
    # so every call into mpv goes through these two guarded helpers.

    def _command(self, name: str, *args: Any) -> None:
        if self._shut_down:
            return
        try:
            self._mpv.command(name, *args)
        except (SystemError, RuntimeError, ValueError) as exc:
            # Commands can fail in harmless ways, e.g. seeking while a file
            # is still opening. Log instead of crashing the UI.
            log.debug("mpv command %s%r failed: %s", name, args, exc)

    def _set_property(self, name: str, value: Any) -> None:
        if self._shut_down:
            return
        try:
            setattr(self._mpv, name, value)
        except (SystemError, RuntimeError, ValueError, TypeError) as exc:
            log.debug("Setting mpv property %s=%r failed: %s", name, value, exc)

    def _get_property(self, name: str, default: Any = None) -> Any:
        if self._shut_down:
            return default
        try:
            value = getattr(self._mpv, name)
        except (AttributeError, SystemError, RuntimeError, ValueError) as exc:
            log.debug("Reading mpv property %s failed: %s", name, exc)
            return default
        return default if value is None else value

    # Runs on mpv's event thread: forward only, touch no state.

    def _forward_property(self, name: str, value: Any) -> None:
        self._backend_event.emit(name, value)

    def _forward_event(self, event: mpv.MpvEvent) -> None:
        event_id = event.event_id.value
        if event_id == mpv.MpvEventID.FILE_LOADED:
            self._backend_event.emit(EVENT_FILE_LOADED, None)
        elif event_id == mpv.MpvEventID.PLAYBACK_RESTART:
            self._backend_event.emit(EVENT_PLAYBACK_RESTART, None)
        elif event_id == mpv.MpvEventID.END_FILE:
            data = event.data
            if data is not None and data.reason == mpv.MpvEventEndFile.ERROR:
                self._backend_event.emit(EVENT_LOAD_ERROR, int(data.error))

    # Runs on the GUI thread.

    @Slot(str, object)
    def _dispatch_backend_event(self, name: str, value: Any) -> None:
        if self._shut_down:
            return
        handler = self._handlers.get(name)
        if handler is not None:
            handler(value)

    def _on_time_pos(self, value: float | None) -> None:
        if value is None:
            return
        self._position = float(value)
        self.position_changed.emit(self._position)

    def _on_duration(self, value: float | None) -> None:
        self._duration = float(value) if value is not None else 0.0
        self.duration_changed.emit(self._duration)

    def _on_pause(self, value: bool | None) -> None:
        self._paused = bool(value)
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
        tracks = subtitle_tracks_from_track_list(value)
        if tracks != self._subtitle_tracks:
            self._subtitle_tracks = tracks
            self.subtitle_tracks_changed.emit(list(tracks))

    def _on_sid(self, value: Any) -> None:
        # mpv reports False (or "no") when subtitles are off.
        track_id = value if isinstance(value, int) and not isinstance(value, bool) else None
        if track_id != self._subtitle_track_id:
            self._subtitle_track_id = track_id
            self.subtitle_track_changed.emit(track_id)

    def _on_video_out_params(self, value: Any) -> None:
        size = display_size_from_video_params(value)
        if size != self._video_size:
            self._video_size = size
            self.video_size_changed.emit(size)

    def _on_playback_restart(self, _value: None) -> None:
        # mpv does not report video-out-params again when a newly opened file
        # has the same parameters as the previous one; by the time playback
        # (re)starts they are set, so read them here too.
        self._on_video_out_params(self._get_property("video_out_params"))

    def _on_adjustment(self, kind: Adjustment, value: Any) -> None:
        if value is None:
            return
        value = float(value)
        if value != self._adjustments[kind]:
            self._adjustments[kind] = value
            self.adjustment_changed.emit(kind, value)

    def _on_file_loaded(self, _value: None) -> None:
        self._has_media = True
        self._eof = False
        self._start_time = self._read_start_time()
        self.file_loaded.emit(str(self._current_path or ""))

    def _on_load_error(self, error_code: int) -> None:
        self._has_media = False
        reason = _LOAD_ERRORS.get(error_code, f"mpv error {error_code}")
        name = self._current_path.name if self._current_path else "the file"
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

    @staticmethod
    def _on_log(level: str, component: str, message: str) -> None:
        severity = _LOG_LEVELS.get(level, logging.DEBUG)
        log.log(severity, "mpv/%s: %s", component, message.rstrip())
