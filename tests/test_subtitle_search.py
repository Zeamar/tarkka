# SPDX-License-Identifier: GPL-3.0-or-later
"""Cue lookups by time, search and hit navigation."""

from __future__ import annotations

import pytest

from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.search import jump_target, next_hit, previous_hit, search


def make_track(lines: list[str], *, key: str = "t", language: str = "", step: float = 10.0):
    cues = [Cue.from_markup(5 + i * step, 5 + i * step + 4, text) for i, text in enumerate(lines)]
    return SubtitleTrack(
        key=key, kind=TrackKind.GENERATED, language=language, status=TrackStatus.READY, cues=cues
    )


def test_cues_are_sorted_and_empty_cues_dropped() -> None:
    track = SubtitleTrack(key="t", kind=TrackKind.GENERATED)
    track.set_cues(
        [
            Cue.from_markup(20, 21, "later"),
            Cue.from_markup(10, 11, "earlier"),
            Cue.from_markup(15, 16, "{\\p1}m 0 0 l 1 1{\\p0}"),
        ]
    )
    assert [cue.plain for cue in track.cues] == ["earlier", "later"]


def test_active_and_focus_index() -> None:
    track = make_track(["a", "b", "c"])  # 5-9, 15-19, 25-29
    assert track.active_index(0) is None
    assert track.focus_index(0) == 0  # before the first line: centre on it
    assert track.active_index(6) == 0
    assert track.active_index(10) is None
    assert track.focus_index(10) == 1  # between lines: the next one
    # A seek to a line's start may land a few milliseconds early.
    assert track.active_index(14.98) == 1
    assert track.focus_index(40) == 2  # after the end: the last line
    assert SubtitleTrack(key="e", kind=TrackKind.GENERATED).focus_index(3) is None


def test_overlapping_cues_prefer_the_latest_start() -> None:
    track = SubtitleTrack(key="t", kind=TrackKind.GENERATED)
    track.set_cues([Cue.from_markup(0, 10, "long"), Cue.from_markup(2, 3, "short")])
    assert track.active_index(2.5) == 1


def test_search_is_case_insensitive_substring() -> None:
    track = make_track(["Talossa oli valo.", "Toinen rivi", "TALOJEN takana", "ei osumaa"])
    hits = search([track], "talo")
    assert [hit.cue_index for hit in hits] == [0, 2]
    assert hits[0].spans == ((0, 4),)


def test_search_ignores_formatting_and_line_breaks() -> None:
    track = make_track(["<i>He took</i> the\nbinoculars"])
    assert len(search([track], "took the binoculars")) == 1
    assert search([track], "<i>") == []


def test_search_skips_tracks_that_are_not_ready() -> None:
    ready = make_track(["word"], key="ready")
    loading = make_track(["word"], key="loading")
    loading.status = TrackStatus.LOADING
    assert [hit.track.key for hit in search([ready, loading], "word")] == ["ready"]


def test_search_across_tracks_is_in_time_order() -> None:
    english = make_track(["boat", "x", "boat"], key="en", language="eng")
    finnish = make_track(["y", "boat"], key="fi", language="fin", step=12.0)
    hits = search([english, finnish], "boat")
    assert [(hit.track.key, hit.start) for hit in hits] == [("en", 5), ("fi", 17), ("en", 25)]


def test_blank_query_finds_nothing() -> None:
    assert search([make_track(["anything"])], "  ") == []


def test_hit_context() -> None:
    track = make_track(["one", "two", "three"])
    before, after = search([track], "two")[0].context()
    assert [cue.plain for cue in before] == ["one"]
    assert [cue.plain for cue in after] == ["three"]
    before, after = search([track], "one")[0].context()
    assert before == []


def test_jump_target() -> None:
    assert jump_target(10.0, 1.5) == 8.5
    assert jump_target(1.0, 1.5) == 0.0


@pytest.fixture
def hits():
    # Lines at 5, 15, 25, 35; hits on the lines at 15 and 35.
    return search([make_track(["a", "hit", "b", "hit"])], "hit")


def test_next_hit_moves_on_after_a_jump(hits) -> None:
    pre_roll = 1.5
    assert next_hit(hits, 0.0, pre_roll) == 0
    # Right after jumping to the first hit the position is 13.5, before its line.
    assert next_hit(hits, jump_target(15, pre_roll), pre_roll) == 1
    assert next_hit(hits, jump_target(35, pre_roll), pre_roll) is None


def test_previous_hit_restarts_the_current_hit_first(hits) -> None:
    pre_roll = 1.5
    assert previous_hit(hits, 40.0, pre_roll) == 1
    # Right after jumping to the second hit, "previous" goes to the first one.
    assert previous_hit(hits, jump_target(35, pre_roll), pre_roll) == 0
    # A while into the second hit's line, "previous" replays it.
    assert previous_hit(hits, 36.0, pre_roll) == 1
    assert previous_hit(hits, 5.0, pre_roll) is None


def test_track_label() -> None:
    track = SubtitleTrack(key="t", kind=TrackKind.EMBEDDED, title="Suomi", language="fin")
    assert track.label == "Suomi (fin)"
    track.title = "English (eng)"
    track.language = "eng"
    assert track.label == "English (eng)"
    assert SubtitleTrack(key="t", kind=TrackKind.EMBEDDED, stream_index=3).label == "Track 3"
