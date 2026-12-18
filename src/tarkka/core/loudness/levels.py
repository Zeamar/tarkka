# SPDX-License-Identifier: GPL-3.0-or-later
"""Peak and RMS levels of an audio track in short blocks (ADR 0029).

A level is stored as one byte: 0.5 dB steps upwards from :data:`FLOOR_DB`,
so 0 is silence (or anything quieter than -100 dB) and 200 is full scale.
Block ``n`` covers the time from ``n * BLOCK_SECONDS`` on the player's
timeline.
"""

from __future__ import annotations

import math

#: Blocks per second of audio: each block is 20 ms long.
BLOCKS_PER_SECOND = 50
BLOCK_SECONDS = 1 / BLOCKS_PER_SECOND
#: The level of byte 0. Quieter blocks are stored as 0 too.
FLOOR_DB = -100.0
#: Byte steps per dB.
STEPS_PER_DB = 2
#: The largest byte; levels above full scale (possible in floating-point
#: audio) are clipped to it.
MAX_LEVEL = 255


def encode_db(db: float) -> int:
    """The byte of a level in dB. -inf and NaN (silence, no data) become 0."""
    if math.isnan(db) or db <= FLOOR_DB:
        return 0
    return min(MAX_LEVEL, round((db - FLOOR_DB) * STEPS_PER_DB))


def decode_db(level: int) -> float:
    """The level in dB of a byte."""
    return FLOOR_DB + level / STEPS_PER_DB


def block_at(seconds: float) -> int:
    """The block that contains this time (never negative)."""
    return max(0, math.floor(seconds * BLOCKS_PER_SECOND))


class Levels:
    """The levels of one audio track, filled in while it is being measured.

    ``peak`` and ``rms`` have one byte per block. Blocks not measured yet
    are 0 (silence). How many blocks have each peak byte and each RMS byte
    is kept up to date (:meth:`peak_counts`, :meth:`rms_counts`), so the
    waveform can scale itself to the file without going through every block
    at each repaint.
    """

    def __init__(self, peak: bytes = b"", rms: bytes = b"", *, complete: bool = False) -> None:
        if len(peak) != len(rms):
            raise ValueError("peak and rms must have one byte per block each")
        self.peak = bytearray(peak)
        self.rms = bytearray(rms)
        self._peak_counts = [self.peak.count(level) for level in range(MAX_LEVEL + 1)]
        self._rms_counts = [self.rms.count(level) for level in range(MAX_LEVEL + 1)]
        #: Every block of the track has been measured.
        self.complete = complete
        #: How far the measuring has got, in seconds of the track.
        self.measured_until = len(self.peak) * BLOCK_SECONDS

    def __len__(self) -> int:
        return len(self.peak)

    @property
    def duration(self) -> float:
        """Seconds covered by the blocks."""
        return len(self.peak) * BLOCK_SECONDS

    def put(self, first_block: int, peak: bytes, rms: bytes) -> None:
        """Store measured blocks from ``first_block`` on, growing the track as needed."""
        if len(peak) != len(rms):
            raise ValueError("peak and rms must have one byte per block each")
        if first_block < 0:
            peak, rms = peak[-first_block:], rms[-first_block:]
            first_block = 0
        end = first_block + len(peak)
        if end > len(self.peak):
            grow = end - len(self.peak)
            self.peak.extend(bytes(grow))
            self.rms.extend(bytes(grow))
            self._peak_counts[0] += grow
            self._rms_counts[0] += grow
        _recount(self._peak_counts, self.peak[first_block:end], peak)
        _recount(self._rms_counts, self.rms[first_block:end], rms)
        self.peak[first_block:end] = peak
        self.rms[first_block:end] = rms
        self.measured_until = max(self.measured_until, end * BLOCK_SECONDS)

    def peak_counts(self) -> list[int]:
        """How many blocks have each peak byte (index 0 to :data:`MAX_LEVEL`).

        Blocks not measured yet count as silence (byte 0). The list is the
        object's own; do not change it.
        """
        return self._peak_counts

    def rms_counts(self) -> list[int]:
        """How many blocks have each RMS byte, as :meth:`peak_counts` for the peaks."""
        return self._rms_counts

    def loudest(self, start: float, end: float) -> tuple[int, int]:
        """The highest peak and RMS byte from ``start`` to ``end`` (seconds).

        At least the block at ``start`` is looked at, so a range narrower
        than a block still has a level. Outside the measured blocks it is
        (0, 0).
        """
        first = block_at(start)
        last = max(first + 1, math.ceil(end * BLOCKS_PER_SECOND))
        peak = self.peak[first:last]
        if not peak:
            return (0, 0)
        return (max(peak), max(self.rms[first:last]))


def _recount(counts: list[int], old: bytes | bytearray, new: bytes) -> None:
    """Update the counts of each byte for blocks changed from ``old`` to ``new``."""
    for level in old:
        counts[level] -= 1
    for level in new:
        counts[level] += 1
