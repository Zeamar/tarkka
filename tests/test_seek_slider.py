# SPDX-License-Identifier: GPL-3.0-or-later
from PySide6.QtCore import QPoint, Qt

from tarkka.ui.seek_slider import SeekSlider


def make_slider(qtbot, duration: float = 100.0) -> SeekSlider:
    slider = SeekSlider()
    qtbot.addWidget(slider)
    slider.resize(400, 30)
    slider.set_duration(duration)
    slider.show()
    qtbot.waitExposed(slider)
    return slider


def test_click_jumps_to_clicked_point(qtbot) -> None:
    slider = make_slider(qtbot)
    moved: list[int] = []
    slider.sliderMoved.connect(moved.append)

    with qtbot.waitSignal(slider.sliderReleased):
        qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(200, 15))

    # The middle of the bar is roughly the middle of a 100 s video.
    assert 40_000 < slider.value() < 60_000
    assert moved and moved[0] == slider.value()


def test_click_near_start_and_end(qtbot) -> None:
    slider = make_slider(qtbot)
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(1, 15))
    assert slider.value() < 3_000
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(399, 15))
    assert slider.value() > 97_000


def test_position_updates_are_ignored_while_dragging(qtbot) -> None:
    slider = make_slider(qtbot)
    qtbot.mousePress(slider, Qt.MouseButton.LeftButton, pos=QPoint(100, 15))
    dragged_value = slider.value()
    slider.set_position(90.0)
    assert slider.value() == dragged_value
    qtbot.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=QPoint(100, 15))
    slider.set_position(90.0)
    assert slider.value() == 90_000


def test_click_without_media_does_nothing(qtbot) -> None:
    slider = make_slider(qtbot, duration=0.0)
    moved: list[int] = []
    slider.sliderMoved.connect(moved.append)
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(200, 15))
    assert moved == []
    assert not slider.isSliderDown()
