# SPDX-License-Identifier: GPL-3.0-or-later
"""Formatting of playback times for display."""

from __future__ import annotations

import math

UNKNOWN_TIME = "--:--"


def format_time(
    seconds: float | None, *, show_hours: bool = False, milliseconds: bool = False
) -> str:
    """Format a time in seconds as ``MM:SS`` or ``H:MM:SS``.

    Hours are shown when ``show_hours`` is true or the time is an hour or more,
    so that a position and a duration can be displayed in the same format.
    Without ``milliseconds`` fractions of a second are truncated; with it the
    time is rounded to the millisecond and shown as ``MM:SS.mmm`` (frame times
    such as 1.04 s are not exact in binary and would otherwise show 1.039).
    Negative times are shown as zero, and ``None`` or NaN give
    :data:`UNKNOWN_TIME`.
    """
    if seconds is None or math.isnan(seconds) or math.isinf(seconds):
        return UNKNOWN_TIME
    if milliseconds:
        total, millis = divmod(max(0, round(seconds * 1000)), 1000)
    else:
        total, millis = max(0, int(seconds)), 0
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    fraction = f".{millis:03d}" if milliseconds else ""
    if show_hours or hours:
        return f"{hours}:{minutes:02d}:{secs:02d}{fraction}"
    return f"{minutes:02d}:{secs:02d}{fraction}"


def needs_hours(duration: float | None) -> bool:
    """True when times within a media of this duration should include hours."""
    return duration is not None and not math.isnan(duration) and duration >= 3600
