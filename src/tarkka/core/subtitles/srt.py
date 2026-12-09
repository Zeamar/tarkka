# SPDX-License-Identifier: GPL-3.0-or-later
"""SubRip (SRT) parsing and writing, and subtitle file decoding.

SRT is the exchange format between FFmpeg and Tarkka: embedded tracks of any
text format are converted to SRT by FFmpeg (see ``ffmpeg.py``), and external
``.srt`` files are read directly. Transcripts are saved as SRT.
"""

from __future__ import annotations

import codecs
import re
from collections.abc import Iterable

from tarkka.core.subtitles.model import Cue

# 00:01:02,345 --> 00:01:04,000, tolerating a dot as decimal separator,
# missing hours, one or two digit fields and trailing position information.
_TIMING = re.compile(
    r"^\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*"
    r"(?:(\d+):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
)

#: Encoding used for subtitle files that are not valid UTF-8. Windows-1252
#: covers Finnish and the other Western European languages, which is where
#: most legacy subtitle files come from.
FALLBACK_ENCODING = "cp1252"


def _seconds(hours: str | None, minutes: str, seconds: str, fraction: str) -> float:
    millis = int(fraction.ljust(3, "0"))
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + millis / 1000


def parse_srt(text: str) -> list[Cue]:
    """Parse SRT text into cues.

    Tolerant of what real files contain: missing or wrong cue numbers, CRLF
    line endings, a byte order mark, and blank lines missing between cues.
    """
    cues: list[Cue] = []
    start = end = 0.0
    lines: list[str] = []
    in_cue = False

    def flush(*, next_cue_follows: bool = False) -> None:
        # Without a blank line before the next cue, its number was read as text.
        if next_cue_follows and lines and lines[-1].strip().isdigit():
            lines.pop()
        if lines:
            cues.append(Cue.from_markup(start, end, "\n".join(lines)))

    for raw_line in text.lstrip("\ufeff").splitlines():
        match = _TIMING.match(raw_line)
        if match:
            if in_cue:
                flush(next_cue_follows=True)
            groups = match.groups()
            start = _seconds(*groups[:4])
            end = _seconds(*groups[4:])
            lines = []
            in_cue = True
        elif in_cue:
            if raw_line.strip():
                lines.append(raw_line.rstrip())
            elif lines:
                flush()
                lines = []
                in_cue = False
    if in_cue:
        flush()
    return cues


def detect_encoding(data: bytes) -> str:
    """Encoding of a subtitle file: from a byte order mark, UTF-8, or the fallback."""
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return FALLBACK_ENCODING
    return "utf-8"


def decode_subtitle_bytes(data: bytes) -> str:
    """Decode the contents of a subtitle file (see :func:`detect_encoding`)."""
    return data.decode(detect_encoding(data), errors="replace")


def format_srt(cues: Iterable[Cue]) -> str:
    """SubRip text of the cues, numbered from 1; times before 0 become 0."""
    blocks = []
    for number, cue in enumerate(cues, start=1):
        text = "\n".join(line for line in cue.text.splitlines() if line.strip()) or cue.plain
        blocks.append(f"{number}\n{_srt_time(cue.start)} --> {_srt_time(cue.end)}\n{text}\n")
    return "\n".join(blocks)


def _srt_time(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, rest = divmod(milliseconds, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    whole, fraction = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole:02d},{fraction:03d}"
