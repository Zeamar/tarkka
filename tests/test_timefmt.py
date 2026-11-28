# SPDX-License-Identifier: GPL-3.0-or-later
import math

import pytest

from tarkka.core.timefmt import UNKNOWN_TIME, format_time, needs_hours


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "00:00"),
        (5.9, "00:05"),
        (65, "01:05"),
        (599, "09:59"),
        (3599.99, "59:59"),
        (3600, "1:00:00"),
        (3661, "1:01:01"),
        (36000, "10:00:00"),
    ],
)
def test_format_time(seconds: float, expected: str) -> None:
    assert format_time(seconds) == expected


def test_format_time_forced_hours() -> None:
    assert format_time(65, show_hours=True) == "0:01:05"


def test_format_time_negative_is_zero() -> None:
    assert format_time(-3) == "00:00"


@pytest.mark.parametrize("value", [None, math.nan, math.inf])
def test_format_time_unknown(value: float | None) -> None:
    assert format_time(value) == UNKNOWN_TIME


@pytest.mark.parametrize(
    ("duration", "expected"),
    [(None, False), (math.nan, False), (0, False), (3599, False), (3600, True), (7200, True)],
)
def test_needs_hours(duration: float | None, expected: bool) -> None:
    assert needs_hours(duration) is expected
