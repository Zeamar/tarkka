# SPDX-License-Identifier: GPL-3.0-or-later
"""Help → Keyboard shortcuts: the list is read from the window's actions (with a fake player)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication, QMenu

from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features import builtin_features
from tarkka.features.api import Feature, FeatureContext
from tarkka.ui.main_window import MainWindow
from tarkka.ui.shortcuts_window import (
    OTHER_GROUP,
    Shortcut,
    ShortcutGroup,
    ShortcutsWindow,
    plain_text,
    shortcut_groups,
)
from tests.fakes import FakePlayer

TIMEOUT_MS = 5000


def native(*keys: str) -> str:
    """How the window writes these keys of one action, on this platform."""
    return " or ".join(
        QKeySequence(key).toString(QKeySequence.SequenceFormat.NativeText) for key in keys
    )


class MeasureFeature(Feature):
    """A plugin with menus of its own: an action with two keys, and a menu without keys."""

    id = "measure"
    title = "Measure"

    def activate(self, context: FeatureContext) -> None:
        context.add_action(
            "&Measure distance…", lambda: None, menu="Tools", shortcuts=["Ctrl+Shift+M", "F9"]
        )
        context.add_action("Measuring &units…", lambda: None, menu="Units")


@pytest.fixture
def window(qtbot, tmp_path: Path) -> Iterator[MainWindow]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    win = MainWindow(
        player,
        settings=settings,
        subtitles=SubtitleStore(player, tools=None),
        features=[*builtin_features(), MeasureFeature()],
    )
    qtbot.addWidget(win)
    win.resize(900, 600)
    win.show()
    qtbot.waitExposed(win)
    yield win
    win.close()


def open_shortcuts(window: MainWindow) -> ShortcutsWindow:
    """Choose Help → Keyboard shortcuts and return the window it shows."""
    (action,) = [a for a in window.menu("Help").actions() if a.text() == "&Keyboard shortcuts"]
    action.trigger()
    (shown,) = window.findChildren(ShortcutsWindow)
    assert shown.isVisible()
    return shown


def listed(shown: ShortcutsWindow) -> dict[str, dict[str, str]]:
    """What the window shows, read from its tree: {heading: {action: keys}}."""
    tree = shown.tree
    result: dict[str, dict[str, str]] = {}
    for index in range(tree.topLevelItemCount()):
        heading = tree.topLevelItem(index)
        rows = [heading.child(row) for row in range(heading.childCount())]
        result[heading.text(0)] = {row.text(0): row.text(1) for row in rows}
    return result


def test_lists_the_menus_and_the_actions_of_features(window: MainWindow) -> None:
    shown = listed(open_shortcuts(window))
    menu_titles = [plain_text(action.text()) for action in window.menuBar().actions()]
    # Grouped like the menus, in menu bar order; menus without keys (Units) are left out.
    assert list(shown) == [title for title in menu_titles if title in shown] + [OTHER_GROUP]
    assert "Units" in menu_titles and "Units" not in shown
    assert list(shown)[:5] == ["File", "Playback", "Audio", "Subtitles", "View"]

    # Built-in menus. Close is listed although it is disabled without a file.
    assert shown["File"]["Close"] == native("Ctrl+W")
    assert shown["File"]["Quit"] == native("Ctrl+Q")  # on every platform
    assert shown["Help"] == {"Keyboard shortcuts": native("F1")}
    assert shown["Playback"]["Play / Pause"] == native("Space")
    assert shown["Audio"]["Mute"] == native("M")
    # Actions that features add to the built-in menus and to menus of their own,
    # with the & mnemonics and the closing ellipsis left out.
    assert shown["Subtitles"]["Find in subtitles"] == native("Ctrl+F")
    assert shown["Playback"]["A–B loop: set A, set B, clear"] == native("L")
    assert shown["View"]["Media information"] == native("I")
    assert shown["Bookmarks"]["Add bookmark with note"] == native("Shift+B")
    assert shown["Tools"] == {"Measure distance": native("Ctrl+Shift+M", "F9")}
    # The panels' actions (MainWindow.panel_action()).
    assert [window.panel_action(dock).text() for dock in window.panels] == [
        "Transcript panel",
        "Words panel",
        "Picture panel",
        "Bookmarks panel",
        "Audio panel",
    ]
    assert shown["View"]["Transcript panel"] == native("T")
    assert shown["View"]["Picture panel"] == native("P")
    assert shown["View"]["Bookmarks panel"] == native("Ctrl+B")
    assert shown["View"]["Audio panel"] == native("A")
    # Keys of the window that are in no menu.
    assert shown[OTHER_GROUP] == {"Leave fullscreen": native("Esc")}

    texts = [text for rows in shown.values() for text in rows]
    assert not [text for text in texts if "&" in text or text.endswith("…")]
    assert len(texts) == len(set(texts))  # an action in a menu and the window is listed once


def test_every_shortcut_of_an_action_is_shown(window: MainWindow) -> None:
    shown = listed(open_shortcuts(window))
    assert shown["View"]["Fullscreen"] == native("F", "F11")
    assert shown["Playback"]["Normal speed"] == native("Z", "Backspace")
    assert shown["Picture"]["Zoom in"] == native("+", "=")
    # And so for every action with a key, in every menu.
    for menu_action in window.menuBar().actions():
        menu = menu_action.menu()
        assert isinstance(menu, QMenu)
        for action in menu.actions():
            # A standard key that the platform does not define is empty.
            keys = [
                key.toString(QKeySequence.SequenceFormat.NativeText)
                for key in action.shortcuts()
                if not key.isEmpty()
            ]
            if keys:
                group = shown[plain_text(menu.title())]
                assert group[plain_text(action.text())] == " or ".join(keys)


def test_a_new_action_is_listed_without_editing_a_list(window: MainWindow) -> None:
    shown = open_shortcuts(window)
    assert "Picture" in listed(shown) and "Audio" in listed(shown)

    window.add_menu_action("Picture", "&Grid overlay", ["G"], lambda: None, section="grid")
    audio = window.menu("Audio")
    louder = audio.addAction("&Boost")  # straight into a menu, not through the window
    louder.setShortcuts([QKeySequence("Shift+Up"), QKeySequence("Ctrl+Up")])
    helper = QAction("Hidden helper", window)  # a key of the window, in no menu
    helper.setShortcut(QKeySequence("Ctrl+Alt+H"))
    window.addAction(helper)
    frame_log = window.menu("Diagnostics").addAction("Frame &log")  # a new menu
    frame_log.setShortcut(QKeySequence("Ctrl+L"))

    again = open_shortcuts(window)
    assert again is shown  # the open window, filled again
    rows = listed(again)
    assert rows["Picture"]["Grid overlay"] == native("G")
    assert rows["Audio"]["Boost"] == native("Shift+Up", "Ctrl+Up")
    assert rows[OTHER_GROUP]["Hidden helper"] == native("Ctrl+Alt+H")
    assert rows["Diagnostics"] == {"Frame log": native("Ctrl+L")}
    assert list(rows)[-4:] == ["Tools", "Diagnostics", "Help", OTHER_GROUP]


def test_f1_opens_the_list(qtbot, window: MainWindow) -> None:
    assert not window.findChildren(ShortcutsWindow)
    qtbot.keyClick(window.video_area.video_widget, Qt.Key.Key_F1)
    (shown,) = window.findChildren(ShortcutsWindow)
    assert shown.isVisible()


def test_one_window_that_does_not_block(qtbot, window: MainWindow) -> None:
    shown = open_shortcuts(window)
    assert not shown.isModal()
    assert QApplication.activeModalWidget() is None
    assert shown.windowTitle() == "Keyboard shortcuts"
    shown.close()
    assert not shown.isVisible()
    assert open_shortcuts(window) is shown


def test_esc_leaves_fullscreen(qtbot, window: MainWindow) -> None:
    window.enter_fullscreen()
    qtbot.waitUntil(window.isFullScreen, timeout=TIMEOUT_MS)
    qtbot.keyClick(window.video_area.video_widget, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not window.isFullScreen(), timeout=TIMEOUT_MS)
    qtbot.keyClick(window.video_area.video_widget, Qt.Key.Key_Escape)  # only leaves
    assert not window.isFullScreen()


def test_plain_text() -> None:
    assert plain_text("&Open…") == "Open"
    assert plain_text("Fish && &Chips") == "Fish & Chips"
    assert plain_text("E&xport...") == "Export"
    assert plain_text("&Save\tCtrl+S") == "Save"


def test_submenus_hidden_actions_and_separators(qapp) -> None:
    menu = QMenu("&Edit")
    recent = menu.addMenu("&Recent")
    recent.addAction("&Last file").setShortcut(QKeySequence("Ctrl+R"))
    menu.addSeparator()
    hidden = menu.addAction("Hidden")
    hidden.setShortcut(QKeySequence("Ctrl+H"))
    hidden.setVisible(False)  # its key does not work either
    menu.addAction("No key")
    empty = QMenu("Empty")
    empty.addAction("No key either")
    shared = menu.addAction("&Undo")
    shared.setShortcut(QKeySequence("Ctrl+Z"))
    loose = QAction("Loose")
    loose.setShortcut(QKeySequence("Ctrl+J"))

    assert shortcut_groups([menu, empty], [shared, loose, QAction("Keyless")]) == [
        ShortcutGroup(
            "Edit",
            (
                Shortcut("Recent → Last file", (native("Ctrl+R"),)),
                Shortcut("Undo", (native("Ctrl+Z"),)),
            ),
        ),
        ShortcutGroup(OTHER_GROUP, (Shortcut("Loose", (native("Ctrl+J"),)),)),
    ]
