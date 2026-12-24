# SPDX-License-Identifier: GPL-3.0-or-later
"""Editing the text of the tracks Tarkka recognises (ADR 0041).

An edit makes a new cue list from a track's cues: :func:`with_line_text`,
:func:`with_spans_replaced` and :func:`without_lines` keep every cue they
do not change, so comparing the lists by identity shows what changed. :class:`EditHistory` holds the
edits of the current media for Undo and Redo.

The feature that made a track keeps its edits in Tarkka's data folder
(:func:`default_edits_dir`), in files named by :func:`content_key`, and
saves them with an :class:`OrderedWriter`, so that a later edit is never
overwritten by an earlier one that was slower to save.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from tarkka.core.bookmarks import content_fingerprint
from tarkka.core.subtitles.model import Cue, SubtitleTrack
from tarkka.core.subtitles.search import merge_spans

log = logging.getLogger(__name__)


def default_edits_dir() -> Path:
    """``~/.local/share/tarkka/edits`` on Linux, ``%LOCALAPPDATA%\\tarkka\\edits`` on Windows."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return Path(base or Path.home() / ".local" / "share") / "tarkka" / "edits"


def content_key(path: Path) -> str:
    """The name of a media file's edits: from its content, as bookmarks in the data folder.

    The size and both ends of the file, not its modification time, so a
    copied or touched file keeps its edits. Reads the file: call it in a
    worker thread.
    """
    return content_fingerprint(path)


# -- edits ---------------------------------------------------------------------


def line_text(text: str) -> str:
    """A line's text as the user typed it, tidied: no blank lines, no spaces at the ends."""
    lines = (line.strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def with_line_text(cues: Sequence[Cue], index: int, text: str) -> list[Cue]:
    """The cues with one line's text replaced; an empty text deletes the line.

    Recognised tracks hold plain text, and so does an edited line: what the
    user types is the text, markup-like characters included.
    """
    text = line_text(text)
    if not text:
        return without_lines(cues, [index])
    old = cues[index]
    changed = list(cues)
    changed[index] = Cue(old.start, old.end, text, text)
    return changed


def with_spans_replaced(
    cues: Sequence[Cue],
    spans: Mapping[int, Iterable[tuple[int, int]]],
    text: str,
    *,
    match_case: bool = False,
) -> list[Cue]:
    """The cues with these spans of their text replaced by ``text``.

    ``spans`` maps a line's index to (start, end) indices into its plain
    text, as search hits give them. The text goes in as typed, or with
    ``match_case`` with the capitals of each span (:func:`matched_case`).
    Spaces the replacement leaves doubled are joined, and a line left
    without text is deleted.
    """
    changed = list(cues)
    emptied: list[int] = []
    for index, line_spans in spans.items():
        old = cues[index]
        pieces: list[str] = []
        at = 0
        for start, end in merge_spans(line_spans):
            hit = old.plain[start:end]
            pieces += [old.plain[at:start], matched_case(hit, text) if match_case else text]
            at = end
        pieces.append(old.plain[at:])
        new = line_text("\n".join(" ".join(line.split()) for line in "".join(pieces).splitlines()))
        if not new:
            emptied.append(index)
        elif new != old.plain:
            changed[index] = Cue(old.start, old.end, new, new)
    return without_lines(changed, emptied) if emptied else changed


def matched_case(hit: str, text: str) -> str:
    """``text`` with the capitals of the ``hit`` it replaces.

    A hit in capitals (two letters or more) gets the text in capitals, and
    a hit that starts with a capital gets its first letter as one; the
    text is otherwise as typed. Replacing "sean" with "shaun" thus keeps a
    sentence's capital ("Sean" becomes "Shaun") and a capitalised track's
    capitals ("SEAN" becomes "SHAUN"), and a name typed with its capital
    is used as typed.
    """
    letters = [char for char in hit if char.isalpha()]
    if len(letters) >= 2 and all(char.isupper() for char in letters):
        return text.upper()
    if letters and letters[0].isupper():
        first = next((at for at, char in enumerate(text) if char.isalpha()), None)
        if first is not None:
            return text[:first] + text[first].upper() + text[first + 1 :]
    return text


def without_lines(cues: Sequence[Cue], indices: Iterable[int]) -> list[Cue]:
    """The cues without the lines at these indices."""
    dropped = set(indices)
    return [cue for index, cue in enumerate(cues) if index not in dropped]


# -- undo and redo ---------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class EditStep:
    """One edit of a track: its cues before and after it."""

    track: SubtitleTrack
    #: What the edit did, for the menu: "Edit line", "Delete line".
    label: str
    before: list[Cue]
    after: list[Cue]


class EditHistory:
    """The edits that can be undone and redone, last one first."""

    def __init__(self) -> None:
        self._done: list[EditStep] = []
        self._undone: list[EditStep] = []

    def push(self, step: EditStep) -> None:
        """Record an edit; the edits undone before it can no longer be redone."""
        self._done.append(step)
        self._undone.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self._done)

    @property
    def can_redo(self) -> bool:
        return bool(self._undone)

    @property
    def undo_label(self) -> str:
        """What Undo would take back, or ""."""
        return self._done[-1].label if self._done else ""

    @property
    def redo_label(self) -> str:
        """What Redo would make again, or ""."""
        return self._undone[-1].label if self._undone else ""

    def undo(self) -> EditStep | None:
        """The edit to take back (its ``before`` is the cues to set), or None."""
        if not self._done:
            return None
        step = self._done.pop()
        self._undone.append(step)
        return step

    def redo(self) -> EditStep | None:
        """The edit to make again (its ``after`` is the cues to set), or None."""
        if not self._undone:
            return None
        step = self._undone.pop()
        self._done.append(step)
        return step

    def forget(self, track: SubtitleTrack) -> bool:
        """Drop the edits of a track that is gone or replaced; whether there were any."""
        done = [step for step in self._done if step.track is not track]
        undone = [step for step in self._undone if step.track is not track]
        changed = len(done) != len(self._done) or len(undone) != len(self._undone)
        self._done, self._undone = done, undone
        return changed

    def clear(self) -> bool:
        """Drop every edit (another file was opened); whether there were any."""
        changed = bool(self._done or self._undone)
        self._done, self._undone = [], []
        return changed


# -- saving ------------------------------------------------------------------------


class OrderedWriter:
    """Runs jobs in one worker thread, one after another in the order given.

    Jobs must hold only plain data, never a Qt object: the worker may be the
    last to hold what a job refers to (ADR 0028).
    """

    def __init__(self, name: str) -> None:
        self._name = name
        self._jobs: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._pending = 0
        self._idle = threading.Condition()
        self._thread: threading.Thread | None = None

    def submit(self, job: Callable[[], None]) -> None:
        with self._idle:
            self._pending += 1
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name=self._name)
                self._thread.start()
        self._jobs.put(job)

    def flush(self, timeout: float | None = None) -> bool:
        """Wait until every job submitted so far has run; False if the time ran out."""
        with self._idle:
            return self._idle.wait_for(lambda: self._pending == 0, timeout)

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception:  # logged, and the next job still runs
                log.exception("Saving edits failed")
            finally:
                del job
                with self._idle:
                    self._pending -= 1
                    self._idle.notify_all()
