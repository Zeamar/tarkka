# SPDX-License-Identifier: GPL-3.0-or-later
"""The clean-up filters and the equalizer's presets, and their mpv filters (ADR 0027)."""

from __future__ import annotations

import pytest

from tarkka.backends.mpv import cleanup as mpv_cleanup
from tarkka.core.audio_cleanup import (
    CLEANUP_OFF,
    MAINS_FREQUENCIES,
    AudioCleanup,
    NoiseReduction,
)
from tarkka.core.equalizer import (
    EQUALIZER_PRESETS,
    FLAT,
    clamp_gains,
    is_flat,
    matching_preset,
)


def test_cleanup_settings() -> None:
    assert CLEANUP_OFF.is_off and AudioCleanup().is_off
    assert not AudioCleanup(rumble=True).is_off
    assert not AudioCleanup(noise=NoiseReduction.LIGHT).is_off
    assert MAINS_FREQUENCIES == (50, 60)
    assert AudioCleanup(hum=60).hum == 60
    with pytest.raises(ValueError):
        AudioCleanup(hum=55)
    assert [level.reduction_db for level in NoiseReduction] == [0.0, 6.0, 15.0]


def test_mpv_filters_in_order() -> None:
    assert mpv_cleanup.filter_entries(CLEANUP_OFF) == []
    rumble, hum, noise = mpv_cleanup.filter_entries(
        AudioCleanup(rumble=True, hum=60, noise=NoiseReduction.LIGHT)
    )
    # A 4th-order Butterworth high-pass from two biquads, in double precision.
    assert rumble == (
        "@tarkka-rumble:lavfi=[highpass=f=80:p=2:t=q:w=0.5412:precision=f64,"
        "highpass=f=80:p=2:t=q:w=1.3066:precision=f64]"
    )
    # Notches at the mains frequency and its multiples.
    assert (
        hum
        == "@tarkka-hum:lavfi=["
        + ",".join(f"bandreject=f={hz}:t=q:w=10:precision=f64" for hz in (60, 120, 180, 240))
        + "]"
    )
    # Light: 50 % of the noise removed, 6 dB lower.
    assert noise == "@tarkka-noise:lavfi=[afwtdn=adaptive=1:percent=49.9]"
    (strong,) = mpv_cleanup.filter_entries(AudioCleanup(noise=NoiseReduction.STRONG))
    assert strong == "@tarkka-noise:lavfi=[afwtdn=adaptive=1:percent=82.2]"
    (fifty,) = mpv_cleanup.filter_entries(AudioCleanup(hum=50))
    assert "bandreject=f=50:" in fifty and "bandreject=f=200:" in fifty


def test_presets() -> None:
    names = [preset.name for preset in EQUALIZER_PRESETS]
    assert names == ["Flat", "Clearer speech", "Less boom", "Less hiss"]
    assert EQUALIZER_PRESETS[0].gains == FLAT
    for preset in EQUALIZER_PRESETS:
        # Whole dB within the range, one per band: what the sliders can show.
        assert clamp_gains(preset.gains) == preset.gains
        assert preset.description
    assert len({preset.gains for preset in EQUALIZER_PRESETS}) == len(EQUALIZER_PRESETS)
    speech = EQUALIZER_PRESETS[1].gains
    assert speech[0] < 0 and speech[4] > 0 and speech[5] > 0  # less bass, more 2-4 kHz
    assert not any(is_flat(preset.gains) for preset in EQUALIZER_PRESETS[1:])


def test_matching_preset() -> None:
    assert matching_preset(FLAT) is EQUALIZER_PRESETS[0]
    assert matching_preset([-9, -3, 0, 0, 4, 4, 0]) is EQUALIZER_PRESETS[1]
    assert matching_preset([-9, -3, 0, 0, 4, 4, 1]) is None
