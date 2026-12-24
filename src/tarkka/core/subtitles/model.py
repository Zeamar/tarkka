# SPDX-License-Identifier: GPL-3.0-or-later
"""Subtitle cues and tracks."""

from __future__ import annotations

import bisect
import enum
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from tarkka.core.subtitles.text import NormalisedText, plain_text

#: When finding the cue at a playback position, a cue counts as started this
#: much early. An exact seek to a cue's start can land on a frame whose
#: timestamp is a few milliseconds before it.
START_TOLERANCE = 0.05

#: Two cues with the same text are one line when the second starts at most
#: this long after the first ends. That covers rounded times and the gap of
#: two frames that subtitlers often leave between cues. A line said again
#: after a pause (over a second in the recordings checked) stays a line of
#: its own.
REPEAT_GAP = 0.1


@dataclass(frozen=True, slots=True)
class Cue:
    """One subtitle: a time span and its text."""

    start: float
    end: float
    #: Text with the original formatting markup.
    text: str
    #: Text without formatting (see :func:`plain_text`); used for display and search.
    plain: str

    @classmethod
    def from_markup(cls, start: float, end: float, text: str) -> Cue:
        return cls(start, max(start, end), text, plain_text(text))

    def shifted(self, offset: float) -> Cue:
        return Cue(self.start + offset, self.end + offset, self.text, self.plain)


def tidy_cues(cues: Iterable[Cue]) -> list[Cue]:
    """The cues with visible text, sorted by time, as a track keeps them."""
    return sorted((cue for cue in cues if cue.plain), key=lambda cue: (cue.start, cue.end))


def merge_repeats(cues: Iterable[Cue]) -> list[Cue]:
    """The cues sorted by time, with back-to-back cues of the same text joined.

    Some subtitle files split a line that stays on screen into several cues
    with the same text, one after another; the player shows them as one
    line, and so should the transcript. The joined cue keeps the first one's
    start and the latest end. Cues without visible text are dropped, as
    :meth:`SubtitleTrack.set_cues` drops them.
    """
    merged: list[Cue] = []
    for cue in sorted((cue for cue in cues if cue.plain), key=lambda cue: (cue.start, cue.end)):
        last = merged[-1] if merged else None
        if last is not None and cue.text == last.text and cue.start <= last.end + REPEAT_GAP:
            if cue.end > last.end:
                merged[-1] = Cue(last.start, cue.end, last.text, last.plain)
            continue
        merged.append(cue)
    return merged


class TrackKind(enum.Enum):
    EMBEDDED = "embedded"
    EXTERNAL = "external"
    #: Created by a feature (for example speech recognition), not read from a file.
    GENERATED = "generated"


class TrackStatus(enum.Enum):
    #: Text is being extracted or loaded.
    LOADING = "loading"
    READY = "ready"
    FAILED = "failed"
    #: Image-based subtitles (PGS, VobSub, DVB): shown by the player, no text.
    IMAGE = "image"
    #: A subtitle format whose text cannot be read.
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class TrackAction:
    """Something a feature offers to do with some tracks, such as recognising their text.

    The transcript panel shows it as a button with a track it applies to
    when that track has no lines to list.
    """

    #: The button's text, e.g. "Recognise text…".
    label: str
    #: Whether the action applies to a track.
    applies: Callable[[SubtitleTrack], bool] = field(repr=False)
    #: Runs the action for the track with this key.
    run: Callable[[str], None] = field(repr=False)


@dataclass(eq=False)
class SubtitleTrack:
    """A subtitle track of the current media.

    Tracks are owned by :class:`~tarkka.core.subtitles.store.SubtitleStore`
    and changed only in the GUI thread. Cues are sorted by start time.
    """

    #: Stable identifier within the current media, e.g. ``"stream:2"`` or
    #: ``"file:/path/to/video.fi.srt"``.
    key: str
    kind: TrackKind
    title: str = ""
    language: str = ""
    codec: str = ""
    stream_index: int | None = None
    path: Path | None = None
    default: bool = False
    forced: bool = False
    status: TrackStatus = TrackStatus.LOADING
    #: Why the track failed or is unsupported, for the user.
    message: str = ""
    #: Extraction progress from 0 to 1 while loading, when known; for a
    #: ready track with an :attr:`activity`, that activity's progress.
    progress: float | None = None
    #: What is still adding cues to a ready track (e.g. "Recognising
    #: speech"); "" once the track is complete. Its cues can be shown and
    #: searched meanwhile.
    activity: str = ""
    #: Stops :attr:`activity`; None when it cannot be stopped.
    stop: Callable[[], None] | None = field(default=None, repr=False)
    #: Engine track id of the same track, for choosing what is shown on screen.
    engine_id: int | None = None
    #: Keeps the user's edits (ADR 0041): called with the track after each
    #: edit by the feature that made it, which saves them. None when the
    #: track cannot be edited; see :meth:`allow_editing`.
    on_edit: Callable[[SubtitleTrack], None] | None = field(default=None, repr=False)
    #: The cues as recognised, before the user's edits.
    recognised: list[Cue] = field(default_factory=list, repr=False)
    cues: list[Cue] = field(default_factory=list)
    _starts: list[float] = field(default_factory=list, repr=False)
    _folded: list[NormalisedText] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.cues:
            self.set_cues(self.cues)

    # -- content -----------------------------------------------------------

    def set_cues(self, cues: Iterable[Cue]) -> None:
        """Replace the cues. Cues without visible text are dropped."""
        kept = tidy_cues(cues)
        self.cues = kept
        self._starts = [cue.start for cue in kept]
        self._folded = None

    def add_cues(self, cues: Iterable[Cue]) -> None:
        """Add cues; ones that start after the last are appended without sorting again."""
        added = [cue for cue in cues if cue.plain]
        if self.cues and added and min(cue.start for cue in added) < self.cues[-1].start:
            self.set_cues([*self.cues, *added])
            return
        added.sort(key=lambda cue: (cue.start, cue.end))
        self.cues.extend(added)
        self._starts.extend(cue.start for cue in added)
        self._folded = None

    # -- editing (ADR 0041) ----------------------------------------------------

    def allow_editing(
        self, on_edit: Callable[[SubtitleTrack], None], recognised: Iterable[Cue] | None = None
    ) -> None:
        """Let the user edit the track; ``on_edit`` keeps the edits (see :attr:`on_edit`).

        ``recognised`` are the cues as recognised, when the track's cues
        already hold earlier edits; by default the cues it has.
        """
        self.on_edit = on_edit
        self.recognised = tidy_cues(recognised) if recognised is not None else list(self.cues)

    @property
    def editable(self) -> bool:
        """Whether the user can edit the track now: allowed, and not still growing."""
        return self.on_edit is not None and self.status is TrackStatus.READY and not self.activity

    @property
    def edited(self) -> bool:
        """Whether the cues differ from the recognised ones."""
        return self.on_edit is not None and self.cues != self.recognised

    @property
    def searchable(self) -> bool:
        return self.status is TrackStatus.READY

    @property
    def is_text(self) -> bool:
        """False for tracks that can never have text (image-based, unsupported)."""
        return self.status not in (TrackStatus.IMAGE, TrackStatus.UNSUPPORTED)

    def folded(self, index: int) -> NormalisedText:
        """The cue's plain text prepared for searching (computed once per track)."""
        if self._folded is None:
            self._folded = [NormalisedText(cue.plain) for cue in self.cues]
        return self._folded[index]

    # -- lookups by time -----------------------------------------------------

    def index_started_before(self, seconds: float) -> int:
        """Index of the last cue that has started at ``seconds``, or -1."""
        return bisect.bisect_right(self._starts, seconds + START_TOLERANCE) - 1

    def active_index(self, seconds: float) -> int | None:
        """Index of the cue shown at ``seconds``, or None between cues.

        When cues overlap, the one that started last wins.
        """
        index = self.index_started_before(seconds)
        if index >= 0 and self.cues[index].end > seconds:
            return index
        return None

    def focus_index(self, seconds: float) -> int | None:
        """The cue a transcript should centre on at ``seconds``.

        That is the cue being shown, or between cues the next one, so that a
        jump that lands just before a line (the pre-roll) already shows that
        line. After the last cue it is the last cue. None when there are no cues.
        """
        if not self.cues:
            return None
        active = self.active_index(seconds)
        if active is not None:
            return active
        return min(self.index_started_before(seconds) + 1, len(self.cues) - 1)

    # -- display -------------------------------------------------------------

    @property
    def label(self) -> str:
        """Short human-readable name: title and language."""
        title = self.title.strip()
        if not title and self.path is not None:
            title = self.path.name
        language = self.language.strip()
        if title and language and language.lower() not in title.lower():
            return f"{title} ({language})"
        if title:
            return title
        if language:
            return language
        if self.stream_index is not None:
            return f"Track {self.stream_index}"
        return "Subtitles"
