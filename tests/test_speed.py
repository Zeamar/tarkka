# SPDX-License-Identifier: GPL-3.0-or-later
"""Playback speed steps."""

from __future__ import annotations

import pytest

from tarkka.core.speed import (
    MAX_SPEED,
    MIN_SPEED,
    SPEED_STEPS,
    clamp_speed,
    faster,
    format_speed,
    is_normal_speed,
    slower,
)


def test_steps_include_normal_speed_and_are_sorted() -> None:
    assert 1.0 in SPEED_STEPS
    assert list(SPEED_STEPS) == sorted(SPEED_STEPS)


@pytest.mark.parametrize(
    ("speed", "up", "down"),
    [(1.0, 1.25, 0.75), (0.1, 0.25, 0.1), (4.0, 4.0, 3.0), (0.6, 0.75, 0.5), (10.0, 4.0, 4.0)],
)
def test_faster_and_slower_move_one_step(speed: float, up: float, down: float) -> None:
    assert faster(speed) == up
    assert slower(speed) == down


def test_steps_tolerate_rounding() -> None:
    assert faster(1.2500000001) == 1.5
    assert slower(0.7499999999) == 0.5


def test_clamp_and_normal() -> None:
    assert clamp_speed(0.0) == MIN_SPEED
    assert clamp_speed(1000) == MAX_SPEED
    assert is_normal_speed(1.0000000001)
    assert not is_normal_speed(1.25)


@pytest.mark.parametrize(
    ("speed", "text"), [(1.0, "1×"), (0.25, "0.25×"), (1.5, "1.5×"), (0.1, "0.1×"), (2, "2×")]
)
def test_format_speed(speed: float, text: str) -> None:
    assert format_speed(speed) == text
