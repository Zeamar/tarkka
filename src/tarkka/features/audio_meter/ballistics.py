# SPDX-License-Identifier: GPL-3.0-or-later
"""How the meter's bars move: instant rise, steady fall, the highest peak held for a moment.

Pure Python without Qt; times are in seconds from any monotonic clock.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from tarkka.core.media_info import AudioLevels

#: The bottom of the scale, in dBFS. Quieter signals, and silence, show nothing.
FLOOR_DB = -60.0
#: How fast bars and released peak marks fall.
RELEASE_DB_PER_SECOND = 20.0
#: How long the peak mark stays at the highest peak before it falls.
PEAK_HOLD_SECONDS = 1.5


def clamp_db(level: float) -> float:
    """A level on the meter's scale, FLOOR_DB to 0; silence (-inf) is the floor."""
    if math.isnan(level):
        return FLOOR_DB
    return max(FLOOR_DB, min(0.0, level))


@dataclass
class ChannelMeter:
    """What one channel's bar shows.

    ``rms_db`` and ``peak_db`` are two bars that rise at once and fall
    steadily; the peak is never below the RMS. ``hold_db`` is the mark at the
    highest recent peak: it stays where the peak bar reached for
    :data:`PEAK_HOLD_SECONDS`, then falls like the bars.
    """

    rms_db: float = FLOOR_DB
    peak_db: float = FLOOR_DB
    hold_db: float = FLOOR_DB
    #: When the peak mark was last raised.
    hold_time: float = -math.inf


class MeterBallistics:
    """Turns level readings into smoothly moving bars, one per channel."""

    def __init__(self) -> None:
        self._channels: list[ChannelMeter] = []
        self._time: float | None = None

    @property
    def channels(self) -> list[ChannelMeter]:
        return list(self._channels)

    @property
    def idle(self) -> bool:
        """True when nothing moves any more: every bar and peak is at the floor."""
        return all(c.hold_db <= FLOOR_DB and c.peak_db <= FLOOR_DB for c in self._channels)

    def clear(self) -> None:
        """No channels (nothing loaded, or no audio)."""
        self._channels = []
        self._time = None

    def feed(self, levels: AudioLevels, now: float) -> None:
        """Take a new reading. A different number of channels starts afresh."""
        self.advance(now)
        if len(levels.channels) != len(self._channels):
            self._channels = [ChannelMeter() for _ in levels.channels]
        for meter, level in zip(self._channels, levels.channels, strict=True):
            meter.rms_db = max(meter.rms_db, clamp_db(level.rms_db))
            meter.peak_db = max(meter.peak_db, clamp_db(level.peak_db), meter.rms_db)
            if meter.peak_db >= meter.hold_db:
                meter.hold_db = meter.peak_db
                meter.hold_time = now

    def advance(self, now: float) -> None:
        """Let bars fall, and peak marks held long enough, for the time since the last call."""
        elapsed = 0.0 if self._time is None else max(0.0, now - self._time)
        self._time = now
        fall = RELEASE_DB_PER_SECOND * elapsed
        for meter in self._channels:
            meter.rms_db = max(FLOOR_DB, meter.rms_db - fall)
            meter.peak_db = max(FLOOR_DB, meter.peak_db - fall)
            held_until = meter.hold_time + PEAK_HOLD_SECONDS
            if now > held_until:
                # Fall only for the part of the interval after the hold ended.
                falling = min(elapsed, now - held_until)
                meter.hold_db = max(FLOOR_DB, meter.hold_db - RELEASE_DB_PER_SECOND * falling)
            # The mark never sinks into the bar it marks.
            meter.hold_db = max(meter.hold_db, meter.peak_db)
