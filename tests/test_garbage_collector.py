# SPDX-License-Identifier: GPL-3.0-or-later
"""Cyclic garbage is collected on the GUI thread only (ADR 0028).

The session fixture in conftest.py runs a :class:`GarbageCollector`, as the
application does. Without it, a Qt object freed by Python's collector on
another thread (python-mpv's event thread) could deadlock the GUI thread:
its destructor holds a Qt signal-slot mutex while PySide waits for the GIL.
"""

from __future__ import annotations

import gc
import threading
import weakref

import pytest
from PySide6.QtCore import QObject

from tarkka.garbage_collector import GarbageCollector, due_generation

TIMEOUT_MS = 5000


@pytest.mark.parametrize(
    ("counts", "thresholds", "expected"),
    [
        ((0, 0, 0), (700, 10, 10), None),
        ((700, 0, 0), (700, 10, 10), None),
        ((701, 0, 0), (700, 10, 10), 0),
        ((701, 11, 0), (700, 10, 10), 1),
        ((701, 11, 11), (700, 10, 10), 2),
        # An older generation is collected only together with the younger ones.
        ((5, 11, 11), (700, 10, 10), None),
        ((701, 5, 11), (700, 10, 10), 0),
        # A threshold of 0 means never (Python 3.14's last generation).
        ((2001, 11, 99), (2000, 10, 0), 1),
        ((5000, 0, 0), (0, 10, 10), None),
    ],
)
def test_due_generation_follows_the_interpreters_thresholds(counts, thresholds, expected) -> None:
    assert due_generation(counts, thresholds) == expected


def test_automatic_collection_is_off_while_the_collector_runs(qapp) -> None:
    # The session's collector has turned it off; a second one restores that state.
    assert not gc.isenabled()
    collector = GarbageCollector(qapp)
    collector.start()
    assert collector.active and not gc.isenabled()
    collector.stop()
    assert not collector.active and not gc.isenabled()


def test_qt_garbage_made_while_a_worker_allocates_is_freed_on_the_gui_thread(qtbot) -> None:
    """The deadlock's precondition: a QObject in a cycle freed on another thread.

    A worker allocating much cyclic garbage would make the interpreter collect
    on the worker, freeing the QObject there. With the collector it stays
    until the GUI thread collects.
    """
    freed_on: list[int] = []
    obj = QObject()
    obj.cycle = obj  # type: ignore[attr-defined]  # only the cyclic collector frees it
    weakref.finalize(obj, lambda: freed_on.append(threading.get_ident()))
    del obj

    def allocate() -> None:
        for _ in range(100_000):
            cycle: list[object] = []
            cycle.append(cycle)

    worker = threading.Thread(target=allocate)
    worker.start()
    worker.join()
    assert freed_on == []

    qtbot.waitUntil(lambda: freed_on != [], timeout=TIMEOUT_MS)
    assert freed_on == [threading.get_ident()]
