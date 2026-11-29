# SPDX-License-Identifier: GPL-3.0-or-later
"""The subtitle cache: keys, round trips and the size limit."""

from __future__ import annotations

import json
import os
from pathlib import Path

from tarkka.core.subtitles.cache import (
    FORMAT_VERSION,
    HASHED_BYTES,
    CachedStream,
    SubtitleCache,
    cache_key,
)
from tarkka.core.subtitles.ffmpeg import StreamInfo
from tarkka.core.subtitles.model import Cue

STREAMS = [
    CachedStream(
        StreamInfo(2, "subrip", "eng", "English", default=True),
        [Cue.from_markup(1.0, 2.0, "<i>Hello</i>"), Cue.from_markup(3.0, 4.5, "Hän")],
    ),
    CachedStream(StreamInfo(3, "hdmv_pgs_subtitle", "fin"), None),
]


def test_round_trip(tmp_path: Path) -> None:
    cache = SubtitleCache(tmp_path)
    assert cache.load("abc") is None
    cache.save("abc", STREAMS)
    loaded = cache.load("abc")
    assert loaded == STREAMS
    assert loaded[0].cues[0].plain == "Hello"


def test_key_follows_size_mtime_and_content_but_not_the_name(tmp_path: Path) -> None:
    media = tmp_path / "video.mkv"
    media.write_bytes(b"a" * (3 * HASHED_BYTES))
    key = cache_key(media)
    assert cache_key(media) == key

    moved = tmp_path / "renamed.mkv"
    media.rename(moved)
    assert cache_key(moved) == key

    stat = moved.stat()
    os.utime(moved, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    assert cache_key(moved) != key

    other = tmp_path / "other.mkv"
    other.write_bytes(b"a" * (3 * HASHED_BYTES - 1) + b"b")  # differs in the last megabyte
    os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert cache_key(other) != key


def test_small_files_have_keys(tmp_path: Path) -> None:
    media = tmp_path / "tiny.mkv"
    media.write_bytes(b"x")
    assert len(cache_key(media)) == 64


def test_damaged_or_old_entries_are_misses(tmp_path: Path) -> None:
    cache = SubtitleCache(tmp_path)
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "old.json").write_text(
        json.dumps({"version": FORMAT_VERSION - 1, "streams": []}), encoding="utf-8"
    )
    (tmp_path / "wrong.json").write_text(
        json.dumps({"version": FORMAT_VERSION, "streams": [{"cues": []}]}), encoding="utf-8"
    )
    assert cache.load("broken") is None
    assert cache.load("old") is None
    assert cache.load("wrong") is None


def test_least_recently_used_entries_are_removed(tmp_path: Path) -> None:
    cache = SubtitleCache(tmp_path, max_bytes=10**9)
    for number, key in enumerate(("first", "second", "third")):
        cache.save(key, STREAMS)
        os.utime(tmp_path / f"{key}.json", (1000 + number, 1000 + number))
    entry_size = (tmp_path / "first.json").stat().st_size
    assert cache.load("first") is not None  # "first" is now the most recently used

    cache.max_bytes = 2 * entry_size
    cache.trim()
    assert sorted(path.stem for path in tmp_path.glob("*.json")) == ["first", "third"]


def test_save_leaves_no_temporary_files(tmp_path: Path) -> None:
    cache = SubtitleCache(tmp_path / "nested" / "dir")
    cache.save("key", STREAMS)
    assert [path.name for path in (tmp_path / "nested" / "dir").iterdir()] == ["key.json"]
