# SPDX-License-Identifier: GPL-3.0-or-later
from PySide6.QtCore import QPoint, Qt

from tarkka.ui.control_bar import SCRUB_SETTLE_MS, ControlBar


def make_bar(qtbot) -> tuple[ControlBar, list[tuple[float, bool]]]:
    bar = ControlBar()
    qtbot.addWidget(bar)
    bar.resize(800, 40)
    bar.set_media_loaded(True)
    bar.set_duration(100.0)
    bar.set_position(10.0)
    bar.show()
    qtbot.waitExposed(bar)
    seeks: list[tuple[float, bool]] = []
    bar.seek_requested.connect(lambda seconds, exact: seeks.append((seconds, exact)))
    return bar, seeks


def slider_point(bar: ControlBar, fraction: float) -> QPoint:
    slider = bar.seek_slider
    return QPoint(round(slider.width() * fraction), slider.height() // 2)


def test_a_click_seeks_exactly_once(qtbot) -> None:
    bar, seeks = make_bar(qtbot)
    slider = bar.seek_slider
    qtbot.mousePress(slider, Qt.MouseButton.LeftButton, pos=slider_point(bar, 0.5))
    assert len(seeks) == 1  # at once, not on release
    qtbot.wait(SCRUB_SETTLE_MS + 100)  # the button is held a while
    qtbot.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=slider_point(bar, 0.5))

    # No second seek on release: playback went on from the clicked point
    # while the button was held, and must not go back there.
    assert len(seeks) == 1
    seconds, exact = seeks[0]
    assert exact and 40 < seconds < 60


def test_dragging_scrubs_by_keyframes_and_ends_exactly(qtbot) -> None:
    bar, seeks = make_bar(qtbot)
    slider = bar.seek_slider
    qtbot.mousePress(slider, Qt.MouseButton.LeftButton, pos=slider_point(bar, 0.3))
    for fraction in (0.4, 0.5, 0.6):
        qtbot.mouseMove(slider, slider_point(bar, fraction))
    qtbot.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=slider_point(bar, 0.6))

    assert seeks[0][1]  # the click itself
    assert [exact for _, exact in seeks[1:-1]] == [False] * (len(seeks) - 2)
    assert seeks[-1] == (slider.value() / 1000, True)


def test_resting_while_dragging_seeks_exactly_and_release_does_not_repeat_it(qtbot) -> None:
    bar, seeks = make_bar(qtbot)
    slider = bar.seek_slider
    qtbot.mousePress(slider, Qt.MouseButton.LeftButton, pos=slider_point(bar, 0.3))
    qtbot.mouseMove(slider, slider_point(bar, 0.6))
    qtbot.waitUntil(lambda: seeks[-1][1], timeout=SCRUB_SETTLE_MS * 5)
    count = len(seeks)
    qtbot.wait(100)
    qtbot.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=slider_point(bar, 0.6))

    assert seeks[-1] == (slider.value() / 1000, True)
    assert len(seeks) == count


def test_pressing_on_the_current_position_does_not_seek(qtbot) -> None:
    bar, seeks = make_bar(qtbot)
    slider = bar.seek_slider
    point = slider_point(bar, 0.5)
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=point)
    seeks.clear()
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=point)
    assert seeks == []
