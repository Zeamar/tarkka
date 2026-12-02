# SPDX-License-Identifier: GPL-3.0-or-later
"""A click on the video plays or pauses; dragging pans, a double-click toggles fullscreen."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.picture import PictureFeature
from tarkka.ui.main_window import KEY_CLICK_TO_PAUSE, MainWindow
from tests.fakes import FakePlayer

TIMEOUT_MS = 5000
CENTRE = QPointF(200, 150)


@pytest.fixture
def settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def make_window(qtbot, settings: QSettings) -> tuple[MainWindow, FakePlayer]:
    player = FakePlayer()
    window = MainWindow(
        player,
        settings=settings,
        subtitles=SubtitleStore(player, tools=None),
        features=[PictureFeature()],
    )
    qtbot.addWidget(window)
    window.resize(900, 600)
    window.show()
    qtbot.waitExposed(window)
    return window, player


@pytest.fixture
def setup(qtbot, settings):
    window, player = make_window(qtbot, settings)
    player.finish_loading(Path("/videos/film.mkv"), video_size=(1280, 720))
    yield window, player
    window.close()


def video(window: MainWindow) -> QWidget:
    return window.video_area.video_widget


def mouse(
    widget: QWidget,
    kind: QEvent.Type,
    position: QPointF = CENTRE,
    button: Qt.MouseButton = Qt.MouseButton.LeftButton,
) -> None:
    buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    if kind == QEvent.Type.MouseMove:
        button = Qt.MouseButton.NoButton
    event = QMouseEvent(
        kind, position, widget.mapToGlobal(position), button, buttons,
        Qt.KeyboardModifier.NoModifier,
    )  # fmt: skip
    QApplication.sendEvent(widget, event)


def click(widget: QWidget, button: Qt.MouseButton = Qt.MouseButton.LeftButton) -> None:
    mouse(widget, QEvent.Type.MouseButtonPress, button=button)
    mouse(widget, QEvent.Type.MouseButtonRelease, button=button)


def drag(widget: QWidget, offset: QPointF) -> None:
    mouse(widget, QEvent.Type.MouseButtonPress)
    mouse(widget, QEvent.Type.MouseMove, CENTRE + offset / 2)
    mouse(widget, QEvent.Type.MouseMove, CENTRE + offset)
    mouse(widget, QEvent.Type.MouseButtonRelease, CENTRE + offset)


def zoom_in(widget: QWidget) -> None:
    event = QWheelEvent(
        CENTRE, widget.mapToGlobal(CENTRE), QPointF().toPoint(), QPointF(0, 480).toPoint(),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
        False,
    )  # fmt: skip
    QApplication.sendEvent(widget, event)


def test_a_click_plays_and_pauses(setup) -> None:
    window, player = setup
    assert player.paused
    click(video(window))
    assert not player.paused
    click(video(window))
    assert player.paused


def test_a_little_movement_is_still_a_click(setup) -> None:
    window, player = setup
    widget = video(window)
    nudge = QApplication.startDragDistance() - 1
    mouse(widget, QEvent.Type.MouseButtonPress)
    mouse(widget, QEvent.Type.MouseMove, CENTRE + QPointF(nudge, 0))
    mouse(widget, QEvent.Type.MouseButtonRelease, CENTRE + QPointF(nudge, 0))
    assert not player.paused


def test_dragging_pans_and_does_not_play(setup) -> None:
    window, player = setup
    widget = video(window)
    zoom_in(widget)
    before = player.video_view
    assert before.scale is not None
    drag(widget, QPointF(60, 0))
    assert player.video_view != before
    assert player.paused
    # Also while playing: panning does not pause.
    player.play()
    drag(widget, QPointF(-60, 0))
    assert not player.paused


@pytest.mark.parametrize("second_press", [False, True], ids=["dblclick", "press-dblclick"])
def test_a_double_click_toggles_fullscreen_only(setup, qtbot, second_press: bool) -> None:
    """Qt may send the second press before the double-click event, or not at all."""
    window, player = setup
    widget = video(window)
    for paused in (True, False):
        if not paused:
            player.play()
        click(widget)
        if second_press:
            mouse(widget, QEvent.Type.MouseButtonPress)
        mouse(widget, QEvent.Type.MouseButtonDblClick)
        mouse(widget, QEvent.Type.MouseButtonRelease)
        assert player.paused is paused
        qtbot.waitUntil(window.isFullScreen, timeout=TIMEOUT_MS)
        window.exit_fullscreen()
        qtbot.waitUntil(lambda: not window.isFullScreen(), timeout=TIMEOUT_MS)


def test_qtbot_double_click(setup, qtbot) -> None:
    window, player = setup
    qtbot.mouseDClick(video(window), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(window.isFullScreen, timeout=TIMEOUT_MS)
    assert player.paused
    window.exit_fullscreen()


def test_other_buttons_do_not_play(setup) -> None:
    window, player = setup
    click(video(window), Qt.MouseButton.RightButton)
    click(video(window), Qt.MouseButton.MiddleButton)
    assert player.paused


def test_without_a_file_a_click_does_nothing(qtbot, settings) -> None:
    window, player = make_window(qtbot, settings)
    try:
        click(video(window))
        assert player.paused
    finally:
        window.close()


def test_the_setting_turns_it_off_and_is_remembered(qtbot, settings) -> None:
    window, player = make_window(qtbot, settings)
    player.finish_loading(Path("/videos/film.mkv"), video_size=(1280, 720))
    action = window._click_to_pause_action
    assert action.isChecked()
    action.trigger()
    click(video(window))
    assert player.paused
    window.close()
    assert settings.value(KEY_CLICK_TO_PAUSE, type=bool) is False

    window, player = make_window(qtbot, settings)
    try:
        assert not window._click_to_pause_action.isChecked()
    finally:
        window.close()
