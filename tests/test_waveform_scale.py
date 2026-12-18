# SPDX-License-Identifier: GPL-3.0-or-later
"""The waveform's scales: contrast fitted to the file, linear and fixed decibels."""

from __future__ import annotations

import pytest

from tarkka.core.loudness.levels import MAX_LEVEL, Levels, encode_db
from tarkka.core.loudness.scale import (
    DEFAULT_SPAN,
    MIN_CONTRAST_DB,
    Span,
    WaveformScale,
    file_span,
    reaches,
)


def _byte(db: float | None) -> bytes:
    return bytes([0 if db is None else encode_db(db)])


def _levels(*runs: tuple[float | None, int], crest: float | None = None) -> Levels:
    """Blocks with these peak levels (dB, or None for silence), each repeated.

    The RMS level is ``crest`` dB below the peak, or silent without one.
    """
    peak = b"".join(_byte(db) * count for db, count in runs)
    rms = b"".join(
        _byte(None if db is None or crest is None else db - crest) * count for db, count in runs
    )
    return Levels(peak, rms)


def _span(levels: Levels) -> Span:
    return file_span(levels.peak_counts(), levels.rms_counts())


def test_the_span_runs_from_the_background_to_the_loudest_moments() -> None:
    # A recording: a quarter of noise at -32 dB, speech up to -6 dB, one click.
    levels = _levels((-32.0, 250), (-20.0, 400), (-6.0, 349), (0.0, 1))
    span = _span(levels)
    assert span == Span(-32.0, -6.0)  # the click is not the loudest moment


def test_the_background_lies_halfway_between_the_peaks_and_the_rms_levels() -> None:
    # A crackling soundtrack: the RMS level 14 dB under the peak. Fitted to
    # the peaks alone, the background would leave every RMS level of the
    # speech (-34 dB) under the centre line.
    levels = _levels((-32.0, 250), (-20.0, 400), (-6.0, 349), (0.0, 1), crest=14.0)
    assert _span(levels) == Span(-39.0, -6.0)
    reach = reaches(WaveformScale.CONTRAST, _span(levels))
    assert reach[encode_db(-32.0)] > 0.0  # the background's peaks: a low band
    assert reach[encode_db(-46.0)] == 0.0  # the background's RMS level: under the line
    assert reach[encode_db(-34.0)] > 0.0  # the speech's RMS level shows


def test_silence_and_unmeasured_blocks_are_not_the_background() -> None:
    levels = _levels((None, 5000), (-40.0, 100), (-10.0, 400))
    assert _span(levels) == Span(-40.0, -10.0)
    assert _span(_levels((None, 5000), (-40.0, 100), (-10.0, 400), crest=10.0)) == Span(
        -45.0, -10.0
    )
    assert _span(_levels((None, 100))) == DEFAULT_SPAN
    assert _span(Levels()) == DEFAULT_SPAN


def test_contrast_puts_the_background_on_the_centre_line() -> None:
    reach = reaches(WaveformScale.CONTRAST, Span(-30.0, 0.0))
    assert len(reach) == MAX_LEVEL + 1
    assert reach[0] == 0.0
    assert reach[encode_db(-35.0)] == 0.0
    assert reach[encode_db(-30.0)] == 0.0
    assert reach[encode_db(-15.0)] == pytest.approx(0.5)
    assert reach[encode_db(0.0)] == 1.0
    assert reach[encode_db(3.0)] == 1.0  # above the loudest moments: clipped


def test_contrast_covers_a_minimum_range_for_sound_without_pauses() -> None:
    reach = reaches(WaveformScale.CONTRAST, Span(-8.0, -2.0))
    low = -2.0 - MIN_CONTRAST_DB
    assert reach[encode_db(low)] == 0.0
    assert reach[encode_db(-8.0)] == pytest.approx(14 / MIN_CONTRAST_DB)


def test_linear_is_proportional_to_the_amplitude_up_to_the_loudest_moments() -> None:
    reach = reaches(WaveformScale.LINEAR, Span(-30.0, -6.0))
    assert reach[0] == 0.0
    assert reach[encode_db(-6.0)] == 1.0
    assert reach[encode_db(-12.0)] == pytest.approx(0.5, abs=0.01)
    assert reach[encode_db(-26.0)] == pytest.approx(0.1)
    assert reach[encode_db(0.0)] == 1.0


def test_fixed_decibels_ignore_the_file() -> None:
    for span in (Span(-30.0, 0.0), Span(-50.0, -20.0)):
        reach = reaches(WaveformScale.DECIBELS, span)
        assert reach[encode_db(-60.0)] == 0.0
        assert reach[encode_db(-30.0)] == pytest.approx(0.5)
        assert reach[encode_db(0.0)] == 1.0


def test_every_scale_grows_with_the_level() -> None:
    for scale in WaveformScale:
        reach = reaches(scale, Span(-40.0, -3.0))
        assert reach == sorted(reach)
