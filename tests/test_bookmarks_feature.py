# SPDX-License-Identifier: GPL-3.0-or-later
"""The built-in bookmarks feature, with a fake player."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QToolButton

from tarkka.core.bookmarks import read_bookmark_file, sidecar_path
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.bookmarks import BookmarksFeature
from tarkka.features.bookmarks.feature import BOOKMARK_COLOUR
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer

TIMEOUT_MS = 5000
SOURCE = "bookmarks:"


class Setup:
    def __init__(self, qtbot, tmp_path: Path) -> None:
        self.qtbot = qtbot
        self.tmp_path = tmp_path
        self.video = tmp_path / "videos" / "holiday.mkv"
        self.video.parent.mkdir(exist_ok=True)
        if not self.video.exists():
            self.video.write_bytes(b"video" * 1000)
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        self.player = FakePlayer()
        self.feature = BookmarksFeature(data_dir=tmp_path / "data")
        self.window = MainWindow(
            self.player,
            settings=settings,
            subtitles=SubtitleStore(self.player, tools=None),
            features=[self.feature],
        )
        qtbot.addWidget(self.window)
        self.window.show()
        self.window.open_path(self.video)
        self.player.finish_loading(self.video, duration=600.0)
        assert self.feature.store is not None
        qtbot.waitUntil(lambda: self.feature.store.loaded, timeout=TIMEOUT_MS)

    def action(self, shortcut: str):
        return next(
            a
            for a in self.window.menu("Bookmarks").actions()
            if a.shortcut().toString() == shortcut
        )

    @property
    def message(self) -> str:
        return self.window.video_area.message_label.text()

    def saved_notes(self) -> list[tuple[float, str]]:
        path = sidecar_path(self.video)
        if not path.exists():
            return []
        return [(mark.time, mark.note) for mark in read_bookmark_file(path).bookmarks]


@pytest.fixture
def setup(qtbot, tmp_path: Path) -> Setup:
    instance = Setup(qtbot, tmp_path)
    yield instance
    instance.window.close()


def test_b_bookmarks_the_current_frame(setup: Setup) -> None:
    setup.player.report_position(83.456)
    setup.action("B").trigger()
    assert setup.message == "Bookmark added at 01:23.456"
    slider = setup.window.controls.seek_slider
    assert slider.markers(SOURCE) == [83.456]
    assert slider.marker_colour(SOURCE) == BOOKMARK_COLOUR
    assert slider.labels_near(slider.x_for_value(83_456)) == ["Bookmark"]
    panel = setup.feature.panel
    assert panel is not None and [mark.time for mark in panel.bookmarks] == [83.456]
    assert panel.selected().time == 83.456
    setup.qtbot.waitUntil(lambda: setup.saved_notes() == [(83.456, "")], timeout=TIMEOUT_MS)

    setup.action("B").trigger()  # the same frame again
    assert setup.message == "Already bookmarked: 01:23.456"
    assert len(panel.bookmarks) == 1


def test_shift_b_asks_for_a_note(setup: Setup, monkeypatch) -> None:
    asked = []

    def answer(title: str, label: str, text: str) -> str:
        asked.append(label)
        return "Car enters\nfrom the left"

    monkeypatch.setattr(setup.feature, "ask_note", answer)
    setup.player.report_position(10.0)
    setup.action("Shift+B").trigger()
    assert asked == ["Note for 00:10.000:"]
    slider = setup.window.controls.seek_slider
    assert slider.labels_near(slider.x_for_value(10_000)) == ["Car enters"]
    setup.qtbot.waitUntil(
        lambda: setup.saved_notes() == [(10.0, "Car enters\nfrom the left")], timeout=TIMEOUT_MS
    )


def test_cancelled_note_adds_nothing(setup: Setup, monkeypatch) -> None:
    monkeypatch.setattr(setup.feature, "ask_note", lambda *_args: None)
    setup.action("Shift+B").trigger()
    assert setup.feature.store.bookmarks == []


def test_edit_and_delete(setup: Setup, monkeypatch) -> None:
    store, panel = setup.feature.store, setup.feature.panel
    mark = store.add(5.0)
    monkeypatch.setattr(setup.feature, "ask_note", lambda *_args: "a note")
    panel.edit_requested.emit(mark)
    assert store.bookmarks[0].note == "a note"

    monkeypatch.setattr(setup.feature, "confirm", lambda _question: False)
    panel.delete_requested.emit(store.bookmarks[0])
    assert len(store.bookmarks) == 1  # a note is not deleted without asking
    monkeypatch.setattr(setup.feature, "confirm", lambda _question: True)
    panel.delete_requested.emit(store.bookmarks[0])
    assert store.bookmarks == []
    assert setup.message == "Bookmark at 00:05.000 deleted"
    setup.qtbot.waitUntil(lambda: not sidecar_path(setup.video).exists(), timeout=TIMEOUT_MS)


def test_jumps_are_exact(setup: Setup) -> None:
    store, panel = setup.feature.store, setup.feature.panel
    for time in (10.0, 20.0, 30.0):
        store.add(time)
    setup.player.report_position(15.0)
    setup.player.seeks.clear()
    setup.action("PgDown").trigger()
    assert setup.player.seeks == [(20.0, True)]  # no pre-roll
    setup.action("PgDown").trigger()
    setup.action("PgDown").trigger()
    assert setup.message == "No later bookmark"
    setup.action("PgUp").trigger()
    assert setup.player.position == 20.0
    assert panel.selected().time == 20.0

    item = panel._list.topLevelItem(0)
    panel._list.itemClicked.emit(item, 0)
    assert setup.player.seeks[-1] == (10.0, True)


def test_bookmarks_come_back(setup: Setup, qtbot, tmp_path: Path) -> None:
    setup.player.report_position(42.0)
    setup.action("B").trigger()
    qtbot.waitUntil(lambda: setup.saved_notes() == [(42.0, "")], timeout=TIMEOUT_MS)
    setup.window.close()
    again = Setup(qtbot, tmp_path)
    try:
        assert [mark.time for mark in again.feature.store.bookmarks] == [42.0]
        assert again.window.controls.seek_slider.markers(SOURCE) == [42.0]
        assert "holiday.mkv.tarkka.json" in again.feature.store.status
    finally:
        again.window.close()


def test_export(setup: Setup, monkeypatch, tmp_path: Path) -> None:
    store = setup.feature.store
    store.add(83.456, "Car enters")
    target = tmp_path / "out.txt"
    suggestions = []
    monkeypatch.setattr(
        setup.feature,
        "ask_export_path",
        lambda suggestion: suggestions.append(suggestion) or target,
    )
    with setup.qtbot.waitSignal(store.exported, timeout=TIMEOUT_MS):
        setup.feature.export()
    assert suggestions == [setup.video.parent / "holiday bookmarks.txt"]
    assert target.read_text(encoding="utf-8") == (
        "Bookmarks: holiday.mkv\n\n01:23.456  Car enters\n"
    )
    assert setup.message == "Bookmarks exported to out.txt"


def test_without_media(qtbot, tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    feature = BookmarksFeature(data_dir=tmp_path / "data")
    window = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(window)
    assert feature.add() is None
    assert window.video_area.message_label.text() == "Open a video first"
    feature.go_next()
    feature.export()
    window.close()


def test_panel_takes_no_keyboard_focus(setup: Setup) -> None:
    panel = setup.feature.panel
    assert panel._list.focusPolicy() == Qt.FocusPolicy.NoFocus
    for button in panel.findChildren(QToolButton):
        assert button.focusPolicy() == Qt.FocusPolicy.NoFocus
