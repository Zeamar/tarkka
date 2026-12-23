# SPDX-License-Identifier: GPL-3.0-or-later
"""Watched words in the transcript panel: the row of found entries and the list's dialog.

The row under the search field names the entries found in the current file,
most lines first, on one line; those that do not fit go behind a "+N more"
button whose menu lists every found entry (ADR 0040).
"""

from __future__ import annotations

import html
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics, QResizeEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.subtitles.watch import FoundEntry

ROW_PREFIX = "Watched:"
SEPARATOR = " · "

DIALOG_HINT = (
    "One word or phrase per line. Case does not matter, and an entry is also found "
    'inside longer words: "computer" finds "computers" and "microcomputer". Put an '
    'entry in double quotes to find it only as a whole word: "art" in quotes finds '
    '"art" but not "party". Alternatives joined with | count as one entry: '
    '"colour" | "color".'
)


def entry_text(found: FoundEntry) -> str:
    return f"{found.entry.label} ({found.lines})"


def per_track_text(found: FoundEntry) -> str:
    """Tooltip: the entry's lines per track."""
    lines = [f"{found.entry.label}: {found.lines} line{'s' if found.lines != 1 else ''}"]
    if len(found.per_track) > 1:
        lines += [f"{label}: {count}" for label, count in found.per_track]
    elif found.per_track:
        lines[0] += f" in {found.per_track[0][0]}"
    return "\n".join(lines)


class WatchRow(QWidget):
    """One line naming the watched entries found in the file; clicking one chooses it."""

    #: An entry was clicked. Argument: the :class:`WatchEntry`.
    entry_chosen = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._found: list[FoundEntry] = []
        self._shown = 0

        self._label = QLabel()
        self._label.setTextFormat(Qt.TextFormat.RichText)
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self._label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._label.setMinimumWidth(0)
        self._label.linkActivated.connect(self._on_link)
        self._label.linkHovered.connect(self._on_hover)

        self._more = QToolButton()
        self._more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._more.setAutoRaise(True)
        self._more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._menu = QMenu(self)
        self._more.setMenu(self._menu)
        self._more.setVisible(False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self._label, 1)
        layout.addWidget(self._more)
        self.setVisible(False)

    @property
    def found(self) -> list[FoundEntry]:
        return list(self._found)

    @property
    def shown_count(self) -> int:
        """How many entries fit on the row; the rest are only in the "+N more" menu."""
        return self._shown

    @property
    def more_button(self) -> QToolButton:
        return self._more

    def set_found(self, found: Sequence[FoundEntry]) -> None:
        self._found = list(found)
        self._menu.clear()
        for item in self._found:
            action = self._menu.addAction(entry_text(item))
            action.setToolTip(per_track_text(item))
            action.triggered.connect(
                lambda _checked=False, entry=item.entry: self.entry_chosen.emit(entry)
            )
        self._menu.setToolTipsVisible(True)
        self.setVisible(bool(self._found))
        self._lay_out()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._lay_out()

    def _lay_out(self) -> None:
        """Put as many entries on the row as its width allows, the rest behind "+N more"."""
        metrics = QFontMetrics(self._label.font())
        width = self.width()
        total = len(self._found)
        shown = 0
        used = metrics.horizontalAdvance(ROW_PREFIX)
        for count, item in enumerate(self._found, start=1):
            used += metrics.horizontalAdvance(" " if count == 1 else SEPARATOR)
            used += metrics.horizontalAdvance(entry_text(item))
            room = width
            if count < total:  # the button is needed for the rest
                self._more.setText(f"+{total - count} more")
                room -= self._more.sizeHint().width() + self.layout().spacing()
            if used > room:
                break
            shown = count
        self._shown = shown
        rest = total - shown
        self._more.setText(f"+{rest} more")
        self._more.setVisible(rest > 0)
        links = [
            f'<a href="{index}">{html.escape(item.entry.label)}</a> ({item.lines})'
            for index, item in enumerate(self._found[:shown])
        ]
        self._label.setText(ROW_PREFIX + (" " + SEPARATOR.join(links) if links else ""))

    def _on_link(self, href: str) -> None:
        index = int(href)
        if 0 <= index < len(self._found):
            self.entry_chosen.emit(self._found[index].entry)

    def _on_hover(self, href: str) -> None:
        if href.isdigit() and int(href) < len(self._found):
            self._label.setToolTip(per_track_text(self._found[int(href)]))
        else:
            self._label.setToolTip("")


class WatchListDialog(QDialog):
    """Edits the watch list: one entry per line, and whether to look for them."""

    def __init__(self, text: str, enabled: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Watched words")
        self._enabled = QCheckBox("Look for these words in every file")
        self._enabled.setChecked(enabled)
        self._editor = QPlainTextEdit()
        self._editor.setPlainText(text)
        self._editor.setPlaceholderText('computer\nmicrocomputer\n"art"')
        self._editor.setTabChangesFocus(True)
        hint = QLabel(DIALOG_HINT)
        hint.setWordWrap(True)
        hint.setEnabled(False)  # greyed-out text
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self._enabled)
        layout.addWidget(self._editor, 1)
        layout.addWidget(hint)
        layout.addWidget(buttons)
        self.resize(420, 420)
        self._editor.setFocus()

    @property
    def text(self) -> str:
        """The list as typed, without trailing blank lines."""
        return self._editor.toPlainText().rstrip()

    @property
    def enabled(self) -> bool:
        return self._enabled.isChecked()

    def set_text(self, text: str) -> None:
        self._editor.setPlainText(text)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled.setChecked(enabled)
