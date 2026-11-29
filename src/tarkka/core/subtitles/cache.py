# SPDX-License-Identifier: GPL-3.0-or-later
"""Cache of subtitle text extracted from media files.

Each media file gets one JSON file, named by a key computed from the file's
size, modification time and a hash of its first and last megabyte. Hashing
the whole file would take as long as extracting the subtitles; the size and
both ends change with practically any edit or remux. The key does not depend
on the path, so a moved or renamed file still hits the cache.

The cache has a size limit. When it is exceeded, the entries used least
recently are removed (a hit refreshes the entry's modification time).

Methods block on disk access and are meant to run in a worker thread.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from tarkka.core.subtitles.ffmpeg import StreamInfo
from tarkka.core.subtitles.model import Cue

log = logging.getLogger(__name__)

#: Bump when the cached content changes meaning (e.g. a better extraction).
FORMAT_VERSION = 1
HASHED_BYTES = 1 << 20
DEFAULT_MAX_BYTES = 100 * 1024 * 1024
SUFFIX = ".json"


def default_cache_dir() -> Path:
    """``~/.cache/tarkka/subtitles`` on Linux; the platform's cache location elsewhere."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericCacheLocation)
    if not base:
        base = str(Path.home() / ".cache")
    return Path(base) / "tarkka" / "subtitles"


def cache_key(path: Path) -> str:
    """Key of a media file's cache entry (see module docstring)."""
    stat = path.stat()
    digest = hashlib.sha256()
    digest.update(f"{stat.st_size}:{stat.st_mtime_ns}:".encode())
    with path.open("rb") as file:
        digest.update(file.read(HASHED_BYTES))
        if stat.st_size > 2 * HASHED_BYTES:
            file.seek(-HASHED_BYTES, os.SEEK_END)
            digest.update(file.read(HASHED_BYTES))
    return digest.hexdigest()


@dataclass(frozen=True)
class CachedStream:
    """A subtitle stream with its text, as stored in the cache.

    ``cues`` is None for streams without text (image-based or unsupported).
    Times are file timestamps, before any shift to the player's timeline.
    """

    info: StreamInfo
    cues: list[Cue] | None


class SubtitleCache:
    def __init__(self, directory: Path | None = None, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.directory = directory if directory is not None else default_cache_dir()
        self.max_bytes = max_bytes

    def load(self, key: str) -> list[CachedStream] | None:
        """The cached streams for ``key``, or None on a miss or a damaged entry."""
        path = self._entry(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("Ignoring unreadable subtitle cache entry %s: %s", path.name, exc)
            return None
        if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION:
            return None
        try:
            streams = [_stream_from_json(entry) for entry in data["streams"]]
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("Ignoring damaged subtitle cache entry %s: %s", path.name, exc)
            return None
        with contextlib.suppress(OSError):
            os.utime(path)  # mark as recently used
        return streams

    def save(self, key: str, streams: list[CachedStream]) -> None:
        """Store an entry, then trim the cache to its size limit. Errors are logged only."""
        data = {"version": FORMAT_VERSION, "streams": [_stream_to_json(s) for s in streams]}
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            # Write to a temporary file first, so a crash never leaves half an entry.
            fd, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
                os.replace(temporary, self._entry(key))
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as exc:
            log.warning("Could not write subtitle cache entry: %s", exc)
            return
        self.trim()

    def trim(self) -> None:
        """Remove least recently used entries until the cache fits its size limit."""
        try:
            entries = []
            for path in self.directory.glob(f"*{SUFFIX}"):
                stat = path.stat()
                entries.append((stat.st_mtime, stat.st_size, path))
        except OSError as exc:
            log.warning("Could not list the subtitle cache: %s", exc)
            return
        total = sum(size for _mtime, size, _path in entries)
        for _mtime, size, path in sorted(entries):
            if total <= self.max_bytes:
                break
            try:
                path.unlink()
                total -= size
            except OSError as exc:
                log.warning("Could not remove subtitle cache entry %s: %s", path.name, exc)

    def _entry(self, key: str) -> Path:
        return self.directory / f"{key}{SUFFIX}"


def _stream_to_json(stream: CachedStream) -> dict:
    info = stream.info
    return {
        "index": info.index,
        "codec": info.codec,
        "language": info.language,
        "title": info.title,
        "default": info.default,
        "forced": info.forced,
        "cues": None
        if stream.cues is None
        else [[cue.start, cue.end, cue.text] for cue in stream.cues],
    }


def _stream_from_json(entry: dict) -> CachedStream:
    info = StreamInfo(
        index=int(entry["index"]),
        codec=str(entry["codec"]),
        language=str(entry.get("language", "")),
        title=str(entry.get("title", "")),
        default=bool(entry.get("default", False)),
        forced=bool(entry.get("forced", False)),
    )
    raw = entry.get("cues")
    cues = (
        None
        if raw is None
        else [Cue.from_markup(float(start), float(end), str(text)) for start, end, text in raw]
    )
    return CachedStream(info, cues)
