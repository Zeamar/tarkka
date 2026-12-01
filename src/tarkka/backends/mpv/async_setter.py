# SPDX-License-Identifier: GPL-3.0-or-later
"""Changing mpv's renderer options without waiting for mpv (docs/decisions/0021).

With the render API the GUI thread is also mpv's render thread, and mpv's
``render.h`` says the render thread must never wait for a synchronous libmpv
call: mpv's core may itself be waiting for the video output thread, which
waits for the render thread to draw the next frame. Since mpv 0.38 every
change of a renderer option (``brightness``, ``contrast``, ``gamma``,
``saturation``, ``scale`` and the other options of mpv's GPU renderer) makes
the core wait for the video output thread like that. Set synchronously during
playback, such a change stops both the GUI and mpv's playback loop until
mpv's 200 ms timeout breaks the wait: the picture lags and the audio runs dry.

:class:`AsyncPropertySetter` sends these changes asynchronously, one at a
time, and keeps only the latest value of each property until it can be sent.
While a change is under way the core may be waiting for the next frame, so
the caller makes no synchronous calls then; work that needs them waits with
:meth:`AsyncPropertySetter.when_idle`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

log = logging.getLogger(__name__)

#: How long a change may stay unanswered before the next one is sent anyway.
#: mpv answers every request; this only guards against a reply that is lost.
REPLY_TIMEOUT_MS = 1000

#: ``send(name, value, done)`` starts one asynchronous change and returns
#: whether it was sent; ``done`` is then called once, from any thread, when
#: mpv has finished the change (also when it failed).
SendFunction = Callable[[str, Any, Callable[[], None]], bool]


class AsyncPropertySetter(QObject):
    """Sends property changes one at a time, without waiting for them.

    :meth:`set` returns at once. At most one change is under way; values set
    meanwhile wait, and a newer value of the same property replaces an older
    one that has not been sent. A slider dragged faster than mpv applies the
    changes therefore costs one change per reply, not one per mouse move.
    """

    #: Internal: a change has finished (its token); queued to this object's thread.
    _finished = Signal(int)

    def __init__(self, send: SendFunction, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._send = send
        #: Values not sent yet, in the order they were first set.
        self._wanted: dict[str, Any] = {}
        #: Token and property of the change under way.
        self._in_flight: tuple[int, str] | None = None
        self._last_token = 0
        #: Work waiting for no change to be under way; see when_idle().
        self._idle_work: dict[object, Callable[[], None]] = {}
        self._closed = False
        self._finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)
        self._reply_timer = QTimer(self)
        self._reply_timer.setSingleShot(True)
        self._reply_timer.setInterval(REPLY_TIMEOUT_MS)
        self._reply_timer.timeout.connect(self._on_reply_timeout)

    @property
    def busy(self) -> bool:
        """Whether a change has been sent and mpv has not finished it yet."""
        return self._in_flight is not None

    def set(self, name: str, value: Any) -> None:
        """Change ``name`` to ``value`` as soon as no other change is under way."""
        if self._closed:
            return
        self._wanted[name] = value
        self._send_next()

    def when_idle(self, work: Callable[[], None], key: object = None) -> None:
        """Run ``work`` now, or after the change under way has finished.

        ``work`` runs before any further change is sent, so it may make
        synchronous calls into mpv. Waiting work with the same ``key``
        (other than None) is replaced, keeping its place in the queue.
        """
        if not self.busy:
            work()
            return
        self._idle_work[object() if key is None else key] = work

    def close(self) -> None:
        """Send nothing more and drop what waits (before mpv shuts down)."""
        self._closed = True
        self._wanted.clear()
        self._idle_work.clear()
        self._in_flight = None
        self._reply_timer.stop()

    # -- internals ---------------------------------------------------------------

    def _send_next(self) -> None:
        while not self.busy and self._wanted and not self._closed:
            name = next(iter(self._wanted))
            value = self._wanted.pop(name)
            self._last_token += 1
            token = self._last_token
            self._in_flight = (token, name)
            self._reply_timer.start()
            if not self._send(name, value, lambda token=token: self._finished.emit(token)):
                self._in_flight = None
                self._reply_timer.stop()
        if not self.busy:
            self._run_idle_work()

    @Slot(int)
    def _on_finished(self, token: int) -> None:
        if self._in_flight is None or self._in_flight[0] != token:
            return  # the reply to a change given up on after REPLY_TIMEOUT_MS
        self._finish()

    def _on_reply_timeout(self) -> None:
        if self._in_flight is not None:
            log.warning(
                "mpv did not finish changing %s within %d ms; going on",
                self._in_flight[1],
                REPLY_TIMEOUT_MS,
            )
            self._finish()

    def _finish(self) -> None:
        self._in_flight = None
        self._reply_timer.stop()
        # Nothing is under way: waiting work may call mpv synchronously now.
        self._run_idle_work()
        self._send_next()

    def _run_idle_work(self) -> None:
        # Work may set a property, which makes the setter busy again; the
        # rest then waits for that change.
        while self._idle_work and not self.busy:
            key = next(iter(self._idle_work))
            self._idle_work.pop(key)()
