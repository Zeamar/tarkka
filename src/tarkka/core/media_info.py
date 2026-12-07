# SPDX-License-Identifier: GPL-3.0-or-later
"""What the engine knows about the open file: container, tracks and audio state.

:class:`MediaInfo` is a snapshot, built by the backend from engine-specific
data (see :attr:`tarkka.core.player.Player.media_info`). Names of codecs,
pixel formats and colour properties are the engine's short names
(``"h264"``, ``"yuv420p10"``, ``"bt.709"``); the container name is meant
for people (``"Matroska"``, ``"MP4"``).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tarkka.core.player import SubtitleTrackInfo


@dataclass(frozen=True)
class VideoTrackInfo:
    """A video track. Picture details are known only for the track being decoded."""

    id: int
    codec: str = ""
    #: The decoder's long name, e.g. "H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10".
    codec_description: str = ""
    title: str = ""
    language: str = ""
    #: Size of the stored frames in pixels.
    width: int | None = None
    height: int | None = None
    #: Size after aspect ratio correction (non-square pixels), before rotation.
    display_width: int | None = None
    display_height: int | None = None
    #: Clockwise rotation in degrees that the player applies (0, 90, 180, 270).
    rotation: int = 0
    #: Frames per second as stored in the container, None when unknown.
    fps: float | None = None
    pixel_format: str = ""
    #: Bits per colour component, from the pixel format.
    bit_depth: int | None = None
    color_matrix: str = ""
    primaries: str = ""
    #: Transfer characteristics (gamma curve), e.g. "bt.1886", "pq", "hlg".
    transfer: str = ""
    #: "limited" (TV range) or "full" (PC range).
    color_range: str = ""
    #: Bits per second, when the container states it.
    bitrate: int | None = None
    #: True for the track being shown.
    selected: bool = False
    #: Whether the engine has a decoder for the codec; None when unknown.
    decodable: bool | None = None
    #: Cover art or another still picture rather than moving video.
    still_image: bool = False
    default: bool = False
    external: bool = False

    @property
    def stored_size(self) -> tuple[int, int] | None:
        if self.width and self.height:
            return (self.width, self.height)
        return None

    @property
    def display_size(self) -> tuple[int, int] | None:
        """Size shown at 1:1 after aspect ratio correction, before rotation."""
        if self.display_width and self.display_height:
            return (self.display_width, self.display_height)
        return self.stored_size


@dataclass(frozen=True)
class AudioTrackInfo:
    """An audio track."""

    id: int
    codec: str = ""
    #: The decoder's long name, e.g. "AAC (Advanced Audio Coding)".
    codec_description: str = ""
    title: str = ""
    language: str = ""
    channels: int | None = None
    #: Channel layout name, e.g. "stereo" or "5.1(side)"; "" when unknown.
    channel_layout: str = ""
    sample_rate: int | None = None
    #: Bits per second, when the container states it.
    bitrate: int | None = None
    #: True for the track being decoded and played.
    selected: bool = False
    #: Whether the engine has a decoder for the codec; None when unknown.
    decodable: bool | None = None
    default: bool = False
    external: bool = False
    #: FFmpeg's number for the stream within the media file; None for an
    #: external track or when the engine does not say.
    stream_index: int | None = None


class AudioStatus(enum.Enum):
    """Whether the file's audio reaches the audio output."""

    #: The file has no audio track.
    NO_TRACK = "no-track"
    #: The file has audio, but it cannot be decoded (no decoder, or it failed).
    CANNOT_DECODE = "cannot-decode"
    #: The audio could be decoded, but the audio device could not be opened.
    NO_OUTPUT = "no-output"
    #: An audio track is being played.
    PLAYING = "playing"


@dataclass(frozen=True)
class MediaInfo:
    """The open file as the engine sees it."""

    path: Path | None = None
    #: Container format for people, e.g. "Matroska", "WebM", "MP4", "MPEG-TS".
    container: str = ""
    #: File size in bytes.
    file_size: int | None = None
    #: Duration in seconds.
    duration: float | None = None
    video_tracks: tuple[VideoTrackInfo, ...] = ()
    audio_tracks: tuple[AudioTrackInfo, ...] = ()
    subtitle_tracks: tuple[SubtitleTrackInfo, ...] = ()
    #: The audio output in use (e.g. "pipewire"), "" when none is open.
    audio_output: str = ""
    #: The audio output could not be opened for this file.
    audio_output_failed: bool = False

    @property
    def bitrate(self) -> int | None:
        """Overall bits per second: file size over duration."""
        if not self.file_size or not self.duration or self.duration <= 0:
            return None
        return round(self.file_size * 8 / self.duration)

    @property
    def video(self) -> VideoTrackInfo | None:
        """The video track being shown, or else the first moving one."""
        for track in self.video_tracks:
            if track.selected:
                return track
        for track in self.video_tracks:
            if not track.still_image:
                return track
        return None

    @property
    def has_moving_picture(self) -> bool:
        """Whether there is video to watch, not just nothing or a still image (cover art)."""
        video = self.video
        return video is not None and not video.still_image

    @property
    def audio(self) -> AudioTrackInfo | None:
        """The audio track being played, or None."""
        for track in self.audio_tracks:
            if track.selected:
                return track
        return None

    @property
    def audio_status(self) -> AudioStatus:
        if not self.audio_tracks:
            return AudioStatus.NO_TRACK
        if self.audio is not None:
            return AudioStatus.PLAYING
        if self.audio_output_failed and any(t.decodable is not False for t in self.audio_tracks):
            return AudioStatus.NO_OUTPUT
        return AudioStatus.CANNOT_DECODE


@dataclass(frozen=True)
class ChannelLevel:
    """Signal level of one audio channel in dBFS (0 is full scale, -inf is silence)."""

    peak_db: float
    rms_db: float


@dataclass(frozen=True)
class AudioLevels:
    """Levels of the decoded audio, before the player's volume and mute."""

    channels: tuple[ChannelLevel, ...]


def audio_problem(info: MediaInfo | None) -> str:
    """Why the file's audio is not heard, in a few words; "" when it is played.

    Used for on-screen messages and the level meter, so a silent file can be
    told from a muted or misrouted system.
    """
    if info is None:
        return ""
    status = info.audio_status
    if status is AudioStatus.NO_TRACK:
        return "No audio track"
    if status is AudioStatus.NO_OUTPUT:
        return "No audio output: the audio device could not be opened"
    if status is AudioStatus.CANNOT_DECODE:
        codecs = sorted({t.codec for t in info.audio_tracks if t.decodable is False and t.codec})
        if codecs:
            return f"Audio cannot be decoded: no decoder for {', '.join(codecs)}"
        if any(t.decodable is False for t in info.audio_tracks):
            return "Audio cannot be decoded: unknown codec"
        return "Audio cannot be decoded"
    return ""
