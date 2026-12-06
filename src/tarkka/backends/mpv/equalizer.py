# SPDX-License-Identifier: GPL-3.0-or-later
"""The equalizer as mpv audio filters: FFmpeg biquads, one labelled filter per band (ADR 0025)."""

from __future__ import annotations

from collections.abc import Sequence

from tarkka.core.equalizer import EQUALIZER_BANDS, BandShape

LABEL_PREFIX = "tarkka-eq-"

#: The FFmpeg filter of each band shape. Its name is also the target of the
#: band's ``af-command``: with the default target ``all`` FFmpeg returns the
#: answer of the graph's last filter, and mpv reports a failure although the
#: gain has changed.
FILTER_NAMES = {
    BandShape.LOW_SHELF: "lowshelf",
    BandShape.PEAK: "equalizer",
    BandShape.HIGH_SHELF: "highshelf",
}
#: A peaking band is one octave wide.
PEAK_WIDTH = ":t=o:w=1"


def label(index: int) -> str:
    return f"{LABEL_PREFIX}{index}"


def _gain_text(gain: float) -> str:
    return f"{gain:g}"


def filter_spec(index: int, gain: float) -> str:
    """mpv's ``af`` entry of band ``index`` at ``gain`` dB.

    ``precision=f32``: the filter works in floating point, so a boosted band
    does not clip inside it when the audio is 16-bit.
    """
    band = EQUALIZER_BANDS[index]
    width = PEAK_WIDTH if band.shape is BandShape.PEAK else ""
    graph = (
        f"{FILTER_NAMES[band.shape]}=f={band.frequency:g}:g={_gain_text(gain)}{width}:precision=f32"
    )
    return f"@{label(index)}:lavfi=[{graph}]"


def filter_chain(gains: Sequence[float]) -> str:
    """All bands at these gains, as entries of mpv's ``af`` list."""
    return ",".join(filter_spec(index, gain) for index, gain in enumerate(gains))


def gain_command(index: int, gain: float) -> tuple[str, ...]:
    """The mpv command that sets band ``index`` to ``gain`` dB while audio plays."""
    shape = EQUALIZER_BANDS[index].shape
    return ("af-command", label(index), "g", _gain_text(gain), FILTER_NAMES[shape])
