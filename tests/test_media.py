# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import pytest

from tarkka.core.media import file_dialog_filter, is_subtitle_file, split_media_and_subtitles


@pytest.mark.parametrize("name", ["a.srt", "A.SRT", "film.fi.ass", "x.vtt", "disc.sup", "y.ssa"])
def test_subtitle_files_are_recognised(name: str) -> None:
    assert is_subtitle_file(Path(name))


@pytest.mark.parametrize("name", ["film.mkv", "clip.mp4", "noext", "notes.txt", "srt"])
def test_other_files_are_not_subtitles(name: str) -> None:
    assert not is_subtitle_file(Path(name))


def test_split_media_and_subtitles() -> None:
    paths = [Path("b.en.srt"), Path("film.mkv"), Path("other.mp4"), Path("a.fi.srt")]
    media, subtitles = split_media_and_subtitles(paths)
    assert media == Path("film.mkv")
    assert subtitles == [Path("b.en.srt"), Path("a.fi.srt")]


def test_split_only_subtitles() -> None:
    media, subtitles = split_media_and_subtitles([Path("a.srt")])
    assert media is None
    assert subtitles == [Path("a.srt")]


def test_file_dialog_filter_lists_common_types() -> None:
    text = file_dialog_filter()
    filters = text.split(";;")
    # The first filter, shown when the dialog opens, has both video and audio.
    assert filters[0].startswith("Media files (")
    assert "*.mkv" in filters[0] and "*.mp3" in filters[0]
    assert [name.split(" (")[0] for name in filters] == [
        "Media files", "Video files", "Audio files", "Subtitle files", "All files",
    ]  # fmt: skip
    assert "*.mp3" in filters[2] and "*.mkv" not in filters[2]
    assert "*.srt" in filters[3]
    assert text.endswith("All files (*)")
