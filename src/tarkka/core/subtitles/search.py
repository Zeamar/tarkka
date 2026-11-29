# SPDX-License-Identifier: GPL-3.0-or-later
"""Searching subtitle text, and moving between search hits.

Matching is a case-insensitive substring match over the plain text of each
cue (formatting removed, whitespace and line breaks collapsed). A substring
match suits inflected languages: "talo" also finds "talossa" and "talojen".
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable
from dataclasses import dataclass

from tarkka.core.subtitles.model import Cue, SubtitleTrack
from tarkka.core.subtitles.text import normalise_query

#: Jumps from the hit navigation are compared with the playback position with
#: this much slack, because a seek lands on a frame, not on the exact time.
NAVIGATION_SLACK = 0.25


@dataclass(frozen=True)
class SearchHit:
    track: SubtitleTrack
    cue_index: int
    #: Where the query occurs in the cue's plain text, as (start, end) indices.
    spans: tuple[tuple[int, int], ...]

    @property
    def cue(self) -> Cue:
        return self.track.cues[self.cue_index]

    @property
    def start(self) -> float:
        return self.cue.start

    def context(self, before: int = 1, after: int = 1) -> tuple[list[Cue], list[Cue]]:
        """Cues around the hit in the same track: (preceding, following)."""
        cues = self.track.cues
        return (
            cues[max(0, self.cue_index - before) : self.cue_index],
            cues[self.cue_index + 1 : self.cue_index + 1 + after],
        )


def search(tracks: Iterable[SubtitleTrack], query: str) -> list[SearchHit]:
    """All cues of the searchable tracks that contain ``query``, in time order.

    Hits at the same time keep the order of ``tracks``. An empty query (after
    normalisation) gives no hits.
    """
    needle = normalise_query(query)
    if not needle:
        return []
    hits: list[SearchHit] = []
    for track in tracks:
        if not track.searchable:
            continue
        for index in range(len(track.cues)):
            spans = track.folded(index).find_all(needle)
            if spans:
                hits.append(SearchHit(track, index, tuple(spans)))
    hits.sort(key=lambda hit: hit.start)  # stable: track order breaks ties
    return hits


def jump_target(start: float, pre_roll: float) -> float:
    """Where a jump to a line starting at ``start`` lands."""
    return max(0.0, start - pre_roll)


def next_hit(hits: list[SearchHit], position: float, pre_roll: float) -> int | None:
    """Index of the first hit whose jump target is after ``position``.

    Comparing jump targets rather than line starts makes repeated "next"
    work: right after jumping to a hit, the position is before that hit's
    line (the pre-roll), and "next" must still move on to the following one.
    """
    targets = [jump_target(hit.start, pre_roll) for hit in hits]
    index = bisect.bisect_right(targets, position + NAVIGATION_SLACK)
    return index if index < len(hits) else None


def previous_hit(hits: list[SearchHit], position: float, pre_roll: float) -> int | None:
    """Index of the last hit whose jump target is before ``position``.

    While a hit is playing, "previous" first returns to the start of that
    hit, like the previous-track button of a music player.
    """
    targets = [jump_target(hit.start, pre_roll) for hit in hits]
    index = bisect.bisect_left(targets, position - NAVIGATION_SLACK) - 1
    return index if index >= 0 else None
