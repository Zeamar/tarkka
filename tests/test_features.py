# SPDX-License-Identifier: GPL-3.0-or-later
"""The feature module interface as hosted by the main window (with a fake player)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QLabel

from tarkka.core.player import SubtitleTrackInfo
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features import builtin_features
from tarkka.features.api import Feature, FeatureContext, PanelArea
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


def test_broken_feature_does_not_stop_the_window(qtbot, settings) -> None:
    window, _player = make_window(qtbot, settings, [BrokenFeature(), ExampleFeature()])
    assert [feature.id for feature in window.features] == ["example"]
    window.close()


def test_builtin_transcript_feature(qtbot, settings) -> None:
    window, _player = make_window(qtbot, settings, builtin_features())
    (dock,) = window.panels
    assert dock.windowTitle() == "Transcript"
    assert window.dockWidgetArea(dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert dock.toggleViewAction().shortcut().toString() == "T"
    subtitles_menu = window.menu("Subtitles")
    texts = [action.text() for action in subtitles_menu.actions()]
    assert "&Find in subtitles…" in texts and "&Next hit" in texts
    # Keyboard focus starts on the video, so Space reaches the player, not the search field.
    assert window.focusWidget() is window.video_area.video_widget
    window.close()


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
