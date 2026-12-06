# SPDX-License-Identifier: GPL-3.0-or-later
"""The audio clean-up as mpv audio filters (ADR 0027).

Each filter that is on is one labelled entry of mpv's ``af`` list, put before
the equalizer. mpv recreates a filter whenever its entry's text changes, and
after every seek; the noise filter then has to learn the noise again. So its
strength is changed with ``af-command`` instead of a new text.

The low-frequency biquads work in double precision: in single precision a
50 Hz notch at 48 kHz removes the tone by only about 33 dB, in double
precision completely (measured with FFmpeg 6.1).
"""

from __future__ import annotations

from tarkka.core.audio_cleanup import (
    HUM_HARMONICS,
    RUMBLE_CUTOFF_HZ,
    AudioCleanup,
    NoiseReduction,
)

RUMBLE_LABEL = "tarkka-rumble"
HUM_LABEL = "tarkka-hum"
NOISE_LABEL = "tarkka-noise"

#: Two biquad high-passes with these Q values make a 4th-order Butterworth
#: filter (24 dB per octave): -3 dB at the cut-off, -24 dB an octave below
#: it, -0.7 dB at 100 Hz.
BUTTERWORTH_4_Q = (0.5412, 1.3066)
#: The hum notches' Q: 5 Hz wide at 50 Hz, still -22 dB 0.2 Hz off the mains
#: frequency, and -0.6 dB at 120 Hz (a low voice) with 50 Hz notches.
HUM_NOTCH_Q = 10


def _rumble() -> str:
    stages = ",".join(
        f"highpass=f={RUMBLE_CUTOFF_HZ}:p=2:t=q:w={q}:precision=f64" for q in BUTTERWORTH_4_Q
    )
    return f"@{RUMBLE_LABEL}:lavfi=[{stages}]"


def _hum(mains_hz: int) -> str:
    notches = ",".join(
        f"bandreject=f={mains_hz * n}:t=q:w={HUM_NOTCH_Q}:precision=f64"
        for n in range(1, HUM_HARMONICS + 1)
    )
    return f"@{HUM_LABEL}:lavfi=[{notches}]"


def _percent(noise: NoiseReduction) -> str:
    # How much of the noise afwtdn finds is removed: 50 % lowers it by 6 dB.
    return f"{100 * (1 - 10 ** (-noise.reduction_db / 20)):.1f}"


def noise_entry(noise: NoiseReduction) -> str:
    """The ``af`` entry of the noise filter at this strength (not OFF).

    FFmpeg's wavelet denoiser, estimating the noise itself (adaptive=1).
    Unlike afftdn it needs no noise level to start from, and its output is
    not delayed against the timestamps (ADR 0027). It learns the noise from
    stretches without anything else, so after a seek it starts again at the
    next pause. Its other options stay at their defaults: with another
    ``levels`` FFmpeg 6.1 crashed at the end of the audio.
    """
    return f"@{NOISE_LABEL}:lavfi=[afwtdn=adaptive=1:percent={_percent(noise)}]"


def strength_command(noise: NoiseReduction) -> tuple[str, ...]:
    """The mpv command that sets the noise filter's strength without recreating it."""
    return ("af-command", NOISE_LABEL, "percent", _percent(noise), "afwtdn")


def filter_entries(cleanup: AudioCleanup) -> list[str]:
    """The ``af`` entries of the filters that are on, in the order they work."""
    entries = []
    if cleanup.rumble:
        entries.append(_rumble())
    if cleanup.hum is not None:
        entries.append(_hum(cleanup.hum))
    if cleanup.noise is not NoiseReduction.OFF:
        entries.append(noise_entry(cleanup.noise))
    return entries
