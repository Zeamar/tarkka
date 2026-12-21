# SPDX-License-Identifier: GPL-3.0-or-later
"""Watched words: parsing the list, matching tracks, and following the store (ADR 0040)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tarkka.core.subtitles import watch as watch_module
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.search import parse_alternatives, parse_query, search
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.core.subtitles.watch import (
    FoldedLines,
    WordWatcher,
    find_watched,
    parse_watch_list,
)
from tests.fakes import FakePlayer


def make_track(lines: list[str], *, key: str = "t", **kwargs) -> SubtitleTrack:
    cues = [Cue.from_markup(10 + i * 10, 14 + i * 10, text) for i, text in enumerate(lines)]
    kwargs.setdefault("kind", TrackKind.EMBEDDED)
    kwargs.setdefault("status", TrackStatus.READY)
    return SubtitleTrack(key=key, cues=cues, **kwargs)


def lines_of(hits) -> list[int]:
    return [hit.cue_index for hit in hits]


# -- the list ------------------------------------------------------------------


def test_the_list_has_one_entry_per_line() -> None:
    entries = parse_watch_list('  Commodore 64  \n\ncomputer\nCOMPUTER\n"ST"\n”Amiga”\nST\n""\n')
    assert [entry.text for entry in entries] == [
        "Commodore 64",
        "computer",  # "COMPUTER" finds the same lines: left out
        '"ST"',
        "”Amiga”",  # Finnish quotation marks
        "ST",  # a substring, unlike the quoted one
        '""',  # nothing inside the quotes: two quote characters to find
    ]
    assert [entry.label for entry in entries] == [
        "Commodore 64", "computer", "ST", "Amiga", "ST", '""',
    ]  # fmt: skip
    assert [entry.queries[0].whole_word for entry in entries] == [
        False, False, True, True, False, False,
    ]  # fmt: skip
    assert parse_watch_list(["tietokone", "  "]) == parse_watch_list("tietokone")


def test_alternatives_make_one_entry() -> None:
    entries = parse_watch_list(['"anna" |  antako ', "antako | anna", 'antako|"anna"', "|", "a ||"])
    assert [entry.text for entry in entries] == ['"anna" |  antako', "antako | anna", "a ||"]
    assert [entry.label for entry in entries] == ["anna | antako", "antako | anna", "a"]
    assert entries[0].queries == parse_alternatives('"anna"|antako')
    track = make_track(["Anna se.", "Annakaan ei.", "Hanna", "antakoon", "muuta"])
    hits = find_watched(track, entries[:1])
    assert [(hit.cue_index, hit.label) for hit in hits] == [
        (0, "anna | antako"),
        (3, "anna | antako"),  # "antako" without quotes is found inside "antakoon"
    ]


def test_quotes_make_a_whole_word_query() -> None:
    assert parse_query('  "Art" ') == parse_query("“art”")
    assert parse_query('"art"').whole_word
    assert not parse_query('"art').whole_word  # unbalanced: found as typed
    assert parse_query('"art').needle == '"art'


# -- matching ------------------------------------------------------------------


def test_a_phrase_is_found_only_as_a_whole() -> None:
    track = make_track(
        [
            "I had a Commodore 64.",
            "Only 64 kilobytes.",  # no "Commodore" before it
            "A COMMODORE\n64 in the attic",  # a line break inside the cue
            "the Commodore",  # the phrase split over two lines
            "64 was enough",
            "<i>Commodore</i>   64:llä pelasin",  # formatting, spaces, a Finnish ending
        ]
    )
    entries = parse_watch_list("Commodore 64")
    assert lines_of(find_watched(track, entries)) == [0, 2, 5]


def test_an_entry_is_found_inside_words_unless_quoted() -> None:
    track = make_track(
        [
            "Kotitietokoneella pelattiin.",
            "Tietokone on rikki.",
            "The first one",
            "Atari ST:llä",
            "ST",
        ]
    )
    assert lines_of(find_watched(track, parse_watch_list("tietokone"))) == [0, 1]
    assert lines_of(find_watched(track, parse_watch_list("st"))) == [2, 3, 4]
    assert lines_of(find_watched(track, parse_watch_list('"ST"'))) == [3, 4]


def test_each_line_names_its_entries_in_list_order() -> None:
    track = make_track(["computer and tietokone", "nothing", "tietokone"])
    entries = parse_watch_list("tietokone\ncomputer")
    hits = find_watched(track, entries)
    assert [(hit.cue_index, hit.label) for hit in hits] == [
        (0, "tietokone, computer"),
        (2, "tietokone"),
    ]
    assert hits[0].start == track.cues[0].start
    assert hits[1].start == track.cues[2].start


def test_a_part_of_a_track_is_matched_with_its_own_line_numbers() -> None:
    track = make_track(["amiga"] * 10)
    entries = parse_watch_list("amiga")
    assert lines_of(find_watched(track, entries, 3, 6)) == [3, 4, 5]
    assert find_watched(track, entries, 10) == []
    assert find_watched(track, []) == []


@pytest.mark.parametrize(
    "query", ["talo", "TALOSSA", "ss", "groß", "line two", "a b", '"talo"', '"ss"', "ä"]
)
def test_folding_a_part_at_once_finds_what_the_search_finds(query: str) -> None:
    lines = [
        "Talossa\toli valo.",
        "<b>TALO</b>",
        "Straße  und\nGROSS",
        "line\none\nline  two",
        "a\u00a0b",
        "ÄITI ja äiti",
        "kerrostalo",
        "with a \x00 in it",  # the separator inside a line
    ]
    track = make_track(lines)
    searched = [hit.cue_index for hit in search([track], query)]
    assert lines_of(find_watched(track, parse_watch_list(query))) == searched


def test_folded_lines_map_matches_back_to_lines() -> None:
    folded = FoldedLines(["abc", "", "ABC abc"])
    assert folded.lines_with(parse_query("abc")) == [0, 2]  # each line once
    assert folded.lines_with(parse_query("")) == []
    assert folded.lines_with_any(parse_alternatives("ab | abc")) == [0, 2]
    assert folded.lines_with_any(parse_alternatives('"" | c')) == [0, 2]


def test_matching_a_long_track_is_quick() -> None:
    import time

    words = ["ja", "sitten", "me", "mentiin", "kotiin", "katsottiin", "televisiota", "ilta"]
    lines = [" ".join(words[(i + j) % len(words)] for j in range(8)) for i in range(5000)]
    lines[4321] = "Sillä Commodore 64:llä pelattiin"
    track = make_track(lines)
    entries = parse_watch_list("\n".join(["Commodore 64", "Amiga", '"ST"', "tietokone"] * 8))
    start = time.perf_counter()
    hits = find_watched(track, entries)
    elapsed = time.perf_counter() - start
    assert lines_of(hits) == [4321]
    assert elapsed < 0.2  # about 5 ms on the development machine


# -- following the store -----------------------------------------------------------


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def store(player: FakePlayer, qapp) -> Iterator[SubtitleStore]:
    store = SubtitleStore(player, tools=None)
    yield store
    store.shutdown()


@pytest.fixture
def watcher(store: SubtitleStore) -> WordWatcher:
    watcher = WordWatcher(store)
    watcher.set_entries(parse_watch_list("amiga\ntietokone"))
    return watcher


def open_file(qtbot, player: FakePlayer, store: SubtitleStore, name: str = "film.mkv") -> None:
    player.finish_loading(Path("/videos") / name)
    qtbot.waitUntil(lambda: not store.loading)  # no FFmpeg: the store gives up at once


def test_the_store_is_loading_until_its_own_tracks_are_read(qtbot, player, store) -> None:
    assert not store.loading
    player.finish_loading(Path("/videos/film.mkv"))
    assert store.loading  # the embedded tracks are being read
    qtbot.waitUntil(lambda: not store.loading)
    store.add_track(make_track(["x"], key="file:a.srt", kind=TrackKind.EXTERNAL,
                               status=TrackStatus.LOADING))  # fmt: skip
    assert store.loading
    store.add_track(make_track(["x"], key="speech", kind=TrackKind.GENERATED,
                               status=TrackStatus.LOADING))  # fmt: skip
    store.set_track_cues("file:a.srt", [Cue.from_markup(1, 2, "x")])
    assert not store.loading  # a generated track does not count
    player.unload()
    assert not store.loading


def test_every_ready_track_is_matched(qtbot, player, store, watcher) -> None:
    open_file(qtbot, player, store)
    settled: list[bool] = []
    watcher.settled.connect(lambda: settled.append(True))
    english = make_track(["an Amiga", "x", "AMIGA 500"], key="en", language="eng")
    finnish = make_track(["Amigalla", "tietokone"], key="fi", language="fin")
    loading = make_track(["amiga"], key="file:b.srt", kind=TrackKind.EXTERNAL,
                         status=TrackStatus.LOADING)  # fmt: skip
    for track in (english, finnish, loading):
        store.add_track(track)
    qtbot.waitUntil(lambda: not watcher.busy)
    assert [(hit.track.key, hit.cue_index) for hit in watcher.hits] == [
        ("en", 0), ("fi", 0), ("fi", 1), ("en", 2),
    ]  # fmt: skip
    assert lines_of(watcher.hits_in(english)) == [0, 2]
    found = watcher.found()
    assert [(item.entry.text, item.lines, item.per_track) for item in found] == [
        ("amiga", 3, (("eng", 2), ("fin", 1))),
        ("tietokone", 1, (("fin", 1),)),
    ]
    assert not settled  # the subtitle file is still being read

    store.set_track_cues("file:b.srt", [Cue.from_markup(1, 2, "amiga")])
    qtbot.waitUntil(lambda: bool(settled))
    assert ("file:b.srt", 0) in [(hit.track.key, hit.cue_index) for hit in watcher.hits]


def test_a_track_is_matched_a_part_at_a_time(qtbot, player, store, watcher, monkeypatch) -> None:
    monkeypatch.setattr(watch_module, "PART_LINES", 4)
    open_file(qtbot, player, store)
    changes: list[int] = []
    watcher.changed.connect(lambda: changes.append(len(watcher.hits)))
    store.add_track(make_track(["amiga"] * 10))
    watcher._timer.stop()
    watcher._work()
    assert watcher.busy and watcher.hits == []  # one part done, nothing reported yet
    watcher._work()
    watcher._work()
    assert not watcher.busy
    assert changes == [10]  # reported once, when the whole track is done


def test_a_track_that_changes_while_matched_is_matched_again(
    qtbot, player, store, watcher, monkeypatch
) -> None:
    monkeypatch.setattr(watch_module, "PART_LINES", 4)
    open_file(qtbot, player, store)
    store.add_track(make_track(["amiga"] * 10))
    watcher._timer.stop()
    watcher._work()
    store.set_track_cues("t", [Cue.from_markup(1, 2, "tietokone")])
    qtbot.waitUntil(lambda: not watcher.busy)
    assert [hit.label for hit in watcher.hits] == ["tietokone"]


def test_a_growing_track_is_matched_when_it_pauses(qtbot, player, store, monkeypatch) -> None:
    monkeypatch.setattr(watch_module, "GROWING_DELAY_MS", 50)
    watcher = WordWatcher(store)
    watcher.set_entries(parse_watch_list("amiga"))
    open_file(qtbot, player, store)
    track = make_track([], key="speech", kind=TrackKind.GENERATED, activity="Recognising")
    store.add_track(track)
    for n in range(5):
        track.add_cues([Cue.from_markup(n * 10, n * 10 + 5, f"line {n} amiga")])
        store.track_changed("speech")
    assert watcher.hits == [] and watcher.busy  # waits for the timer
    qtbot.waitUntil(lambda: len(watcher.hits) == 5)

    track.activity = ""
    track.add_cues([Cue.from_markup(60, 65, "amiga again")])
    store.track_changed("speech")  # finished: matched at once
    qtbot.waitUntil(lambda: len(watcher.hits) == 6)


def test_switching_off_or_emptying_the_list_clears_the_hits(qtbot, player, store, watcher) -> None:
    open_file(qtbot, player, store)
    store.add_track(make_track(["amiga"]))
    qtbot.waitUntil(lambda: len(watcher.hits) == 1)
    watcher.set_enabled(False)
    assert watcher.hits == [] and not watcher.active
    store.add_track(make_track(["amiga"], key="u"))
    qtbot.wait(10)
    assert watcher.hits == []
    watcher.set_enabled(True)
    qtbot.waitUntil(lambda: len(watcher.hits) == 2)
    watcher.set_entries([])
    assert watcher.hits == [] and not watcher.active


def test_another_file_or_closing_forgets_the_hits(qtbot, player, store, watcher) -> None:
    open_file(qtbot, player, store)
    store.add_track(make_track(["amiga"]))
    qtbot.waitUntil(lambda: len(watcher.hits) == 1)
    open_file(qtbot, player, store, "other.mkv")
    assert watcher.hits == []
    store.add_track(make_track(["amiga"]))
    qtbot.waitUntil(lambda: len(watcher.hits) == 1)
    player.unload()
    assert watcher.hits == []


def test_a_removed_or_failed_track_loses_its_hits(qtbot, player, store, watcher) -> None:
    open_file(qtbot, player, store)
    store.add_track(make_track(["amiga"], key="a", kind=TrackKind.GENERATED))
    store.add_track(make_track(["amiga"], key="b", kind=TrackKind.GENERATED))
    qtbot.waitUntil(lambda: len(watcher.hits) == 2)
    store.remove_track("a")
    assert [hit.track.key for hit in watcher.hits] == ["b"]
    store.set_track_cues("b", [], TrackStatus.FAILED)
    assert watcher.hits == []


def test_unchanged_tracks_are_not_matched_again(qtbot, player, store, watcher, monkeypatch):
    open_file(qtbot, player, store)
    store.add_track(make_track(["amiga"], key="a"))
    qtbot.waitUntil(lambda: not watcher.busy)
    calls: list[str] = []
    original = watch_module.find_watched

    def find_watched(track, *args):
        calls.append(track.key)
        return original(track, *args)

    monkeypatch.setattr(watch_module, "find_watched", find_watched)
    store.add_track(make_track(["tietokone"], key="b"))  # tracks_changed for every track
    qtbot.waitUntil(lambda: not watcher.busy)
    assert calls == ["b"]
