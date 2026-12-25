# SPDX-License-Identifier: GPL-3.0-or-later
"""Item models for the transcript list and the search results."""

from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPersistentModelIndex, Qt

from tarkka.core.subtitles.model import Cue, SubtitleTrack
from tarkka.core.subtitles.search import SearchHit
from tarkka.core.timefmt import format_time, needs_hours

CueRole = Qt.ItemDataRole.UserRole + 1
HitRole = Qt.ItemDataRole.UserRole + 2
TimeTextRole = Qt.ItemDataRole.UserRole + 3
#: The only role in ``dataChanged`` when only a row's marks changed (playing,
#: previous, hit, watched word): it looks different but keeps its text and size. The data
#: itself is read from the model (``current_row`` etc.), not by this role.
MarksRole = Qt.ItemDataRole.UserRole + 4

_Index = QModelIndex | QPersistentModelIndex


class CueListModel(QAbstractListModel):
    """The cues of one track. Knows which row is playing and which rows contain hits.

    Rows with watched words (ADR 0040) carry the entries found in them.

    Between lines no row is playing; the line before the position is then the
    previous row, so the list still shows where playback is.
    """

    def __init__(self, parent: object = None) -> None:
        super().__init__(parent)
        self._track: SubtitleTrack | None = None
        self._cues: list[Cue] = []
        #: The track's cue list the rows were last taken from. A track that
        #: grows extends this list; an edit gives the track a new one.
        self._source: list[Cue] = []
        self._current: int | None = None
        self._previous: int | None = None
        self._hit_rows: frozenset[int] = frozenset()
        #: Row → the watched entries found in it, e.g. "Commodore 64, computer".
        self._watch_rows: dict[int, str] = {}
        self._show_hours = False

    @property
    def track(self) -> SubtitleTrack | None:
        return self._track

    @property
    def current_row(self) -> int | None:
        return self._current

    @property
    def previous_row(self) -> int | None:
        """The line before the position, marked while no line is shown."""
        return self._previous

    def set_track(self, track: SubtitleTrack | None) -> None:
        """Show this track's cues (call again after its cues changed)."""
        self.beginResetModel()
        self._track = track
        self._source = track.cues if track is not None else []
        self._cues = list(self._source)
        self._current = None
        self._previous = None
        self._hit_rows = frozenset()
        self._watch_rows = {}
        self._show_hours = bool(self._cues) and needs_hours(self._cues[-1].end)
        self.endResetModel()

    def shows_all_cues(self) -> bool:
        """Whether the rows are the track's cues as they are now."""
        track = self._track
        return (
            track is not None and track.cues is self._source and len(track.cues) == len(self._cues)
        )

    def show_added_cues(self) -> bool:
        """Add the cues the track got at its end since it was set; False if it changed otherwise."""
        track = self._track
        if track is None or track.cues is not self._source or len(track.cues) < len(self._cues):
            return False
        if self._cues and track.cues[len(self._cues) - 1] is not self._cues[-1]:
            return False
        first, last = len(self._cues), len(track.cues) - 1
        if last >= first:
            self.beginInsertRows(QModelIndex(), first, last)
            self._cues.extend(track.cues[first:])
            self.endInsertRows()
            if not self._show_hours and needs_hours(self._cues[-1].end):
                self._show_hours = True
                self.dataChanged.emit(self.index(0), self.index(last))
        return True

    def show_changed_cues(self) -> None:
        """Show the track's cues after they were replaced, as by an edit (ADR 0041).

        Rows before and after the changed ones stay, so the list keeps its
        place: the cues that differ are updated, removed or inserted.
        """
        track = self._track
        if track is None:
            return
        old, new = self._cues, track.cues
        limit = min(len(old), len(new))
        first = 0
        while first < limit and old[first] is new[first]:
            first += 1
        kept_end = 0
        while kept_end < limit - first and old[-1 - kept_end] is new[-1 - kept_end]:
            kept_end += 1
        removed, added = len(old) - first - kept_end, len(new) - first - kept_end
        # The rows move: the playing row is marked again by whoever follows playback.
        self._current = self._previous = None
        if removed == added:
            self._cues[first : first + removed] = new[first : first + added]
            if removed:
                self.dataChanged.emit(self.index(first), self.index(first + removed - 1))
        else:
            if removed:
                self.beginRemoveRows(QModelIndex(), first, first + removed - 1)
                del self._cues[first : first + removed]
                self.endRemoveRows()
            if added:
                self.beginInsertRows(QModelIndex(), first, first + added - 1)
                self._cues[first:first] = new[first : first + added]
                self.endInsertRows()
        self._source = new
        show_hours = bool(self._cues) and needs_hours(self._cues[-1].end)
        if show_hours != self._show_hours and self._cues:
            self._show_hours = show_hours
            self.dataChanged.emit(self.index(0), self.index(len(self._cues) - 1))

    def set_current_row(self, row: int | None, *, previous: int | None = None) -> None:
        """Mark the playing row, or between lines (``row`` None) the ``previous`` one."""
        if row is not None:
            previous = None
        if (row, previous) == (self._current, self._previous):
            return
        changed = {self._current, self._previous, row, previous}
        self._current, self._previous = row, previous
        for changed_row in changed:
            if changed_row is not None and 0 <= changed_row < len(self._cues):
                index = self.index(changed_row)
                self.dataChanged.emit(index, index, [MarksRole])

    def is_hit_row(self, row: int) -> bool:
        return row in self._hit_rows

    def set_hit_rows(self, rows: set[int]) -> None:
        if rows == self._hit_rows:
            return
        self._hit_rows = frozenset(rows)
        if self._cues:
            self.dataChanged.emit(self.index(0), self.index(len(self._cues) - 1), [MarksRole])

    def watch_label(self, row: int) -> str:
        """The watched entries found in a row, or ""."""
        return self._watch_rows.get(row, "")

    def set_watch_rows(self, rows: dict[int, str]) -> None:
        """Mark the rows with watched words: row → the entries found in it."""
        if rows == self._watch_rows:
            return
        self._watch_rows = dict(rows)
        if self._cues:
            self.dataChanged.emit(self.index(0), self.index(len(self._cues) - 1), [MarksRole])

    def cue(self, row: int) -> Cue:
        return self._cues[row]

    # -- QAbstractListModel ----------------------------------------------------

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._cues)

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self._cues):
            return None
        cue = self._cues[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return cue.plain
        if role == Qt.ItemDataRole.ToolTipRole:
            start = format_time(cue.start, show_hours=True)
            tip = f"{start} to {format_time(cue.end, show_hours=True)}"
            watched = self._watch_rows.get(index.row())
            return f"{tip}\nWatched: {watched}" if watched else tip
        if role == CueRole:
            return cue
        if role == TimeTextRole:
            return format_time(cue.start, show_hours=self._show_hours)
        return None


class HitListModel(QAbstractListModel):
    """Search hits, each shown with the line before and after it.

    When not all hits are listed, a last row says how many were left out
    (:attr:`unlisted_count`). That row has no :data:`HitRole` and cannot be
    selected.
    """

    def __init__(self, parent: object = None) -> None:
        super().__init__(parent)
        self._hits: list[SearchHit] = []
        self._unlisted = 0
        self._show_track = False
        self._show_hours = False

    @property
    def show_track(self) -> bool:
        """True when hits come from several tracks and each shows its track."""
        return self._show_track

    @property
    def listed_count(self) -> int:
        """Number of hit rows, not counting the "not listed" row."""
        return len(self._hits)

    @property
    def unlisted_count(self) -> int:
        return self._unlisted

    def set_hits(self, hits: list[SearchHit], *, show_track: bool, unlisted: int = 0) -> None:
        self.beginResetModel()
        self._hits = list(hits)
        self._unlisted = max(0, unlisted)
        self._show_track = show_track
        self._show_hours = any(needs_hours(hit.cue.end) for hit in hits[-1:])
        self.endResetModel()

    def hit(self, row: int) -> SearchHit:
        return self._hits[row]

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        if parent.isValid():
            return 0
        return len(self._hits) + (1 if self._unlisted else 0)

    def flags(self, index: _Index) -> Qt.ItemFlag:
        if index.isValid() and index.row() >= len(self._hits):
            return Qt.ItemFlag.NoItemFlags  # the "not listed" row
        return super().flags(index)

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or not 0 <= index.row() < self.rowCount():
            return None
        if index.row() >= len(self._hits):
            if role == Qt.ItemDataRole.DisplayRole:
                more = self._unlisted
                return (
                    f"{more} more line{'s' if more != 1 else ''} with hits "
                    f"{'are' if more != 1 else 'is'} not listed. Refine the search to see "
                    "them; F3 and Shift+F3 still visit every line, and all are marked on "
                    "the seek bar."
                )
            return None
        hit = self._hits[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return hit.cue.plain
        if role == HitRole:
            return hit
        if role == TimeTextRole:
            return format_time(hit.start, show_hours=self._show_hours)
        return None
