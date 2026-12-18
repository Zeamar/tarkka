# SPDX-License-Identifier: GPL-3.0-or-later
"""How far the waveform reaches for each level: its scale (ADR 0029, follow-up 2026-12-17).

The waveform is drawn from the centre line outwards; a level's *reach* is
the fraction of the half height it covers, 0 at the centre and 1 at the
edge. Three scales:

- :attr:`WaveformScale.CONTRAST` (the default) is a decibel scale from the
  file's own background up to its loudest moments. The background (the
  noise or the pauses) is at the centre line, so it stays low and speech
  stands out. It lies halfway between the level that the quietest fifth of
  the blocks' peaks stay under and the level that the quietest fifth of
  their RMS levels stay under: the background's peaks draw a low band, and
  the RMS level of speech and music rises above the line even where the
  peaks stand far above it, as on a crackling film soundtrack.
- :attr:`WaveformScale.LINEAR` is proportional to the amplitude, as audio
  editors draw by default, with the file's loudest moments at the edge.
- :attr:`WaveformScale.DECIBELS` is the fixed scale from -60 dB to full
  scale, which shows how loud a recording really is.

The file's span is read from :meth:`Levels.peak_counts` and
:meth:`Levels.rms_counts`, so it follows the blocks measured so far while
the rest is being measured.
"""

from __future__ import annotations

import enum
import math
from collections.abc import Sequence
from dataclasses import dataclass

from tarkka.core.loudness.levels import MAX_LEVEL, decode_db, encode_db


class WaveformScale(enum.Enum):
    """How the waveform turns levels into heights; the value is the stored setting."""

    CONTRAST = "contrast"
    LINEAR = "linear"
    DECIBELS = "decibels"


#: The fixed decibel scale's centre line, below full scale.
FIXED_RANGE_DB = 60.0
#: Blocks this quiet or quieter are digital silence or not measured yet; they
#: do not count towards the file's background.
SILENT_DB = -90.0
#: The share of the sounding blocks whose peak, and whose RMS level, the
#: background is fitted to.
BACKGROUND_SHARE = 0.2
#: The share of the sounding blocks below the loudest level, so that a few
#: clicks do not flatten the rest.
LOUDEST_SHARE = 0.999
#: The contrast scale covers at least this many dB, so that sound without
#: pauses (music, a constant tone) is not stretched over the whole height.
MIN_CONTRAST_DB = 20.0


@dataclass(frozen=True)
class Span:
    """The levels of a file that the contrast and linear scales are fitted to, in dB."""

    background_db: float
    loudest_db: float


#: The span of a file without any sound yet: the fixed scale's.
DEFAULT_SPAN = Span(-FIXED_RANGE_DB, 0.0)


def file_span(peak_counts: Sequence[int], rms_counts: Sequence[int]) -> Span:
    """The background and loudest levels of a file, from its peak and RMS counts.

    The background lies halfway between the peaks' and the RMS levels' own
    (:data:`BACKGROUND_SHARE`); the loudest moments are the peaks'. Silent
    blocks (:data:`SILENT_DB` and below) are left out. Without any sounding
    block, :data:`DEFAULT_SPAN`.
    """
    first = encode_db(SILENT_DB) + 1
    sounding = sum(peak_counts[first:])
    if sounding == 0:
        return DEFAULT_SPAN
    background = decode_db(_level_at_share(peak_counts, first, sounding, BACKGROUND_SHARE))
    loudest = _level_at_share(peak_counts, first, sounding, LOUDEST_SHARE)
    sounding_rms = sum(rms_counts[first:])
    if sounding_rms:
        rms = decode_db(_level_at_share(rms_counts, first, sounding_rms, BACKGROUND_SHARE))
        background = (background + rms) / 2
    return Span(background, decode_db(loudest))


def _level_at_share(counts: Sequence[int], first: int, total: int, share: float) -> int:
    """The lowest level that at least ``share`` of the ``total`` blocks are at or below."""
    wanted = math.ceil(share * total)
    seen = 0
    for level in range(first, len(counts)):
        seen += counts[level]
        if seen >= wanted:
            return level
    return len(counts) - 1


def reaches(scale: WaveformScale, span: Span = DEFAULT_SPAN) -> list[float]:
    """The reach of every level byte (0 to :data:`MAX_LEVEL`) on ``scale``.

    Byte 0 (silence, or not measured) never reaches out. Reaches are
    clipped to 0 and 1.
    """
    if scale is WaveformScale.DECIBELS:
        low, high = -FIXED_RANGE_DB, 0.0
    elif scale is WaveformScale.CONTRAST:
        high = span.loudest_db
        low = min(span.background_db, high - MIN_CONTRAST_DB)
    else:
        return [0.0] + [
            _clip(10 ** ((decode_db(level) - span.loudest_db) / 20))
            for level in range(1, MAX_LEVEL + 1)
        ]
    width = high - low
    return [0.0] + [_clip((decode_db(level) - low) / width) for level in range(1, MAX_LEVEL + 1)]


def _clip(fraction: float) -> float:
    return min(1.0, max(0.0, fraction))
