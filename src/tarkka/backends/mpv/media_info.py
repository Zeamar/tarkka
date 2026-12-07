# SPDX-License-Identifier: GPL-3.0-or-later
"""Translation of mpv's file, track and level properties into engine-neutral types.

Pure functions, so they can be tested without libmpv.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from tarkka.core.media_info import (
    AudioLevels,
    AudioTrackInfo,
    ChannelLevel,
    MediaInfo,
    VideoTrackInfo,
)
from tarkka.core.player import SubtitleTrackInfo

#: mpv's ``file-format`` (its own demuxer names, or FFmpeg's) in plain words.
CONTAINER_NAMES: dict[str, str] = {
    "mkv": "Matroska",
    "matroska,webm": "Matroska",
    "mov,mp4,m4a,3gp,3g2,mj2": "MP4",
    "mpegts": "MPEG-TS",
    "mpeg": "MPEG-PS",
    "avi": "AVI",
    "flv": "FLV",
    "ogg": "Ogg",
    "asf": "ASF",
    "nut": "NUT",
    "mxf": "MXF",
    "rm": "RealMedia",
    "dv": "DV",
    "wav": "WAV",
    "flac": "FLAC",
    "mp3": "MP3",
    "aac": "AAC (ADTS)",
    "h264": "raw H.264",
    "hevc": "raw H.265",
}

#: More precise names for some containers, by file extension.
_CONTAINER_BY_SUFFIX: dict[tuple[str, str], str] = {
    ("Matroska", ".webm"): "WebM",
    ("MP4", ".mov"): "QuickTime",
    ("MP4", ".3gp"): "3GP",
    ("MP4", ".3g2"): "3GP",
}

#: Pixel formats whose bit depth does not follow the "...p10" naming.
_BIT_DEPTHS: dict[str, int] = {
    "nv12": 8,
    "nv21": 8,
    "nv16": 8,
    "nv24": 8,
    "nv42": 8,
    "p010": 10,
    "p012": 12,
    "p016": 16,
    "p210": 10,
    "p216": 16,
    "p410": 10,
    "p416": 16,
    "y210": 10,
    "y212": 12,
    "rgb30": 10,
    "x2rgb10": 10,
    "x2bgr10": 10,
    "xyz12": 12,
    "rgb48": 16,
    "bgr48": 16,
    "rgba64": 16,
    "bgra64": 16,
    "ya16": 16,
}
#: FFmpeg's byte order suffix ("yuv420p10le"); mpv's own names have none.
_ENDIANNESS = re.compile(r"\d(?:le|be)$")
#: Planar formats such as yuv420p10, gbrp12, yuva444p16: the digits give the depth.
_PLANAR_DEPTH = re.compile(r"^(?:yuva?|yuvj|gbra?)\d*p(\d{1,2})$")
_GRAY_DEPTH = re.compile(r"^gray(\d{1,2})?$")
#: Formats with 8 bits per component.
_EIGHT_BIT = re.compile(
    r"^(?:yuva?\d{3}p|yuvj\d{3}p|yuv410p|yuv411p|gbrap?|rgba?|bgra?|argb|abgr|rgb24|bgr24"
    r"|[rgb0a]{4}|uyvy422|yuyv422|yvyu422|ya8|pal8)$"
)

#: mpv's channel layout names for layouts it could not identify ("unknown2").
_UNKNOWN_LAYOUT = re.compile(r"^unknown\d*$")

#: Key in mpv's audio filter metadata for one channel's statistic (astats).
_LEVEL_KEY = re.compile(r"^lavfi\.astats\.(\d+)\.(Peak_level|RMS_level)$")


def container_name(file_format: str, path: Path | None = None) -> str:
    """mpv's ``file-format`` in plain words; unknown formats are returned unchanged."""
    name = CONTAINER_NAMES.get(file_format, file_format)
    if path is not None:
        name = _CONTAINER_BY_SUFFIX.get((name, path.suffix.lower()), name)
    return name


def bit_depth_from_pixel_format(pixel_format: str) -> int | None:
    """Bits per colour component of an mpv pixel format name, None when unknown."""
    name = pixel_format.lower()
    if _ENDIANNESS.search(name):
        name = name[:-2]
    if name in _BIT_DEPTHS:
        return _BIT_DEPTHS[name]
    planar = _PLANAR_DEPTH.match(name)
    if planar:
        return int(planar.group(1))
    gray = _GRAY_DEPTH.match(name)
    if gray:
        return int(gray.group(1) or 8)
    if _EIGHT_BIT.match(name):
        return 8
    return None


def decoder_codecs(decoder_list: Any) -> frozenset[str] | None:
    """Codec names that mpv can decode, from its ``decoder-list`` property."""
    if not isinstance(decoder_list, list):
        return None
    return frozenset(
        str(entry["codec"])
        for entry in decoder_list
        if isinstance(entry, dict) and "codec" in entry
    )


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    return int(value)


def _index(value: Any) -> int | None:
    """A stream number, which unlike the other numbers may be 0."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    return float(value)


def _str(value: Any) -> str:
    return str(value) if value else ""


def _decodable(codec: str, decoders: frozenset[str] | None) -> bool | None:
    if decoders is None:
        return None
    return bool(codec) and codec in decoders


def _video_track(
    entry: Mapping[str, Any], params: Mapping[str, Any] | None, decoders: frozenset[str] | None
) -> VideoTrackInfo:
    codec = _str(entry.get("codec"))
    selected = bool(entry.get("selected"))
    width, height = _int(entry.get("demux-w")), _int(entry.get("demux-h"))
    display_width, display_height = width, height
    par = _float(entry.get("demux-par"))
    if width and height and par and par != 1.0:
        # Like mpv: widen for wide pixels, heighten for tall ones.
        if par > 1.0:
            display_width = round(width * par)
        else:
            display_height = round(height / par)
    rotation = int(entry.get("demux-rotation") or 0)
    details: dict[str, Any] = {}
    if selected and params and _int(params.get("w")) and _int(params.get("h")):
        width, height = _int(params.get("w")), _int(params.get("h"))
        display_width = _int(params.get("dw")) or width
        display_height = _int(params.get("dh")) or height
        rotation = int(params.get("rotate") or 0)
        # With hardware decoding the format is the GPU surface ("vaapi");
        # the format of the pixels inside it is reported separately.
        pixel_format = _str(params.get("hw-pixelformat")) or _str(params.get("pixelformat"))
        details = {
            "pixel_format": pixel_format,
            "bit_depth": bit_depth_from_pixel_format(pixel_format) if pixel_format else None,
            "color_matrix": _str(params.get("colormatrix")),
            "primaries": _str(params.get("primaries")),
            "transfer": _str(params.get("gamma")),
            "color_range": _str(params.get("colorlevels")),
        }
    return VideoTrackInfo(
        id=int(entry["id"]),
        codec=codec,
        codec_description=_str(entry.get("decoder-desc")),
        title=_str(entry.get("title")),
        language=_str(entry.get("lang")),
        width=width,
        height=height,
        display_width=display_width,
        display_height=display_height,
        rotation=rotation % 360,
        fps=_float(entry.get("demux-fps")),
        bitrate=_int(entry.get("demux-bitrate")),
        selected=selected,
        decodable=_decodable(codec, decoders),
        still_image=bool(entry.get("albumart") or entry.get("image")),
        default=bool(entry.get("default")),
        external=bool(entry.get("external")),
        **details,
    )


def _audio_track(
    entry: Mapping[str, Any], params: Mapping[str, Any] | None, decoders: frozenset[str] | None
) -> AudioTrackInfo:
    codec = _str(entry.get("codec"))
    selected = bool(entry.get("selected"))
    channels = _int(entry.get("demux-channel-count"))
    layout = _str(entry.get("demux-channels"))
    sample_rate = _int(entry.get("demux-samplerate"))
    if selected and params:
        # What the decoder delivers is more reliable than the container's claim.
        channels = _int(params.get("channel-count")) or channels
        layout = _str(params.get("hr-channels")) or _str(params.get("channels")) or layout
        sample_rate = _int(params.get("samplerate")) or sample_rate
    if _UNKNOWN_LAYOUT.match(layout):
        layout = ""
    return AudioTrackInfo(
        id=int(entry["id"]),
        codec=codec,
        codec_description=_str(entry.get("decoder-desc")),
        title=_str(entry.get("title")),
        language=_str(entry.get("lang")),
        channels=channels,
        channel_layout=layout,
        sample_rate=sample_rate,
        bitrate=_int(entry.get("demux-bitrate")),
        selected=selected,
        decodable=_decodable(codec, decoders),
        default=bool(entry.get("default")),
        external=bool(entry.get("external")),
        stream_index=None if entry.get("external") else _index(entry.get("ff-index")),
    )


def media_info_from_properties(
    *,
    path: Path | None,
    file_format: Any,
    file_size: Any,
    duration: Any,
    track_list: Any,
    video_params: Any,
    audio_params: Any,
    decoders: frozenset[str] | None,
    subtitle_tracks: Sequence[SubtitleTrackInfo] = (),
    audio_output: Any = None,
    audio_output_failed: bool = False,
) -> MediaInfo:
    """Build a :class:`MediaInfo` from the values of mpv's properties.

    ``video_params`` and ``audio_params`` describe the tracks being decoded;
    ``decoders`` are the codecs mpv can decode (see :func:`decoder_codecs`).
    """
    entries: Iterable[Any] = track_list if isinstance(track_list, list) else []
    v_params = video_params if isinstance(video_params, dict) else None
    a_params = audio_params if isinstance(audio_params, dict) else None
    video: list[VideoTrackInfo] = []
    audio: list[AudioTrackInfo] = []
    for entry in entries:
        if not isinstance(entry, dict) or "id" not in entry:
            continue
        if entry.get("type") == "video":
            video.append(_video_track(entry, v_params, decoders))
        elif entry.get("type") == "audio":
            audio.append(_audio_track(entry, a_params, decoders))
    return MediaInfo(
        path=path,
        container=container_name(_str(file_format), path) if file_format else "",
        file_size=_int(file_size),
        duration=_float(duration),
        video_tracks=tuple(video),
        audio_tracks=tuple(audio),
        subtitle_tracks=tuple(subtitle_tracks),
        audio_output=_str(audio_output),
        audio_output_failed=audio_output_failed,
    )


def _level(value: Any) -> float | None:
    try:
        level = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(level):
        return None
    return level


def audio_levels_from_metadata(metadata: Any) -> AudioLevels | None:
    """Per-channel levels from the metadata of mpv's ``astats`` audio filter.

    The filter reports ``lavfi.astats.<channel>.Peak_level`` and
    ``...RMS_level`` in dBFS as strings, ``"-inf"`` for silence.
    """
    if not isinstance(metadata, dict):
        return None
    values: dict[int, dict[str, float]] = {}
    for key, value in metadata.items():
        match = _LEVEL_KEY.match(str(key))
        level = _level(value)
        if match and level is not None:
            values.setdefault(int(match.group(1)), {})[match.group(2)] = level
    channels = []
    for number in sorted(values):
        stats = values[number]
        if "Peak_level" not in stats or "RMS_level" not in stats:
            continue
        channels.append(ChannelLevel(peak_db=stats["Peak_level"], rms_db=stats["RMS_level"]))
    if not channels:
        return None
    return AudioLevels(tuple(channels))
