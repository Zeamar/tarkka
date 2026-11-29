# SPDX-License-Identifier: GPL-3.0-or-later
"""The built-in A–B loop feature, with a fake player."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.loop import LoopFeature
from tarkka.features.loop.feature import LOOP_POINT_COLOUR
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer

SOURCE = "loop:"


@pytest.fixture
def setup(qtbot, tmp_path: Path) -> tuple[MainWindow, FakePlayer, LoopFeature]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    feature = LoopFeature()
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(win)
    win.show()
    film = tmp_path / "film.mkv"
    film.write_bytes(b"x")
    win.open_path(film)
    player.finish_loading(film, duration=100.0)
    return win, player, feature


def message(win: MainWindow) -> str:
    return win.video_area.message_label.text()


def test_l_sets_a_then_b_then_clears(setup) -> None:
    win, player, _feature = setup
    loop_action = next(a for a in win.menu("Playback").actions() if a.shortcut().toString() == "L")
    slider = win.controls.seek_slider

    player.report_position(10.0)
    loop_action.trigger()
    assert player.ab_loop == (10.0, None)
    assert message(win) == "Loop start (A): 00:10.000"
    assert slider.markers(SOURCE) == [10.0]
    assert slider.marker_colour(SOURCE) == LOOP_POINT_COLOUR
    assert slider.range(SOURCE) is None

    player.report_position(15.5)
    player.seeks.clear()
    loop_action.trigger()
    assert player.ab_loop == (10.0, 15.5)
    assert message(win) == "Loop 00:10.000 – 00:15.500"
    # The loop starts at once: back to A, exactly.
    assert player.seeks == [(10.0, True)]
    assert player.position == 10.0
    assert slider.range(SOURCE) == (10.0, 15.5)
    assert slider.markers(SOURCE) == [10.0, 15.5]

    loop_action.trigger()
    assert player.ab_loop == (None, None)
    assert message(win) == "Loop cleared"
    assert slider.range(SOURCE) is None
    assert slider.markers(SOURCE) == []


def test_end_before_start_swaps(setup) -> None:
    _win, player, feature = setup
    player.report_position(20.0)
    feature.cycle()
    player.report_position(12.0)
    player.seeks.clear()
    feature.cycle()
    assert player.ab_loop == (12.0, 20.0)
    assert player.seeks == []  # already at the start of the loop


def test_end_on_the_start_frame_is_refused(setup) -> None:
    win, player, feature = setup
    player.report_position(20.0)
    feature.set_start()
    feature.set_end()
    assert player.ab_loop == (20.0, None)
    assert "Move away" in message(win)


def test_end_alone_loops_from_the_beginning(setup) -> None:
    _win, player, feature = setup
    player.report_position(8.0)
    feature.set_end()
    assert player.ab_loop == (0.0, 8.0)
    assert player.position == 0.0


def test_new_start_after_the_end_drops_the_end(setup) -> None:
    _win, player, feature = setup
    player.set_ab_loop(5.0, 10.0)
    player.report_position(12.0)
    feature.set_start()
    assert player.ab_loop == (12.0, None)
    player.report_position(7.0)
    feature.set_start()
    feature.set_end()  # at 7.0 again: refused, the loop stays (7.0, None)
    assert player.ab_loop == (7.0, None)


def test_opening_a_file_clears_the_loop(setup, tmp_path: Path) -> None:
    win, player, _feature = setup
    player.set_ab_loop(5.0, 10.0)
    assert win.controls.seek_slider.range(SOURCE) == (5.0, 10.0)
    win.open_path(tmp_path / "film.mkv")
    assert player.ab_loop == (None, None)
    assert win.controls.seek_slider.range(SOURCE) is None


def test_nothing_happens_without_media(qtbot, tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    feature = LoopFeature()
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(win)
    feature.cycle()
    feature.set_end()
    feature.clear()
    assert player.ab_loop == (None, None)
