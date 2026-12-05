# SPDX-License-Identifier: GPL-3.0-or-later
"""Help → System information: the ``--system-info`` report, with a Copy button."""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

log = logging.getLogger(__name__)

TITLE = "System information"
INTRO = (
    "For a bug report: Copy puts this on the clipboard. "
    "The folders contain your user name; replace it if you prefer."
)
COLLECTING_TEXT = "Collecting system information…"


class _Signals(QObject):
    #: The report, or "" when it could not be collected, and the error. Emitted in a worker.
    finished = Signal(str, str)


class SystemInfoWindow(QDialog):
    """Shows the text that ``report`` returns; Copy puts it on the clipboard.

    ``report`` starts libmpv and runs FFmpeg, so it is called in a worker
    thread when the window is first shown; until it returns, the window says
    it is collecting and Copy is disabled. Like the media information window,
    it opens without taking the keyboard from the main window.
    """

    #: The report has arrived (or failed) and is shown.
    report_shown = Signal()

    def __init__(self, report: Callable[[], str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._report = report
        self._text = ""
        self._started = False
        self._signals = _Signals(self)
        self._signals.finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

        intro = QLabel(INTRO)
        intro.setWordWrap(True)

        self._view = QPlainTextEdit()
        self._view.setReadOnly(True)
        self._view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self._view.setPlaceholderText(COLLECTING_TEXT)

        self._copy_button = QPushButton("&Copy")
        self._copy_button.setToolTip("Copy the information as text")
        self._copy_button.clicked.connect(self.copy)
        self._copy_button.setEnabled(False)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.addButton(self._copy_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.close)
        for button in buttons.buttons():
            # Space must not press a button by accident.
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self._view)
        layout.addWidget(buttons)
        self.resize(760, 480)

    @property
    def view(self) -> QPlainTextEdit:
        return self._view

    @property
    def copy_button(self) -> QPushButton:
        return self._copy_button

    def text(self) -> str:
        """The report as shown, or "" until it has arrived."""
        return self._text

    def copy(self) -> None:
        if self._text:
            QGuiApplication.clipboard().setText(self._text)

    def collect(self) -> None:
        """Start collecting the report, unless that has been done already."""
        if self._started:
            return
        self._started = True
        # Not a daemon thread: if the program quits meanwhile, Python waits
        # for it rather than stopping it while libmpv is running.
        threading.Thread(target=self._run, name="tarkka-system-info").start()

    def _run(self) -> None:
        """Worker: call ``report`` and hand the result to the GUI thread."""
        try:
            text, error = self._report(), ""
        except Exception as exc:  # shown in the window instead of the report
            log.exception("Could not collect the system information")
            text, error = "", str(exc) or type(exc).__name__
        with contextlib.suppress(RuntimeError):  # the window has been destroyed meanwhile
            self._signals.finished.emit(text, error)

    @Slot(str, str)
    def _on_finished(self, text: str, error: str) -> None:
        if error:
            self._view.setPlaceholderText(f"The system information could not be collected: {error}")
        else:
            self._text = text
            self._view.setPlainText(text)
            self._copy_button.setEnabled(True)
        self.report_shown.emit()
