# SPDX-License-Identifier: GPL-3.0-or-later
"""The A–B loop: repeat a stretch of the video, for example to watch a moment over and over.

The player does the looping (:meth:`Player.set_ab_loop`); this feature sets
the points from the current position, shows the loop on the seek bar and
says what happened on screen. Setting the end jumps back to the start, so
the loop begins at once (as in other players). Opening a file clears the
loop.
"""

from __future__ import annotations

from PySide6.QtGui import QColor

from tarkka.core.player import Player
from tarkka.core.timefmt import format_time, needs_hours
from tarkka.features.api import Feature, FeatureContext

#: The loop on the seek bar: a translucent band, and a line while only A is set.
LOOP_RANGE_COLOUR = QColor(60, 190, 90, 110)
LOOP_POINT_COLOUR = QColor(40, 170, 70)
#: Points closer than this (seconds) are the same frame for practical purposes.
MIN_LOOP_LENGTH = 0.02


class LoopFeature(Feature):
    id = "loop"
    title = "A–B loop"

    def __init__(self) -> None:
        self._context: FeatureContext | None = None

    @property
    def player(self) -> Player:
        assert self._context is not None
        return self._context.player

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        menu = "Playback"
        context.add_action("A–B &loop: set A, set B, clear", self.cycle, menu=menu, shortcuts=["L"])
        context.add_action("Set loop &start (A)", self.set_start, menu=menu)
        context.add_action("Set loop &end (B)", self.set_end, menu=menu)
        context.add_action("&Clear loop", self.clear, menu=menu)
        context.player.ab_loop_changed.connect(self._show_loop)

    # -- commands --------------------------------------------------------------

    def cycle(self) -> None:
        """First press sets A, the second B (and the loop starts), the third clears it."""
        start, end = self.player.ab_loop
        if start is None:
            self.set_start()
        elif end is None:
            self.set_end()
        else:
            self.clear()

    def set_start(self) -> None:
        if not self.player.has_media:
            return
        position = self.player.position
        _start, end = self.player.ab_loop
        if end is not None and end - position < MIN_LOOP_LENGTH:
            end = None  # A at or after B: start over from A
        self.player.set_ab_loop(position, end)
        if end is None:
            self._say(f"Loop start (A): {self._time(position)}")
        else:
            self._say_loop(position, end)

    def set_end(self) -> None:
        if not self.player.has_media:
            return
        position = self.player.position
        start, _end = self.player.ab_loop
        if start is None:
            start = 0.0  # B alone loops from the beginning
        if abs(position - start) < MIN_LOOP_LENGTH:
            self._say("Move away from the loop start (A) to set the end (B)")
            return
        start, end = sorted((start, position))
        self.player.set_ab_loop(start, end)
        # The engine loops only when playback reaches the end from before it,
        # and playback is at (or, by the time the engine sees it, just past)
        # the end now. Start the loop right away.
        if abs(position - start) >= MIN_LOOP_LENGTH:
            self.player.seek(start, precise=True)
        self._say_loop(start, end)

    def clear(self) -> None:
        if self.player.ab_loop == (None, None):
            return
        self.player.set_ab_loop(None, None)
        self._say("Loop cleared")

    # -- display ---------------------------------------------------------------

    def _show_loop(self, start: float | None, end: float | None) -> None:
        context = self._context
        assert context is not None
        if start is not None and end is not None:
            context.set_seekbar_range(start, end, color=LOOP_RANGE_COLOUR)
        else:
            context.set_seekbar_range(None, None)
        points = [point for point in (start, end) if point is not None]
        context.set_seekbar_markers(points, color=LOOP_POINT_COLOUR)

    def _time(self, seconds: float) -> str:
        hours = needs_hours(self.player.duration)
        return format_time(seconds, show_hours=hours, milliseconds=True)

    def _say_loop(self, start: float, end: float) -> None:
        self._say(f"Loop {self._time(start)} – {self._time(end)}")

    def _say(self, text: str) -> None:
        assert self._context is not None
        self._context.show_message(text)
