# SPDX-License-Identifier: GPL-3.0-or-later
"""Frame stepping, speed, the precise time display and on-screen messages (fake player)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QAction

from tarkka.core.subtitles.store import SubtitleStore
from tarkka.ui.control_bar import PLAIN_TIME_DELAY_MS, ControlBar
from tarkka.ui.main_window import MainWindow
from tests.fakes import FRAME_SECONDS, FakePlayer

TIMEOUT_MS = 5000


@pytest.fixture
def window(qtbot, tmp_path: Path) -> tuple[MainWindow, FakePlayer]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    win = MainWindow(player, settings=settings, subtitles=SubtitleStore(player, tools=None))
    qtbot.addWidget(win)
    win.resize(900, 600)
    win.show()
    qtbot.waitExposed(win)
    film = tmp_path / "film.mkv"
    film.write_bytes(b"x")
    win.open_path(film)
    player.finish_loading(film, duration=100.0)
    return win, player


def action(win: MainWindow, menu: str, text: str) -> QAction:
    return next(a for a in win.menu(menu).actions() if a.text().replace("&", "") == text)


def test_frame_step_actions(window) -> None:
    win, player = window
    player.report_position(10.0)
    next_frame = action(win, "Playback", "Next frame")
    previous_frame = action(win, "Playback", "Previous frame")
    assert next_frame.shortcut().toString() == "."
    assert previous_frame.shortcut().toString() == ","
    next_frame.trigger()
    next_frame.trigger()
    previous_frame.trigger()
    assert player.frame_steps == [True, True, False]
    assert player.position == pytest.approx(10.0 + FRAME_SECONDS)
    assert player.paused


def test_speed_actions_step_through_the_ladder(window) -> None:
    win, player = window
    faster = action(win, "Playback", "Faster")
    slower = action(win, "Playback", "Slower")
    normal = action(win, "Playback", "Normal speed")
    assert [s.toString() for s in normal.shortcuts()] == ["Z", "Backspace"]
    faster.trigger()
    faster.trigger()
    assert player.speed == 1.5
    normal.trigger()
    slower.trigger()
    slower.trigger()
    slower.trigger()
    assert player.speed == 0.25
    message = win.video_area.message_label
    assert message.isVisible()
    assert message.text() == "Speed 0.25×"


def test_speed_button_follows_and_requests(window) -> None:
    win, player = window
    button = win.controls.speed_button
    assert button.text() == "1×"
    assert not button.font().bold()
    player.set_speed(0.5)
    assert button.text() == "0.5×"
    assert button.font().bold()  # stands out while not normal
    checked = [a.text() for a in button.menu().actions() if a.isChecked()]
    assert checked == ["0.5×"]
    choice = next(a for a in button.menu().actions() if a.text() == "2×")
    choice.trigger()
    assert player.speed == 2.0


def test_opening_a_file_returns_to_normal_speed(window, tmp_path: Path) -> None:
    win, player = window
    player.set_speed(0.25)
    other = tmp_path / "other.mkv"
    other.write_bytes(b"x")
    win.open_path(other)
    assert player.speed == 1.0


def test_message_disappears(qtbot, window) -> None:
    win, _player = window
    win.video_area.show_message("Hello", timeout_ms=50)
    label = win.video_area.message_label
    assert label.isVisible()
    assert label.x() < 30 and label.y() < 30  # top left
    qtbot.waitUntil(lambda: not label.isVisible(), timeout=TIMEOUT_MS)


def test_position_shows_milliseconds_while_paused(qtbot) -> None:
    bar = ControlBar()
    qtbot.addWidget(bar)
    bar.set_media_loaded(True)
    bar.set_duration(100.0)
    bar.set_paused(True)
    bar.set_position(83.04)
    assert bar.position_text == "01:23.040"
    width = bar._position_label.width()
    bar.set_paused(False)
    assert bar.position_text == "01:23.040"  # not at once: a frame step plays briefly
    qtbot.wait(PLAIN_TIME_DELAY_MS + 100)
    assert bar.position_text == "01:23"
    assert bar._position_label.width() == width
    bar.set_paused(True)
    assert bar.position_text == "01:23.040"


def test_short_play_keeps_milliseconds(qtbot) -> None:
    bar = ControlBar()
    qtbot.addWidget(bar)
    bar.set_media_loaded(True)
    bar.set_duration(100.0)
    bar.set_position(1.0)
    bar.set_paused(False)
    bar.set_paused(True)
    qtbot.wait(PLAIN_TIME_DELAY_MS + 100)
    assert bar.position_text == "00:01.000"
