# SPDX-License-Identifier: GPL-3.0-or-later
"""The picture feature (zoom, pan, scaling) with a fake player."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSettings, QSize, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

from tarkka.core.picture import Adjustment, ScalingMode
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.core.view import FIT, VideoView
from tarkka.features.api import Corner, VideoSurface
from tarkka.features.picture import PictureFeature
from tarkka.features.picture.zoom import ScalingChoice
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer

TIMEOUT_MS = 5000


@pytest.fixture
def settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def setup(qtbot, settings):
    feature = PictureFeature()
    player = FakePlayer()
    window = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(window)
    window.resize(900, 600)
    window.show()
    qtbot.waitExposed(window)
    player.finish_loading(Path("/videos/film.mkv"), video_size=(1280, 720))
    yield window, player, feature
    window.close()


def video(window: MainWindow) -> QWidget:
    return window.video_area.video_widget


def wheel(widget: QWidget, position: QPointF, notches: float) -> None:
    event = QWheelEvent(
        position, widget.mapToGlobal(position), QPoint(), QPoint(0, round(notches * 120)),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
        False,
    )  # fmt: skip
    QApplication.sendEvent(widget, event)


def mouse(widget: QWidget, kind: QEvent.Type, position: QPointF, button: Qt.MouseButton) -> None:
    buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    event = QMouseEvent(
        kind, position, widget.mapToGlobal(position), button, buttons,
        Qt.KeyboardModifier.NoModifier,
    )  # fmt: skip
    QApplication.sendEvent(widget, event)


def action(window: MainWindow, text: str):
    return next(a for a in window.menu("Picture").actions() if a.text().replace("&", "") == text)


def test_wheel_zooms_towards_the_cursor(setup) -> None:
    window, player, feature = setup
    widget = video(window)
    # Right of centre, on the middle row: zooming twice keeps this point
    # away from the edges, so clamping does not move it.
    point = QPointF(widget.width() * 0.75, widget.height() * 0.5)
    geometry = feature.zoom.geometry()
    under_cursor = geometry.frame_point(FIT, (point.x(), point.y()))

    wheel(widget, point, 4)  # four notches: twice the fitted size
    view = player.video_view
    assert view.scale == pytest.approx(geometry.fit_scale * 2)
    assert geometry.frame_point(view, (point.x(), point.y())) == pytest.approx(under_cursor)

    wheel(widget, point, -4)
    assert player.video_view == FIT


def test_drag_pans_and_middle_click_fits(setup) -> None:
    window, player, feature = setup
    widget = video(window)
    centre = QPointF(widget.width() / 2, widget.height() / 2)
    assert widget.cursor().shape() == Qt.CursorShape.ArrowCursor  # nothing to drag yet
    wheel(widget, centre, 8)
    assert widget.cursor().shape() == Qt.CursorShape.OpenHandCursor
    before = player.video_view

    left = Qt.MouseButton.LeftButton
    mouse(widget, QEvent.Type.MouseButtonPress, centre, left)
    assert widget.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    mouse(widget, QEvent.Type.MouseMove, centre + QPointF(40, -20), left)
    mouse(widget, QEvent.Type.MouseButtonRelease, centre + QPointF(40, -20), left)
    assert widget.cursor().shape() == Qt.CursorShape.OpenHandCursor
    after = player.video_view
    width, height = feature.zoom.geometry().displayed_size(after)
    assert after.center_x == pytest.approx(before.center_x - 40 / width)
    assert after.center_y == pytest.approx(before.center_y + 20 / height)

    mouse(widget, QEvent.Type.MouseButtonPress, centre, Qt.MouseButton.MiddleButton)
    assert player.video_view == FIT
    assert widget.cursor().shape() == Qt.CursorShape.ArrowCursor


def test_double_click_still_toggles_fullscreen(setup, qtbot) -> None:
    window, _player, _feature = setup
    wheel(video(window), QPointF(100, 100), 4)
    qtbot.mouseDClick(video(window), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(window.isFullScreen, timeout=TIMEOUT_MS)
    assert window.isFullScreen()
    window.exit_fullscreen()


def test_menu_actions_and_shortcuts(setup) -> None:
    window, player, _feature = setup
    shortcuts = {
        text: [key.toString() for key in action(window, text).shortcuts()]
        for text in ("Zoom in", "Zoom out", "Fit to window", "Actual size (1:1)")
    }
    assert shortcuts == {
        "Zoom in": ["+", "="],
        "Zoom out": ["-"],
        "Fit to window": ["0"],
        "Actual size (1:1)": ["1"],
    }
    action(window, "Actual size (1:1)").trigger()
    assert player.video_view.scale == 1.0
    action(window, "Zoom in").trigger()
    assert player.video_view.scale == pytest.approx(2**0.25)
    action(window, "Zoom out").trigger()
    assert player.video_view.scale == pytest.approx(1.0)
    action(window, "Fit to window").trigger()
    assert player.video_view == FIT


def test_keypad_plus_zooms_in(setup, qtbot) -> None:
    window, player, _feature = setup
    qtbot.keyClick(video(window), Qt.Key.Key_Plus, Qt.KeyboardModifier.KeypadModifier)
    assert player.video_view.scale is not None


def test_actual_size_survives_resizing_and_other_zoom_scales_with_the_window(setup, qtbot):
    window, player, feature = setup
    feature.zoom.actual_size()
    first_fit = feature.zoom.geometry().fit_scale
    window.resize(1100, 700)
    qtbot.waitUntil(lambda: feature.zoom.geometry().fit_scale > first_fit, timeout=TIMEOUT_MS)
    assert player.video_view.scale == 1.0

    feature.zoom.fit()
    feature.zoom.zoom_by(4)  # twice the fitted size
    old_fit = feature.zoom.geometry().fit_scale
    window.resize(800, 520)
    qtbot.waitUntil(lambda: feature.zoom.geometry().fit_scale < old_fit, timeout=TIMEOUT_MS)
    new_fit = feature.zoom.geometry().fit_scale
    assert player.video_view.scale == pytest.approx(2 * new_fit)


def test_automatic_scaling_turns_sharp_at_three_to_one(setup) -> None:
    _window, player, feature = setup
    assert player.scaling_mode is ScalingMode.SMOOTH
    zoom = feature.zoom
    zoom.actual_size()
    while zoom.scale() * 2**0.25 < 3.0:  # up to 2.83:1
        zoom.zoom_in()
    assert player.scaling_mode is ScalingMode.SMOOTH
    zoom.zoom_in()  # 3.36:1
    assert player.scaling_mode is ScalingMode.SHARP
    zoom.zoom_out()
    assert player.scaling_mode is ScalingMode.SMOOTH


def test_scaling_choice_is_applied_and_remembered(setup, qtbot, settings) -> None:
    window, player, feature = setup
    action(window, "Sharp pixels").trigger()
    assert player.scaling_mode is ScalingMode.SHARP  # even at the fitted size
    assert feature.zoom.scaling_choice is ScalingChoice.SHARP
    assert settings.value("features/picture/scaling") == "sharp"
    window.close()

    again = PictureFeature()
    other = FakePlayer()
    win = MainWindow(other, settings=settings, subtitles=SubtitleStore(other, tools=None),
                     features=[again])  # fmt: skip
    qtbot.addWidget(win)
    assert again.zoom.scaling_choice is ScalingChoice.SHARP
    assert again.scaling_actions[ScalingChoice.SHARP].isChecked()
    assert other.scaling_mode is ScalingMode.SHARP
    win.close()


def test_opening_a_file_returns_to_fit_and_stop_keeps_the_zoom(setup) -> None:
    _window, player, feature = setup
    feature.zoom.zoom_by(6)
    player.stop()
    assert player.video_view.scale is not None
    player.finish_loading(Path("/videos/other.mkv"), video_size=(1280, 720))
    assert player.video_view == FIT
    assert feature.zoom.view == FIT


def test_no_video_means_no_zoom(setup) -> None:
    window, player, feature = setup
    player.finish_loading(Path("/music/song.flac"), video_size=None)
    widget = video(window)
    wheel(widget, QPointF(50, 50), 4)
    feature.zoom.actual_size()
    feature.zoom.zoom_in()
    assert player.video_view == FIT
    assert feature.zoom.geometry() is None


def test_zoom_is_limited(setup) -> None:
    _window, player, feature = setup
    for _ in range(200):
        feature.zoom.zoom_in()
    assert player.video_view.scale == 32.0
    assert isinstance(player.video_view, VideoView)


# -- overview inset -------------------------------------------------------------------


def test_overview_shows_the_visible_part_while_zoomed(setup) -> None:
    window, player, feature = setup
    overview = feature.overview
    area = window.video_area
    assert not overview.isVisible()

    feature.zoom.actual_size()  # 1280x720 at 1:1 does not fit the video area
    assert overview.isVisible()
    assert overview.parent() is area
    assert overview.geometry().right() == area.width() - 12 - 1
    assert overview.y() == 12
    geometry = feature.zoom.geometry()
    assert overview.region == pytest.approx(geometry.visible_region(player.video_view))
    assert overview.label == "100%"

    feature.zoom.fit()
    assert not overview.isVisible()


def test_clicking_the_overview_moves_the_view(setup, qtbot) -> None:
    _window, player, feature = setup
    feature.zoom.zoom_by(16)  # 16 times the fitted size
    overview = feature.overview
    frame = overview._frame
    target = QPointF(frame.x() + frame.width() * 0.25, frame.y() + frame.height() * 0.75)
    qtbot.mouseClick(overview, Qt.MouseButton.LeftButton, pos=target.toPoint())
    view = player.video_view
    assert view.center_x == pytest.approx(0.25, abs=0.01)
    assert view.center_y == pytest.approx(0.75, abs=0.01)


# -- Picture panel ----------------------------------------------------------------------


def test_panel_zoom_readout_and_buttons(setup, qtbot) -> None:
    _window, player, feature = setup
    panel = feature.panel
    fit_scale = feature.zoom.geometry().fit_scale
    assert panel.zoom_text == f"Fit ({fit_scale * 100:.0f}%)"
    qtbot.mouseClick(panel._actual_button, Qt.MouseButton.LeftButton)
    assert player.video_view.scale == 1.0
    assert panel.zoom_text == "100%"
    qtbot.mouseClick(panel._fit_button, Qt.MouseButton.LeftButton)
    assert player.video_view == FIT


def test_panel_scaling_buttons(setup, qtbot, settings) -> None:
    window, player, feature = setup
    panel = feature.panel
    assert panel.scaling_button(ScalingChoice.AUTO).isChecked()
    qtbot.mouseClick(panel.scaling_button(ScalingChoice.SHARP), Qt.MouseButton.LeftButton)
    assert player.scaling_mode is ScalingMode.SHARP
    assert action(window, "Sharp pixels").isChecked()
    assert settings.value("features/picture/scaling") == "sharp"
    action(window, "Smooth scaling").trigger()
    assert panel.scaling_button(ScalingChoice.SMOOTH).isChecked()


def test_adjustment_sliders_apply_live_and_reset(setup, qtbot) -> None:
    window, player, feature = setup
    panel = feature.panel
    gamma = panel.row(Adjustment.GAMMA)
    assert not gamma.reset.isEnabled()
    assert not panel._reset_all.isEnabled()

    gamma.slider.setValue(40)
    assert player.adjustment(Adjustment.GAMMA) == 40
    assert gamma.value.text() == "+40"
    assert gamma.reset.isEnabled() and panel._reset_all.isEnabled()
    panel.row(Adjustment.BRIGHTNESS).slider.setValue(-15)
    assert panel.row(Adjustment.BRIGHTNESS).value.text() == "-15"

    qtbot.mouseClick(gamma.reset, Qt.MouseButton.LeftButton)
    assert player.adjustment(Adjustment.GAMMA) == 0
    assert gamma.value.text() == "0"
    assert not gamma.reset.isEnabled()

    player.set_adjustment(Adjustment.SATURATION, 25)  # changed elsewhere: the panel follows
    assert panel.row(Adjustment.SATURATION).slider.value() == 25

    action(window, "Reset adjustments").trigger()
    assert all(player.adjustment(kind) == 0 for kind in Adjustment)
    assert not panel._reset_all.isEnabled()
    # Panel controls never take keyboard focus (Space must reach the player).
    assert gamma.slider.focusPolicy() == Qt.FocusPolicy.NoFocus


class SurfaceStub(VideoSurface):
    """A video area of fixed size, for widgets tested on their own."""

    def size(self) -> QSize:
        return QSize(640, 360)

    def device_pixel_ratio(self) -> float:
        return 1.0

    def install_event_filter(self, event_filter: QObject) -> None:
        pass

    def add_overlay(self, widget: QWidget, corner: Corner, *, margin: int = 12) -> None:
        pass

    def set_cursor(self, shape: Qt.CursorShape | None) -> None:
        pass


class DelayedFakePlayer(FakePlayer):
    """Reports adjustment changes only when told to, like an engine thread would."""

    def __init__(self) -> None:
        super().__init__()
        self.queued: list[tuple[Adjustment, float]] = []

    def set_adjustment(self, kind: Adjustment, value: float) -> None:
        self.queued.append((kind, value))

    def deliver(self) -> None:
        kind, value = self.queued.pop(0)
        FakePlayer.set_adjustment(self, kind, value)


def test_stale_reports_do_not_move_a_dragged_slider(qtbot) -> None:
    from tarkka.features.picture.panel import PicturePanel
    from tarkka.features.picture.zoom import ZoomController

    player = DelayedFakePlayer()
    zoom = ZoomController(player, SurfaceStub())
    panel = PicturePanel(player, zoom, lambda _choice: None)
    qtbot.addWidget(panel)
    contrast = panel.row(Adjustment.CONTRAST)
    contrast.slider.setValue(10)
    contrast.slider.setValue(20)
    player.deliver()  # the engine reports 10, already outdated
    assert contrast.slider.value() == 20
    player.deliver()
    assert contrast.slider.value() == 20
    player.set_adjustment(Adjustment.CONTRAST, 5)
    player.deliver()  # later changes from elsewhere are shown again
    assert contrast.slider.value() == 5


def test_actual_size_shows_the_resolution(setup) -> None:
    window, _player, feature = setup
    actual = next(a for a in window.menu("Picture").actions() if a.shortcut().toString() == "1")
    actual.trigger()
    assert window.video_area.message_label.text() == "1:1 · 1280 × 720"
    assert window.video_area.message_label.isVisible()

    # The panel's button does the same.
    window.video_area.message_label.hide()
    feature.panel._actual_button.click()
    assert window.video_area.message_label.isVisible()


def test_actual_size_message_names_the_stored_size() -> None:
    from tarkka.core.media_info import MediaInfo, VideoTrackInfo
    from tarkka.features.picture.feature import actual_size_message

    square = VideoTrackInfo(id=1, width=320, height=240, selected=True)
    anamorphic = VideoTrackInfo(
        id=1, width=720, height=576, display_width=768, display_height=576, selected=True
    )
    rotated = VideoTrackInfo(id=1, width=1920, height=1080, rotation=90, selected=True)
    assert actual_size_message(None, None) == "1:1"
    assert actual_size_message((320, 240), None) == "1:1 · 320 × 240"
    assert actual_size_message((320, 240), MediaInfo(video_tracks=(square,))) == ("1:1 · 320 × 240")
    assert actual_size_message((768, 576), MediaInfo(video_tracks=(anamorphic,))) == (
        "1:1 · 768 × 576 (stored 720 × 576)"
    )
    assert actual_size_message((1080, 1920), MediaInfo(video_tracks=(rotated,))) == (
        "1:1 · 1080 × 1920 (rotated 90°)"
    )


def test_actual_size_without_video_shows_nothing(qtbot, settings) -> None:
    feature = PictureFeature()
    player = FakePlayer()
    window = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(window)
    window.show()
    feature.zoom.actual_size()
    assert not window.video_area.message_label.isVisible()
    window.close()
