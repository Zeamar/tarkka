# SPDX-License-Identifier: GPL-3.0-or-later
"""Help → Keyboard shortcuts: the program's shortcuts, read from its actions."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QFont, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QMenu,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

TITLE = "Keyboard shortcuts"
#: Heading for window actions that are in no menu (such as Esc, leave fullscreen).
OTHER_GROUP = "Other"
#: Between the shortcuts of one action. Not ", ": Qt writes a key sequence of
#: several presses (Ctrl+K, Ctrl+C) that way.
KEY_SEPARATOR = " or "


@dataclass(frozen=True)
class Shortcut:
    """One action and all of its keys, as the user sees them."""

    text: str
    keys: tuple[str, ...]

    @property
    def keys_text(self) -> str:
        return KEY_SEPARATOR.join(self.keys)


@dataclass(frozen=True)
class ShortcutGroup:
    """The shortcuts of one menu, in menu order."""

    title: str
    shortcuts: tuple[Shortcut, ...]


def plain_text(text: str) -> str:
    """An action's text without ``&`` mnemonics, a closing ellipsis or a tab-separated key."""
    text = text.split("\t", 1)[0]
    text = re.sub(r"&(.)", r"\1", text, flags=re.DOTALL)  # "&&" is a literal "&"
    return text.removesuffix("…").removesuffix("...").strip()


def key_texts(action: QAction) -> tuple[str, ...]:
    """Every shortcut of ``action`` in the platform's native format."""
    return tuple(
        key.toString(QKeySequence.SequenceFormat.NativeText)
        for key in action.shortcuts()
        if not key.isEmpty()
    )


def _menu_shortcuts(menu: QMenu, prefix: str, seen: set[QAction]) -> list[Shortcut]:
    shortcuts: list[Shortcut] = []
    for action in menu.actions():
        seen.add(action)
        if action.isSeparator() or not action.isVisible():
            continue
        submenu = action.menu()
        if isinstance(submenu, QMenu):
            name = f"{prefix}{plain_text(submenu.title())} → "
            shortcuts += _menu_shortcuts(submenu, name, seen)
            continue
        keys = key_texts(action)
        if keys:
            shortcuts.append(Shortcut(prefix + plain_text(action.text()), keys))
    return shortcuts


def shortcut_groups(
    menus: Iterable[QMenu], other_actions: Iterable[QAction] = ()
) -> list[ShortcutGroup]:
    """The shortcuts of ``menus`` grouped by menu, then those of ``other_actions``.

    Actions without a shortcut, separators, hidden actions and menus without
    any shortcut are left out. ``other_actions`` (the window's own actions,
    say) that are also in one of the menus are listed only there; the rest
    form a last group, :data:`OTHER_GROUP`. Submenus are listed in their
    menu's group as "Submenu → Action".
    """
    groups: list[ShortcutGroup] = []
    seen: set[QAction] = set()
    for menu in menus:
        shortcuts = _menu_shortcuts(menu, "", seen)
        if shortcuts:
            groups.append(ShortcutGroup(plain_text(menu.title()), tuple(shortcuts)))
    others = [
        Shortcut(plain_text(action.text()), keys)
        for action in other_actions
        if action not in seen and action.isVisible() and (keys := key_texts(action))
    ]
    if others:
        groups.append(ShortcutGroup(OTHER_GROUP, tuple(others)))
    return groups


class ShortcutsWindow(QDialog):
    """Shows :class:`ShortcutGroup` lists: one heading per menu, an action and its keys per row.

    Like the media information window, it opens without taking the keyboard
    from the main window, so a key can be tried while the list is open.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._groups: list[ShortcutGroup] = []

        self._tree = QTreeWidget()
        self._tree.setColumnCount(2)
        self._tree.setHeaderHidden(True)
        self._tree.setRootIsDecorated(False)
        self._tree.setItemsExpandable(False)
        self._tree.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        self._tree.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._tree.header().setStretchLastSection(True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        for button in buttons.buttons():
            # Space must not press a button by accident.
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        layout = QVBoxLayout(self)
        layout.addWidget(self._tree)
        layout.addWidget(buttons)
        self.resize(480, 720)

    @property
    def groups(self) -> list[ShortcutGroup]:
        return list(self._groups)

    @property
    def tree(self) -> QTreeWidget:
        return self._tree

    def show_groups(self, groups: Iterable[ShortcutGroup]) -> None:
        self._groups = list(groups)
        tree = self._tree
        tree.clear()
        bold = QFont(tree.font())
        bold.setBold(True)
        for group in self._groups:
            heading = QTreeWidgetItem([group.title])
            heading.setFont(0, bold)
            tree.addTopLevelItem(heading)
            heading.setFirstColumnSpanned(True)
            for shortcut in group.shortcuts:
                heading.addChild(QTreeWidgetItem([shortcut.text, shortcut.keys_text]))
        tree.expandAll()
