# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QProxyStyle,
    QSlider,
    QStyle,
    QStyleFactory,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)

from tarkka.ui.seek_slider import (
    HANDLE_EDGE,
    HANDLE_RIM,
    HANDLE_RIM_COLOUR,
    MIN_HEIGHT,
    PLAYHEAD_COLOUR,
    SeekSlider,
)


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


def test_whole_height_takes_clicks(qtbot) -> None:
    slider = make_slider(qtbot)
    assert slider.height() >= MIN_HEIGHT
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(100, 1))
    assert 20_000 < slider.value() < 30_000
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(300, slider.height() - 2))
    assert 70_000 < slider.value() < 80_000


def test_hover_time_is_shown_above_and_lets_clicks_through(qtbot) -> None:
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    layout.addStretch(1)
    slider = SeekSlider()
    layout.addWidget(slider)
    window.resize(400, 200)
    slider.set_duration(100.0)
    window.show()
    qtbot.waitExposed(window)

    qtbot.mouseMove(slider, QPoint(200, slider.height() // 2))
    label = slider.hover_label
    assert label is not None and label.isVisible()
    assert label.parentWidget() is window
    assert label.text().startswith("00:")
    assert label.geometry().bottom() < slider.geometry().top()  # above, never over the bar
    assert label.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    slider.setEnabled(False)
    assert not label.isVisible()


class TopAlignedSliderStyle(QProxyStyle):
    """Puts the slider at the top of the widget, as Windows 11's style does."""

    def __init__(self) -> None:
        super().__init__(QStyleFactory.create("Fusion"))
        self.drawn_rects: list[QRect] = []

    def subControlRect(self, control, option, sub_control, widget=None) -> QRect:
        rect = super().subControlRect(control, option, sub_control, widget)
        if control == QStyle.ComplexControl.CC_Slider:
            # Fusion centres the parts on the widget's middle; move them all
            # up together so that they are centred 8 px below the top.
            rect.translate(0, option.rect.top() + 8 - option.rect.center().y())
        return rect

    def drawComplexControl(self, control, option, painter, widget=None) -> None:
        if control == QStyle.ComplexControl.CC_Slider:
            self.drawn_rects.append(QRect(option.rect))
        super().drawComplexControl(control, option, painter, widget)


def test_the_slider_is_centred_in_the_tall_bar_with_any_style(qtbot) -> None:
    """The bar is tall to be easy to hit; the slider is drawn in its middle."""
    style = TopAlignedSliderStyle()
    slider = make_slider(qtbot)
    slider.setStyle(style)
    plain = QSlider(Qt.Orientation.Horizontal)
    plain.setStyle(style)
    plain.resize(400, MIN_HEIGHT)
    option = QStyleOptionSlider()
    plain.initStyleOption(option)
    top_groove = style.subControlRect(
        QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, plain
    )
    assert top_groove.center().y() < MIN_HEIGHT // 2 - 2  # the style really is top-aligned

    _option, groove, handle = slider._geometry()
    middle = slider.rect().center().y()
    assert abs(groove.center().y() - middle) <= 1
    assert abs(handle.center().y() - middle) <= 1
    style.drawn_rects.clear()
    slider.grab()
    assert style.drawn_rects
    shift = style.drawn_rects[-1].top() - slider.rect().top()
    assert abs(top_groove.center().y() + shift - middle) <= 1
    # Clicks still map along the whole width.
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(200, 2))
    assert 40_000 < slider.value() < 60_000


def test_the_handle_is_drawn_over_the_marks(qtbot) -> None:
    """Hundreds of marks must not hide where playback is."""
    slider = make_slider(qtbot)
    slider.set_position(50.0)
    magenta = QColor(255, 0, 255)
    marks = [45.0 + step / 10 for step in range(101)]  # 45 s to 55 s, under the handle
    slider.set_markers("test:", [*marks, 20.0], magenta)
    _option, groove, handle = slider._geometry()
    assert handle.contains(slider.x_for_value(50_000), groove.center().y())
    image = slider.grab().toImage()
    assert image.pixelColor(handle.center()) != magenta
    assert image.pixelColor(slider.x_for_value(20_000), groove.center().y()) == magenta


def close(colour: QColor, expected: QColor, tolerance: int = 40) -> bool:
    pairs = zip(colour.getRgb()[:3], expected.getRgb()[:3], strict=True)
    return all(abs(a - b) <= tolerance for a, b in pairs)


@pytest.mark.parametrize("base", [QColor(255, 255, 255), QColor(45, 45, 45)])
def test_the_handle_is_red_with_a_rim_and_an_edge_in_the_background_colour(qtbot, base) -> None:
    """Red like the waveform's playhead, so that it is found among marks in any theme."""
    slider = make_slider(qtbot)
    palette = slider.palette()
    palette.setColor(QPalette.ColorRole.Base, base)
    slider.setPalette(palette)
    slider.set_position(50.0)
    slider.set_markers("test:", [48.0 + step / 10 for step in range(41)], QColor(170, 90, 230))
    _option, _groove, handle = slider._geometry()
    centre, radius = slider._handle_circle()
    image = slider.grab().toImage()
    y = int(centre.y())
    assert image.pixelColor(handle.center()) == PLAYHEAD_COLOUR
    # The red is as wide as the style's handle; rim and edge lie outside it.
    assert image.pixelColor(handle.left() + 1, y) == PLAYHEAD_COLOUR
    assert image.pixelColor(handle.right() - 1, y) == PLAYHEAD_COLOUR
    rim = radius - HANDLE_EDGE / 2 - HANDLE_RIM / 2
    for x in (centre.x() + rim, centre.x() - rim - 1):  # both sides
        assert close(image.pixelColor(int(x), y), HANDLE_RIM_COLOUR, tolerance=15)
    for x in (centre.x() + radius, centre.x() - radius - 1):
        assert close(image.pixelColor(int(x), y), base)


@pytest.mark.parametrize("style_name", ["Fusion", "Windows"])
def test_the_handle_is_whole_at_both_ends_of_the_bar(qtbot, style_name) -> None:
    """A style puts its handle at the bar's very end; the rim and edge reach past it."""
    style = QStyleFactory.create(style_name)
    slider = make_slider(qtbot)
    slider.setStyle(style)
    for seconds in (0.0, 100.0):
        slider.set_position(seconds)
        centre, radius = slider._handle_circle()
        outer = radius + HANDLE_EDGE / 2
        assert centre.x() - outer >= 0 and centre.x() + outer <= slider.width()
        image = slider.grab().toImage()
        y = int(centre.y())
        rim = radius - HANDLE_EDGE / 2 - HANDLE_RIM / 2
        for x in (centre.x() + rim, centre.x() - rim - 1):  # both sides, as in the middle
            assert close(image.pixelColor(int(x), y), HANDLE_RIM_COLOUR, tolerance=15)
    # Clicks at the very ends still reach the start and the end.
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(0, 15))
    assert slider.value() == slider.minimum()
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(slider.width() - 1, 15))
    assert slider.value() == slider.maximum()


class BigHandleStyle(QProxyStyle):
    """A handle almost as high as the bar."""

    def __init__(self) -> None:
        super().__init__(QStyleFactory.create("Fusion"))

    def pixelMetric(self, metric, option=None, widget=None) -> int:
        if metric in (
            QStyle.PixelMetric.PM_SliderLength,
            QStyle.PixelMetric.PM_SliderThickness,
            QStyle.PixelMetric.PM_SliderControlThickness,
        ):
            return MIN_HEIGHT - 4
        return super().pixelMetric(metric, option, widget)


def test_a_handle_too_big_for_its_rim_keeps_the_whole_disc_in_the_bar(qtbot) -> None:
    style = BigHandleStyle()
    slider = make_slider(qtbot)
    slider.setStyle(style)
    slider.set_position(50.0)
    _option, _groove, handle = slider._geometry()
    assert handle.height() == MIN_HEIGHT - 4
    centre, radius = slider._handle_circle()
    top, bottom = centre.y() - radius, centre.y() + radius  # the middle of the edge
    assert top - HANDLE_EDGE / 2 >= 0 and bottom + HANDLE_EDGE / 2 <= slider.height()
    image = slider.grab().toImage()
    column = [image.pixelColor(int(centre.x()), y) for y in range(image.height())]
    base = slider.palette().color(QPalette.ColorRole.Base)
    assert close(column[int(top) - 1], base) and close(column[int(bottom)], base)
    assert sum(close(colour, HANDLE_RIM_COLOUR, tolerance=15) for colour in column) >= 2
    assert column[int(centre.y())] == PLAYHEAD_COLOUR


def test_with_nothing_open_the_style_draws_its_own_handle(qtbot) -> None:
    slider = make_slider(qtbot, duration=0.0)
    slider.setEnabled(False)
    image = slider.grab().toImage()
    reds = [
        (x, y)
        for x in range(image.width())
        for y in range(image.height())
        if close(image.pixelColor(x, y), PLAYHEAD_COLOUR, tolerance=60)
    ]
    assert reds == []
