# SPDX-License-Identifier: GPL-3.0-or-later
"""The feature module interface as hosted by the main window (with a fake player)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QLabel

from tarkka.core.player import SubtitleTrackInfo
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features import builtin_features
from tarkka.features.api import Corner, Feature, FeatureContext, PanelArea
from tarkka.features.transcript import TranscriptFeature
from tarkka.ui.main_window import MainWindow, onscreen_track_label
from tests.fakes import FakePlayer

TIMEOUT_MS = 5000


class ExampleFeature(Feature):
    """What a third-party plugin might do, using only the context."""

    id = "example"
    title = "Example"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.deactivated = False

    def activate(self, context: FeatureContext) -> None:
        self.context = context
        self.action = context.add_action(
            "Do it", lambda: self.calls.append("done"), menu="Tools", shortcuts=["Ctrl+Shift+D"]
        )
        self.dock = context.add_panel("info", QLabel("hello"), "Info", PanelArea.BOTTOM)
        context.set_seekbar_markers([1.0, 2.0])
        context.settings.set_value("count", 3)

    def deactivate(self) -> None:
        self.deactivated = True


class EventRecorder(QObject):
    """Event filter that records and consumes wheel events and double-clicks."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[QEvent.Type] = []

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Wheel, QEvent.Type.MouseButtonDblClick):
            self.events.append(event.type())
            return True  # consumed: the window does not see it
        return False


class VideoExampleFeature(Feature):
    """A plugin working on the picture: an overlay, mouse input and a cursor."""

    id = "video-example"
    title = "Video example"

    def activate(self, context: FeatureContext) -> None:
        self.context = context
        self.badge = QLabel("badge")
        self.badge.setFixedSize(60, 20)
        context.video.add_overlay(self.badge, Corner.TOP_RIGHT, margin=10)
        self.recorder = EventRecorder()
        context.video.install_event_filter(self.recorder)
        context.video.set_cursor(Qt.CursorShape.OpenHandCursor)


class BrokenFeature(Feature):
    id = "broken"
    title = "Broken"

    def activate(self, context: FeatureContext) -> None:
        raise RuntimeError("plugin bug")


@pytest.fixture
def settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def make_window(qtbot, settings: QSettings, features) -> tuple[MainWindow, FakePlayer]:
    player = FakePlayer()
    store = SubtitleStore(player, tools=None)
    window = MainWindow(player, settings=settings, subtitles=store, features=features)
    qtbot.addWidget(window)
    window.resize(900, 600)
    window.show()
    qtbot.waitExposed(window)
    return window, player


def menu_titles(window: MainWindow) -> list[str]:
    return [action.text().replace("&", "") for action in window.menuBar().actions()]


def test_feature_uses_the_context(qtbot, settings) -> None:
    feature = ExampleFeature()
    window, _player = make_window(qtbot, settings, [feature])
    assert menu_titles(window)[-2:] == ["Tools", "Help"]  # new menus go before Help
    assert feature.action.shortcut().toString() == "Ctrl+Shift+D"
    feature.action.trigger()
    assert feature.calls == ["done"]
    assert window.dockWidgetArea(feature.dock) == Qt.DockWidgetArea.BottomDockWidgetArea
    assert feature.dock.objectName() == "panel:example.info"
    assert window.controls.seek_slider.markers() == [1.0, 2.0]
    assert settings.value("features/example/count", type=int) == 3
    feature.context.set_seekbar_markers([])
    assert window.controls.seek_slider.markers() == []

    window.close()
    assert feature.deactivated


def test_seek_bar_marks_ranges_and_messages(qtbot, settings) -> None:
    from PySide6.QtGui import QColor

    feature = ExampleFeature()
    window, player = make_window(qtbot, settings, [feature])
    player.finish_loading(Path("/videos/film.mkv"), duration=100.0)
    context, slider = feature.context, window.controls.seek_slider
    blue = QColor(0, 0, 255)
    context.set_seekbar_markers([40.0, 20.0], group="notes", color=blue, labels=["b", "a"])
    assert slider.markers("example:notes") == [20.0, 40.0]
    assert slider.marker_colour("example:notes") == blue
    assert slider.hover_text(20_000).splitlines() == ["00:20", "00:20.000  a"]
    assert slider.hover_text(30_000) == "00:30"
    with pytest.raises(ValueError):
        context.set_seekbar_markers([1.0, 2.0], labels=["only one"])

    context.set_seekbar_range(30.0, 10.0, group="span")
    assert slider.range("example:span") == (10.0, 30.0)
    context.set_seekbar_range(None, None, group="span")
    assert slider.range("example:span") is None

    context.show_message("Hello from a plugin")
    assert window.video_area.message_label.text() == "Hello from a plugin"
    assert window.video_area.message_label.isVisible()
    window.close()


def test_broken_feature_does_not_stop_the_window(qtbot, settings) -> None:
    window, _player = make_window(qtbot, settings, [BrokenFeature(), ExampleFeature()])
    assert [feature.id for feature in window.features] == ["example"]
    window.close()


def test_builtin_features(qtbot, settings) -> None:
    window, _player = make_window(qtbot, settings, builtin_features())
    transcript, words, picture, bookmarks, audio = window.panels
    assert transcript.windowTitle() == "Transcript"
    assert words.windowTitle() == "Words"
    assert picture.windowTitle() == "Picture"
    assert bookmarks.windowTitle() == "Bookmarks"
    assert audio.windowTitle() == "Audio"
    # Words, Bookmarks and Audio start as tabs behind the transcript.
    assert window.tabifiedDockWidgets(transcript) == [words, bookmarks, audio]
    assert window.panel_action(bookmarks).shortcut().toString() == "Ctrl+B"
    assert window.panel_action(audio).shortcut().toString() == "A"
    for dock in (transcript, picture):
        assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    # The Picture panel sits under the transcript.
    assert picture.y() > transcript.y()
    assert window.panel_action(transcript).shortcut().toString() == "T"
    assert window.panel_action(picture).shortcut().toString() == "P"
    subtitles_menu = window.menu("Subtitles")
    texts = [action.text() for action in subtitles_menu.actions()]
    assert "&Find in subtitles…" in texts and "&Next hit" in texts
    # Keyboard focus starts on the video, so Space reaches the player, not the search field.
    assert window.focusWidget() is window.video_area.video_widget
    window.close()


def in_front(window: MainWindow, dock) -> bool:
    QApplication.processEvents()
    return dock.isVisible() and not dock.visibleRegion().isEmpty()


def test_a_panel_behind_a_tab_comes_forward_before_it_closes(qtbot, settings) -> None:
    window, _player = make_window(qtbot, settings, builtin_features())
    transcript, _words, _picture, bookmarks, _audio = window.panels
    action = window.panel_action(bookmarks)
    assert in_front(window, transcript) and not in_front(window, bookmarks)
    assert action.isChecked()  # open, behind the transcript

    action.trigger()
    assert in_front(window, bookmarks) and action.isChecked()
    action.trigger()
    assert bookmarks.isHidden() and not action.isChecked()
    assert in_front(window, transcript)
    window.close()


def test_a_panel_shown_again_opens_in_front_of_its_tabs(qtbot, settings) -> None:
    window, _player = make_window(qtbot, settings, builtin_features())
    transcript, words, _picture, _bookmarks, _audio = window.panels
    action = window.panel_action(transcript)
    action.trigger()  # in front: closes
    assert transcript.isHidden() and not action.isChecked()
    assert in_front(window, words)  # the next tab

    action.trigger()
    assert in_front(window, transcript) and action.isChecked()
    assert not in_front(window, words)
    window.close()


def test_the_panel_action_follows_the_dock(qtbot, settings) -> None:
    window, _player = make_window(qtbot, settings, builtin_features())
    _transcript, _words, picture, _bookmarks, _audio = window.panels
    action = window.panel_action(picture)
    picture.close()  # the dock's own close button
    assert not action.isChecked()
    picture.show()
    assert action.isChecked()
    window.close()


def test_the_panel_actions_match_the_panels_after_a_restart(qtbot, settings) -> None:
    """Panels closed at quit stay closed and unchecked; the others stay open and checked."""
    from tarkka.features.audio_meter import AudioMeterFeature
    from tarkka.features.waveform import WaveformFeature

    window, _player = make_window(qtbot, settings, builtin_features())
    transcript, words, picture, bookmarks, audio = window.panels
    picture.close()  # the dock's own close button
    window.panel_action(bookmarks).trigger()  # behind the transcript: comes forward
    window.panel_action(bookmarks).trigger()  # and closes
    assert picture.isHidden() and bookmarks.isHidden()
    (meter,) = (f for f in window.features if isinstance(f, AudioMeterFeature))
    (waveform,) = (f for f in window.features if isinstance(f, WaveformFeature))
    meter.action.trigger()  # off
    waveform.action.trigger()  # on
    window.close()

    again, _player = make_window(qtbot, settings, builtin_features())
    open_panels = {dock.windowTitle() for dock in again.panels if dock.isVisible()}
    assert open_panels == {transcript.windowTitle(), words.windowTitle(), audio.windowTitle()}
    for dock in again.panels:
        assert again.panel_action(dock).isChecked() == dock.isVisible(), dock.windowTitle()
    (meter,) = (f for f in again.features if isinstance(f, AudioMeterFeature))
    (waveform,) = (f for f in again.features if isinstance(f, WaveformFeature))
    assert not meter.action.isChecked() and meter.meter is not None and meter.meter.isHidden()
    assert waveform.action.isChecked()
    again.close()


def test_search_marks_the_seek_bar(qtbot, settings) -> None:
    feature = TranscriptFeature()
    window, player = make_window(qtbot, settings, [feature])
    player.finish_loading(Path("/videos/film.mkv"))
    track = SubtitleTrack(key="en", kind=TrackKind.EMBEDDED, status=TrackStatus.READY)
    track.set_cues([Cue.from_markup(10, 12, "red box"), Cue.from_markup(20, 22, "a red car")])
    window.subtitles.add_track(track)
    feature.panel.set_query("red")
    assert window.controls.seek_slider.markers() == [10.0, 20.0]
    window.close()


def test_onscreen_track_menu(qtbot, settings) -> None:
    window, player = make_window(qtbot, settings, [])
    player.finish_loading(
        Path("/videos/film.mkv"),
        tracks=[
            SubtitleTrackInfo(id=1, title="English", language="eng"),
            SubtitleTrackInfo(id=2, title="Rock & Roll", language="fin", forced=True),
        ],
    )
    menu = window.menu("Subtitles")
    labels = [action.text() for action in menu.actions() if action.isCheckable()]
    # "eng" is already part of "English"; "fin" is not part of "Rock & Roll".
    assert labels == ["Off", "English", "Rock && Roll (fin) [forced]"]
    choose_second = next(a for a in menu.actions() if a.data() == 2)
    choose_second.trigger()
    assert player.subtitle_track_id == 2
    assert choose_second.isChecked()
    off = next(a for a in menu.actions() if a.text() == "Off")
    off.trigger()
    assert player.subtitle_track_id is None
    # The control bar's subtitles button offers the same choices.
    button_menu = window.controls._subtitles_button.menu()
    assert [a.data() for a in button_menu.actions() if a.isCheckable()] == [None, 1, 2]
    window.close()


def test_onscreen_track_label_for_files() -> None:
    info = SubtitleTrackInfo(id=3, external=True, path=Path("/v/film.fi.srt"), image_based=True)
    assert onscreen_track_label(info) == "film.fi.srt [image]"


def test_fullscreen_hides_panels_and_layout_is_remembered(qtbot, settings) -> None:
    window, _player = make_window(qtbot, settings, [ExampleFeature()])
    (dock,) = window.panels
    assert dock.isVisible()
    window.enter_fullscreen()
    qtbot.waitUntil(window.isFullScreen, timeout=TIMEOUT_MS)
    assert not dock.isVisible()
    window.exit_fullscreen()
    qtbot.waitUntil(lambda: not window.isFullScreen(), timeout=TIMEOUT_MS)
    qtbot.waitUntil(dock.isVisible, timeout=TIMEOUT_MS)

    dock.hide()
    window.close()

    again, _player = make_window(qtbot, settings, [ExampleFeature()])
    (dock_again,) = again.panels
    assert not dock_again.isVisible()  # the hidden panel stays hidden
    again.close()


def test_feature_works_on_the_video_surface(qtbot, settings) -> None:
    feature = VideoExampleFeature()
    window, _player = make_window(qtbot, settings, [feature])
    area = window.video_area
    video = area.video_widget
    surface = feature.context.video
    assert surface.size() == video.size()
    assert surface.device_pixel_ratio() > 0

    # The overlay sits in its corner and follows resizes.
    assert feature.badge.parent() is area
    assert feature.badge.geometry().topRight() == QPoint(area.width() - 11, 10)
    window.resize(1000, 700)
    qtbot.waitUntil(lambda: feature.badge.x() == area.width() - 70, timeout=TIMEOUT_MS)
    feature.badge.setFixedSize(80, 20)
    assert feature.badge.x() == area.width() - 90

    # Mouse input arrives in the feature; consumed events stop there.
    centre = QPointF(video.width() / 2, video.height() / 2)
    wheel = QWheelEvent(
        centre, video.mapToGlobal(centre), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
    )  # fmt: skip
    QApplication.sendEvent(video, wheel)
    qtbot.mouseDClick(video, Qt.MouseButton.LeftButton)
    assert feature.recorder.events == [QEvent.Type.Wheel, QEvent.Type.MouseButtonDblClick]
    assert not window.isFullScreen()  # the double-click never reached the window

    # The feature's cursor gives way to fullscreen hiding and comes back.
    assert video.cursor().shape() == Qt.CursorShape.OpenHandCursor
    area.set_cursor_hidden(True)
    assert video.cursor().shape() == Qt.CursorShape.BlankCursor
    area.set_cursor_hidden(False)
    assert video.cursor().shape() == Qt.CursorShape.OpenHandCursor
    surface.set_cursor(None)
    assert video.cursor().shape() == Qt.CursorShape.ArrowCursor
    window.close()


# -- resize window to video (P3.5) ------------------------------------------------------


def test_window_keeps_its_size_by_default(qtbot, settings, tmp_path) -> None:
    window, player = make_window(qtbot, settings, [])
    film = tmp_path / "film.mkv"
    film.write_bytes(b"x")
    size_before = window.size()
    window.open_path(film)
    player.finish_loading(film, video_size=(400, 300))
    assert window.size() == size_before
    window.close()


def test_resize_window_to_video_when_opening(qtbot, settings, tmp_path) -> None:
    from tarkka.ui.main_window import KEY_RESIZE_TO_VIDEO

    window, player = make_window(qtbot, settings, [])
    label = "&Resize window to video when opening"
    action = next(a for a in window.menu("View").actions() if a.text() == label)
    action.trigger()
    film = tmp_path / "film.mkv"
    film.write_bytes(b"x")
    window.open_path(film)
    # Wider than the control bar's minimum width, which limits the window.
    player.finish_loading(film, video_size=(640, 360))
    area = window.video_area
    qtbot.waitUntil(lambda: (area.width(), area.height()) == (640, 360), timeout=TIMEOUT_MS)

    # A video larger than the screen: the window stays on the screen.
    window.open_path(film)
    player.finish_loading(film, video_size=(8000, 6000))
    available = window.screen().availableGeometry()
    qtbot.waitUntil(lambda: window.width() != 640, timeout=TIMEOUT_MS)
    assert window.width() <= available.width()
    assert window.height() <= available.height()
    window.close()
    assert settings.value(KEY_RESIZE_TO_VIDEO, type=bool) is True


def test_new_tabbed_panel_finds_its_tab_in_an_old_layout(qtbot, settings) -> None:
    """A layout saved before a panel existed must not leave the new panel stacked below."""
    from tarkka.features.picture import PictureFeature
    from tarkka.ui.main_window import KEY_PANELS

    class TabbedFeature(Feature):
        id = "tabbed"
        title = "Tabbed"

        def activate(self, context: FeatureContext) -> None:
            context.add_panel("list", QLabel("list"), "List", tabbed=True)

    old, _player = make_window(qtbot, settings, [TranscriptFeature(), PictureFeature()])
    old.close()
    settings.remove(KEY_PANELS)  # as saved by a version without the list of panels

    window, _player = make_window(
        qtbot, settings, [TranscriptFeature(), PictureFeature(), TabbedFeature()]
    )
    transcript, words, picture, tab = window.panels
    assert window.tabifiedDockWidgets(transcript) == [words, tab]

    # Once the layout knows the panel, the user's arrangement wins.
    window.splitDockWidget(picture, tab, Qt.Orientation.Vertical)
    assert window.tabifiedDockWidgets(transcript) == [words]
    window.close()
    again, _player = make_window(
        qtbot, settings, [TranscriptFeature(), PictureFeature(), TabbedFeature()]
    )
    transcript, words, _picture, tab = again.panels
    assert again.tabifiedDockWidgets(transcript) == [words]
    again.close()
