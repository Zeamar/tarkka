# SPDX-License-Identifier: GPL-3.0-or-later
"""The audio equalizer's bands and gains (docs/decisions/0025)."""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass


class BandShape(enum.Enum):
    """How a band changes the sound around its frequency."""

    #: Everything below the frequency (the bass control).
    LOW_SHELF = "low-shelf"
    #: A range about one octave wide around the frequency.
    PEAK = "peak"
    #: Everything above the frequency (the treble control).
    HIGH_SHELF = "high-shelf"


@dataclass(frozen=True)
class EqualizerBand:
    label: str
    frequency: float
    shape: BandShape

    @property
    def description(self) -> str:
        """For tooltips: what the band covers."""
        hz = format_frequency(self.frequency)
        if self.shape is BandShape.LOW_SHELF:
            return f"{self.label}: below about {hz}"
        if self.shape is BandShape.HIGH_SHELF:
            return f"{self.label}: above about {hz}"
        return f"Around {hz}"


EQUALIZER_BANDS: tuple[EqualizerBand, ...] = (
    EqualizerBand("Bass", 100.0, BandShape.LOW_SHELF),
    EqualizerBand("250", 250.0, BandShape.PEAK),
    EqualizerBand("500", 500.0, BandShape.PEAK),
    EqualizerBand("1k", 1000.0, BandShape.PEAK),
    EqualizerBand("2k", 2000.0, BandShape.PEAK),
    EqualizerBand("4k", 4000.0, BandShape.PEAK),
    EqualizerBand("Treble", 8000.0, BandShape.HIGH_SHELF),
)

GAIN_MIN_DB = -12.0
GAIN_MAX_DB = 12.0
#: Every band at 0 dB: the sound is left as it is.
FLAT: tuple[float, ...] = (0.0,) * len(EQUALIZER_BANDS)


@dataclass(frozen=True)
class EqualizerPreset:
    """Named gains for listening: one gain per band."""

    name: str
    gains: tuple[float, ...]
    description: str


#: Presets for listening to speech and recordings rather than music
#: (docs/decisions/0027). Each starts from flat, so choosing one replaces
#: the gains instead of adding to them.
EQUALIZER_PRESETS: tuple[EqualizerPreset, ...] = (
    EqualizerPreset("Flat", FLAT, "Every band at 0 dB: the sound as it was recorded"),
    EqualizerPreset(
        "Clearer speech",
        (-9.0, -3.0, 0.0, 0.0, 4.0, 4.0, 0.0),
        "Less bass and boom, more of the 2 to 4 kHz range that carries the consonants",
    ),
    EqualizerPreset(
        "Less boom",
        (-4.0, -6.0, -2.0, 0.0, 0.0, 0.0, 0.0),
        "Less of the booming low range of small rooms and close microphones",
    ),
    EqualizerPreset(
        "Less hiss",
        (0.0, 0.0, 0.0, 0.0, 0.0, -3.0, -9.0),
        "Softer high frequencies, where hiss is; voices sound duller",
    ),
)


def matching_preset(gains: Sequence[float]) -> EqualizerPreset | None:
    """The preset with exactly these gains, if any."""
    gains = tuple(float(gain) for gain in gains)
    return next((preset for preset in EQUALIZER_PRESETS if preset.gains == gains), None)


def format_frequency(hz: float) -> str:
    return f"{hz / 1000:g} kHz" if hz >= 1000 else f"{hz:g} Hz"


def format_gain(db: float) -> str:
    rounded = round(db)
    return f"{rounded:+d}" if rounded else "0"


def clamp_gains(gains: Sequence[float]) -> tuple[float, ...]:
    """One gain per band, each within the range and rounded to whole dB.

    Raises ValueError if the number of gains is not the number of bands.
    """
    if len(gains) != len(EQUALIZER_BANDS):
        raise ValueError(f"{len(EQUALIZER_BANDS)} gains needed, got {len(gains)}")
    return tuple(float(round(max(GAIN_MIN_DB, min(GAIN_MAX_DB, float(g))))) for g in gains)


def is_flat(gains: Sequence[float]) -> bool:
    return all(gain == 0 for gain in gains)
