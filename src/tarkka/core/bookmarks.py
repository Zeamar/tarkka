# SPDX-License-Identifier: GPL-3.0-or-later
"""Bookmarks with notes, kept in a small file next to the video.

A video's bookmarks live in ``<video name>.tarkka.json`` in the video's own
folder (``holiday.mkv.tarkka.json``), so they travel with the video when it
is moved or backed up. The file exists only while the video has bookmarks.
It records a fingerprint of the video's content (size and a hash of its
first and last megabyte, like the subtitle cache but without the
modification time), so bookmarks are found again after the video has been
renamed in its folder. When the folder cannot be written to, the file goes
to Tarkka's data folder instead, named by the fingerprint. See
docs/decisions/0016.

The file format is specified in docs/bookmark-format.md. Fields this
version does not know are kept when the file is rewritten: top-level and
``video`` fields as they were, bookmark fields with their bookmark
(docs/decisions/0023).

The file functions block on disk access and run in a worker thread;
:class:`BookmarkStore` runs them there and keeps the bookmarks of the current
video for the GUI thread.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QStandardPaths, Qt, Signal, Slot

from tarkka.core.timefmt import format_time

log = logging.getLogger(__name__)

FORMAT_NAME = "tarkka-bookmarks"
#: Changes only when an older reader would misread the file; fields added
#: under the same version are kept by versions that do not know them.
FORMAT_VERSION = 1
SIDECAR_SUFFIX = ".tarkka.json"
HASHED_BYTES = 1 << 20
#: Bookmarks closer than this (seconds) are on the same frame.
SAME_FRAME = 0.01

#: The fields this version reads, at each level of the file. Other fields
#: are kept as they are when the file is rewritten.
_FILE_FIELDS = frozenset({"format", "version", "video", "bookmarks"})
_VIDEO_FIELDS = frozenset({"name", "fingerprint"})
_BOOKMARK_FIELDS = frozenset({"time", "note", "created"})


@dataclass(frozen=True)
class Bookmark:
    """A moment in the video, with an optional note."""

    time: float
    note: str = ""
    #: When the bookmark was made (ISO 8601, local time), for the record.
    created: str = ""
    #: Fields of this bookmark in the file that this version does not know,
    #: written back unchanged. Not to be modified.
    extra: Mapping[str, Any] = field(default_factory=dict, hash=False)

    @property
    def title(self) -> str:
        """The first line of the note."""
        return self.note.strip().splitlines()[0] if self.note.strip() else ""


def sidecar_path(video: Path) -> Path:
    """``holiday.mkv`` → ``holiday.mkv.tarkka.json`` in the same folder."""
    return video.with_name(video.name + SIDECAR_SUFFIX)


def default_data_dir() -> Path:
    """``~/.local/share/tarkka/bookmarks`` on Linux, for folders that cannot be written to."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return Path(base or Path.home() / ".local" / "share") / "tarkka" / "bookmarks"


def content_fingerprint(path: Path) -> str:
    """A key for the video's content that does not change with its name or modification time."""
    size = path.stat().st_size
    digest = hashlib.sha256(f"{size}:".encode())
    with path.open("rb") as file:
        digest.update(file.read(HASHED_BYTES))
        if size > 2 * HASHED_BYTES:
            file.seek(-HASHED_BYTES, os.SEEK_END)
            digest.update(file.read(HASHED_BYTES))
    return digest.hexdigest()


def now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# -- file format ------------------------------------------------------------------


def bookmarks_to_json(
    video: Path,
    fingerprint: str,
    bookmarks: Iterable[Bookmark],
    *,
    extra: Mapping[str, Any] | None = None,
    video_extra: Mapping[str, Any] | None = None,
) -> dict:
    """The file's JSON. ``extra`` and ``video_extra`` are fields this version does not know."""
    return _with_extra(
        {
            "format": FORMAT_NAME,
            "version": FORMAT_VERSION,
            "video": _with_extra({"name": video.name, "fingerprint": fingerprint}, video_extra),
            "bookmarks": [
                _with_extra(
                    {"time": round(mark.time, 6), "note": mark.note, "created": mark.created},
                    mark.extra,
                )
                for mark in sorted(bookmarks, key=lambda mark: mark.time)
            ],
        },
        extra,
    )


def _with_extra(known: dict[str, Any], extra: Mapping[str, Any] | None) -> dict[str, Any]:
    """``known`` followed by the unknown fields in ``extra``, which never replace a known one."""
    if extra:
        known.update((key, value) for key, value in extra.items() if key not in known)
    return known


def _unknown(data: Mapping[str, Any], known: frozenset[str]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key not in known}


@dataclass(frozen=True)
class BookmarkFile:
    """The contents of a bookmark file."""

    video_name: str
    fingerprint: str
    bookmarks: list[Bookmark]
    #: Top-level fields this version does not know, written back unchanged.
    extra: Mapping[str, Any] = field(default_factory=dict)
    #: Fields of ``video`` this version does not know, written back unchanged.
    video_extra: Mapping[str, Any] = field(default_factory=dict)


def bookmarks_from_json(data: Any) -> BookmarkFile:
    """Parse a bookmark file's JSON; ValueError if it is not one.

    Unknown fields are not an error: they are returned for writing back.
    A newer version number is, because that file may mean something else.
    """
    if not isinstance(data, dict) or data.get("format") != FORMAT_NAME:
        raise ValueError("not a Tarkka bookmarks file")
    if not isinstance(data.get("version"), int) or data["version"] > FORMAT_VERSION:
        raise ValueError("made by a newer version of Tarkka")
    video = data.get("video") if isinstance(data.get("video"), dict) else {}
    marks: list[Bookmark] = []
    for entry in data.get("bookmarks") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("time"), int | float):
            raise ValueError("a bookmark has no valid time")
        marks.append(
            Bookmark(
                time=max(0.0, float(entry["time"])),
                note=str(entry.get("note") or ""),
                created=str(entry.get("created") or ""),
                extra=_unknown(entry, _BOOKMARK_FIELDS),
            )
        )
    marks.sort(key=lambda mark: mark.time)
    return BookmarkFile(
        str(video.get("name") or ""),
        str(video.get("fingerprint") or ""),
        marks,
        extra=_unknown(data, _FILE_FIELDS),
        video_extra=_unknown(video, _VIDEO_FIELDS),
    )


def read_bookmark_file(path: Path) -> BookmarkFile:
    """Raises OSError when the file cannot be read, ValueError when it is not valid."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"damaged file ({exc.msg}, line {exc.lineno})") from exc
    return bookmarks_from_json(data)


def write_atomically(path: Path, text: str) -> None:
    """Write via a temporary file in the same folder, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


# -- finding and saving -----------------------------------------------------------


@dataclass(frozen=True)
class Located:
    """Where a video's bookmarks are, and what they are."""

    bookmarks: list[Bookmark]
    fingerprint: str
    #: The file to write when the bookmarks change.
    target: Path
    #: The target is in the data folder, not next to the video.
    central: bool = False
    #: False when an existing file could not be read: it is never overwritten.
    writable: bool = True
    #: Something the user should know (a renamed file, a problem), or "".
    note: str = ""
    #: Top-level and ``video`` fields of the file that this version does not
    #: know, written back unchanged.
    extra: Mapping[str, Any] = field(default_factory=dict)
    video_extra: Mapping[str, Any] = field(default_factory=dict)


def _located(contents: BookmarkFile, fingerprint: str, target: Path, **options: Any) -> Located:
    return Located(
        contents.bookmarks,
        fingerprint,
        target,
        extra=contents.extra,
        video_extra=contents.video_extra,
        **options,
    )


def locate(video: Path, data_dir: Path) -> Located:
    """Find the bookmarks of ``video``: next to it, under an old name, or in ``data_dir``.

    Raises OSError when the video itself cannot be read.
    """
    fingerprint = content_fingerprint(video)
    sidecar = sidecar_path(video)
    central = data_dir / f"{fingerprint}.json"
    if sidecar.exists():
        return _read_located(sidecar, fingerprint, central=False)
    renamed = _find_renamed(video, fingerprint)
    if renamed is not None:
        old_path, contents = renamed
        try:
            old_path.rename(sidecar)
        except OSError:
            # A folder we cannot change: keep the old file, save elsewhere.
            return _located(contents, fingerprint, central, central=True)
        return _located(
            contents,
            fingerprint,
            sidecar,
            note=f"Found the bookmarks of {contents.video_name} and renamed their file",
        )
    if central.exists():
        return _read_located(central, fingerprint, central=True)
    return Located([], fingerprint, sidecar)


def _read_located(path: Path, fingerprint: str, *, central: bool) -> Located:
    try:
        contents = read_bookmark_file(path)
    except (OSError, ValueError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        return Located(
            [], fingerprint, path, central=central, writable=False,
            note=f"Cannot read {path.name}: {reason}",
        )  # fmt: skip
    return _located(contents, fingerprint, path, central=central)


def _find_renamed(video: Path, fingerprint: str) -> tuple[Path, BookmarkFile] | None:
    """A bookmark file in the video's folder whose video has the same content but is gone."""
    try:
        candidates = sorted(video.parent.glob(f"*{SIDECAR_SUFFIX}"))
    except OSError:
        return None
    for candidate in candidates:
        try:
            contents = read_bookmark_file(candidate)
        except (OSError, ValueError):
            continue
        if contents.fingerprint != fingerprint or not contents.video_name:
            continue
        if (video.parent / contents.video_name).exists():
            continue  # an identical copy under another name keeps its own bookmarks
        return candidate, contents
    return None


@dataclass(frozen=True)
class Saved:
    """Where bookmarks were written; None when there were none and the file was removed."""

    path: Path | None
    central: bool


def save_bookmarks(
    located: Located, video: Path, bookmarks: list[Bookmark], data_dir: Path
) -> Saved:
    """Write the bookmarks to ``located.target``, or to ``data_dir`` if that fails.

    Fields of the file that this version does not know are written back
    (bookmark fields with their bookmark). With no bookmarks left the file is
    removed, unknown fields and all. Raises OSError when nothing could be
    written.
    """
    if not bookmarks:
        with contextlib.suppress(FileNotFoundError):
            located.target.unlink()
        return Saved(None, located.central)
    data = bookmarks_to_json(
        video, located.fingerprint, bookmarks, extra=located.extra, video_extra=located.video_extra
    )
    text = json.dumps(data, ensure_ascii=False, indent=2)
    try:
        write_atomically(located.target, text + "\n")
        return Saved(located.target, located.central)
    except OSError:
        if located.central:
            raise
        central = data_dir / f"{located.fingerprint}.json"
        log.info("Cannot write %s; saving bookmarks to %s", located.target, central)
        write_atomically(central, text + "\n")
        return Saved(central, True)


def merge_bookmarks(existing: Iterable[Bookmark], added: Iterable[Bookmark]) -> list[Bookmark]:
    """``existing`` plus the ``added`` bookmarks that are not on the same frame as one of them."""
    merged = list(existing)
    for mark in added:
        if all(abs(mark.time - item.time) >= SAME_FRAME for item in merged):
            merged.append(mark)
    return sorted(merged, key=lambda item: item.time)


def merge_and_save(video: Path, added: list[Bookmark], data_dir: Path) -> Saved | None:
    """Add bookmarks to those already stored for ``video``, and save them all.

    For bookmarks made while the video's file was still being read, when the
    video is closed (or another one opened) before reading finished. None
    when the stored bookmarks cannot be read: that file is never overwritten.
    """
    located = locate(video, data_dir)
    if not located.writable:
        log.warning("Bookmarks added to %s were not saved: %s", video.name, located.note)
        return None
    return save_bookmarks(located, video, merge_bookmarks(located.bookmarks, added), data_dir)


def export_text(video_name: str, bookmarks: Iterable[Bookmark], *, show_hours: bool) -> str:
    """Bookmarks as plain text: one line per bookmark, later note lines indented."""
    lines = [f"Bookmarks: {video_name}", ""]
    for mark in sorted(bookmarks, key=lambda mark: mark.time):
        stamp = format_time(mark.time, show_hours=show_hours, milliseconds=True)
        note_lines = mark.note.strip().splitlines() or [""]
        lines.append(f"{stamp}  {note_lines[0]}".rstrip())
        lines.extend(f"{' ' * len(stamp)}  {line}".rstrip() for line in note_lines[1:])
    return "\n".join(lines) + "\n"


def write_text_file(path: Path, text: str) -> Path:
    write_atomically(path, text)
    return path


# -- the store ----------------------------------------------------------------------

_LOADED = "loaded"
_SAVED = "saved"
_EXPORTED = "exported"
_ERROR = ":error"


class BookmarkStore(QObject):
    """The bookmarks of the current video, loaded and saved in a worker thread.

    Changes are saved at once, one file operation after another in order.
    Bookmarks added while the file is still being read are merged with what
    it contains.
    """

    #: The list of bookmarks changed (opened, added, edited, removed).
    changed = Signal()
    #: Where the bookmarks are stored, or a problem; for showing to the user.
    status_changed = Signal(str)
    #: An export finished. Arguments: path, error message ("" on success).
    exported = Signal(str, str)

    #: Internal: (generation, kind, payload) posted by the worker.
    _job_event = Signal(int, str, object)

    def __init__(self, data_dir: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._data_dir = data_dir if data_dir is not None else default_data_dir()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tarkka-bookmarks")
        self._generation = 0
        self._video: Path | None = None
        self._bookmarks: list[Bookmark] = []
        self._located: Located | None = None
        self._changed_while_loading = False
        self._status = ""
        self._problem = False
        self._shut_down = False
        self._job_event.connect(self._on_job_event, Qt.ConnectionType.QueuedConnection)

    # -- state -------------------------------------------------------------------

    @property
    def video(self) -> Path | None:
        return self._video

    @property
    def bookmarks(self) -> list[Bookmark]:
        """Sorted by time."""
        return list(self._bookmarks)

    @property
    def loaded(self) -> bool:
        return self._located is not None

    @property
    def status(self) -> str:
        return self._status

    @property
    def has_problem(self) -> bool:
        """True while bookmarks cannot be read or saved."""
        return self._problem

    def find(self, time: float) -> Bookmark | None:
        """The bookmark on the frame at ``time``, if any."""
        return next((mark for mark in self._bookmarks if abs(mark.time - time) < SAME_FRAME), None)

    def next_after(self, time: float) -> Bookmark | None:
        return next((mark for mark in self._bookmarks if mark.time > time + SAME_FRAME), None)

    def previous_before(self, time: float) -> Bookmark | None:
        earlier = [mark for mark in self._bookmarks if mark.time < time - SAME_FRAME]
        return earlier[-1] if earlier else None

    # -- changes -----------------------------------------------------------------

    def open(self, video: Path) -> None:
        """Show the bookmarks of ``video`` (read in the background)."""
        self._leave_video()
        self._video = video
        self._bookmarks = []
        self._located = None
        self._changed_while_loading = False
        self._set_status("Loading bookmarks…", problem=False)
        self.changed.emit()
        self._submit(_LOADED, locate, video, self._data_dir)

    def close(self) -> None:
        """Show no bookmarks: the video was closed. Changes made so far are still saved."""
        if self._video is None:
            return
        self._leave_video()
        self._video = None
        self._bookmarks = []
        self._located = None
        self._set_status("", problem=False)
        self.changed.emit()

    def add(self, time: float, note: str = "") -> Bookmark | None:
        """Add a bookmark; None if there is no video or one is already on that frame."""
        if self._video is None or self.find(time) is not None:
            return None
        mark = Bookmark(max(0.0, time), note, now_text())
        self._bookmarks = sorted([*self._bookmarks, mark], key=lambda item: item.time)
        self._after_change()
        return mark

    def set_note(self, mark: Bookmark, note: str) -> Bookmark:
        updated = dataclasses.replace(mark, note=note)
        self._bookmarks = [updated if item == mark else item for item in self._bookmarks]
        self._after_change()
        return updated

    def remove(self, mark: Bookmark) -> None:
        self._bookmarks = [item for item in self._bookmarks if item != mark]
        self._after_change()

    def export(self, path: Path, text: str) -> None:
        """Write ``text`` to ``path`` in the background; the result comes with :attr:`exported`."""
        self._submit(_EXPORTED, write_text_file, path, text)

    def shutdown(self) -> None:
        """Finish pending saves. Called when the window closes."""
        self._shut_down = True
        self._executor.shutdown(wait=True)

    # -- internals ---------------------------------------------------------------

    def _leave_video(self) -> None:
        """Before another video (or none) is shown: nothing made for this one may be lost.

        Saves already submitted run in order and write what they were given.
        Bookmarks made while the file was still being read have not been
        saved yet; they are merged with the file and saved in the worker.
        Results about this video that are still on their way are dropped.
        """
        video, added = self._video, list(self._bookmarks)
        if video is not None and self._located is None and self._changed_while_loading:
            self._submit(_SAVED, merge_and_save, video, added, self._data_dir)
        self._changed_while_loading = False
        self._generation += 1  # after submitting: the result belongs to this video

    def _after_change(self) -> None:
        self.changed.emit()
        if self._located is None:
            self._changed_while_loading = True
        else:
            self._save()

    def _save(self) -> None:
        located, video = self._located, self._video
        if located is None or video is None:
            return
        if not located.writable:
            self._set_status(f"{located.note}. Changes are not saved.", problem=True)
            return
        self._submit(_SAVED, save_bookmarks, located, video, list(self._bookmarks), self._data_dir)

    def _submit(self, kind: str, function: Callable[..., Any], *args: Any) -> None:
        if self._shut_down:
            return
        generation = self._generation

        def run() -> None:
            try:
                result = function(*args)
            except Exception as exc:  # reported to the user, never lost in the worker
                log.warning("Bookmarks: %s failed: %s", kind, exc)
                self._post(generation, kind + _ERROR, exc)
            else:
                self._post(generation, kind, result)

        self._executor.submit(run)

    def _post(self, generation: int, kind: str, payload: object) -> None:
        """Hand a result to the GUI thread. Runs in the worker."""
        with contextlib.suppress(RuntimeError):  # the store is being destroyed
            self._job_event.emit(generation, kind, payload)

    @Slot(int, str, object)
    def _on_job_event(self, generation: int, kind: str, payload: object) -> None:
        if kind == _EXPORTED or kind == _EXPORTED + _ERROR:
            path = payload if isinstance(payload, Path) else Path()
            self.exported.emit(str(path), "" if kind == _EXPORTED else _reason(payload))
            return
        if generation != self._generation or self._shut_down:
            return  # about a video that is no longer open
        if kind == _LOADED:
            assert isinstance(payload, Located)
            self._on_loaded(payload)
        elif kind == _LOADED + _ERROR:
            assert self._video is not None
            self._located = Located([], "", sidecar_path(self._video), writable=False,
                                    note=f"Cannot read the video ({_reason(payload)})")  # fmt: skip
            self._set_status(f"Bookmarks are not saved: {self._located.note}", problem=True)
        elif kind == _SAVED:
            assert isinstance(payload, Saved) and self._located is not None
            if payload.central != self._located.central and payload.path is not None:
                self._located = dataclasses.replace(
                    self._located, target=payload.path, central=payload.central
                )
            self._describe_location()
        elif kind == _SAVED + _ERROR:
            self._set_status(f"Could not save bookmarks: {_reason(payload)}", problem=True)

    def _on_loaded(self, located: Located) -> None:
        self._bookmarks = merge_bookmarks(located.bookmarks, self._bookmarks)
        self._located = located
        if not located.writable:
            self._set_status(located.note, problem=True)
        else:
            self._describe_location(located.note)
        self.changed.emit()
        if self._changed_while_loading:
            self._changed_while_loading = False
            self._save()

    def _describe_location(self, note: str = "") -> None:
        located = self._located
        if located is None:
            return
        if located.central:
            text = f"Saved in {self._data_dir} (the video's folder cannot be written to)"
        else:
            text = f"Saved next to the video in {located.target.name}"
        self._set_status(f"{note}. {text}" if note else text, problem=False)

    def _set_status(self, text: str, *, problem: bool) -> None:
        self._problem = problem
        if text != self._status:
            self._status = text
            self.status_changed.emit(text)


def _reason(error: object) -> str:
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error)
