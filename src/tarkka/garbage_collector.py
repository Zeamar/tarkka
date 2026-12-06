# SPDX-License-Identifier: GPL-3.0-or-later
"""Python's cyclic garbage collector, run on the GUI thread only (docs/decisions/0028).

Objects that are kept alive only by reference cycles are freed by Python's
cyclic garbage collector. The interpreter runs it on whichever thread is
executing Python code when a collection falls due: in Tarkka also on
python-mpv's event thread and on the worker threads (subtitles, bookmarks,
screenshots, system information). A Qt object made in Python and freed there
runs its C++ destructor on that thread. The destructor holds one of Qt's
signal-slot mutexes while it calls into PySide, which needs the GIL; if the
GUI thread holds the GIL and wants the same mutex at that moment (any
``connect()`` can: Qt shares a small pool of mutexes between all objects),
both threads wait for ever.

:class:`GarbageCollector` turns the automatic collection off and collects
from a timer on the GUI thread instead, when the interpreter would have:
with its own thresholds, see :func:`due_generation`. Reference counting is
not affected; objects outside cycles are still freed as soon as the last
reference goes.
"""

from __future__ import annotations

import gc
from collections.abc import Sequence

from PySide6.QtCore import QObject, QTimer, Slot

#: How often the GUI thread checks whether a collection is due.
CHECK_INTERVAL_MS = 500


def due_generation(counts: Sequence[int], thresholds: Sequence[int]) -> int | None:
    """The generation the interpreter would collect now, or ``None``.

    ``counts`` and ``thresholds`` are :func:`gc.get_count` and
    :func:`gc.get_threshold`. A generation is due when its count exceeds its
    threshold and so does every younger generation's; the oldest due
    generation is collected, together with the younger ones. A threshold of 0
    means never (generation 0: collection disabled).
    """
    due = None
    for generation, (count, threshold) in enumerate(zip(counts, thresholds, strict=False)):
        if threshold <= 0 or count <= threshold:
            break
        due = generation
    return due


class GarbageCollector(QObject):
    """Collects cyclic garbage on the thread this object lives in (the GUI thread).

    :meth:`start` turns the interpreter's automatic collection off and
    :meth:`stop` restores it as it was before.
    """

    def __init__(self, parent: QObject | None = None, interval_ms: int = CHECK_INTERVAL_MS) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.collect_if_due)
        self._was_enabled: bool | None = None

    @property
    def active(self) -> bool:
        return self._was_enabled is not None

    def start(self) -> None:
        if self.active:
            return
        self._was_enabled = gc.isenabled()
        gc.disable()
        self._timer.start()

    def stop(self) -> None:
        if not self.active:
            return
        self._timer.stop()
        if self._was_enabled:
            gc.enable()
        self._was_enabled = None

    @Slot()
    def collect_if_due(self) -> int | None:
        """Collect if the interpreter would have; the number of unreachable objects found."""
        generation = due_generation(gc.get_count(), gc.get_threshold())
        if generation is None:
            return None
        return gc.collect(generation)
