# SPDX-License-Identifier: GPL-3.0-or-later
"""A window listing the open file's container, tracks and audio state."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QPushButton,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.media_info import MediaInfo
from tarkka.features.media_info.report import NO_FILE_TEXT, Section, build_report, report_text

TITLE = "Media information"


class MediaInfoDialog(QDialog):
    """Shows :func:`build_report` as a two-column tree; Copy puts it on the clipboard.

    It opens without taking the keyboard from the main window, so the
    player's keys keep working while it is visible. ``I`` and ``Esc`` close it.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._sections: list[Section] = []

        self._tree = QTreeWidget()
        self._tree.setColumnCount(2)
        self._tree.setHeaderHidden(True)
        self._tree.setRootIsDecorated(False)
        self._tree.setItemsExpandable(False)
        self._tree.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        self._tree.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._tree.header().setStretchLastSection(True)
        # Long values (folders) lose their middle; the whole value is in the tooltip.
        self._tree.setWordWrap(False)
        self._tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)

        self._copy_button = QPushButton("&Copy")
        self._copy_button.setToolTip("Copy the information as text")
        self._copy_button.clicked.connect(self.copy)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.addButton(self._copy_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.close)
        for button in buttons.buttons():
            # Space must not press a button by accident.
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        layout = QVBoxLayout(self)
        layout.addWidget(self._tree)
        layout.addWidget(buttons)
        QShortcut(QKeySequence("I"), self, self.close)
        self.resize(560, 600)
        self.show_info(None)

    @property
    def sections(self) -> list[Section]:
        return list(self._sections)

    @property
    def tree(self) -> QTreeWidget:
        return self._tree

    def text(self) -> str:
        """The information as plain text."""
        if not self._sections:
            return NO_FILE_TEXT + "\n"
        return report_text(self._sections)

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text())

    def show_info(self, info: MediaInfo | None) -> None:
        self._sections = build_report(info) if info is not None else []
        name = info.path.name if info is not None and info.path is not None else ""
        self.setWindowTitle(f"{TITLE} – {name}" if name else TITLE)
        self._copy_button.setEnabled(info is not None)
        self._fill()

    def _fill(self) -> None:
        tree = self._tree
        tree.clear()
        if not self._sections:
            tree.addTopLevelItem(QTreeWidgetItem([NO_FILE_TEXT]))
            tree.topLevelItem(0).setFirstColumnSpanned(True)
            return
        bold = QFont(tree.font())
        bold.setBold(True)
        warning = self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning)
        for section in self._sections:
            heading = QTreeWidgetItem([section.title])
            heading.setFont(0, bold)
            tree.addTopLevelItem(heading)
            heading.setFirstColumnSpanned(True)
            if section.note:
                note = QTreeWidgetItem([section.note])
                note.setIcon(0, warning)
                note.setFont(0, bold)
                heading.addChild(note)
                note.setFirstColumnSpanned(True)
            for label, value in section.rows:
                row = QTreeWidgetItem([label, value])
                row.setToolTip(1, value)
                heading.addChild(row)
        tree.expandAll()
