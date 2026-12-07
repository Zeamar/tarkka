# SPDX-License-Identifier: GPL-3.0-or-later
"""Media information and audio levels: the core types and the mpv translation."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from tarkka.backends.mpv.media_info import (
    audio_levels_from_metadata,
    bit_depth_from_pixel_format,
    container_name,
    decoder_codecs,
    media_info_from_properties,
)
from tarkka.core.media_info import (
    AudioStatus,
    AudioTrackInfo,
    ChannelLevel,
    MediaInfo,
    VideoTrackInfo,
)
from tarkka.core.player import SubtitleTrackInfo

# Entries as mpv 0.37 reports them (shortened).
VIDEO_ENTRY = {
    "id": 1,
    "type": "video",
    "selected": True,
    "ff-index": 0,
    "decoder-desc": "MPEG-4 part 2",
    "codec": "mpeg4",
    "demux-w": 320,
    "demux-h": 240,
    "demux-fps": 25.0,
    "demux-par": 1.0,
}
AUDIO_ENTRY = {
    "id": 1,
    "type": "audio",
    "selected": True,
    "ff-index": 1,
    "decoder-desc": "FLAC (Free Lossless Audio Codec)",
    "codec": "flac",
    "lang": "fin",
    "demux-channel-count": 1,
    "demux-channels": "unknown1",
    "demux-samplerate": 44100,
}
SUB_ENTRY = {"id": 1, "type": "sub", "codec": "subrip", "lang": "eng", "ff-index": 2}
VIDEO_PARAMS = {
    "pixelformat": "yuv420p",
    "w": 320,
    "h": 240,
    "dw": 320,
    "dh": 240,
    "colormatrix": "bt.601",
    "colorlevels": "limited",
    "primaries": "bt.709",
    "gamma": "bt.1886",
    "rotate": 0,
}
AUDIO_PARAMS = {
    "samplerate": 44100,
    "channel-count": 1,
    "channels": "mono",
    "hr-channels": "mono",
    "format": "s16",
}
DECODERS = frozenset({"mpeg4", "flac", "h264", "aac"})


def build(**overrides) -> MediaInfo:
    values = {
        "path": Path("clip.mkv"),
        "file_format": "mkv",
        "file_size": 300_000,
        "duration": 6.0,
        "track_list": [VIDEO_ENTRY, AUDIO_ENTRY, SUB_ENTRY],
        "video_params": VIDEO_PARAMS,
        "audio_params": AUDIO_PARAMS,
        "decoders": DECODERS,
        "audio_output": "pipewire",
    }
    values.update(overrides)
    return media_info_from_properties(**values)


@pytest.mark.parametrize(
    ("file_format", "name", "expected"),
    [
        ("mkv", "a.mkv", "Matroska"),
        ("mkv", "a.webm", "WebM"),
        ("matroska,webm", "a.WEBM", "WebM"),
        ("mov,mp4,m4a,3gp,3g2,mj2", "a.mp4", "MP4"),
        ("mov,mp4,m4a,3gp,3g2,mj2", "a.mov", "QuickTime"),
        ("mpegts", "a.ts", "MPEG-TS"),
        ("avi", "a.avi", "AVI"),
        ("something-new", "a.xyz", "something-new"),
    ],
)
def test_container_name(file_format: str, name: str, expected: str) -> None:
    assert container_name(file_format, Path(name)) == expected


@pytest.mark.parametrize(
    ("pixel_format", "depth"),
    [
        ("yuv420p", 8),
        ("yuvj420p", 8),
        ("yuv444p", 8),
        ("nv12", 8),
        ("rgb24", 8),
        ("bgr0", 8),
        ("gray", 8),
        ("yuv420p10", 10),
        ("yuv420p10le", 10),
        ("yuv422p12", 12),
        ("yuva444p16be", 16),
        ("gbrp10", 10),
        ("p010", 10),
        ("p016", 16),
        ("gray10", 10),
        ("rgba64", 16),
        ("vaapi", None),
        ("", None),
    ],
)
def test_bit_depth_from_pixel_format(pixel_format: str, depth: int | None) -> None:
    assert bit_depth_from_pixel_format(pixel_format) == depth


def test_decoder_codecs() -> None:
    decoders = [
        {"codec": "h264", "driver": "h264", "description": "H.264"},
        {"codec": "h264", "driver": "h264_v4l2m2m", "description": "V4L2"},
        {"codec": "flac", "driver": "flac", "description": "FLAC"},
    ]
    assert decoder_codecs(decoders) == {"h264", "flac"}
    assert decoder_codecs(None) is None


def test_file_video_audio_and_subtitles() -> None:
    sub = SubtitleTrackInfo(id=1, language="eng", codec="subrip", stream_index=2)
    info = build(subtitle_tracks=[sub])
    assert info.container == "Matroska"
    assert info.file_size == 300_000
    assert info.duration == 6.0
    assert info.bitrate == 400_000
    assert info.audio_output == "pipewire"
    assert info.subtitle_tracks == (sub,)

    video = info.video
    assert video is not None
    assert video.codec == "mpeg4"
    assert video.codec_description == "MPEG-4 part 2"
    assert video.stored_size == (320, 240)
    assert video.display_size == (320, 240)
    assert video.fps == 25.0
    assert video.pixel_format == "yuv420p"
    assert video.bit_depth == 8
    assert (video.color_matrix, video.primaries, video.transfer, video.color_range) == (
        "bt.601",
        "bt.709",
        "bt.1886",
        "limited",
    )
    assert video.decodable is True

    audio = info.audio
    assert audio is not None
    assert audio.codec == "flac"
    assert audio.language == "fin"
    # The decoder's parameters replace the container's unknown layout.
    assert (audio.channels, audio.channel_layout, audio.sample_rate) == (1, "mono", 44100)
    assert audio.stream_index == 1  # FFmpeg's number, for measuring its loudness
    assert info.audio_status is AudioStatus.PLAYING


def test_display_size_and_hardware_pixel_format() -> None:
    entry = {**VIDEO_ENTRY, "codec": "h264", "demux-w": 720, "demux-h": 576, "demux-par": 16 / 15}
    params = {
        **VIDEO_PARAMS,
        "w": 720,
        "h": 576,
        "dw": 768,
        "dh": 576,
        "pixelformat": "vaapi",
        "hw-pixelformat": "p010",
        "rotate": 90,
    }
    video = build(track_list=[entry], video_params=params).video
    assert video is not None
    assert video.stored_size == (720, 576)
    assert video.display_size == (768, 576)
    assert video.rotation == 90
    assert (video.pixel_format, video.bit_depth) == ("p010", 10)


def test_tracks_not_being_decoded_use_the_container_values() -> None:
    wide = {**VIDEO_ENTRY, "id": 2, "selected": False, "demux-w": 720, "demux-par": 16 / 15}
    tall = {**VIDEO_ENTRY, "id": 3, "selected": False, "demux-h": 240, "demux-par": 0.5}
    other_audio = {
        **AUDIO_ENTRY,
        "id": 2,
        "selected": False,
        "demux-channel-count": 6,
        "demux-channels": "5.1(side)",
        "demux-samplerate": 48000,
        "demux-bitrate": 640_000,
    }
    info = build(track_list=[VIDEO_ENTRY, wide, tall, AUDIO_ENTRY, other_audio])
    assert info.video_tracks[1].display_size == (768, 240)
    assert info.video_tracks[2].display_size == (320, 480)
    assert info.video_tracks[1].pixel_format == ""
    second = info.audio_tracks[1]
    assert (second.channels, second.channel_layout, second.sample_rate) == (6, "5.1(side)", 48000)
    assert second.bitrate == 640_000
    assert not second.selected


def test_cover_art_is_not_the_video() -> None:
    cover = {**VIDEO_ENTRY, "selected": False, "albumart": True, "codec": "mjpeg"}
    info = build(track_list=[cover, AUDIO_ENTRY], video_params=None)
    assert info.video_tracks[0].still_image
    assert info.video is None


def test_no_audio_track() -> None:
    info = build(track_list=[VIDEO_ENTRY], audio_params=None)
    assert info.audio_tracks == ()
    assert info.audio is None
    assert info.audio_status is AudioStatus.NO_TRACK


def test_stream_numbers_start_at_0_and_external_tracks_have_none() -> None:
    first = build(track_list=[{**AUDIO_ENTRY, "ff-index": 0}]).audio_tracks[0]
    external = build(track_list=[{**AUDIO_ENTRY, "external": True}]).audio_tracks[0]
    assert (first.stream_index, external.stream_index) == (0, None)


def test_audio_without_a_decoder() -> None:
    # What mpv reports for a Matroska codec id it does not know.
    unknown = {
        "id": 1,
        "type": "audio",
        "selected": False,
        "ff-index": 1,
        "codec": "",
        "demux-channel-count": 1,
        "demux-samplerate": 44100,
    }
    info = build(track_list=[VIDEO_ENTRY, unknown], audio_params=None)
    assert info.audio_tracks[0].decodable is False
    assert info.audio_status is AudioStatus.CANNOT_DECODE
    # Even when the audio device failed too, the audio could not have played.
    failed = build(track_list=[VIDEO_ENTRY, unknown], audio_params=None, audio_output_failed=True)
    assert failed.audio_status is AudioStatus.CANNOT_DECODE


def test_audio_device_failure() -> None:
    deselected = {**AUDIO_ENTRY, "selected": False}
    info = build(
        track_list=[VIDEO_ENTRY, deselected],
        audio_params=None,
        audio_output=None,
        audio_output_failed=True,
    )
    assert info.audio_tracks[0].decodable is True
    assert info.audio_output == ""
    assert info.audio_status is AudioStatus.NO_OUTPUT
    # Without the device failure, a decodable track that does not play
    # failed in its decoder.
    assert build(track_list=[deselected]).audio_status is AudioStatus.CANNOT_DECODE


def test_unknown_values_are_left_empty() -> None:
    info = media_info_from_properties(
        path=None,
        file_format=None,
        file_size=None,
        duration=None,
        track_list=None,
        video_params=None,
        audio_params=None,
        decoders=None,
    )
    assert info == MediaInfo()
    assert info.bitrate is None
    track = build(decoders=None).audio_tracks[0]
    assert track.decodable is None


def test_selected_video_track_wins() -> None:
    first = VideoTrackInfo(id=1)
    second = VideoTrackInfo(id=2, selected=True)
    assert MediaInfo(video_tracks=(first, second)).video is second
    assert MediaInfo(audio_tracks=(AudioTrackInfo(id=1),)).audio is None


def test_audio_levels_from_metadata() -> None:
    metadata = {
        "lavfi.astats.1.Peak_level": "-6.020600",
        "lavfi.astats.1.RMS_level": "-9.031",
        "lavfi.astats.2.Peak_level": "-inf",
        "lavfi.astats.2.RMS_level": "-inf",
        "lavfi.astats.Overall.Peak_level": "-6.0",
    }
    levels = audio_levels_from_metadata(metadata)
    assert levels is not None
    assert levels.channels[0] == ChannelLevel(peak_db=pytest.approx(-6.0206), rms_db=-9.031)
    assert levels.channels[1].peak_db == -math.inf
    assert len(levels.channels) == 2


def test_audio_levels_need_peak_and_rms() -> None:
    assert audio_levels_from_metadata(None) is None
    assert audio_levels_from_metadata({}) is None
    assert audio_levels_from_metadata({"lavfi.astats.1.Peak_level": "-3"}) is None
    assert audio_levels_from_metadata({"lavfi.astats.1.Peak_level": "nan"}) is None


def test_audio_problem() -> None:
    from tarkka.core.media_info import audio_problem

    unknown = {"id": 1, "type": "audio", "selected": False, "codec": ""}
    no_decoder = {**unknown, "codec": "ac4"}
    decoder_failed = {**AUDIO_ENTRY, "selected": False}
    assert audio_problem(None) == ""
    assert audio_problem(build()) == ""
    assert audio_problem(build(track_list=[VIDEO_ENTRY])) == "No audio track"
    assert audio_problem(build(track_list=[unknown])) == "Audio cannot be decoded: unknown codec"
    assert audio_problem(build(track_list=[no_decoder])) == (
        "Audio cannot be decoded: no decoder for ac4"
    )
    assert audio_problem(build(track_list=[decoder_failed])) == "Audio cannot be decoded"
    assert audio_problem(build(track_list=[decoder_failed], audio_output_failed=True)) == (
        "No audio output: the audio device could not be opened"
    )
