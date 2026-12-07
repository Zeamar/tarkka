# SPDX-License-Identifier: GPL-3.0-or-later
"""Cache of measured loudness (ADR 0029).

One file per audio stream of a media file, named by the subtitle cache's key
of the media file (size, modification time and both ends; see
:func:`tarkka.core.subtitles.cache.cache_key`) and the stream's number. The
content is a short header and the peak and RMS bytes, compressed with zlib.
Only complete measurements are stored.

Like the subtitle cache, it keeps the entries used most recently up to a
size limit. Methods block on disk access and are meant to run in a worker
thread.
"""

from __future__ import annotations

import contextlib
import logging
import os
import struct
import tempfile
import zlib
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from tarkka.core.loudness.levels import BLOCKS_PER_SECOND, Levels

log = logging.getLogger(__name__)

MAGIC = b"TKLD"
#: Bump when the stored levels change meaning (another scale or block length).
#: Version 2: blocks placed by exact timestamps (version 1 lost blocks after 10 000 s).
FORMAT_VERSION = 2
DEFAULT_MAX_BYTES = 50 * 1024 * 1024
SUFFIX = ".loudness"
#: Magic, format version, blocks per second, number of blocks.
_HEADER = struct.Struct("<4sHHI")


def default_cache_dir() -> Path:
    """``~/.cache/tarkka/loudness`` on Linux; the platform's cache location elsewhere."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericCacheLocation)
    if not base:
        base = str(Path.home() / ".cache")
    return Path(base) / "tarkka" / "loudness"


def encode(levels: Levels) -> bytes:
    header = _HEADER.pack(MAGIC, FORMAT_VERSION, BLOCKS_PER_SECOND, len(levels))
    return header + zlib.compress(bytes(levels.peak) + bytes(levels.rms))


def decode(data: bytes) -> Levels:
    """The levels in a cache entry. Raises ValueError for anything else."""
    try:
        magic, version, rate, count = _HEADER.unpack_from(data)
    except struct.error as exc:
        raise ValueError("too short") from exc
    if magic != MAGIC or version != FORMAT_VERSION or rate != BLOCKS_PER_SECOND:
        raise ValueError("another format")
    try:
        body = zlib.decompress(data[_HEADER.size :])
    except zlib.error as exc:
        raise ValueError(f"damaged: {exc}") from exc
    if len(body) != 2 * count:
        raise ValueError("wrong length")
    return Levels(body[:count], body[count:], complete=True)


class LoudnessCache:
    def __init__(self, directory: Path | None = None, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.directory = directory if directory is not None else default_cache_dir()
        self.max_bytes = max_bytes

    def load(self, key: str, stream_index: int) -> Levels | None:
        """The cached levels, or None on a miss or an unreadable entry."""
        path = self._entry(key, stream_index)
        try:
            levels = decode(path.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("Ignoring unreadable loudness cache entry %s: %s", path.name, exc)
            return None
        with contextlib.suppress(OSError):
            os.utime(path)  # mark as recently used
        return levels

    def save(self, key: str, stream_index: int, levels: Levels) -> None:
        """Store an entry, then trim the cache to its size limit. Errors are logged only."""
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            # Write to a temporary file first, so a crash never leaves half an entry.
            fd, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as file:
                    file.write(encode(levels))
                os.replace(temporary, self._entry(key, stream_index))
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as exc:
            log.warning("Could not write loudness cache entry: %s", exc)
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
            log.warning("Could not list the loudness cache: %s", exc)
            return
        total = sum(size for _mtime, size, _path in entries)
        for _mtime, size, path in sorted(entries):
            if total <= self.max_bytes:
                break
            try:
                path.unlink()
                total -= size
            except OSError as exc:
                log.warning("Could not remove loudness cache entry %s: %s", path.name, exc)

    def _entry(self, key: str, stream_index: int) -> Path:
        return self.directory / f"{key}-{stream_index}{SUFFIX}"
