# SPDX-License-Identifier: GPL-3.0-or-later
"""Filters that clean up a recording before the equalizer (docs/decisions/0027).

Low rumble, mains hum and steady background noise: each is either on or off,
and none of them changes what the equalizer's sliders show.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

#: The rumble filter removes what lies below this frequency: traffic, wind,
#: handling noise. Voices start above it.
RUMBLE_CUTOFF_HZ = 80
#: The frequencies of mains electricity. Its hum is a tone at one of them,
#: with overtones at its multiples.
MAINS_FREQUENCIES = (50, 60)
#: How many of the hum's tones are removed: the mains frequency and its
#: multiples up to this one (50, 100, 150 and 200 Hz).
HUM_HARMONICS = 4


class NoiseReduction(enum.Enum):
    """How much steady background noise, such as hiss, is reduced."""

    OFF = "off"
    LIGHT = "light"
    STRONG = "strong"

    @property
    def reduction_db(self) -> float:
        """How far the noise that is removed is lowered, in dB."""
        return _REDUCTION_DB[self]


_REDUCTION_DB = {NoiseReduction.OFF: 0.0, NoiseReduction.LIGHT: 6.0, NoiseReduction.STRONG: 15.0}


@dataclass(frozen=True)
class AudioCleanup:
    """Which clean-up filters are on.

    ``hum`` is the mains frequency whose hum is removed (one of
    :data:`MAINS_FREQUENCIES`), or None.
    """

    rumble: bool = False
    hum: int | None = None
    noise: NoiseReduction = NoiseReduction.OFF

    def __post_init__(self) -> None:
        if self.hum is not None and self.hum not in MAINS_FREQUENCIES:
            raise ValueError(f"hum must be one of {MAINS_FREQUENCIES} or None, not {self.hum!r}")

    @property
    def is_off(self) -> bool:
        return self == CLEANUP_OFF


#: No clean-up: the sound goes to the equalizer as it is.
CLEANUP_OFF = AudioCleanup()
