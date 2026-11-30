# SPDX-License-Identifier: GPL-3.0-or-later
"""The media information feature and its report, with a fake player."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QGuiApplication

from tarkka.core.media_info import AudioTrackInfo, MediaInfo, VideoTrackInfo
from tarkka.core.player import SubtitleTrackInfo
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.media_info import MediaInfoFeature
from tarkka.features.media_info.report import (
    NO_FILE_TEXT,
    build_report,
    format_bitrate,
    format_channels,
    format_codec,
    format_fps,
    format_sample_rate,
    format_size,
    report_text,
)
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer

VIDEO = VideoTrackInfo(
    id=1,
    codec="h264",
    codec_description="H.264 / AVC",
    width=1920,
    height=1080,
    fps=23.976,
    pixel_format="yuv420p10",
    bit_depth=10,
    color_matrix="bt.709",
    primaries="bt.709",
    transfer="bt.1886",
    color_range="limited",
    selected=True,
    decodable=True,
)
AUDIO = AudioTrackInfo(
    id=1,
    codec="aac",
    codec_description="AAC (Advanced Audio Coding)",
    channels=2,
    channel_layout="stereo",
    sample_rate=48000,
    language="eng",
    selected=True,
    decodable=True,
)
SUBTITLE = SubtitleTrackInfo(id=1, language="fin", title="Suomi", codec="subrip", default=True)
INFO = MediaInfo(
    path=Path("/videos/film.mkv"),
    container="Matroska",
    file_size=1_234_567_890,
    duration=5400.25,
    video_tracks=(VIDEO,),
    audio_tracks=(AUDIO,),
    subtitle_tracks=(SUBTITLE,),
    audio_output="pipewire",
)


def rows(sections, title: str) -> dict[str, str]:
    section = next(s for s in sections if s.title == title)
    return dict(section.rows)


def note(sections, title: str) -> str:
    return next(s for s in sections if s.title == title).note


# -- report ----------------------------------------------------------------------


def test_formatting() -> None:
    assert format_size(512) == "512 bytes"
    assert format_size(1_234_567_890) == "1.2 GB (1,234,567,890 bytes)"
    assert format_size(45_000) == "45.0 kB (45,000 bytes)"
    assert format_bitrate(1_828_800) == "1,829 kb/s"
    assert format_fps(25.0) == "25 fps"
    assert format_fps(30000 / 1001) == "29.97 fps"
    assert format_fps(23.976) == "23.976 fps"
    assert format_sample_rate(44100) == "44.1 kHz"
    assert format_sample_rate(48000) == "48 kHz"
    assert format_channels(AUDIO) == "2 (stereo)"
    assert format_channels(replace(AUDIO, channel_layout="")) == "2"
    assert format_codec("aac", "AAC") == "AAC (aac)"
    assert format_codec("", "") == "unknown"


def test_report_of_a_typical_file() -> None:
    sections = build_report(INFO)
    assert [s.title for s in sections] == ["File", "Video", "Audio", "Subtitles"]
    file = rows(sections, "File")
    assert file["Name"] == "film.mkv"
    assert file["Folder"] == str(Path("/videos"))  # with the platform's separators
    assert file["Container"] == "Matroska"
    assert file["Duration"] == "1:30:00.250"
    assert file["Overall bitrate"] == f"{round(INFO.bitrate / 1000):,} kb/s"
    video = rows(sections, "Video")
    assert video["Codec"] == "H.264 / AVC (h264)"
    assert video["Resolution"] == "1920 × 1080"
    assert "Display size" not in video
    assert video["Frame rate"] == "23.976 fps"
    assert video["Pixel format"] == "yuv420p10 (10-bit)"
    assert video["Colour matrix"] == "bt.709"
    audio = rows(sections, "Audio")
    assert audio["Channels"] == "2 (stereo)"
    assert audio["Sample rate"] == "48 kHz"
    assert audio["Language"] == "eng"
    assert audio["Audio output"] == "pipewire"
    assert not any(s.note for s in sections)
    assert rows(sections, "Subtitles") == {"Track 1": "fin · Suomi · subrip · default"}


def test_report_marks_display_size_and_several_tracks() -> None:
    anamorphic = replace(VIDEO, width=720, height=576, display_width=768, display_height=576)
    second = replace(AUDIO, id=2, selected=False, language="fin", channels=6, channel_layout="5.1")
    info = replace(INFO, video_tracks=(anamorphic,), audio_tracks=(AUDIO, second))
    sections = build_report(info)
    video = rows(sections, "Video")
    assert (video["Resolution"], video["Display size"]) == ("720 × 576", "768 × 576")
    assert rows(sections, "Audio track 1 (playing)")["Audio output"] == "pipewire"
    other = rows(sections, "Audio track 2")
    assert other["Channels"] == "6 (5.1)"
    assert "Audio output" not in other
    assert note(sections, "Audio track 2") == ""


def test_report_notes_audio_problems() -> None:
    no_audio = build_report(replace(INFO, audio_tracks=()))
    assert note(no_audio, "Audio") == "No audio track"

    unknown = replace(AUDIO, codec="", codec_description="", selected=False, decodable=False)
    sections = build_report(replace(INFO, audio_tracks=(unknown,)))
    assert note(sections, "Audio") == "Cannot be decoded: unknown codec"
    assert rows(sections, "Audio")["Codec"] == "unknown"

    no_decoder = replace(unknown, codec="ac4")
    sections = build_report(replace(INFO, audio_tracks=(no_decoder,)))
    assert note(sections, "Audio") == "Cannot be decoded: no decoder for ac4"

    deselected = replace(AUDIO, selected=False)
    device = replace(INFO, audio_tracks=(deselected,), audio_output="", audio_output_failed=True)
    assert note(build_report(device), "Audio") == (
        "Not played: the audio device could not be opened"
    )
    failed = replace(INFO, audio_tracks=(deselected,))
    assert note(build_report(failed), "Audio") == "Cannot be decoded: the decoder failed"


def test_report_without_video_or_subtitles() -> None:
    sections = build_report(MediaInfo(path=Path("song.flac"), audio_tracks=(AUDIO,)))
    assert note(sections, "Video") == "No video track"
    assert rows(sections, "Subtitles") == {"Tracks": "none"}
    assert "Folder" not in rows(sections, "File")


def test_report_text() -> None:
    text = report_text(build_report(replace(INFO, audio_tracks=())))
    assert text.startswith("File\n  Name:            film.mkv\n")
    assert "\nAudio\n  No audio track\n" in text
    # Values line up within a section.
    assert re.search(r"^  Resolution: +1920 × 1080$", text, re.MULTILINE)
    assert re.search(r"^  Colour primaries: bt\.709$", text, re.MULTILINE)
    assert text.endswith("\n")


# -- feature ---------------------------------------------------------------------


@pytest.fixture
def setup(qtbot, tmp_path: Path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    feature = MediaInfoFeature()
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    yield win, player, feature
    win.close()


def info_action(win: MainWindow):
    return next(a for a in win.menu("View").actions() if a.shortcut().toString() == "I")


def test_i_opens_and_closes_the_window(setup, qtbot) -> None:
    win, _player, feature = setup
    action = info_action(win)
    assert action.text() == "&Media information…"
    action.trigger()
    dialog = feature.dialog
    assert dialog is not None and dialog.isVisible()
    assert dialog.text() == NO_FILE_TEXT + "\n"
    action.trigger()
    assert not dialog.isVisible()


def test_window_follows_the_player(setup, qtbot) -> None:
    win, player, feature = setup
    player.finish_loading(Path("/videos/film.mkv"), media_info=INFO)
    info_action(win).trigger()
    dialog = feature.dialog
    assert dialog.windowTitle() == "Media information – film.mkv"
    assert [s.title for s in dialog.sections] == ["File", "Video", "Audio", "Subtitles"]
    assert dialog.tree.topLevelItemCount() == 4

    # Details that become known later, and the next file, update it.
    player.report_media_info(replace(INFO, audio_tracks=()))
    assert "No audio track" in dialog.text()
    player.load(Path("/videos/other.mkv"))
    assert dialog.text() == NO_FILE_TEXT + "\n"
    player.finish_loading(Path("/videos/other.mkv"))
    assert dialog.windowTitle() == "Media information – other.mkv"


def test_copy_puts_the_text_on_the_clipboard(setup, qtbot) -> None:
    win, player, feature = setup
    player.finish_loading(Path("/videos/film.mkv"), media_info=INFO)
    info_action(win).trigger()
    feature.dialog.copy()
    assert QGuiApplication.clipboard().text() == feature.dialog.text()
    assert re.search(r"^  Container: +Matroska$", feature.dialog.text(), re.MULTILINE)


def test_window_keeps_its_geometry(setup, qtbot) -> None:
    win, _player, feature = setup
    info_action(win).trigger()
    feature.dialog.resize(400, 300)
    feature.dialog.close()
    assert feature._context.settings.value("geometry") is not None
