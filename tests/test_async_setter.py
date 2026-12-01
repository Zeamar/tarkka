# SPDX-License-Identifier: GPL-3.0-or-later
"""AsyncPropertySetter: renderer option changes without waiting (ADR 0021)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
import shiboken6

from tarkka.backends.mpv import async_setter
from tarkka.backends.mpv.async_setter import AsyncPropertySetter


class FakeMpv:
    """Records sent changes; the test finishes them like mpv's replies."""

    def __init__(self) -> None:
        self.log: list[Any] = []
        self.replies: list[Callable[[], None]] = []
        self.accept = True

    def send(self, name: str, value: Any, done: Callable[[], None]) -> bool:
        if not self.accept:
            self.log.append(("refused", name, value))
            return False
        self.log.append((name, value))
        self.replies.append(done)
        return True

    def reply(self, qtbot) -> None:
        """Finish the oldest change; the reply arrives through the event loop."""
        done = self.replies.pop(0)
        done()
        qtbot.wait(1)


@pytest.fixture
def fake() -> FakeMpv:
    return FakeMpv()


@pytest.fixture
def new_setter(qtbot, fake: FakeMpv) -> Iterator[Callable[[], AsyncPropertySetter]]:
    """Makes setters and deletes them after the test.

    A change left under way keeps a setter in a reference cycle with the fake,
    its reply timer running. Python's cycle collector would delete it at some
    later moment, from whichever thread happens to run it; deleting a QObject
    with a running timer from another thread can crash Qt's event loop in a
    later test. So they are deleted here, now, in the GUI thread.
    """
    made: list[AsyncPropertySetter] = []

    def new() -> AsyncPropertySetter:
        setter = AsyncPropertySetter(fake.send)
        made.append(setter)
        return setter

    yield new
    fake.replies.clear()
    for setter in made:
        setter.close()
        shiboken6.delete(setter)


@pytest.fixture
def setter(new_setter: Callable[[], AsyncPropertySetter]) -> AsyncPropertySetter:
    return new_setter()


def test_a_change_goes_out_at_once_when_idle(qtbot, fake: FakeMpv, setter) -> None:
    assert not setter.busy
    setter.set("gamma", 12.0)
    assert fake.log == [("gamma", 12.0)]
    assert setter.busy
    fake.reply(qtbot)
    assert not setter.busy


def test_changes_wait_and_only_the_latest_value_is_sent(qtbot, fake: FakeMpv, setter) -> None:
    setter.set("brightness", 1.0)
    for value in (2.0, 3.0, 4.0):
        setter.set("brightness", value)
    setter.set("scale", "nearest")
    setter.set("brightness", 5.0)
    assert fake.log == [("brightness", 1.0)]
    fake.reply(qtbot)
    # In the order first set; the newest value of each.
    assert fake.log == [("brightness", 1.0), ("brightness", 5.0)]
    fake.reply(qtbot)
    assert fake.log[-1] == ("scale", "nearest")
    fake.reply(qtbot)
    assert not setter.busy
    assert len(fake.log) == 3


def test_work_runs_at_once_when_idle(fake: FakeMpv, setter) -> None:
    ran: list[str] = []
    setter.when_idle(lambda: ran.append("now"))
    assert ran == ["now"]


def test_work_waits_for_the_change_and_runs_before_the_next(qtbot, fake: FakeMpv, setter) -> None:
    setter.set("contrast", 1.0)
    setter.set("contrast", 2.0)
    setter.when_idle(lambda: fake.log.append("view 1"), key="view")
    setter.when_idle(lambda: fake.log.append("screenshot"))
    setter.when_idle(lambda: fake.log.append("view 2"), key="view")
    assert fake.log == [("contrast", 1.0)]
    fake.reply(qtbot)
    # The newer view replaced the older one in its place; then the next change.
    assert fake.log == [("contrast", 1.0), "view 2", "screenshot", ("contrast", 2.0)]


def test_work_that_sets_a_property_holds_back_the_rest(qtbot, fake: FakeMpv, setter) -> None:
    setter.set("saturation", 1.0)
    setter.when_idle(lambda: setter.set("scale", "nearest"))
    setter.when_idle(lambda: fake.log.append("later"))
    fake.reply(qtbot)
    assert fake.log == [("saturation", 1.0), ("scale", "nearest")]
    fake.reply(qtbot)
    assert fake.log[-1] == "later"


def test_a_change_that_could_not_be_sent_is_not_waited_for(qtbot, fake: FakeMpv, setter) -> None:
    fake.accept = False
    setter.set("gamma", 1.0)
    assert not setter.busy
    fake.accept = True
    setter.set("gamma", 2.0)
    assert fake.log == [("refused", "gamma", 1.0), ("gamma", 2.0)]


def test_a_lost_reply_ends_after_the_timeout(
    qtbot, monkeypatch, fake: FakeMpv, new_setter: Callable[[], AsyncPropertySetter]
) -> None:
    monkeypatch.setattr(async_setter, "REPLY_TIMEOUT_MS", 50)
    setter = new_setter()
    setter.set("gamma", 1.0)
    setter.set("gamma", 2.0)
    qtbot.waitUntil(lambda: len(fake.log) == 2, timeout=2000)
    assert fake.log[-1] == ("gamma", 2.0)
    # The late reply to the first change is not taken for the second one's.
    fake.reply(qtbot)
    assert setter.busy
    fake.reply(qtbot)
    assert not setter.busy


def test_close_drops_what_waits(qtbot, fake: FakeMpv, setter) -> None:
    setter.set("gamma", 1.0)
    setter.set("brightness", 2.0)
    ran: list[str] = []
    setter.when_idle(lambda: ran.append("waiting"))
    setter.close()
    assert not setter.busy
    fake.reply(qtbot)
    setter.set("contrast", 3.0)
    assert fake.log == [("gamma", 1.0)]
    assert ran == []
    # Work still runs at once: nothing is under way.
    setter.when_idle(lambda: ran.append("after"))
    assert ran == ["after"]
