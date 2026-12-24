# SPDX-License-Identifier: GPL-3.0-or-later
"""Recognised text of image subtitle tracks, kept with the subtitle cache (ADR 0038).

One JSON file per media file, in the subtitle cache's folder and named by
its key (see :func:`tarkka.core.subtitles.cache.cache_key`), so that a file
opens with the text recognised earlier. It holds the last complete
recognition of each track, with the language model it was made with and
the image track's language tag and title. The subtitle cache's size limit
covers these files too. Times are the file's own timestamps.

The edited tracks (ADR 0041) are kept in the same format, by another
:class:`RecognisedTextCache` in the data folder, with the recognised
subtitles beside the edited ones.

Methods block on disk access and are meant to run in a worker thread.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tarkka.core.subtitles.cache import default_cache_dir
from tarkka.core.subtitles.model import Cue

log = logging.getLogger(__name__)

FORMAT_VERSION = 1
SUFFIX = ".text.json"


@dataclass(frozen=True)
class RecognisedTrack:
    """The recognised text of one image subtitle stream."""

    stream_index: int
    #: The Tesseract model's language (``fin``).
    language: str
    cues: list[Cue]
    #: The image track's language tag and title, which the recognised track takes.
    tag: str = ""
    title: str = ""
    #: The subtitles as recognised, when :attr:`cues` holds the user's edits
    #: (ADR 0041); None for text as recognised.
    recognised: list[Cue] | None = None
    #: Recognition was stopped before the end. Only an edited track is kept stopped.
    stopped: bool = False


class RecognisedTextCache:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory if directory is not None else default_cache_dir()

    def load(self, key: str) -> list[RecognisedTrack]:
        """The recognised tracks of a media file, in stream order; [] if none."""
        path = self._entry(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            log.warning("Ignoring unreadable recognised text %s: %s", path.name, exc)
            return []
        if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION:
            return []
        try:
            tracks = [_track(entry) for entry in data["tracks"]]
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("Ignoring damaged recognised text %s: %s", path.name, exc)
            return []
        with contextlib.suppress(OSError):
            os.utime(path)  # recently used, for the subtitle cache's trimming
        return sorted(tracks, key=lambda track: track.stream_index)

    def save(self, key: str, track: RecognisedTrack) -> None:
        """Store a track's text, replacing an earlier one of the same stream.

        Errors are logged only.
        """
        kept = [old for old in self.load(key) if old.stream_index != track.stream_index]
        self._write(key, [*kept, track])

    def delete(self, key: str, stream_index: int) -> None:
        """Remove the text of one stream, and the file with its last one. Errors are logged only."""
        tracks = self.load(key)
        kept = [old for old in tracks if old.stream_index != stream_index]
        if len(kept) == len(tracks):
            return
        if kept:
            self._write(key, kept)
            return
        try:
            self._entry(key).unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Could not remove the recognised text: %s", exc)

    def _write(self, key: str, tracks: list[RecognisedTrack]) -> None:
        data = {
            "version": FORMAT_VERSION,
            "tracks": [
                _entry_data(entry) for entry in sorted(tracks, key=lambda entry: entry.stream_index)
            ],
        }
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
                os.replace(temporary, self._entry(key))
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as exc:
            log.warning("Could not save the recognised text: %s", exc)

    def _entry(self, key: str) -> Path:
        return self.directory / f"{key}{SUFFIX}"


def _entry_data(track: RecognisedTrack) -> dict:
    data = {
        "stream": track.stream_index,
        "language": track.language,
        "tag": track.tag,
        "title": track.title,
        "cues": _rows(track.cues),
    }
    if track.recognised is not None:
        data["recognised"] = _rows(track.recognised)
    if track.stopped:
        data["stopped"] = True
    return data


def _track(entry: dict) -> RecognisedTrack:
    recognised = entry.get("recognised")
    return RecognisedTrack(
        int(entry["stream"]), str(entry["language"]), _cues(entry["cues"]),
        tag=str(entry.get("tag", "")), title=str(entry.get("title", "")),
        recognised=_cues(recognised) if recognised is not None else None,
        stopped=bool(entry.get("stopped", False)),
    )  # fmt: skip


def _cues(rows: list) -> list[Cue]:
    """Cues from ``[start, end, text]`` rows; the text is plain."""
    return [Cue(float(start), float(end), str(text), str(text)) for start, end, text in rows]


def _rows(cues: list[Cue]) -> list[list]:
    return [[cue.start, cue.end, cue.text] for cue in cues]
