# SPDX-License-Identifier: GPL-3.0-or-later
"""Searching subtitle text, and moving between search hits.

Matching is a case-insensitive substring match over the plain text of each
cue (formatting removed, whitespace and line breaks collapsed). A substring
match suits inflected languages: "talo" also finds "talossa" and "talojen".
A query in double quotes is found only as a whole word: ``"art"`` finds
"art" but not "party" (ADR 0040). A ``|`` separates alternatives:
``"colour" | "color"`` finds the lines with either spelling.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from tarkka.core.subtitles.model import Cue, SubtitleTrack
from tarkka.core.subtitles.text import normalise_query

#: Jumps from the hit navigation are compared with the playback position with
#: this much slack, because a seek lands on a frame, not on the exact time.
NAVIGATION_SLACK = 0.25


#: Separates the alternatives of a query.
ALTERNATIVE = "|"
#: Quotes that may open and close a whole-word query (straight and typographic).
_OPENING_QUOTES = '"\u201c\u201d\u201e'
_CLOSING_QUOTES = '"\u201c\u201d'


@dataclass(frozen=True)
class Query:
    """What a search or a watched entry looks for, or one of its alternatives."""

    #: The text to find, normalised (see :func:`normalise_query`); "" finds nothing.
    needle: str
    #: Found only with no letter or digit right before or after it.
    whole_word: bool = False


def parse_query(query: str) -> Query:
    """The query a user typed: in double quotes, a whole word; otherwise a substring."""
    text = query.strip()
    if len(text) >= 3 and text[0] in _OPENING_QUOTES and text[-1] in _CLOSING_QUOTES:
        inner = normalise_query(text[1:-1])
        if inner:
            return Query(inner, whole_word=True)
    return Query(normalise_query(text))


def parse_alternatives(query: str) -> tuple[Query, ...]:
    """The alternatives of a query, separated by ``|``, each parsed by :func:`parse_query`.

    Empty alternatives and repeats are left out; a query without ``|`` is
    one alternative, and an empty one none.
    """
    alternatives: list[Query] = []
    for part in query.split(ALTERNATIVE):
        parsed = parse_query(part)
        if parsed.needle and parsed not in alternatives:
            alternatives.append(parsed)
    return tuple(alternatives)


def query_text(query: str) -> str:
    """The text of a query's first alternative as typed, without its quotes.

    What a replacement of the hits starts from: ``"Sean" | "Shawn"`` gives
    "Sean".
    """
    text = query.split(ALTERNATIVE)[0].strip()
    if len(text) >= 3 and text[0] in _OPENING_QUOTES and text[-1] in _CLOSING_QUOTES:
        return text[1:-1].strip()
    return text


def merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Spans in order, those that overlap joined into one."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


class Timed(Protocol):
    """Anything with a line start time to jump to, such as a :class:`SearchHit`."""

    @property
    def start(self) -> float: ...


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
    normalisation) gives no hits. See :func:`parse_query` for quotes and
    :func:`parse_alternatives` for ``|``.
    """
    alternatives = parse_alternatives(query)
    if not alternatives:
        return []
    hits: list[SearchHit] = []
    for track in tracks:
        if not track.searchable:
            continue
        for index in range(len(track.cues)):
            folded = track.folded(index)
            spans = [
                span
                for alternative in alternatives
                for span in folded.find_all(alternative.needle, whole_word=alternative.whole_word)
            ]
            if spans:
                if len(alternatives) > 1:
                    spans = merge_spans(spans)
                hits.append(SearchHit(track, index, tuple(spans)))
    hits.sort(key=lambda hit: hit.start)  # stable: track order breaks ties
    return hits


def jump_target(start: float, pre_roll: float) -> float:
    """Where a jump to a line starting at ``start`` lands."""
    return max(0.0, start - pre_roll)


def next_hit(hits: Sequence[Timed], position: float, pre_roll: float) -> int | None:
    """Index of the first hit whose jump target is after ``position``.

    Comparing jump targets rather than line starts makes repeated "next"
    work: right after jumping to a hit, the position is before that hit's
    line (the pre-roll), and "next" must still move on to the following one.
    """
    targets = [jump_target(hit.start, pre_roll) for hit in hits]
    index = bisect.bisect_right(targets, position + NAVIGATION_SLACK)
    return index if index < len(hits) else None


def previous_hit(hits: Sequence[Timed], position: float, pre_roll: float) -> int | None:
    """Index of the last hit whose jump target is before ``position``.

    While a hit is playing, "previous" first returns to the start of that
    hit, like the previous-track button of a music player.
    """
    targets = [jump_target(hit.start, pre_roll) for hit in hits]
    index = bisect.bisect_left(targets, position - NAVIGATION_SLACK) - 1
    return index if index >= 0 else None
