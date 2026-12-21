# SPDX-License-Identifier: GPL-3.0-or-later
"""Watched words: a standing list of words and phrases looked for in every track.

An entry is matched like a search query (:func:`~tarkka.core.subtitles.search.parse_query`):
case and formatting do not matter, a phrase is found only as a whole and
never across two lines, and an entry is found anywhere in a word unless it
stands in double quotes, which ask for a whole word (ADR 0040). Alternatives
separated by ``|`` make one entry, found where any of them is.

:class:`WordWatcher` follows a :class:`~tarkka.core.subtitles.store.SubtitleStore`
and matches each text track as it becomes ready or grows, a part of a track
per turn of the event loop, so that opening a file never waits for it. A
part's lines are folded into one string at once and each entry found with
``str.find``: for a track of 5000 lines and 30 entries that takes a few
milliseconds, where folding line by line, as the search does, takes several
times as long.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from tarkka.core.subtitles.model import SubtitleTrack, TrackStatus
from tarkka.core.subtitles.search import ALTERNATIVE, Query, parse_alternatives, parse_query
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.core.subtitles.text import is_whole_word

#: Lines matched in one turn of the event loop.
PART_LINES = 2000
#: A track that is still growing (a transcript being recognised) is matched
#: again at most this often.
GROWING_DELAY_MS = 1000

#: Joins the lines of a part; no entry contains it, so no match spans two lines.
_SEPARATOR = "\x00"
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class WatchEntry:
    """One line of the watch list."""

    #: The entry as written, quotes included; searching for it finds the same lines.
    text: str
    #: Its alternatives, at least one.
    queries: tuple[Query, ...] = field(compare=False)

    @property
    def label(self) -> str:
        """The entry for display: without quotes, whitespace collapsed."""
        labels: list[str] = []
        for part in self.text.split(ALTERNATIVE):
            text = " ".join(part.split())
            if parse_query(text).whole_word:
                text = " ".join(text[1:-1].split())
            if text:
                labels.append(text)
        return f" {ALTERNATIVE} ".join(labels)


def parse_watch_list(text: str | Iterable[str]) -> list[WatchEntry]:
    """Entries from the list's text, one per line; blank lines and repeats are left out."""
    lines = text.splitlines() if isinstance(text, str) else text
    entries: list[WatchEntry] = []
    seen: set[frozenset[Query]] = set()
    for line in lines:
        written = line.strip()
        queries = parse_alternatives(written)
        if not queries or frozenset(queries) in seen:
            continue
        seen.add(frozenset(queries))
        entries.append(WatchEntry(written, queries))
    return entries


@dataclass(frozen=True)
class WatchHit:
    """A line with at least one watched entry in it."""

    track: SubtitleTrack
    cue_index: int
    #: The line's start, kept so that a hit stays usable while its track
    #: changes and waits to be matched again.
    start: float
    #: The entries found in the line, in the order of the list.
    entries: tuple[WatchEntry, ...]

    @property
    def label(self) -> str:
        """The entries found in the line, for a mark's or a line's tooltip."""
        return ", ".join(entry.label for entry in self.entries)


@dataclass(frozen=True)
class FoundEntry:
    """An entry found in the current media, with the number of lines per track."""

    entry: WatchEntry
    #: (track label, number of lines) for each track the entry was found in.
    per_track: tuple[tuple[str, int], ...]

    @property
    def lines(self) -> int:
        return sum(count for _label, count in self.per_track)


class FoldedLines:
    """Lines folded for matching all at once, as the search folds each line.

    Whitespace runs become one space and case is folded, so a needle from
    :func:`~tarkka.core.subtitles.text.normalise_query` is found where the
    search would find it.
    """

    def __init__(self, lines: Sequence[str]) -> None:
        joined = _SEPARATOR.join(lines)
        if joined.count(_SEPARATOR) != max(0, len(lines) - 1):  # a line holds the separator
            joined = _SEPARATOR.join(line.replace(_SEPARATOR, " ") for line in lines)
        self.text = _SPACES.sub(" ", joined).casefold()
        self._starts = [0] + [match.end() for match in re.finditer(_SEPARATOR, self.text)]

    def lines_with(self, query: Query) -> list[int]:
        """Indices of the lines where the query is found, in order."""
        needle = query.needle
        if not needle:
            return []
        text = self.text
        lines: list[int] = []
        start = text.find(needle)
        while start != -1:
            end = start + len(needle)
            if query.whole_word and not is_whole_word(text, start, end):
                start = text.find(needle, start + 1)
                continue
            line = bisect.bisect_right(self._starts, start) - 1
            if not lines or lines[-1] != line:
                lines.append(line)
            start = text.find(needle, end)
        return lines

    def lines_with_any(self, queries: Sequence[Query]) -> list[int]:
        """Indices of the lines where any of the queries is found, in order."""
        if len(queries) == 1:
            return self.lines_with(queries[0])
        return sorted({line for query in queries for line in self.lines_with(query)})


def find_watched(
    track: SubtitleTrack, entries: Sequence[WatchEntry], first: int = 0, stop: int | None = None
) -> list[WatchHit]:
    """The lines of ``track`` (from ``first`` up to ``stop``) with watched entries."""
    cues = track.cues[first:stop]
    if not cues or not entries:
        return []
    folded = FoldedLines([cue.plain for cue in cues])
    found: dict[int, list[WatchEntry]] = {}
    for entry in entries:
        for line in folded.lines_with_any(entry.queries):
            found.setdefault(line, []).append(entry)
    order = {entry: number for number, entry in enumerate(entries)}
    return [
        WatchHit(
            track,
            first + line,
            cues[line].start,
            tuple(sorted(found[line], key=order.__getitem__)),
        )
        for line in sorted(found)
    ]


@dataclass
class _Job:
    """A track being matched part by part."""

    key: str
    signature: tuple[int, int]
    next_line: int = 0
    hits: list[WatchHit] = field(default_factory=list)


def _signature(track: SubtitleTrack) -> tuple[int, int]:
    """Changes when the track's lines change: replaced (a new list) or added to."""
    return (id(track.cues), len(track.cues))


class WordWatcher(QObject):
    """Finds the watched entries in every text track of the current media.

    Runs on the GUI thread: tracks are matched a part (:data:`PART_LINES`)
    per turn of the event loop and only when their lines have changed.
    """

    #: The hits changed.
    changed = Signal()
    #: Every track has been matched and the media's own tracks have been read.
    settled = Signal()

    def __init__(self, store: SubtitleStore, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._store = store
        self._entries: list[WatchEntry] = []
        self._enabled = True
        self._media_path: Path | None = None
        #: Hits per track key, for the tracks matched with the current entries.
        self._hits: dict[str, list[WatchHit]] = {}
        #: The signature of each track when it was matched.
        self._matched: dict[str, tuple[int, int]] = {}
        self._queue: list[str] = []
        self._job: _Job | None = None
        self._all_hits: list[WatchHit] | None = None
        self._growing: set[str] = set()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._work)
        self._growing_timer = QTimer(self)
        self._growing_timer.setSingleShot(True)
        self._growing_timer.setInterval(GROWING_DELAY_MS)
        self._growing_timer.timeout.connect(self._on_growing_due)

        store.tracks_changed.connect(self._on_tracks_changed)
        store.track_updated.connect(self._on_track_updated)
        self._on_tracks_changed()

    # -- public API ------------------------------------------------------------

    @property
    def entries(self) -> list[WatchEntry]:
        return list(self._entries)

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def active(self) -> bool:
        """Watching is on and the list has entries."""
        return self._enabled and bool(self._entries)

    @property
    def busy(self) -> bool:
        """Some tracks are still to be matched."""
        return self._job is not None or bool(self._queue) or bool(self._growing)

    def set_entries(self, entries: Sequence[WatchEntry]) -> None:
        entries = list(entries)
        if entries == self._entries:
            return
        self._entries = entries
        self._restart()

    def set_enabled(self, enabled: bool) -> None:
        if bool(enabled) == self._enabled:
            return
        self._enabled = bool(enabled)
        self._restart()

    @property
    def hits(self) -> list[WatchHit]:
        """All lines with watched entries, in time order; ties keep the store's track order."""
        if self._all_hits is None:
            order = {track.key: number for number, track in enumerate(self._store.tracks)}
            hits = [
                hit
                for key in sorted(self._hits, key=lambda key: order.get(key, len(order)))
                for hit in self._hits[key]
            ]
            hits.sort(key=lambda hit: hit.start)
            self._all_hits = hits
        return list(self._all_hits)

    def hits_in(self, track: SubtitleTrack) -> list[WatchHit]:
        """The lines of one track with watched entries."""
        return list(self._hits.get(track.key, []))

    def found(self) -> list[FoundEntry]:
        """The entries found in the current media, most lines first, then in list order."""
        counts: dict[WatchEntry, list[tuple[str, int]]] = {}
        for track in self._store.tracks:
            in_track: dict[WatchEntry, int] = {}
            for hit in self._hits.get(track.key, []):
                for entry in hit.entries:
                    in_track[entry] = in_track.get(entry, 0) + 1
            for entry, count in in_track.items():
                counts.setdefault(entry, []).append((track.label, count))
        found = [
            FoundEntry(entry, tuple(counts[entry])) for entry in self._entries if entry in counts
        ]
        found.sort(key=lambda item: -item.lines)  # stable: list order breaks ties
        return found

    # -- matching --------------------------------------------------------------

    def _restart(self) -> None:
        """Forget all results and match every track again."""
        had_hits = bool(self._hits)
        self._hits = {}
        self._matched = {}
        self._queue = []
        self._job = None
        self._growing = set()
        self._growing_timer.stop()
        self._all_hits = None
        self._schedule_changed_tracks()
        if had_hits:
            self.changed.emit()
        self._check_settled()

    def _on_tracks_changed(self) -> None:
        if self._store.media_path != self._media_path:
            self._media_path = self._store.media_path
            self._restart()
            return
        keys = {track.key for track in self._store.tracks}
        gone = [key for key in self._hits if key not in keys]
        for key in gone:
            del self._hits[key]
        for key in [key for key in self._matched if key not in keys]:
            del self._matched[key]
        self._queue = [key for key in self._queue if key in keys]
        self._growing &= keys
        if self._job is not None and self._job.key not in keys:
            self._job = None
        if gone:
            self._all_hits = None
            self.changed.emit()
        self._schedule_changed_tracks()
        self._check_settled()

    def _on_track_updated(self, key: str) -> None:
        track = self._store.track(key)
        if track is None or not self.active:
            return
        if track.status is not TrackStatus.READY:
            if key in self._hits:  # a track that failed or is loading again
                del self._hits[key]
                self._matched.pop(key, None)
                self._all_hits = None
                self.changed.emit()
            return
        if track.activity:
            self._growing.add(key)
            if not self._growing_timer.isActive():
                self._growing_timer.start()
            return
        self._growing.discard(key)
        self._schedule(track)
        self._check_settled()

    def _on_growing_due(self) -> None:
        keys, self._growing = self._growing, set()
        for key in keys:
            track = self._store.track(key)
            if track is not None and track.status is TrackStatus.READY:
                self._schedule(track)

    def _schedule_changed_tracks(self) -> None:
        if not self.active:
            return
        for track in self._store.tracks:
            # A growing track waits for its timer.
            if track.status is TrackStatus.READY and track.key not in self._growing:
                self._schedule(track)

    def _schedule(self, track: SubtitleTrack) -> None:
        """Match the track if its lines changed since it was last matched."""
        if not self.active:
            return
        signature = _signature(track)
        if self._matched.get(track.key) == signature:
            return
        if self._job is not None and self._job.key == track.key:
            if self._job.signature == signature:
                return
            self._job = None  # changed while being matched: start again
        if track.key not in self._queue:
            self._queue.append(track.key)
        if not self._timer.isActive():
            self._timer.start()

    def _work(self) -> None:
        """Match one part of a track."""
        if self._job is None:
            while self._queue:
                track = self._store.track(self._queue.pop(0))
                if track is not None and track.status is TrackStatus.READY:
                    self._job = _Job(track.key, _signature(track))
                    break
        job = self._job
        if job is None:
            self._check_settled()
            return
        track = self._store.track(job.key)
        if track is None or _signature(track) != job.signature:
            self._job = None
            if track is not None:
                self._schedule(track)
        else:
            stop = min(len(track.cues), job.next_line + PART_LINES)
            job.hits.extend(find_watched(track, self._entries, job.next_line, stop))
            job.next_line = stop
            if stop >= len(track.cues):
                self._job = None
                self._matched[job.key] = job.signature
                previous = self._hits.get(job.key, [])
                if job.hits:
                    self._hits[job.key] = job.hits
                else:
                    self._hits.pop(job.key, None)
                if previous or job.hits:
                    self._all_hits = None
                    self.changed.emit()
        if self._job is not None or self._queue:
            self._timer.start()
        else:
            self._check_settled()

    def _check_settled(self) -> None:
        if not self.busy and not self._store.loading:
            self.settled.emit()
