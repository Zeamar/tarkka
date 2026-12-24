# SPDX-License-Identifier: GPL-3.0-or-later
"""The dialog that corrects a line of a recognised track (ADR 0041)."""

from __future__ import annotations

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.subtitles.model import Cue
from tarkka.core.timefmt import format_time

HINT = "Empty the text to delete the line."


class LineDialog(QDialog):
    """A line's times and its text to correct; Ctrl+Enter accepts, as OK does."""

    def __init__(self, cue: Cue, *, show_hours: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit line")
        start = format_time(cue.start, show_hours=show_hours)
        end = format_time(cue.end, show_hours=show_hours)
        self._times = QLabel(f"{start} – {end}")
        self._edit = QPlainTextEdit(cue.text)
        self._edit.setTabChangesFocus(True)
        hint = QLabel(HINT)
        hint.setEnabled(False)  # greyed out
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, activated=self.accept)

        layout = QVBoxLayout(self)
        layout.addWidget(self._times)
        layout.addWidget(self._edit)
        layout.addWidget(hint)
        layout.addWidget(buttons)
        line_height = self._edit.fontMetrics().lineSpacing()
        self._edit.setMinimumHeight(line_height * 4)
        self.resize(max(self.sizeHint().width(), 420), self.sizeHint().height())
        self._edit.selectAll()
        self._edit.setFocus()

    @property
    def text(self) -> str:
        return self._edit.toPlainText()
