# SPDX-License-Identifier: GPL-3.0-or-later
"""The dialogs that correct a recognised track: a line, or the search hits (ADR 0041)."""

from __future__ import annotations

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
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


class ReplaceDialog(QDialog):
    """The text that replaces the search hits of a track, with how many it replaces.

    "Match each hit's capitals" is on whenever the dialog opens: it suits
    a word or name replaced everywhere, and is turned off only to change
    the capitals themselves.
    """

    def __init__(
        self, title: str, hits: int, lines: int, text: str, *, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Replace hits")
        hits_text = f"{hits} hit{'s' if hits != 1 else ''}"
        lines_text = f"{lines} line{'s' if lines != 1 else ''}"
        question = QLabel(f"Replace the {hits_text} in {lines_text} of {title} with:")
        question.setWordWrap(True)
        self._edit = QLineEdit(text)
        self._match_case = QCheckBox("Match each hit's capitals")
        self._match_case.setChecked(True)
        self._match_case.setToolTip(
            "A hit that starts with a capital gets one, and a hit in capitals gets\n"
            "the text in capitals. Off: every hit gets the text as typed."
        )
        hint = QLabel("A line left empty is deleted.")
        hint.setWordWrap(True)
        hint.setEnabled(False)  # greyed out
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        replace = buttons.addButton("Replace", QDialogButtonBox.ButtonRole.AcceptRole)
        replace.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(question)
        layout.addWidget(self._edit)
        layout.addWidget(self._match_case)
        layout.addWidget(hint)
        layout.addWidget(buttons)
        self.resize(max(self.sizeHint().width(), 420), self.sizeHint().height())
        self._edit.selectAll()
        self._edit.setFocus()

    @property
    def text(self) -> str:
        return self._edit.text()

    @property
    def match_case(self) -> bool:
        return self._match_case.isChecked()
