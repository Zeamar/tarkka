# SPDX-License-Identifier: GPL-3.0-or-later
"""The timeline strip and the waveform feature on it (ADR 0029)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import (
    QAction,
    QColor,
    QContextMenuEvent,
    QImage,
    QMouseEvent,
    QPainter,
    QPalette,
    QWheelEvent,
)
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QMenu, QSlider

from tarkka.core.loudness.levels import Levels, encode_db
from tarkka.core.loudness.scale import WaveformScale, reaches
from tarkka.core.loudness.store import FFMPEG_MISSING, LoudnessStatus
from tarkka.core.media_info import MediaInfo
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.api import Feature, FeatureContext
from tarkka.features.waveform import WaveformFeature
from tarkka.features.waveform.feature import (
    KEY_SCALE,
    KEY_UNDER_VIDEO,
    MEASURING,
    ONE_TONE_UP_TO,
    PEAK_ALPHA,
    RMS_ALPHA,
    TWO_TONES_FROM,
    tone_alphas,
    waveform_lines,
)
from tarkka.ui.main_window import (
    KEY_LANE_HEIGHT,
    KEY_TIMELINE_FOLLOW,
    KEY_TIMELINE_HEIGHT,
    MainWindow,
)
from tarkka.ui.timeline_strip import (
    FOLLOW_MARGIN,
    MIN_SPAN,
    OVERVIEW_HEIGHT,
    PLAYHEAD_COLOUR,
    STRIP_HEIGHT,
    TimelineStrip,
)
from tests.fakes import DEFAULT_AUDIO_TRACK, FakePlayer

WIDTH = 500


@pytest.fixture
def strip(qtbot) -> TimelineStrip:
    widget = TimelineStrip()
    qtbot.addWidget(widget)
    widget.resize(WIDTH, 96)
    widget.set_duration(100.0)
    widget.show()
    qtbot.waitExposed(widget)
    return widget


# -- the strip ------------------------------------------------------------------------


def test_zoom_keeps_the_time_under_the_cursor_in_place(strip: TimelineStrip) -> None:
    assert strip.visible_range() == (0.0, 100.0) and not strip.zoomed
    strip.zoom(0.1, anchor=50.0)
    assert strip.zoomed
    assert strip.visible_range() == pytest.approx((45.0, 55.0))
    strip.zoom(0.5, anchor=47.0)  # 47 s stays 20 % from the left edge
    assert strip.visible_range() == pytest.approx((46.0, 51.0))
    strip.zoom(0.01)
    start, end = strip.visible_range()
    assert end - start == pytest.approx(MIN_SPAN)
    # Zooming out past the whole file shows the whole file.
    strip.zoom(1000)
    assert strip.visible_range() == (0.0, 100.0) and not strip.zoomed
    # The view never leaves the file.
    strip.zoom(0.1, anchor=50.0)
    strip.zoom(8, anchor=54.0)  # 54 s would stay 90 % from the left edge
    assert strip.visible_range() == pytest.approx((0.0, 80.0))


def test_a_click_seeks_and_a_drag_pans_a_zoomed_view(qtbot, strip: TimelineStrip) -> None:
    with qtbot.waitSignal(strip.seek_requested) as blocker:
        QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(WIDTH // 4, 60))
    assert blocker.args[0] == pytest.approx(25.0, abs=0.3)

    strip.zoom(0.1, anchor=50.0)
    seeks: list[float] = []
    strip.seek_requested.connect(seeks.append)
    QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=QPoint(300, 60))
    QTest.mouseMove(strip, QPoint(200, 60))
    QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(200, 60))
    assert not seeks
    # 100 pixels of 500 are a fifth of the 10 s shown.
    assert strip.visible_range() == pytest.approx((47.0, 57.0), abs=0.05)


def test_the_overview_moves_the_view_and_a_double_click_shows_everything(
    qtbot, strip: TimelineStrip
) -> None:
    strip.zoom(0.1, anchor=50.0)
    seeks: list[float] = []
    strip.seek_requested.connect(seeks.append)
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(WIDTH // 5, OVERVIEW_HEIGHT // 2))
    assert strip.visible_range() == pytest.approx((15.0, 25.0), abs=0.3)
    assert not seeks  # the overview moves the view, it does not seek
    QTest.mouseDClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(250, 60))
    assert not strip.zoomed


def _play(strip: TimelineStrip, start: float, end: float, step: float = 0.04) -> None:
    """Report positions from ``start`` to ``end`` as playback does, ``step`` apart."""
    for number in range(round((end - start) / step) + 1):
        strip.set_position(start + number * step)


def _drag(strip: TimelineStrip, start_x: int, end_x: int, y: int = 60) -> None:
    QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=QPoint(start_x, y))
    QTest.mouseMove(strip, QPoint((start_x + end_x) // 2, y))
    QTest.mouseMove(strip, QPoint(end_x, y))
    QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(end_x, y))


def _wheel(strip: TimelineStrip, x: int, notches: int) -> None:
    position = QPointF(x, 60)
    event = QWheelEvent(
        position, QPointF(strip.mapToGlobal(position)), QPoint(), QPoint(0, 120 * notches),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
        False,
    )  # fmt: skip
    QApplication.sendEvent(strip, event)


def test_a_zoomed_view_stays_where_it_is_unless_following_playback(strip: TimelineStrip) -> None:
    assert not strip.follows and not strip.follow_action.isChecked()  # off by default
    strip.set_position(50.0)
    strip.zoom(0.1, anchor=50.0)  # 45 to 55 s
    _play(strip, 54.0, 56.0)  # past the right edge
    assert strip.visible_range() == pytest.approx((45.0, 55.0))
    strip.set_position(90.0)  # a seek elsewhere
    assert strip.visible_range() == pytest.approx((45.0, 55.0))


def test_following_turns_a_page_at_the_right_edge_and_shows_seeks(strip: TimelineStrip) -> None:
    strip.set_position(20.0)
    strip.zoom(0.1, anchor=50.0)  # 45 to 55 s
    changes = QSignalSpy(strip.follow_changed)
    strip.follow_action.trigger()
    assert strip.follows and changes.count() == 1 and changes.at(0) == [True]
    # Turned on, it shows the playhead at once.
    assert strip.visible_range() == pytest.approx((15.0, 25.0))
    _play(strip, 20.0, 24.96)
    assert strip.visible_range() == pytest.approx((15.0, 25.0))  # still in view
    strip.set_position(25.0)  # the right edge itself is in view
    assert strip.visible_range() == pytest.approx((15.0, 25.0))
    strip.set_position(25.04)  # played past the right edge: the next page
    page = 25.04 - FOLLOW_MARGIN * 10
    assert strip.visible_range() == pytest.approx((page, page + 10.0))
    strip.set_position(90.0)  # a seek elsewhere centres the view
    assert strip.visible_range() == pytest.approx((85.0, 95.0))
    strip.set_position(88.0)  # a seek within the view leaves it
    assert strip.visible_range() == pytest.approx((85.0, 95.0))
    strip.set_follow(False)
    assert not strip.follow_action.isChecked() and changes.at(1) == [False]
    strip.set_position(20.0)
    assert strip.visible_range() == pytest.approx((85.0, 95.0))


def test_panning_by_hand_pauses_following_until_the_playhead_is_back(
    strip: TimelineStrip,
) -> None:
    strip.set_follow(True)
    strip.set_position(50.0)
    strip.zoom(0.1, anchor=50.0)  # 45 to 55 s, 50 pixels a second
    # Looking ahead: the playhead is left of the view, which stays.
    _drag(strip, 400, 100)
    assert strip.visible_range() == pytest.approx((51.0, 61.0), abs=0.05)
    _play(strip, 50.0, 50.96)
    assert strip.visible_range() == pytest.approx((51.0, 61.0), abs=0.05)
    # Playback reaches the view, which follows from then on.
    _play(strip, 51.0, 60.96)
    assert strip.visible_range()[0] == pytest.approx(51.0, abs=0.05)
    strip.set_position(61.04)
    assert strip.visible_range()[0] == pytest.approx(61.04 - FOLLOW_MARGIN * 10, abs=0.05)
    # Looking back: the playhead runs on to the right, and the view stays.
    _drag(strip, 50, 500)
    _drag(strip, 50, 300)
    looked_at = strip.visible_range()
    assert looked_at[1] < 61.04
    _play(strip, 61.04, 64.0)
    assert strip.visible_range() == looked_at
    # A seek follows again.
    strip.set_position(30.0)
    assert strip.visible_range() == pytest.approx((25.0, 35.0))


def test_zooming_by_hand_pauses_following_and_playing_resumes_it(strip: TimelineStrip) -> None:
    strip.set_follow(True)
    strip.set_position(80.0)
    _wheel(strip, 100, 3)  # zooms in around 20 s, far from the playhead
    zoomed_at = strip.visible_range()
    assert strip.zoomed and zoomed_at[1] < 80.0
    _play(strip, 80.0, 81.0)
    assert strip.visible_range() == zoomed_at
    strip.resume_following()  # playback started
    start, end = strip.visible_range()
    assert start < 81.0 < end and (start + end) / 2 == pytest.approx(81.0)
    # Moving the view with the overview pauses following too.
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(50, OVERVIEW_HEIGHT // 2))
    moved_to = strip.visible_range()
    assert moved_to[1] < 81.0
    _play(strip, 81.0, 82.0)
    assert strip.visible_range() == moved_to
    # Zooming out to the whole file and in again: still the user's view.
    QTest.mouseDClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(250, 60))
    _wheel(strip, 100, 3)
    _play(strip, 82.0, 83.0)
    assert strip.visible_range() == zoomed_at


def test_the_a_b_loop_jumping_back_is_playback_not_a_seek(strip: TimelineStrip) -> None:
    strip.set_follow(True)
    strip.set_loop(40.0, 52.0)
    strip.set_position(46.0)
    strip.zoom(0.1, anchor=46.0)  # 41 to 51 s
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(325, OVERVIEW_HEIGHT // 2))
    assert strip.visible_range() == pytest.approx((60.0, 70.0), abs=0.3)
    looked_at = strip.visible_range()
    _play(strip, 46.0, 51.96)
    strip.set_position(40.0)  # the loop jumps back to its start
    assert strip.visible_range() == looked_at
    # Without the loop, the same jump is a seek, which brings following back.
    strip.set_loop(None, 52.0)
    _play(strip, 40.0, 51.96)
    strip.set_position(40.0)
    assert strip.visible_range() == pytest.approx((35.0, 45.0))
    # Following, the loop's jump back shows its start.
    strip.set_loop(40.0, 52.0)
    strip.zoom(0.5, anchor=40.0)  # 5 s: 37.5 to 42.5 s
    _play(strip, 40.0, 51.96)
    strip.set_position(40.0)
    start, end = strip.visible_range()
    assert start < 40.0 < end


def test_fast_playback_is_not_taken_for_seeks(strip: TimelineStrip) -> None:
    strip.set_follow(True)
    strip.set_speed(8.0)
    strip.set_position(50.0)
    strip.zoom(0.1, anchor=50.0)  # 45 to 55 s
    _play(strip, 50.0, 54.5, step=1.5)
    strip.set_position(56.0)  # past the right edge by more than a second: a page all the same
    page = 56.0 - FOLLOW_MARGIN * 10
    assert strip.visible_range() == pytest.approx((page, page + 10.0))
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(125, OVERVIEW_HEIGHT // 2))
    looked_at = strip.visible_range()
    _play(strip, 56.0, 72.5, step=1.5)
    assert strip.visible_range() == looked_at


def test_lanes_draw_the_visible_range_and_only_when_shown(qtbot, strip: TimelineStrip) -> None:
    calls: list[tuple[QRectF, float, float]] = []
    lane = strip.add_lane(lambda painter, rect, start, end: calls.append((rect, start, end)))
    with qtbot.waitSignal(strip.lanes_changed):
        lane.set_visible(True)
    assert strip.has_visible_lanes
    strip.repaint()
    assert calls and calls[-1][1:] == (0.0, 100.0)
    # A redraw for the playhead alone reuses the drawn lane.
    count = len(calls)
    strip.set_position(10.0)
    strip.repaint()
    assert len(calls) == count
    lane.update()
    strip.repaint()
    assert len(calls) == count + 1
    # Zoomed: the main view and the overview of the whole file.
    strip.zoom(0.1, anchor=50.0)
    calls.clear()
    strip.repaint()
    assert sorted((start, end) for _rect, start, end in calls) == [(0.0, 100.0), (45.0, 55.0)]
    lane.set_visible(False)
    calls.clear()
    strip.repaint()
    assert not calls and not strip.has_visible_lanes


def test_a_right_click_shows_the_menu_of_the_visible_lanes(strip: TimelineStrip) -> None:
    shown: list[list[str]] = []
    strip._show_menu = lambda menu, _position: shown.append(  # type: ignore[method-assign]
        [action.text() for action in menu.actions()]
    )
    first = strip.add_lane(lambda *args: None)
    second = strip.add_lane(lambda *args: None)
    first.set_menu_actions([QAction("One", strip), QAction("Two", strip)])
    second.set_menu_actions([QAction("Three", strip)])

    def right_click() -> bool:
        centre = strip.rect().center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, centre, strip.mapToGlobal(centre))
        QApplication.sendEvent(strip, event)
        return event.isAccepted()

    assert not right_click() and shown == []  # no lane is visible
    second.set_visible(True)
    assert right_click() and shown == [["Three", "", "Follow playback"]]
    first.set_visible(True)
    right_click()
    assert shown[-1] == ["One", "Two", "Three", "", "Follow playback"]
    first.set_visible(False)
    second.set_menu_actions([])
    right_click()
    assert shown[-1] == ["Follow playback"]  # the strip's own, with any lane
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not strip.findChildren(QMenu)  # each menu is thrown away after use


def test_marks_are_drawn_where_their_times_are(strip: TimelineStrip) -> None:
    strip.add_lane(lambda *args: None).set_visible(True)
    strip.set_position(0.0)
    strip.set_markers("test:", [50.0], QColor(255, 0, 0))
    image = strip.grab().toImage()
    assert image.pixelColor(250, 60) == QColor(255, 0, 0)
    assert image.pixelColor(150, 60) != QColor(255, 0, 0)
    strip.set_markers("test:", [])
    assert strip.grab().toImage().pixelColor(250, 60) != QColor(255, 0, 0)


def test_the_playhead_stands_out_among_marks_of_any_colour(strip: TimelineStrip) -> None:
    """A red line edged in the background's colour, with a triangle at each end."""
    strip.add_lane(lambda *args: None).set_visible(True)
    violet = QColor(170, 90, 230)
    strip.set_range("test:", 40.0, 60.0, violet)  # marks all around the playhead
    strip.set_position(50.0)  # x = 250: the line covers the columns 249 and 250
    background = strip.palette().color(QPalette.ColorRole.Base)
    red = PLAYHEAD_COLOUR
    image = strip.grab().toImage()
    middle = 48
    line = [image.pixelColor(x, middle) for x in range(246, 254)]
    assert line == [violet, violet, background, red, red, background, violet, violet]
    for y in (3, 92):  # a triangle at the top and the bottom, wider than the line
        assert image.pixelColor(248, y) == red and image.pixelColor(251, y) == red
        assert image.pixelColor(245, y) != red

    # The edge is the background's colour in a dark palette too.
    palette = strip.palette()
    palette.setColor(QPalette.ColorRole.Base, QColor(30, 30, 30))
    strip.setPalette(palette)
    image = strip.grab().toImage()
    assert image.pixelColor(248, middle) == QColor(30, 30, 30)
    assert image.pixelColor(249, middle) == red

    # Zoomed, the overview's playhead has no triangles: it is only 16 pixels high.
    strip.zoom(0.5, anchor=50.0)  # 25 s to 75 s: the playhead stays at x = 250
    image = strip.grab().toImage()
    top = round(strip.main_rect().top())
    assert image.pixelColor(248, top + 3) == red
    assert image.pixelColor(248, 3) == QColor(30, 30, 30)
    assert image.pixelColor(249, 3) == red
    # Nor has a main view too low for them.
    strip.resize(WIDTH, 40)
    image = strip.grab().toImage()
    top = round(strip.main_rect().top())
    assert strip.main_rect().height() < 21
    assert image.pixelColor(248, top + 3) == QColor(30, 30, 30)
    assert image.pixelColor(249, top + 3) == red


# -- in the window ---------------------------------------------------------------------------


class LaneFeature(Feature):
    """A feature with one lane that is always shown."""

    id = "lane"
    title = "Lane"

    def activate(self, context: FeatureContext) -> None:
        self.context = context
        self.lane = context.add_timeline_lane(lambda *args: None)
        self.lane.set_visible(True)


@pytest.fixture
def window(qtbot, tmp_path: Path) -> Iterator[tuple[MainWindow, FakePlayer, LaneFeature]]:
    player = FakePlayer()
    feature = LaneFeature()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    yield win, player, feature


def _audio_only(path: Path) -> MediaInfo:
    track = replace(DEFAULT_AUDIO_TRACK, stream_index=0)
    return MediaInfo(path=path, duration=60.0, audio_tracks=(track,))


def test_the_strip_is_under_videos_and_over_the_picture_of_audio_files(
    qtbot, window, tmp_path
) -> None:
    win, player, _feature = window
    strip = win.timeline
    assert not strip.isVisible()  # nothing open
    player.load(tmp_path / "film.mkv")
    player.finish_loading(tmp_path / "film.mkv")
    assert strip.isVisible()
    assert strip.parentWidget() is win._splitter
    assert win._splitter.handle(1).isVisible()  # for dragging its height
    assert strip.y() > win.video_area.y()

    player.load(tmp_path / "talk.flac")
    player.finish_loading(tmp_path / "talk.flac", video_size=None, media_info=_audio_only(tmp_path))
    assert strip.isVisible()
    assert strip.parentWidget() is win.video_area
    qtbot.waitUntil(lambda: strip.size() == win.video_area.size())

    player.unload()
    assert not strip.isVisible()
    assert strip.parentWidget() is win._splitter
    assert not win._splitter.handle(1).isVisible()


def test_the_strip_under_a_video_is_dragged_higher_and_keeps_its_height(
    qtbot, window, tmp_path
) -> None:
    win, player, _feature = window
    player.finish_loading(tmp_path / "film.mkv")
    strip = win.timeline
    qtbot.waitUntil(lambda: strip.height() == STRIP_HEIGHT)
    handle = win._splitter.handle(1)
    middle = QPointF(handle.rect().center())
    above = middle - QPointF(0, 60)
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    # QTest.mouseMove sends no buttons, which the splitter handle needs.
    for kind, position, buttons in (
        (QEvent.Type.MouseButtonPress, middle, left),
        (QEvent.Type.MouseMove, above, left),
        (QEvent.Type.MouseButtonRelease, above, Qt.MouseButton.NoButton),
    ):
        global_position = QPointF(handle.mapToGlobal(position))
        QApplication.sendEvent(
            handle,
            QMouseEvent(kind, position, global_position, left, buttons, none),
        )
    qtbot.waitUntil(lambda: strip.height() == STRIP_HEIGHT + 60)
    assert win.settings.value(KEY_TIMELINE_HEIGHT, type=int) == STRIP_HEIGHT + 60
    # An audio file in between, and the next video gets the same height.
    player.finish_loading(tmp_path / "talk.flac", video_size=None, media_info=_audio_only(tmp_path))
    player.finish_loading(tmp_path / "film.mkv")
    qtbot.waitUntil(lambda: strip.height() == STRIP_HEIGHT + 60)


def test_a_slider_sets_the_lane_height_over_the_picture(qtbot, window, tmp_path) -> None:
    win, player, _feature = window
    strip = win.timeline
    slider = strip.findChild(QSlider)
    player.finish_loading(tmp_path / "film.mkv")
    assert not slider.isVisible()  # under a video the strip is dragged instead
    player.finish_loading(tmp_path / "talk.flac", video_size=None, media_info=_audio_only(tmp_path))
    assert slider.isVisible()
    assert slider.geometry().left() >= strip.content_width()
    assert strip.lanes_rect() == strip.main_rect()
    slider.setValue(50)
    main, lanes = strip.main_rect(), strip.lanes_rect()
    assert lanes.height() == pytest.approx(main.height() / 2)
    assert lanes.center().y() == pytest.approx(main.center().y())
    assert win.settings.value(KEY_LANE_HEIGHT, type=int) == 50


def test_following_playback_is_remembered_and_playing_resumes_it(qtbot, window, tmp_path) -> None:
    win, player, _feature = window
    strip = win.timeline
    player.finish_loading(tmp_path / "film.mkv", duration=600.0)
    assert not strip.follows
    strip.follow_action.trigger()
    assert win.settings.value(KEY_TIMELINE_FOLLOW, type=bool)

    player.report_position(100.0)
    strip.zoom(0.05, anchor=100.0)  # 85 to 115 s
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(strip.width() // 2, 8))
    assert strip.visible_range()[0] > 100.0  # the user looks elsewhere
    player.pause()
    player.play()
    start, end = strip.visible_range()
    assert start < 100.0 < end
    # The window tells the strip about the A–B loop and the speed.
    player.set_ab_loop(10.0, 20.0)
    player.set_speed(2.0)
    assert strip._loop == (10.0, 20.0) and strip._speed == 2.0

    other = MainWindow(
        FakePlayer(), settings=win.settings, subtitles=SubtitleStore(player, tools=None)
    )
    qtbot.addWidget(other)
    assert other.timeline.follows and other.timeline.follow_action.isChecked()


def test_the_strip_under_a_video_hides_with_the_controls(window, tmp_path) -> None:
    win, player, _feature = window
    player.finish_loading(tmp_path / "film.mkv")
    win._set_controls_hidden(True)
    assert not win.timeline.isVisible() and not win._splitter.handle(1).isVisible()
    win._set_controls_hidden(False)
    assert win.timeline.isVisible() and win._splitter.handle(1).isVisible()
    # Over the picture of an audio file it is the content, and stays.
    player.finish_loading(tmp_path / "talk.flac", video_size=None, media_info=_audio_only(tmp_path))
    win._set_controls_hidden(True)
    assert win.timeline.isVisible()


def test_moving_over_the_strip_over_the_picture_counts_as_moving_over_the_video(
    qtbot, window, tmp_path
) -> None:
    win, player, _feature = window
    player.finish_loading(tmp_path / "talk.flac", video_size=None, media_info=_audio_only(tmp_path))
    strip = win.timeline
    with qtbot.waitSignal(win.video_area.mouse_moved):
        QTest.mouseMove(strip, QPoint(100, 100))
        QTest.mouseMove(strip, QPoint(120, 100))
    win.video_area.set_cursor_hidden(True)
    assert strip.cursor().shape() == Qt.CursorShape.BlankCursor
    win.video_area.set_cursor_hidden(False)
    assert strip.cursor().shape() != Qt.CursorShape.BlankCursor
    player.unload()
    assert strip.cursor().shape() != Qt.CursorShape.BlankCursor


def test_the_seek_bar_marks_are_mirrored_and_clicks_seek(window, tmp_path) -> None:
    win, player, feature = window
    player.finish_loading(tmp_path / "film.mkv", duration=100.0)
    feature.context.set_seekbar_markers([10.0, 20.0], group="hits")
    feature.context.set_seekbar_range(30.0, 40.0)
    assert win.timeline._markers["lane:hits"].times == (10.0, 20.0)
    assert (win.timeline._ranges["lane:"].start, win.timeline._ranges["lane:"].end) == (30, 40)
    strip = win.timeline
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(strip.width() // 2, 50))
    assert player.position == pytest.approx(50.0, abs=0.5)


# -- the waveform feature -------------------------------------------------------------------


@pytest.fixture
def waveform(qtbot, tmp_path: Path) -> Iterator[tuple[MainWindow, FakePlayer, WaveformFeature]]:
    player = FakePlayer()
    feature = WaveformFeature()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    assert feature.store is not None
    feature.store._tools = None  # never measure here; the store has its own tests
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    yield win, player, feature


def test_the_waveform_shows_for_audio_files_and_under_videos_when_turned_on(
    waveform, tmp_path
) -> None:
    win, player, feature = waveform
    assert feature.store is not None
    player.finish_loading(tmp_path / "film.mkv")
    assert not win.timeline.isVisible() and not feature.store.enabled
    player.finish_loading(tmp_path / "talk.flac", video_size=None, media_info=_audio_only(tmp_path))
    assert win.timeline.isVisible() and feature.store.enabled
    assert win.timeline.parentWidget() is win.video_area

    feature.action.trigger()  # View → Waveform: under videos
    assert win.settings.value(f"features/waveform/{KEY_UNDER_VIDEO}", type=bool)
    player.finish_loading(tmp_path / "film.mkv")
    assert win.timeline.isVisible() and win.timeline.parentWidget() is win._splitter
    feature.action.trigger()
    assert not win.timeline.isVisible()


def test_the_waveform_says_what_it_is_doing(waveform, tmp_path) -> None:
    _win, player, feature = waveform
    store = feature.store
    assert store is not None
    player.finish_loading(
        tmp_path / "talk.flac", duration=60.0, video_size=None, media_info=_audio_only(tmp_path)
    )
    assert feature.status_text() == FFMPEG_MISSING
    store._status = LoudnessStatus.MEASURING
    store._levels = Levels()
    assert feature.status_text() == MEASURING
    store._levels.put(0, bytes(500), bytes(500))  # 10 s of 60
    assert feature.status_text() == f"{MEASURING} 16 %"
    store._status = LoudnessStatus.READY
    assert feature.status_text() == ""


def test_the_scale_is_chosen_on_the_waveform_and_remembered(qtbot, waveform, tmp_path) -> None:
    win, player, feature = waveform
    player.finish_loading(
        tmp_path / "talk.flac", duration=60.0, video_size=None, media_info=_audio_only(tmp_path)
    )
    menu = win.timeline.menu_actions()
    assert [action.text() for action in menu] == [
        "Automatic contrast",
        "Linear amplitude",
        "Fixed decibels (-60 to 0 dB)",
    ]
    assert feature.scale is WaveformScale.CONTRAST and menu[0].isChecked()
    menu[1].trigger()
    assert feature.scale is WaveformScale.LINEAR
    assert [action.isChecked() for action in menu] == [False, True, False]
    assert win.settings.value(f"features/waveform/{KEY_SCALE}") == "linear"

    again = WaveformFeature()
    other = MainWindow(
        FakePlayer(), settings=win.settings, subtitles=SubtitleStore(player, tools=None),
        features=[again],
    )  # fmt: skip
    qtbot.addWidget(other)
    assert (
        again.scale is WaveformScale.LINEAR
        and again.scale_actions[WaveformScale.LINEAR].isChecked()
    )

    win.settings.setValue(f"features/waveform/{KEY_SCALE}", "spectrogram")
    newest = WaveformFeature()
    third = MainWindow(
        FakePlayer(), settings=win.settings, subtitles=SubtitleStore(player, tools=None),
        features=[newest],
    )  # fmt: skip
    qtbot.addWidget(third)
    assert newest.scale is WaveformScale.CONTRAST  # a value it does not know


def test_automatic_contrast_flattens_the_background_of_a_recording(waveform, tmp_path) -> None:
    _win, player, feature = waveform
    assert feature.store is not None
    player.finish_loading(
        tmp_path / "talk.flac", duration=1.0, video_size=None, media_info=_audio_only(tmp_path)
    )
    # Noise at -30 dB for 0.4 s, then speech at -6 dB.
    peak = bytes([encode_db(-30.0)] * 20 + [encode_db(-6.0)] * 30)
    feature.store._levels = Levels(peak, bytes(50))
    rect = QRectF(0, 0, 50, 102)  # one column per block, half height 50 pixels

    def noise_and_speech() -> tuple[float, float]:
        peaks, _rms = waveform_lines(feature.store.levels, rect, 0.0, 1.0, feature.reach())
        reach = {int(line.x1()): (line.y2() - line.y1()) / 2 for line in peaks}
        return reach.get(5, 0.0), reach[45]

    assert noise_and_speech() == (0.0, 50.0)
    feature.set_scale(WaveformScale.DECIBELS)
    assert noise_and_speech() == (25.0, 45.0)
    feature.set_scale(WaveformScale.LINEAR)
    noise, speech = noise_and_speech()
    assert speech == 50.0 and noise == pytest.approx(50 * 10 ** (-24 / 20))


def _overlap(peak_alpha: int, rms_alpha: int) -> float:
    """Opacity where the RMS lines are drawn over the peak lines."""
    return 1 - (1 - peak_alpha / 255) * (1 - rms_alpha / 255)


def test_low_lanes_draw_one_tone_and_the_peak_tone_fades_in_as_they_grow() -> None:
    today = _overlap(PEAK_ALPHA, RMS_ALPHA)
    assert tone_alphas(16) == tone_alphas(ONE_TONE_UP_TO) == (round(today * 255), 0)
    assert tone_alphas(TWO_TONES_FROM) == tone_alphas(600) == (PEAK_ALPHA, RMS_ALPHA)
    peaks = [tone_alphas(height)[0] for height in range(ONE_TONE_UP_TO, TWO_TONES_FROM + 1, 10)]
    assert peaks == sorted(peaks, reverse=True) and len(set(peaks)) == len(peaks)
    for height in range(0, 400, 5):  # the body's tone never changes
        assert _overlap(*tone_alphas(height)) == pytest.approx(today, abs=0.01)


def _paint_lane(feature: WaveformFeature, height: int) -> QImage:
    image = QImage(20, height, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    feature.paint(painter, QRectF(0, 0, 20, height), 0.0, 1.0)
    painter.end()
    return image


def test_the_waveform_draws_the_peak_in_its_own_tone_only_in_high_lanes(waveform, tmp_path) -> None:
    _win, player, feature = waveform
    assert feature.store is not None
    player.finish_loading(
        tmp_path / "talk.flac", duration=1.0, video_size=None, media_info=_audio_only(tmp_path)
    )
    # One second at full scale with the RMS level at -30 dB: half the reach.
    feature.set_scale(WaveformScale.DECIBELS)
    feature.store._levels = Levels(bytes([encode_db(0.0)] * 50), bytes([encode_db(-30.0)] * 50))
    tones = {}
    for height in (ONE_TONE_UP_TO, TWO_TONES_FROM):
        image = _paint_lane(feature, height)
        centre, half = height / 2, height / 2 - 1
        body = image.pixelColor(5, int(centre - half / 4))
        band = image.pixelColor(5, int(centre - half * 3 / 4))
        tones[height] = (body.name(), band.name())
    low_body, low_band = tones[ONE_TONE_UP_TO]
    high_body, high_band = tones[TWO_TONES_FROM]
    assert low_band == low_body  # one tone: no light edge that looks blurred
    assert high_band != high_body
    assert QColor(high_band).lightness() > QColor(high_body).lightness()
    assert QColor(high_body).lightness() == pytest.approx(QColor(low_body).lightness(), abs=3)


def test_waveform_lines_reach_out_by_decibels() -> None:
    full, quiet = encode_db(0.0), encode_db(-30.0)
    levels = Levels(bytes([full, 0, quiet]), bytes([quiet, 0, 0]))
    rect = QRectF(0, 0, 3, 102)  # half height 50 pixels
    peaks, rms = waveform_lines(levels, rect, 0.0, 3 / 50, reaches(WaveformScale.DECIBELS))
    assert [(line.x1(), line.y1(), line.y2()) for line in peaks] == [
        (0.5, 1.0, 101.0),
        (2.5, 26.0, 76.0),
    ]
    assert [(line.x1(), line.y1()) for line in rms] == [(0.5, 26.0)]
    assert QPointF(rms[0].p2()) == QPointF(0.5, 76.0)
