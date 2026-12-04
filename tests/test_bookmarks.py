# SPDX-License-Identifier: GPL-3.0-or-later
"""Bookmark files next to the video, finding them again, and the bookmark store."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tarkka.core.bookmarks import (
    HASHED_BYTES,
    Bookmark,
    BookmarkStore,
    Located,
    bookmarks_from_json,
    bookmarks_to_json,
    content_fingerprint,
    export_text,
    locate,
    read_bookmark_file,
    save_bookmarks,
    sidecar_path,
)

TIMEOUT_MS = 5000


def make_video(folder: Path, name: str = "holiday.mkv", content: bytes = b"video") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content * 1000)
    return path


def write_sidecar(video: Path, marks: list[Bookmark], name: str | None = None) -> Path:
    data = bookmarks_to_json(video, content_fingerprint(video), marks)
    if name is not None:
        data["video"]["name"] = name
    path = sidecar_path(video.with_name(name) if name else video)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


needs_permissions = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores file permissions"
)


# -- files ----------------------------------------------------------------------


def test_sidecar_path() -> None:
    assert sidecar_path(Path("/v/holiday.mkv")) == Path("/v/holiday.mkv.tarkka.json")


def test_fingerprint_follows_content_not_name_or_time(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    first = content_fingerprint(video)
    os.utime(video, (0, 0))
    moved = video.rename(tmp_path / "renamed.mkv")
    assert content_fingerprint(moved) == first
    other = make_video(tmp_path, "other.mkv", b"other")
    assert content_fingerprint(other) != first


def test_fingerprint_of_a_large_file_reads_both_ends(tmp_path: Path) -> None:
    big = tmp_path / "big.mkv"
    big.write_bytes(b"a" * (3 * HASHED_BYTES))
    before = content_fingerprint(big)
    with big.open("r+b") as file:
        file.seek(-10, os.SEEK_END)
        file.write(b"b" * 10)
    assert content_fingerprint(big) != before


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"hello", "a3a285698dc7dbfe23947339ee187d471f643617f88b4af70209bb1a01edd9d9"),
        (bytes(1_572_864), "7da15061cbe9f4913956ea85c8bc72fadb74b3224e4f21ee337823299f9abefc"),
        (bytes(3_145_728), "50732875800f8bfca3bf01ca871e6ce9e9d01118bf802df7f9274b5c888bcd8f"),
    ],
)
def test_fingerprint_matches_the_documented_test_vectors(
    tmp_path: Path, content: bytes, expected: str
) -> None:
    """docs/bookmark-format.md lists these; other programs rely on them."""
    path = tmp_path / "video.mkv"
    path.write_bytes(content)
    assert content_fingerprint(path) == expected


def test_json_round_trip() -> None:
    marks = [Bookmark(5.5, "second\nmore", "2026-11-29T10:00:00+02:00"), Bookmark(1.25, "first")]
    data = bookmarks_to_json(Path("/v/holiday.mkv"), "abc", marks)
    assert [entry["time"] for entry in data["bookmarks"]] == [1.25, 5.5]
    parsed = bookmarks_from_json(json.loads(json.dumps(data)))
    assert parsed.video_name == "holiday.mkv"
    assert parsed.fingerprint == "abc"
    assert parsed.bookmarks == sorted(marks, key=lambda mark: mark.time)
    assert parsed.bookmarks[1].title == "second"


@pytest.mark.parametrize(
    "data",
    [
        [],
        {"format": "something else"},
        {"format": "tarkka-bookmarks", "version": 99, "bookmarks": []},
        {"format": "tarkka-bookmarks", "version": 1, "bookmarks": [{"note": "no time"}]},
    ],
)
def test_invalid_json_is_refused(data: object) -> None:
    with pytest.raises(ValueError):
        bookmarks_from_json(data)


def test_damaged_file_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "x.tarkka.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="damaged"):
        read_bookmark_file(path)


def test_locate_new_video(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    located = locate(video, tmp_path / "data")
    assert located.bookmarks == []
    assert located.target == sidecar_path(video)
    assert located.writable and not located.central


def test_locate_reads_the_sidecar(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    write_sidecar(video, [Bookmark(3.0, "car")])
    located = locate(video, tmp_path / "data")
    assert located.bookmarks == [Bookmark(3.0, "car")]
    assert located.target == sidecar_path(video)


def test_locate_finds_and_renames_after_the_video_was_renamed(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    old_sidecar = write_sidecar(video, [Bookmark(3.0, "car")])
    renamed = video.rename(tmp_path / "trip.mkv")
    located = locate(renamed, tmp_path / "data")
    assert located.bookmarks == [Bookmark(3.0, "car")]
    assert located.target == sidecar_path(renamed)
    assert sidecar_path(renamed).exists() and not old_sidecar.exists()
    assert "holiday.mkv" in located.note


def test_identical_copy_does_not_take_the_bookmarks(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    write_sidecar(video, [Bookmark(3.0, "car")])
    copy = make_video(tmp_path, "copy.mkv")  # same content, the original still exists
    located = locate(copy, tmp_path / "data")
    assert located.bookmarks == []
    assert sidecar_path(video).exists()


def test_damaged_sidecar_is_never_overwritten(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    sidecar_path(video).write_text("{oops", encoding="utf-8")
    located = locate(video, tmp_path / "data")
    assert not located.writable
    assert "Cannot read" in located.note


def test_save_and_remove(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    located = locate(video, tmp_path / "data")
    saved = save_bookmarks(located, video, [Bookmark(1.0, "a")], tmp_path / "data")
    assert saved.path == sidecar_path(video) and not saved.central
    assert read_bookmark_file(sidecar_path(video)).bookmarks == [Bookmark(1.0, "a")]
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []
    saved = save_bookmarks(located, video, [], tmp_path / "data")
    assert saved.path is None
    assert not sidecar_path(video).exists()


@needs_permissions
@pytest.mark.skipif(
    os.name == "nt", reason="a read-only folder attribute does not stop writing on Windows"
)
def test_read_only_folder_saves_to_the_data_folder(tmp_path: Path) -> None:
    folder = tmp_path / "videos"
    video = make_video(folder)
    data = tmp_path / "data"
    located = locate(video, data)
    folder.chmod(0o555)
    try:
        saved = save_bookmarks(located, video, [Bookmark(1.0, "a")], data)
        assert saved.central
        assert saved.path == data / f"{located.fingerprint}.json"
        # Next time the bookmarks are found there.
        again = locate(video, data)
        assert again.bookmarks == [Bookmark(1.0, "a")] and again.central
    finally:
        folder.chmod(0o755)


def test_export_text() -> None:
    marks = [Bookmark(83.456, "Car enters\nfrom the left"), Bookmark(1.0)]
    assert export_text("holiday.mkv", marks, show_hours=False) == (
        "Bookmarks: holiday.mkv\n\n00:01.000\n01:23.456  Car enters\n           from the left\n"
    )


# -- the store --------------------------------------------------------------------


@pytest.fixture
def store(qtbot, tmp_path: Path):
    instance = BookmarkStore(tmp_path / "data")
    yield instance
    instance.shutdown()


def open_video(qtbot, store: BookmarkStore, video: Path) -> None:
    store.open(video)
    qtbot.waitUntil(lambda: store.loaded, timeout=TIMEOUT_MS)


def test_store_adds_edits_and_removes(qtbot, store: BookmarkStore, tmp_path: Path) -> None:
    video = make_video(tmp_path)
    open_video(qtbot, store, video)
    assert store.bookmarks == []
    later = store.add(20.0, "later")
    first = store.add(5.0)
    assert first is not None and later is not None
    assert store.add(5.004) is None  # the same frame
    assert [mark.time for mark in store.bookmarks] == [5.0, 20.0]
    assert first.created  # time stamp for the record
    store.set_note(first, "car enters")
    sidecar = sidecar_path(video)

    def saved_notes() -> list[str]:
        if not sidecar.exists():
            return []
        return [mark.note for mark in read_bookmark_file(sidecar).bookmarks]

    qtbot.waitUntil(lambda: saved_notes() == ["car enters", "later"], timeout=TIMEOUT_MS)
    assert store.status == "Saved next to the video in holiday.mkv.tarkka.json"
    for mark in store.bookmarks:
        store.remove(mark)
    qtbot.waitUntil(lambda: not sidecar.exists(), timeout=TIMEOUT_MS)


def test_store_navigation(qtbot, store: BookmarkStore, tmp_path: Path) -> None:
    open_video(qtbot, store, make_video(tmp_path))
    for time in (10.0, 20.0, 30.0):
        store.add(time)
    assert store.next_after(10.0).time == 20.0
    assert store.next_after(10.005).time == 20.0  # on the bookmark's frame
    assert store.next_after(30.0) is None
    assert store.previous_before(20.0).time == 10.0
    assert store.previous_before(10.0) is None
    assert store.find(20.003).time == 20.0


def test_bookmarks_added_while_loading_are_merged(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    video = make_video(tmp_path)
    write_sidecar(video, [Bookmark(3.0, "old")])
    store.open(video)
    store.add(7.0, "new")  # before the file has been read
    qtbot.waitUntil(lambda: store.loaded, timeout=TIMEOUT_MS)
    assert [mark.note for mark in store.bookmarks] == ["old", "new"]
    qtbot.waitUntil(
        lambda: len(read_bookmark_file(sidecar_path(video)).bookmarks) == 2, timeout=TIMEOUT_MS
    )


def test_store_keeps_a_damaged_file(qtbot, store: BookmarkStore, tmp_path: Path) -> None:
    video = make_video(tmp_path)
    sidecar_path(video).write_text("{oops", encoding="utf-8")
    open_video(qtbot, store, video)
    assert store.has_problem
    store.add(1.0, "new")
    assert "not saved" in store.status
    qtbot.wait(200)
    assert sidecar_path(video).read_text(encoding="utf-8") == "{oops"


def test_switching_videos_ignores_late_results(qtbot, store: BookmarkStore, tmp_path: Path) -> None:
    first = make_video(tmp_path, "a.mkv", b"a")
    second = make_video(tmp_path, "b.mkv", b"b")
    write_sidecar(first, [Bookmark(1.0, "from a")])
    store.open(first)
    store.open(second)
    qtbot.waitUntil(lambda: store.loaded, timeout=TIMEOUT_MS)
    qtbot.wait(100)
    assert store.video == second
    assert store.bookmarks == []


def saved(video: Path) -> list[tuple[float, str]]:
    path = sidecar_path(video)
    if not path.exists():
        return []
    return [(mark.time, mark.note) for mark in read_bookmark_file(path).bookmarks]


def test_close_shows_nothing_and_keeps_what_was_saved(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    video = make_video(tmp_path)
    open_video(qtbot, store, video)
    store.add(5.0, "kept")
    with qtbot.waitSignal(store.changed, timeout=TIMEOUT_MS):
        store.close()
    assert store.video is None and store.bookmarks == [] and store.status == ""
    assert store.add(9.0) is None  # no video: nothing to add to
    store.shutdown()  # waits for the save submitted before closing
    assert saved(video) == [(5.0, "kept")]


def test_close_while_loading_saves_what_was_added(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    """Bookmarks made before the file was read are merged with it, not lost or overwriting it."""
    video = make_video(tmp_path)
    write_sidecar(video, [Bookmark(3.0, "old")])
    store.open(video)
    store.add(7.0, "new")  # before the file has been read
    store.add(3.001, "same frame as old")  # the file's bookmark wins
    store.close()
    assert store.bookmarks == []
    store.shutdown()
    assert saved(video) == [(3.0, "old"), (7.0, "new")]


def test_close_while_loading_never_overwrites_a_damaged_file(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    video = make_video(tmp_path)
    sidecar_path(video).write_text("{oops", encoding="utf-8")
    store.open(video)
    store.add(7.0, "new")
    store.close()
    store.shutdown()
    assert sidecar_path(video).read_text(encoding="utf-8") == "{oops"


def test_opening_another_video_while_loading_saves_what_was_added(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    first = make_video(tmp_path, "a.mkv", b"a")
    second = make_video(tmp_path, "b.mkv", b"b")
    store.open(first)
    store.add(7.0, "for a")
    open_video(qtbot, store, second)
    assert store.bookmarks == []
    store.add(1.0, "for b")
    store.shutdown()
    assert saved(first) == [(7.0, "for a")]
    assert saved(second) == [(1.0, "for b")]


def test_unreadable_video(qtbot, store: BookmarkStore, tmp_path: Path) -> None:
    store.open(tmp_path / "missing.mkv")
    qtbot.waitUntil(lambda: store.loaded, timeout=TIMEOUT_MS)
    assert store.has_problem
    assert "Cannot read the video" in store.status


def test_export_in_the_background(qtbot, store: BookmarkStore, tmp_path: Path) -> None:
    target = tmp_path / "out" / "notes.txt"
    with qtbot.waitSignal(store.exported, timeout=TIMEOUT_MS) as blocker:
        store.export(target, "hello\n")
    assert blocker.args == [str(target), ""]
    assert target.read_text(encoding="utf-8") == "hello\n"


def test_located_defaults() -> None:
    located = Located([], "f", Path("/x"))
    assert located.writable and not located.central and located.note == ""


# -- compatibility: fields this version does not know -----------------------------

#: Bookmarks as a later version might write them, with fields this version does not know.
CAR = {"time": 3.0, "note": "car", "created": "", "colour": "red", "until": 4.5}
DOG = {"time": 8.0, "note": "dog", "created": "", "colour": "blue"}


def later_file(video: Path, marks: list[dict]) -> dict:
    """A version 1 file with unknown fields at every level."""
    return {
        "format": "tarkka-bookmarks",
        "version": 1,
        "video": {"name": video.name, "fingerprint": content_fingerprint(video), "duration": 12.5},
        "bookmarks": marks,
        "generator": {"name": "Tarkka", "version": "9.9"},
        "tags": ["traffic", None],
    }


def write_raw(video: Path, data: dict) -> Path:
    path = sidecar_path(video)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def read_raw(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_unknown_fields_survive_a_round_trip(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    data = later_file(video, [DOG, CAR])
    parsed = bookmarks_from_json(json.loads(json.dumps(data)))
    assert [mark.note for mark in parsed.bookmarks] == ["car", "dog"]
    assert parsed.bookmarks[0].extra == {"colour": "red", "until": 4.5}
    assert parsed.video_extra == {"duration": 12.5}
    assert parsed.extra == {
        "generator": {"name": "Tarkka", "version": "9.9"},
        "tags": ["traffic", None],
    }
    expected = {**data, "bookmarks": [CAR, DOG]}  # sorted by time
    assert (
        bookmarks_to_json(
            video,
            parsed.fingerprint,
            parsed.bookmarks,
            extra=parsed.extra,
            video_extra=parsed.video_extra,
        )
        == expected
    )
    # The same through the file functions.
    sidecar = write_raw(video, data)
    located = locate(video, tmp_path / "data")
    assert located.writable
    save_bookmarks(located, video, located.bookmarks, tmp_path / "data")
    assert read_raw(sidecar) == expected


def test_unknown_fields_never_replace_known_ones() -> None:
    mark = Bookmark(1.0, "a", extra={"time": 99.0, "kept": True})
    data = bookmarks_to_json(
        Path("/v/holiday.mkv"),
        "abc",
        [mark],
        extra={"version": 7, "format": "x"},
        video_extra={"name": "other.mkv"},
    )
    assert data["format"] == "tarkka-bookmarks" and data["version"] == 1
    assert data["video"]["name"] == "holiday.mkv"
    assert data["bookmarks"] == [{"time": 1.0, "note": "a", "created": "", "kept": True}]


def test_a_renamed_file_keeps_unknown_fields(tmp_path: Path) -> None:
    video = make_video(tmp_path)
    data = later_file(video, [CAR])
    write_raw(video, data)
    renamed = video.rename(tmp_path / "trip.mkv")
    located = locate(renamed, tmp_path / "data")
    save_bookmarks(located, renamed, located.bookmarks, tmp_path / "data")
    assert read_raw(sidecar_path(renamed)) == {
        **data,
        "video": {**data["video"], "name": "trip.mkv"},
    }


def test_editing_and_deleting_keep_unknown_fields_with_their_bookmark(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    video = make_video(tmp_path)
    data = later_file(video, [CAR, DOG])
    sidecar = write_raw(video, data)
    open_video(qtbot, store, video)
    car, dog = store.bookmarks

    store.set_note(car, "red car")
    qtbot.waitUntil(
        lambda: read_raw(sidecar)["bookmarks"][0]["note"] == "red car", timeout=TIMEOUT_MS
    )
    assert read_raw(sidecar) == {**data, "bookmarks": [{**CAR, "note": "red car"}, DOG]}

    store.remove(dog)  # its fields go with it
    qtbot.waitUntil(lambda: len(read_raw(sidecar)["bookmarks"]) == 1, timeout=TIMEOUT_MS)
    assert read_raw(sidecar) == {**data, "bookmarks": [{**CAR, "note": "red car"}]}

    new = store.add(10.0, "new")  # a new bookmark has only the fields this version knows
    assert new is not None
    qtbot.waitUntil(lambda: len(read_raw(sidecar)["bookmarks"]) == 2, timeout=TIMEOUT_MS)
    assert read_raw(sidecar)["bookmarks"][1] == {
        "time": 10.0,
        "note": "new",
        "created": new.created,
    }


def test_bookmarks_added_while_loading_keep_unknown_fields(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    video = make_video(tmp_path)
    data = later_file(video, [CAR])
    sidecar = write_raw(video, data)
    store.open(video)
    new = store.add(7.0, "new")  # before the file has been read
    store.add(3.004, "same frame")  # the file's bookmark on this frame wins
    assert new is not None and not store.loaded
    qtbot.waitUntil(lambda: store.loaded, timeout=TIMEOUT_MS)
    assert [mark.note for mark in store.bookmarks] == ["car", "new"]
    qtbot.waitUntil(lambda: len(read_raw(sidecar)["bookmarks"]) == 2, timeout=TIMEOUT_MS)
    assert read_raw(sidecar) == {
        **data,
        "bookmarks": [CAR, {"time": 7.0, "note": "new", "created": new.created}],
    }


def test_closing_while_loading_keeps_unknown_fields(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    """The other merge: the video is closed before its file has been read."""
    video = make_video(tmp_path)
    data = later_file(video, [CAR])
    sidecar = write_raw(video, data)
    store.open(video)
    new = store.add(7.0, "new")
    assert new is not None and not store.loaded
    store.close()
    store.shutdown()
    assert read_raw(sidecar) == {
        **data,
        "bookmarks": [CAR, {"time": 7.0, "note": "new", "created": new.created}],
    }


def test_a_newer_version_is_refused_and_never_overwritten(
    qtbot, store: BookmarkStore, tmp_path: Path
) -> None:
    video = make_video(tmp_path)
    sidecar = sidecar_path(video)
    text = json.dumps({**later_file(video, [CAR]), "version": 2})
    sidecar.write_text(text, encoding="utf-8")
    located = locate(video, tmp_path / "data")
    assert not located.writable
    assert "newer version" in located.note

    open_video(qtbot, store, video)
    assert store.has_problem
    assert store.bookmarks == []
    store.add(1.0, "new")
    assert "not saved" in store.status
    qtbot.wait(200)
    assert sidecar.read_text(encoding="utf-8") == text
    assert not (tmp_path / "data").exists()  # not saved elsewhere either
