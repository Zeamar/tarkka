# SPDX-License-Identifier: GPL-3.0-or-later
"""The playback engine interface that the UI talks to.

Backends (see ``tarkka.backends``) subclass :class:`Player`. The UI only uses
the methods and signals defined here, so a different engine can be plugged in
without touching UI code.

Contract for backends: signals are always emitted in the thread the player
object lives in (the GUI thread). A backend whose engine reports from other
threads must hand the events over to that thread first, so that receivers,
including plain Python callables, never run on an engine thread.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from tarkka.core.audio_cleanup import CLEANUP_OFF, AudioCleanup
from tarkka.core.equalizer import FLAT
from tarkka.core.media_info import MediaInfo
from tarkka.core.picture import Adjustment, ScalingMode, ScreenshotKind
from tarkka.core.view import FIT, VideoView

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget


@dataclass(frozen=True)
class SubtitleTrackInfo:
    """A subtitle track as the engine knows it (for choosing what is shown on screen)."""

    #: Engine-specific track id, passed back to :meth:`Player.select_subtitle_track`.
    id: int
    title: str = ""
    #: Language code as found in the file or file name ("eng", "fi", ...), or "".
    language: str = ""
    codec: str = ""
    #: True for a separate subtitle file, False for a track inside the media file.
    external: bool = False
    #: Path of an external subtitle file.
    path: Path | None = None
    #: Stream index inside the media file, numbered as FFmpeg numbers streams.
    stream_index: int | None = None
    #: Image-based subtitles (PGS, VobSub, DVB): the engine shows them, but
    #: they contain no text.
    image_based: bool = False
    default: bool = False
    forced: bool = False
    #: The key of a track Tarkka made (:meth:`Player.set_generated_subtitles`),
    #: or "" for the media's own tracks and subtitle files.
    generated_key: str = ""


class Player(QObject):
    """Abstract playback engine."""

    #: Playback position in seconds.
    position_changed = Signal(float)
    #: Media duration in seconds (0.0 when unknown).
    duration_changed = Signal(float)
    #: True when paused.
    paused_changed = Signal(bool)
    #: Volume in percent (0 to 100).
    volume_changed = Signal(float)
    #: True when muted.
    muted_changed = Signal(bool)
    #: A file finished loading and is ready to play. Argument: file path.
    file_loaded = Signal(str)
    #: Nothing is loaded any more: :meth:`unload` closed the media, or a file
    #: failed to open or to play (which also ends the file it replaced).
    #: Receivers return to their no-file state.
    media_closed = Signal()
    #: Playback reached the end of the file. The last frame stays visible.
    end_reached = Signal()
    #: Something went wrong. Argument: human-readable message.
    error_occurred = Signal(str)
    #: The subtitle tracks of the current media changed. Argument: list of
    #: :class:`SubtitleTrackInfo`.
    subtitle_tracks_changed = Signal(list)
    #: The subtitle track shown on screen changed. Argument: track id or None.
    subtitle_track_changed = Signal(object)
    #: The video's display size changed. Argument: (width, height) or None
    #: when there is no video (nothing loaded, or an audio file).
    video_size_changed = Signal(object)
    #: An image adjustment changed. Arguments: :class:`Adjustment`, new value.
    adjustment_changed = Signal(object, float)
    #: Playback speed changed. Argument: the factor (1.0 is normal speed).
    speed_changed = Signal(float)
    #: The A–B loop changed. Arguments: loop start and end in seconds, each
    #: None when not set. Playback loops only while both are set.
    ab_loop_changed = Signal(object, object)
    #: A screenshot was written. Argument: its path.
    screenshot_saved = Signal(str)
    #: A screenshot could not be taken or written. Arguments: the intended
    #: path, a human-readable reason.
    screenshot_failed = Signal(str, str)
    #: :attr:`media_info` changed (a file was opened, a track was selected or
    #: could not be played, the picture format became known).
    media_info_changed = Signal()
    #: New audio levels while metering is on (see :meth:`set_audio_metering`).
    #: Argument: :class:`~tarkka.core.media_info.AudioLevels`. Nothing is
    #: reported while no audio is being played (paused, no audio track).
    audio_levels_changed = Signal(object)
    #: The equalizer's gains changed. Argument: tuple of gains in dB, one per
    #: band of :data:`~tarkka.core.equalizer.EQUALIZER_BANDS`.
    equalizer_changed = Signal(object)
    #: The clean-up filters changed. Argument:
    #: :class:`~tarkka.core.audio_cleanup.AudioCleanup`.
    audio_cleanup_changed = Signal(object)

    # -- media -----------------------------------------------------------

    def load(self, path: Path) -> None:
        """Open a media file and start playing it. The A–B loop is cleared."""
        raise NotImplementedError

    def unload(self) -> None:
        """Close the current media (or the file being opened); nothing is loaded afterwards.

        Playback stops, and what belonged to the file is cleared and reported
        before :attr:`media_closed`: the duration (0.0), the subtitle tracks
        and the shown track, the video size, the media information and the
        A–B loop. Volume, mute, speed, image adjustments, the equalizer, the
        audio clean-up and audio metering stay. The next :meth:`load` starts
        playing, as after start-up.
        """
        raise NotImplementedError

    def add_subtitle_file(self, path: Path) -> None:
        """Add an external subtitle file to the current media and show it."""
        raise NotImplementedError

    def set_generated_subtitles(self, key: str, title: str, srt: str, language: str = "") -> None:
        """Add a subtitle track that Tarkka made, as SRT text, or replace the one with ``key``.

        It is listed in :attr:`subtitle_tracks` with ``generated_key`` set and
        ``language`` as its language (the menu shows it, as for other tracks), and
        is not shown until it is selected; a replaced track that was shown
        stays shown. The tracks go with the media.
        """
        raise NotImplementedError

    def remove_generated_subtitles(self, key: str) -> None:
        """Remove the track that :meth:`set_generated_subtitles` added with ``key``."""
        raise NotImplementedError

    @property
    def has_media(self) -> bool:
        """True when a file is loaded."""
        raise NotImplementedError

    @property
    def duration(self) -> float:
        """Duration in seconds, 0.0 when unknown."""
        raise NotImplementedError

    @property
    def position(self) -> float:
        """Current position in seconds."""
        raise NotImplementedError

    @property
    def start_time(self) -> float:
        """Media timestamp that the engine shows as position 0.0.

        Engines start their timeline at zero even when the timestamps in the
        file do not (MPEG-TS files, for example, often start at 1.4 s). Times
        read from the file directly must have this subtracted to match
        :attr:`position`. Valid after :attr:`file_loaded`.
        """
        return 0.0

    @property
    def video_size(self) -> tuple[int, int] | None:
        """Display size of the video in pixels, or None when there is no video.

        This is the size the frame is shown at 1:1: after aspect ratio
        correction (non-square pixels) and rotation.
        """
        return None

    @property
    def media_info(self) -> MediaInfo | None:
        """The open file's container, tracks and audio state; None when nothing is loaded.

        Valid from :attr:`file_loaded` on; details that become known later
        (the picture format once decoding starts, an audio track that cannot
        be played) are reported with :attr:`media_info_changed`.
        """
        return None

    # -- picture ---------------------------------------------------------

    @property
    def video_view(self) -> VideoView:
        """The zoom and pan last set with :meth:`set_video_view`."""
        return FIT

    def set_video_view(self, view: VideoView) -> None:
        """Show the frame fitted into the view, or magnified around a point.

        The caller keeps the view valid (see :class:`~tarkka.core.view.ViewGeometry`);
        the engine draws it as given. A scale is in output pixels, so
        ``VideoView(scale=1.0)`` shows one video pixel per screen pixel.
        """
        raise NotImplementedError

    @property
    def scaling_mode(self) -> ScalingMode:
        return ScalingMode.SMOOTH

    def set_scaling_mode(self, mode: ScalingMode) -> None:
        """Choose the scaling algorithm used when the picture is magnified."""
        raise NotImplementedError

    def adjustment(self, kind: Adjustment) -> float:
        """Current value of an image adjustment (0 leaves the picture unchanged)."""
        raise NotImplementedError

    def set_adjustment(self, kind: Adjustment, value: float) -> None:
        """Set an image adjustment; the value is clamped to its range. Applies live.

        The engine may apply the value a moment later, and may skip values
        that a newer one replaces before they are applied; each applied value
        is reported with :attr:`adjustment_changed`.
        """
        raise NotImplementedError

    def save_screenshot(self, path: Path, kind: ScreenshotKind) -> None:
        """Write a PNG of the current picture to ``path`` (see :class:`ScreenshotKind`).

        Returns at once; the file is written in the background and the result
        reported with :attr:`screenshot_saved` or :attr:`screenshot_failed`.
        Missing folders are created.
        """
        raise NotImplementedError

    # -- subtitles -------------------------------------------------------

    @property
    def subtitle_tracks(self) -> list[SubtitleTrackInfo]:
        """Subtitle tracks of the current media, embedded and external."""
        raise NotImplementedError

    @property
    def subtitle_track_id(self) -> int | None:
        """Id of the track shown on screen, or None when subtitles are off."""
        raise NotImplementedError

    def select_subtitle_track(self, track_id: int | None) -> None:
        """Show this track on screen; None turns subtitles off."""
        raise NotImplementedError

    # -- transport -------------------------------------------------------

    def play(self) -> None:
        """Start or resume playback. At the end of the file, restart from the beginning."""
        raise NotImplementedError

    def pause(self) -> None:
        raise NotImplementedError

    def toggle_pause(self) -> None:
        if self.paused:
            self.play()
        else:
            self.pause()

    def stop(self) -> None:
        """Pause and return to the start. The file stays loaded."""
        raise NotImplementedError

    @property
    def paused(self) -> bool:
        raise NotImplementedError

    def seek(self, seconds: float, *, precise: bool = True) -> None:
        """Seek to an absolute position.

        With ``precise=False`` the engine may jump to the nearest keyframe,
        which is much faster; use it while the user is scrubbing.
        """
        raise NotImplementedError

    def seek_relative(self, seconds: float) -> None:
        """Seek forwards (positive) or backwards (negative) precisely."""
        raise NotImplementedError

    def step_frame(self, forward: bool = True) -> None:
        """Show the next (or previous) video frame and pause."""
        raise NotImplementedError

    @property
    def speed(self) -> float:
        """Playback speed factor; 1.0 is normal speed."""
        return 1.0

    def set_speed(self, speed: float) -> None:
        """Set the playback speed (clamped to :data:`tarkka.core.speed.MIN_SPEED` … ``MAX_SPEED``).

        The speed stays when another file is opened.
        """
        raise NotImplementedError

    @property
    def ab_loop(self) -> tuple[float | None, float | None]:
        """The A–B loop's start and end in seconds; None where not set."""
        return (None, None)

    def set_ab_loop(self, start: float | None, end: float | None) -> None:
        """Loop between ``start`` and ``end`` (seconds); None clears a point.

        With only the start set nothing loops yet. When playback reaches the
        end it continues from the start. Playback that is already at or past
        the end is not moved: seek to the start to begin looping.
        """
        raise NotImplementedError

    # -- audio -----------------------------------------------------------

    @property
    def volume(self) -> float:
        raise NotImplementedError

    def set_volume(self, percent: float) -> None:
        raise NotImplementedError

    @property
    def muted(self) -> bool:
        raise NotImplementedError

    def set_muted(self, muted: bool) -> None:
        raise NotImplementedError

    @property
    def audio_metering(self) -> bool:
        return False

    def set_audio_metering(self, enabled: bool) -> None:
        """Measure the audio's level and report it with :attr:`audio_levels_changed`.

        The levels are those of the decoded audio after the clean-up filters
        and the equalizer, before volume and mute, timed to match what is
        being heard. Metering stays on across files.
        """
        raise NotImplementedError

    @property
    def equalizer_gains(self) -> tuple[float, ...]:
        """The equalizer's gains in dB, one per band (:data:`~tarkka.core.equalizer.FLAT`: off)."""
        return FLAT

    def set_equalizer_gains(self, gains: Sequence[float]) -> None:
        """Set the equalizer's gains (dB, one per band); applies live.

        The gains are clamped and rounded with
        :func:`~tarkka.core.equalizer.clamp_gains` and reported with
        :attr:`equalizer_changed` when they change. They stay across files.
        """
        raise NotImplementedError

    @property
    def audio_cleanup(self) -> AudioCleanup:
        """The clean-up filters that are on (:data:`~tarkka.core.audio_cleanup.CLEANUP_OFF`)."""
        return CLEANUP_OFF

    def set_audio_cleanup(self, cleanup: AudioCleanup) -> None:
        """Turn the clean-up filters on or off; applies live.

        They work on the audio before the equalizer. Changes are reported
        with :attr:`audio_cleanup_changed`; the filters stay across files.
        """
        raise NotImplementedError

    # -- lifecycle -------------------------------------------------------

    def create_video_widget(self, parent: QWidget | None = None) -> QWidget:
        """Create the widget that shows this player's video. Call once."""
        raise NotImplementedError

    def shutdown(self) -> None:
        """Release all engine resources. The player is unusable afterwards."""
        raise NotImplementedError
