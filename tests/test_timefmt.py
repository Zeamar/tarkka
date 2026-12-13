# SPDX-License-Identifier: GPL-3.0-or-later
import math

import pytest

from tarkka.core.timefmt import UNKNOWN_TIME, format_elapsed, format_time, needs_hours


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


@pytest.mark.parametrize(
    ("seconds", "show_hours", "expected"),
    [
        (0, False, "00:00.000"),
        (1.04, False, "00:01.040"),  # 1.04 is 1.0399999... in binary
        (59.9996, False, "01:00.000"),
        (83.4567, False, "01:23.457"),
        (83.4567, True, "0:01:23.457"),
        (3723.5, False, "1:02:03.500"),
        (-1, False, "00:00.000"),
    ],
)
def test_format_time_with_milliseconds(seconds: float, show_hours: bool, expected: str) -> None:
    assert format_time(seconds, show_hours=show_hours, milliseconds=True) == expected


def test_format_time_with_milliseconds_unknown() -> None:
    assert format_time(None, milliseconds=True) == UNKNOWN_TIME


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (-1, "0.0 s"),
        (3.44, "3.4 s"),
        (59.9, "59.9 s"),
        (59.96, "1 min"),
        (63.2, "1 min 3 s"),
        (3599.6, "1 h"),
        (3725, "1 h 2 min"),
        (7200, "2 h"),
    ],
)
def test_format_elapsed(seconds: float, expected: str) -> None:
    assert format_elapsed(seconds) == expected
