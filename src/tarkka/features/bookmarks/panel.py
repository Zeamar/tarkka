# SPDX-License-Identifier: GPL-3.0-or-later
"""The Bookmarks panel: the list of bookmarks with their notes."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.bookmarks import Bookmark
from tarkka.core.timefmt import format_time

EMPTY_HINT = (
    "No bookmarks yet.\n"
    "B adds one at the current frame, Shift+B one with a note.\n"
    "Bookmarks are saved next to the video."
)


def _button(text: str, tooltip: str, slot: Callable[[], object]) -> QToolButton:
    button = QToolButton()
    button.setText(text)
    button.setToolTip(tooltip)
    # Panel controls never take keyboard focus: single-key shortcuts must
    # keep reaching the player.
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.clicked.connect(lambda _checked=False: slot())
    return button


class BookmarksPanel(QWidget):
    """Lists bookmarks; clicking one jumps there, double-clicking edits its note."""

    jump_requested = Signal(float)
    add_requested = Signal()
    edit_requested = Signal(object)
    delete_requested = Signal(object)
    export_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._bookmarks: list[Bookmark] = []

        self._list = QTreeWidget()
        self._list.setColumnCount(2)
        self._list.setHeaderLabels(["Time", "Note"])
        self._list.setRootIsDecorated(False)
        self._list.setUniformRowHeights(True)
        self._list.setAlternatingRowColors(True)
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._list.header().setStretchLastSection(True)
        self._list.itemClicked.connect(self._on_clicked)
        self._list.itemDoubleClicked.connect(self._on_double_clicked)
        self._list.itemSelectionChanged.connect(self._update_buttons)
        self._list.customContextMenuRequested.connect(self._show_context_menu)
        self._time_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)

        self._hint = QLabel(EMPTY_HINT)
        self._hint.setWordWrap(True)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setEnabled(False)  # greyed out

        self._add_button = _button(
            "Add", "Add a bookmark at the current frame (B)", self.add_requested.emit
        )
        self._edit_button = _button(
            "Note…", "Write or change the note (double-click)", self._edit_selected
        )
        self._delete_button = _button(
            "Delete", "Delete the selected bookmark", self._delete_selected
        )
        self._export_button = _button(
            "Export…", "Save all bookmarks as a text file", self.export_requested.emit
        )

        self._status = QLabel()
        self._status.setWordWrap(True)
        self._status.setEnabled(False)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        for button in (self._add_button, self._edit_button, self._delete_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self._export_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self._list, 1)
        layout.addWidget(self._hint, 1)
        layout.addLayout(buttons)
        layout.addWidget(self._status)
        self.set_bookmarks([], show_hours=False)

    # -- updates -----------------------------------------------------------------

    @property
    def bookmarks(self) -> list[Bookmark]:
        return list(self._bookmarks)

    def set_bookmarks(self, bookmarks: list[Bookmark], *, show_hours: bool) -> None:
        selected = self.selected()
        self._bookmarks = list(bookmarks)
        self._list.clear()
        for mark in self._bookmarks:
            item = QTreeWidgetItem(
                [format_time(mark.time, show_hours=show_hours, milliseconds=True), _note_line(mark)]
            )
            item.setFont(0, self._time_font)
            item.setTextAlignment(0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if mark.note.strip():
                item.setToolTip(1, mark.note.strip())
            self._list.addTopLevelItem(item)
        if selected is not None:
            self.select(selected.time)
        empty = not self._bookmarks
        self._list.setVisible(not empty)
        self._hint.setVisible(empty)
        self._export_button.setEnabled(not empty)
        self._update_buttons()

    def set_status(self, text: str) -> None:
        self._status.setText(text)
        self._status.setVisible(bool(text))

    def set_add_enabled(self, enabled: bool) -> None:
        self._add_button.setEnabled(enabled)

    def select(self, time: float) -> None:
        """Select (and scroll to) the bookmark at ``time``."""
        for index, mark in enumerate(self._bookmarks):
            if mark.time == time:
                item = self._list.topLevelItem(index)
                self._list.setCurrentItem(item)
                self._list.scrollToItem(item)
                return

    def selected(self) -> Bookmark | None:
        item = self._list.currentItem()
        if item is None or not item.isSelected():
            return None
        index = self._list.indexOfTopLevelItem(item)
        return self._bookmarks[index] if 0 <= index < len(self._bookmarks) else None

    # -- internals ---------------------------------------------------------------

    def _mark(self, item: QTreeWidgetItem) -> Bookmark | None:
        index = self._list.indexOfTopLevelItem(item)
        return self._bookmarks[index] if 0 <= index < len(self._bookmarks) else None

    def _on_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        mark = self._mark(item)
        if mark is not None:
            self.jump_requested.emit(mark.time)

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        mark = self._mark(item)
        if mark is not None:
            self.edit_requested.emit(mark)

    def _edit_selected(self) -> None:
        mark = self.selected()
        if mark is not None:
            self.edit_requested.emit(mark)

    def _delete_selected(self) -> None:
        mark = self.selected()
        if mark is not None:
            self.delete_requested.emit(mark)

    def _update_buttons(self) -> None:
        has_selection = self.selected() is not None
        self._edit_button.setEnabled(has_selection)
        self._delete_button.setEnabled(has_selection)

    def _show_context_menu(self, position: QPoint) -> None:
        item = self._list.itemAt(position)
        mark = self._mark(item) if item is not None else None
        if mark is None:
            return
        menu = QMenu(self)
        menu.addAction("Edit note…", lambda: self.edit_requested.emit(mark))
        menu.addAction("Delete bookmark", lambda: self.delete_requested.emit(mark))
        menu.exec(self._list.viewport().mapToGlobal(position))


def _note_line(mark: Bookmark) -> str:
    lines = mark.note.strip().splitlines()
    if not lines:
        return ""
    return lines[0] + (" …" if len(lines) > 1 else "")
