# SPDX-License-Identifier: GPL-3.0-or-later
"""Finished transcripts, kept with the subtitle cache (ADR 0034).

One JSON file per media file, in the subtitle cache's folder and named by
its key (size, modification time and both ends of the file; see
:func:`tarkka.core.subtitles.cache.cache_key`), so that a recognised file
opens with its transcript at once, and another for its translation into
English (ADR 0039), so that neither replaces the other. The subtitle
cache's size limit covers these files too. Only complete transcripts are
stored: the last one made for the file, and the last translation, with the
audio stream, spoken language and model each was made with. Times are the
file's own timestamps.

The edited transcripts (ADR 0041) are kept in the same format, by another
:class:`TranscriptCache` in the data folder, with the recognised lines
beside the edited ones.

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
SUFFIX = ".speech.json"
#: The translation into English.
TRANSLATED_SUFFIX = ".speech-en.json"


@dataclass(frozen=True)
class Transcript:
    """A finished transcript of one audio stream."""

    stream_index: int
    #: Whisper's language code.
    language: str
    #: The :class:`~tarkka.core.speech.models.SpeechModel` id.
    model: str
    cues: list[Cue]
    #: Translated into English; :attr:`language` is still the spoken language.
    translated: bool = False
    #: The lines as recognised, when :attr:`cues` holds the user's edits
    #: (ADR 0041); None for a transcript as recognised.
    recognised: list[Cue] | None = None
    #: Recognition was stopped before the end of the audio. Only an edited
    #: transcript is kept stopped.
    stopped: bool = False


class TranscriptCache:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory if directory is not None else default_cache_dir()

    def load(self, key: str, *, translated: bool = False) -> Transcript | None:
        """The transcript of a media file, or its translation; None if there is none."""
        path = self._entry(key, translated)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("Ignoring unreadable transcript %s: %s", path.name, exc)
            return None
        if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION:
            return None
        try:
            recognised = data.get("recognised")
            transcript = Transcript(
                int(data["stream"]), str(data["language"]), str(data["model"]),
                _cues(data["cues"]), translated,
                recognised=_cues(recognised) if recognised is not None else None,
                stopped=bool(data.get("stopped", False)),
            )  # fmt: skip
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("Ignoring damaged transcript %s: %s", path.name, exc)
            return None
        with contextlib.suppress(OSError):
            os.utime(path)  # recently used, for the subtitle cache's trimming
        return transcript

    def save(self, key: str, transcript: Transcript) -> None:
        """Store the transcript, replacing an earlier one of its kind. Errors are logged only.

        A translation replaces only a translation, and a transcript in the
        spoken language only such a transcript.
        """
        data = {
            "version": FORMAT_VERSION,
            "stream": transcript.stream_index,
            "language": transcript.language,
            "model": transcript.model,
            "translated": transcript.translated,
            "cues": _rows(transcript.cues),
        }
        if transcript.recognised is not None:
            data["recognised"] = _rows(transcript.recognised)
        if transcript.stopped:
            data["stopped"] = True
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
                os.replace(temporary, self._entry(key, transcript.translated))
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as exc:
            log.warning("Could not save the transcript: %s", exc)

    def delete(self, key: str, *, translated: bool = False) -> None:
        """Remove the transcript of a media file, or its translation. Errors are logged only."""
        try:
            self._entry(key, translated).unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Could not remove the transcript: %s", exc)

    def _entry(self, key: str, translated: bool) -> Path:
        return self.directory / f"{key}{TRANSLATED_SUFFIX if translated else SUFFIX}"


def _cues(rows: list) -> list[Cue]:
    """Cues from ``[start, end, text]`` rows; the text is plain."""
    return [Cue(float(start), float(end), str(text), str(text)) for start, end, text in rows]


def _rows(cues: list[Cue]) -> list[list]:
    return [[cue.start, cue.end, cue.text] for cue in cues]
