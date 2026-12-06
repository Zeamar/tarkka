# SPDX-License-Identifier: GPL-3.0-or-later
"""The equalizer's bands and gains, and their mpv audio filters (ADR 0025)."""

from __future__ import annotations

import pytest

from tarkka.backends.mpv import equalizer as mpv_equalizer
from tarkka.core.equalizer import (
    EQUALIZER_BANDS,
    FLAT,
    BandShape,
    clamp_gains,
    format_frequency,
    format_gain,
    is_flat,
)


def test_bass_and_treble_are_the_outer_bands() -> None:
    assert len(EQUALIZER_BANDS) == 7
    bass, *peaks, treble = EQUALIZER_BANDS
    assert (bass.label, bass.shape) == ("Bass", BandShape.LOW_SHELF)
    assert (treble.label, treble.shape) == ("Treble", BandShape.HIGH_SHELF)
    assert all(band.shape is BandShape.PEAK for band in peaks)
    frequencies = [band.frequency for band in EQUALIZER_BANDS]
    assert frequencies == sorted(frequencies)
    assert bass.description == "Bass: below about 100 Hz"
    assert treble.description == "Treble: above about 8 kHz"
    assert peaks[2].description == "Around 1 kHz"


def test_gains_are_clamped_rounded_and_counted() -> None:
    assert clamp_gains((-40, -0.4, 2.6, 0, 0, 0, 99)) == (-12.0, 0.0, 3.0, 0.0, 0.0, 0.0, 12.0)
    with pytest.raises(ValueError):
        clamp_gains((1.0,))
    assert is_flat(FLAT) and not is_flat((0, 0, 0, 1, 0, 0, 0))


def test_formats() -> None:
    assert [format_gain(g) for g in (-12, -0.4, 0, 3)] == ["-12", "0", "0", "+3"]
    assert [format_frequency(f) for f in (100, 250, 1000, 8000)] == [
        "100 Hz",
        "250 Hz",
        "1 kHz",
        "8 kHz",
    ]


def test_mpv_filters() -> None:
    assert mpv_equalizer.filter_spec(0, -3) == (
        "@tarkka-eq-0:lavfi=[lowshelf=f=100:g=-3:precision=f32]"
    )
    assert mpv_equalizer.filter_spec(3, 6) == (
        "@tarkka-eq-3:lavfi=[equalizer=f=1000:g=6:t=o:w=1:precision=f32]"
    )
    assert mpv_equalizer.filter_spec(6, 0) == (
        "@tarkka-eq-6:lavfi=[highshelf=f=8000:g=0:precision=f32]"
    )
    chain = mpv_equalizer.filter_chain(FLAT).split(",")
    assert [entry.split(":", 1)[0] for entry in chain] == [f"@tarkka-eq-{i}" for i in range(7)]
    # The filter's name as the target: with "all", mpv reports a failure.
    assert mpv_equalizer.gain_command(0, 4) == ("af-command", "tarkka-eq-0", "g", "4", "lowshelf")
    assert mpv_equalizer.gain_command(2, -1.0) == (
        "af-command",
        "tarkka-eq-2",
        "g",
        "-1",
        "equalizer",
    )
