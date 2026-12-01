# SPDX-License-Identifier: GPL-3.0-or-later
"""The built-in screenshot feature, with a fake player."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QFileDialog

from tarkka.core.picture import ScreenshotKind
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.screenshot import ScreenshotFeature
from tarkka.features.screenshot.feature import (
    default_folder,
    file_time,
    screenshot_name,
    unique_path,
)
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer


@pytest.fixture
def setup(qtbot, tmp_path: Path) -> tuple[MainWindow, FakePlayer, ScreenshotFeature]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    feature = ScreenshotFeature()
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(win)
    win.show()
    feature.set_folder(tmp_path / "shots")
    film = tmp_path / "holiday.mkv"
    film.write_bytes(b"x")
    win.open_path(film)
    player.finish_loading(film, duration=4000.0)
    return win, player, feature


def message(win: MainWindow) -> str:
    return win.video_area.message_label.text()


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "00-00-00.000"),
        (754.567, "00-12-34.567"),
        (1.04, "00-00-01.040"),
        (3723.5, "01-02-03.500"),
    ],
)
def test_file_time(seconds: float, text: str) -> None:
    assert file_time(seconds) == text


def test_names() -> None:
    video = Path("/videos/holiday.mkv")
    assert screenshot_name(video, 754.567, ScreenshotKind.VIEW) == "holiday_00-12-34.567.png"
    assert screenshot_name(video, 1, ScreenshotKind.FRAME) == "holiday_00-00-01.000_frame.png"
    assert screenshot_name(None, 1, ScreenshotKind.VIEW) == "screenshot_00-00-01.000.png"


def test_unique_path(tmp_path: Path) -> None:
    (tmp_path / "a.png").write_bytes(b"")
    assert unique_path(tmp_path, "b.png", set()) == tmp_path / "b.png"
    assert unique_path(tmp_path, "a.png", set()) == tmp_path / "a-2.png"
    assert unique_path(tmp_path, "a.png", {tmp_path / "a-2.png"}) == tmp_path / "a-3.png"


def test_default_folder() -> None:
    assert default_folder().name == "Tarkka"


def test_shortcuts_and_saving(setup, tmp_path: Path) -> None:
    win, player, _feature = setup
    actions = {a.shortcut().toString(): a for a in win.menu("Picture").actions()}
    player.report_position(754.567)
    actions["Ctrl+S"].trigger()
    actions["Ctrl+Shift+S"].trigger()
    folder = tmp_path / "shots"
    assert player.screenshots == [
        (folder / "holiday_00-12-34.567.png", ScreenshotKind.VIEW),
        (folder / "holiday_00-12-34.567_frame.png", ScreenshotKind.FRAME),
    ]
    assert (folder / "holiday_00-12-34.567.png").is_file()
    assert message(win) == "Screenshot saved: holiday_00-12-34.567_frame.png"


def test_same_moment_twice_gets_a_new_name(setup, tmp_path: Path) -> None:
    _win, player, feature = setup
    player.report_position(10.0)
    first = feature.take(ScreenshotKind.VIEW)
    second = feature.take(ScreenshotKind.VIEW)
    assert first == tmp_path / "shots" / "holiday_00-00-10.000.png"
    assert second == tmp_path / "shots" / "holiday_00-00-10.000-2.png"


def test_pending_names_are_not_reused(setup, tmp_path: Path) -> None:
    _win, player, feature = setup
    player.screenshot_saved.disconnect()  # as if the first file were still being written
    player.save_screenshot = lambda path, kind: player.screenshots.append((path, kind))
    player.report_position(10.0)
    feature.take(ScreenshotKind.VIEW)
    feature.take(ScreenshotKind.VIEW)
    names = [path.name for path, _kind in player.screenshots]
    assert names == ["holiday_00-00-10.000.png", "holiday_00-00-10.000-2.png"]


def test_failure_is_reported(setup) -> None:
    win, player, feature = setup
    player.screenshot_error = "the disk is full"
    feature.take(ScreenshotKind.FRAME)
    assert message(win) == "Screenshot failed: the disk is full"


def test_without_media(qtbot, tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    feature = ScreenshotFeature()
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(win)
    assert feature.take(ScreenshotKind.VIEW) is None
    assert player.screenshots == []
    assert message(win) == "Open a video first"


def test_folder_setting_and_dialog(setup, tmp_path: Path) -> None:
    _win, _player, feature = setup
    assert feature.folder == tmp_path / "shots"
    dialog = feature.create_folder_dialog()
    assert dialog.fileMode() == QFileDialog.FileMode.Directory
    assert dialog.testOption(QFileDialog.Option.DontUseNativeDialog)
    assert Path(dialog.directory().absolutePath()) == tmp_path  # "shots" does not exist yet
    dialog.deleteLater()
    feature.set_folder(tmp_path / "elsewhere")
    assert feature.folder == tmp_path / "elsewhere"


def test_open_folder_creates_it(setup, tmp_path: Path, monkeypatch) -> None:
    _win, _player, feature = setup
    opened = []
    monkeypatch.setattr(
        "tarkka.features.screenshot.feature.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()),
    )
    feature.open_folder()
    assert (tmp_path / "shots").is_dir()
    assert [Path(path) for path in opened] == [tmp_path / "shots"]
