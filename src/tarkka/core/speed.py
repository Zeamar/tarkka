# SPDX-License-Identifier: GPL-3.0-or-later
"""Playback speed steps and their display."""

from __future__ import annotations

#: The speeds offered by "faster" and "slower" and in the speed menu.
SPEED_STEPS: tuple[float, ...] = (0.1, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)
NORMAL_SPEED = 1.0
#: Limits for :meth:`~tarkka.core.player.Player.set_speed` (the engine may allow more).
MIN_SPEED = 0.01
MAX_SPEED = 100.0
_TOLERANCE = 1e-6


def clamp_speed(speed: float) -> float:
    return max(MIN_SPEED, min(MAX_SPEED, float(speed)))


def faster(speed: float) -> float:
    """The next step above ``speed``, or the fastest step."""
    for step in SPEED_STEPS:
        if step > speed + _TOLERANCE:
            return step
    return SPEED_STEPS[-1]


def slower(speed: float) -> float:
    """The next step below ``speed``, or the slowest step."""
    for step in reversed(SPEED_STEPS):
        if step < speed - _TOLERANCE:
            return step
    return SPEED_STEPS[0]


def is_normal_speed(speed: float) -> bool:
    return abs(speed - NORMAL_SPEED) < _TOLERANCE


def format_speed(speed: float) -> str:
    """``1×``, ``0.25×``, ``1.5×``: up to two decimals, without trailing zeros."""
    text = f"{speed:.2f}".rstrip("0").rstrip(".")
    return f"{text}×"
