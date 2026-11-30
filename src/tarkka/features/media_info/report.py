# SPDX-License-Identifier: GPL-3.0-or-later
"""The media information as sections of labelled values, and as plain text.

Pure functions without Qt, used by the dialog and its Copy button.
"""

from __future__ import annotations

from dataclasses import dataclass

from tarkka.core.media_info import (
    AudioStatus,
    AudioTrackInfo,
    MediaInfo,
    VideoTrackInfo,
)
from tarkka.core.player import SubtitleTrackInfo
from tarkka.core.timefmt import format_time

NO_FILE_TEXT = "No file is open."


@dataclass(frozen=True)
class Section:
    """A heading with (label, value) rows; ``note`` is a problem to point out."""

    title: str
    rows: tuple[tuple[str, str], ...] = ()
    note: str = ""


def format_size(size: int) -> str:
    """Bytes in decimal units with the exact count: ``"12.3 MB (12,345,678 bytes)"``."""
    if size < 1000:
        return f"{size} bytes"
    value = float(size)
    for unit in ("kB", "MB", "GB", "TB"):
        value /= 1000
        if value < 1000 or unit == "TB":
            break
    return f"{value:.1f} {unit} ({size:,} bytes)"


def format_bitrate(bits_per_second: int) -> str:
    return f"{round(bits_per_second / 1000):,} kb/s"


def format_fps(fps: float) -> str:
    """``25.0`` → ``"25 fps"``, ``29.97003`` → ``"29.97 fps"``, ``23.976`` stays."""
    text = f"{fps:.3f}".rstrip("0").rstrip(".")
    return f"{text} fps"


def format_sample_rate(rate: int) -> str:
    text = f"{rate / 1000:.3f}".rstrip("0").rstrip(".")
    return f"{text} kHz"


def format_channels(track: AudioTrackInfo) -> str:
    if track.channels is None:
        return track.channel_layout
    if track.channel_layout:
        return f"{track.channels} ({track.channel_layout})"
    return str(track.channels)


def format_codec(codec: str, description: str) -> str:
    if codec and description:
        return f"{description} ({codec})"
    return description or codec or "unknown"


def _size(size: tuple[int, int] | None) -> str:
    return f"{size[0]} × {size[1]}" if size else ""


def _title(kind: str, index: int, count: int, marker: str) -> str:
    title = kind if count == 1 else f"{kind} track {index}"
    return f"{title} ({marker})" if marker else title


def _rows(*pairs: tuple[str, str | None]) -> tuple[tuple[str, str], ...]:
    """The pairs that have a value."""
    return tuple((label, value) for label, value in pairs if value)


def file_section(info: MediaInfo) -> Section:
    path = info.path
    return Section(
        "File",
        _rows(
            ("Name", path.name if path else ""),
            ("Folder", str(path.parent) if path and str(path.parent) != "." else ""),
            ("Container", info.container),
            ("Size", format_size(info.file_size) if info.file_size else ""),
            ("Duration", format_time(info.duration, milliseconds=True) if info.duration else ""),
            ("Overall bitrate", format_bitrate(info.bitrate) if info.bitrate else ""),
        ),
    )


def video_section(track: VideoTrackInfo, index: int, count: int) -> Section:
    marker = ""
    if track.still_image:
        marker = "cover art"
    elif count > 1 and track.selected:
        marker = "shown"
    display = track.display_size
    pixel_format = track.pixel_format
    if pixel_format and track.bit_depth:
        pixel_format = f"{pixel_format} ({track.bit_depth}-bit)"
    note = ""
    if track.decodable is False:
        note = "Cannot be decoded: no decoder for this codec"
    return Section(
        _title("Video", index, count, marker),
        _rows(
            ("Codec", format_codec(track.codec, track.codec_description)),
            ("Resolution", _size(track.stored_size)),
            ("Display size", _size(display) if display != track.stored_size else ""),
            ("Rotation", f"{track.rotation}°" if track.rotation else ""),
            ("Frame rate", format_fps(track.fps) if track.fps else ""),
            ("Pixel format", pixel_format),
            ("Colour matrix", track.color_matrix),
            ("Colour primaries", track.primaries),
            ("Transfer", track.transfer),
            ("Range", track.color_range),
            ("Bitrate", format_bitrate(track.bitrate) if track.bitrate else ""),
            ("Language", track.language),
            ("Title", track.title),
        ),
        note,
    )


def _audio_note(track: AudioTrackInfo, status: AudioStatus) -> str:
    if status is AudioStatus.PLAYING:
        return ""
    if track.decodable is False:
        if track.codec:
            return f"Cannot be decoded: no decoder for {track.codec}"
        return "Cannot be decoded: unknown codec"
    if status is AudioStatus.NO_OUTPUT:
        return "Not played: the audio device could not be opened"
    return "Cannot be decoded: the decoder failed"


def audio_sections(info: MediaInfo) -> list[Section]:
    tracks = info.audio_tracks
    if not tracks:
        return [Section("Audio", note="No audio track")]
    status = info.audio_status
    sections = []
    for index, track in enumerate(tracks, start=1):
        marker = "playing" if track.selected and len(tracks) > 1 else ""
        output = info.audio_output if track.selected else ""
        rate = format_sample_rate(track.sample_rate) if track.sample_rate else ""
        sections.append(
            Section(
                _title("Audio", index, len(tracks), marker),
                _rows(
                    ("Codec", format_codec(track.codec, track.codec_description)),
                    ("Channels", format_channels(track)),
                    ("Sample rate", rate),
                    ("Bitrate", format_bitrate(track.bitrate) if track.bitrate else ""),
                    ("Language", track.language),
                    ("Title", track.title),
                    ("Audio output", output),
                ),
                _audio_note(track, status),
            )
        )
    return sections


def _subtitle_text(track: SubtitleTrackInfo) -> str:
    parts = [track.language, track.title, track.codec]
    if track.external:
        parts.append(f"file {track.path.name}" if track.path else "external file")
    if track.image_based:
        parts.append("image-based")
    if track.default:
        parts.append("default")
    if track.forced:
        parts.append("forced")
    return " · ".join(part for part in parts if part) or "unknown"


def subtitles_section(info: MediaInfo) -> Section:
    tracks = info.subtitle_tracks
    if not tracks:
        return Section("Subtitles", (("Tracks", "none"),))
    rows = tuple(
        (f"Track {index}", _subtitle_text(track)) for index, track in enumerate(tracks, start=1)
    )
    return Section("Subtitles", rows)


def build_report(info: MediaInfo) -> list[Section]:
    """All sections: the file, each video track, each audio track, the subtitles."""
    sections = [file_section(info)]
    video = info.video_tracks
    if video:
        sections += [video_section(t, i, len(video)) for i, t in enumerate(video, start=1)]
    else:
        sections.append(Section("Video", note="No video track"))
    sections += audio_sections(info)
    sections.append(subtitles_section(info))
    return sections


def report_text(sections: list[Section]) -> str:
    """Sections as indented plain text, for the clipboard."""
    lines: list[str] = []
    for section in sections:
        if lines:
            lines.append("")
        lines.append(section.title)
        if section.note:
            lines.append(f"  {section.note}")
        width = max((len(label) for label, _ in section.rows), default=0)
        lines += [f"  {label + ':':<{width + 1}} {value}" for label, value in section.rows]
    return "\n".join(lines) + "\n"
