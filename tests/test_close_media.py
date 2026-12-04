# SPDX-License-Identifier: GPL-3.0-or-later
"""File → Close: the window and every feature return to the no-file state (fake player)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QKeySequence

from tarkka.core.bookmarks import read_bookmark_file, sidecar_path
from tarkka.core.media_info import AudioLevels, ChannelLevel
from tarkka.core.player import SubtitleTrackInfo
from tarkka.core.speed import format_speed
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.core.timefmt import UNKNOWN_TIME
from tarkka.core.view import FIT
from tarkka.features import Feature
from tarkka.features.audio_meter import AudioMeterFeature
from tarkka.features.bookmarks import BookmarksFeature
from tarkka.features.loop import LoopFeature
from tarkka.features.media_info import MediaInfoFeature
from tarkka.features.picture import PictureFeature
from tarkka.features.screenshot import ScreenshotFeature
from tarkka.features.transcript import TranscriptFeature
from tarkka.ui.main_window import APP_NAME, MainWindow
from tests.fakes import FakePlayer

TIMEOUT_MS = 5000
DVD_TRACKS = [
    SubtitleTrackInfo(id=1, language="dan", codec="dvd_subtitle", stream_index=2, image_based=True),
    SubtitleTrackInfo(id=2, language="eng", codec="dvd_subtitle", stream_index=3, image_based=True),
]


class Setup:
    """A window with the built-in features (bookmarks in a temporary folder)."""

    def __init__(self, qtbot, tmp_path: Path) -> None:
        self.qtbot = qtbot
        self.video = tmp_path / "videos" / "film.mkv"
        self.video.parent.mkdir()
        self.video.write_bytes(b"video" * 1000)
        self.player = FakePlayer()
        self.transcript = TranscriptFeature()
        self.picture = PictureFeature()
        self.bookmarks = BookmarksFeature(data_dir=tmp_path / "data")
        self.media_info = MediaInfoFeature()
        self.meter = AudioMeterFeature()
        features: list[Feature] = [
            self.transcript,
            self.picture,
            LoopFeature(),
            ScreenshotFeature(),
            self.bookmarks,
            self.media_info,
            self.meter,
        ]
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        self.window = MainWindow(
            self.player,
            settings=settings,
            subtitles=SubtitleStore(self.player, tools=None),
            features=features,
        )
        qtbot.addWidget(self.window)
        self.window.resize(900, 600)
        self.window.show()
        qtbot.waitExposed(self.window)

    def open(self) -> None:
        self.window.open_path(self.video)
        self.player.finish_loading(self.video, duration=600.0, tracks=DVD_TRACKS)
        self.player.select_subtitle_track(1)
        store = self.bookmarks.store
        assert store is not None
        self.qtbot.waitUntil(lambda: store.loaded, timeout=TIMEOUT_MS)

    def onscreen_choices(self) -> list[tuple[str, bool]]:
        """The control bar's subtitle menu: (text, enabled) of each track choice."""
        menu = self.window.controls._subtitles_button.menu()
        return [(a.text(), a.isEnabled()) for a in menu.actions() if not a.isSeparator()][:-1]

    def menu_bar_choices(self) -> list[str]:
        actions = self.window.menu("Subtitles").actions()
        end = next(index for index, action in enumerate(actions) if action.isSeparator())
        return [action.text() for action in actions[:end]]


@pytest.fixture
def setup(qtbot, tmp_path: Path) -> Iterator[Setup]:
    instance = Setup(qtbot, tmp_path)
    yield instance
    instance.window.close()


def test_close_action_and_shortcut(setup: Setup) -> None:
    action = setup.window._close_action
    assert action in setup.window.menu("File").actions()
    assert QKeySequence("Ctrl+W") in action.shortcuts()
    assert action in setup.window.actions()  # the shortcut works in fullscreen too
    assert not action.isEnabled()  # nothing to close yet
    setup.window.close_media()  # harmless with nothing open
    assert setup.window.windowTitle() == APP_NAME
    setup.open()
    assert action.isEnabled()


def test_close_resets_every_per_file_state(setup: Setup, qtbot) -> None:
    window, player = setup.window, setup.player
    slider = window.controls.seek_slider
    setup.open()

    # Per-file state everywhere: subtitle menus, transcript and search hits,
    # a bookmark, an A–B loop, a zoomed view, media information and levels.
    assert setup.onscreen_choices()[1:] == [
        ("Track 1 (dan) [image]", True),
        ("Track 2 (eng) [image]", True),
    ]
    track = SubtitleTrack(key="gen", kind=TrackKind.GENERATED, status=TrackStatus.READY)
    track.set_cues([Cue.from_markup(10, 12, "red box"), Cue.from_markup(20, 22, "a red car")])
    window.subtitles.add_track(track)
    transcript = setup.transcript.panel
    assert transcript is not None
    transcript.select_track("gen")
    transcript.set_query("red")
    player.report_position(83.5)
    assert setup.bookmarks.add() is not None
    player.set_ab_loop(10.0, 20.0)
    assert slider.markers("transcript:hits") == [10.0, 20.0]
    assert slider.markers("bookmarks:") == [83.5]
    assert slider.range("loop:") == (10.0, 20.0)
    zoom = setup.picture.zoom
    assert zoom is not None
    zoom.zoom_in()
    assert player.video_view != FIT
    setup.media_info.show()
    dialog = setup.media_info.dialog
    assert dialog is not None and "film.mkv" in dialog.windowTitle()
    player.play()
    player.set_audio_metering(True)
    player.report_audio_levels(AudioLevels((ChannelLevel(-6.0, -9.0), ChannelLevel(-6.0, -9.0))))
    meter = setup.meter.meter
    assert meter is not None and meter.channels
    window.set_speed(2.0)

    window._close_action.trigger()

    assert not player.has_media and player.paused
    # The window: title, hint, controls, close action.
    assert window.windowTitle() == APP_NAME
    assert window.video_area._hint.isVisibleTo(window)
    controls = window.controls
    assert not slider.isEnabled() and not controls._play_button.isEnabled()
    assert controls._position_label.text() == UNKNOWN_TIME
    assert controls._duration_label.text() == UNKNOWN_TIME
    assert not window._close_action.isEnabled()
    # The seek bar: no marks or loop left by any feature.
    assert slider.markers() == []
    assert slider.range("loop:") is None
    assert player.ab_loop == (None, None)
    # Subtitle menus in the menu bar and on the control bar: only "Off", disabled.
    assert setup.onscreen_choices() == [("Off", False)]
    assert setup.menu_bar_choices() == ["Off"]
    # Transcript: no tracks, nothing to list, no hits.
    assert window.subtitles.tracks == [] and window.subtitles.media_path is None
    assert transcript.track is None and transcript.hits == []
    assert transcript._tracks_combo.count() == 0
    assert transcript._message.text().startswith("No subtitles.")
    # Bookmarks: empty panel, nothing to add to; the bookmark stays saved.
    panel = setup.bookmarks.panel
    assert panel is not None and panel._bookmarks == [] and not panel._add_button.isEnabled()
    assert setup.bookmarks.store is not None and setup.bookmarks.store.video is None
    setup.bookmarks.store.shutdown()
    assert [mark.time for mark in read_bookmark_file(sidecar_path(setup.video)).bookmarks] == [83.5]
    # Media information: no file; the meter: no levels and no status.
    assert dialog.windowTitle() == "Media information"
    assert not dialog._copy_button.isEnabled()
    assert meter.channels == [] and meter.status == ""
    # The picture: fitted again; normal speed.
    assert zoom.view == FIT and player.video_view == FIT
    assert player.speed == 1.0 and window.controls.speed_button.text() == format_speed(1.0)


def test_the_next_file_opens_as_after_start_up(setup: Setup, tmp_path: Path) -> None:
    setup.open()
    setup.bookmarks.add()
    setup.window.close_media()
    other = tmp_path / "videos" / "other.mkv"
    other.write_bytes(b"other" * 1000)
    setup.window.open_path(other)
    assert setup.window._close_action.isEnabled()  # also while the file is opening
    setup.player.finish_loading(other, duration=60.0)
    assert setup.window.windowTitle() == f"other.mkv — {APP_NAME}"
    assert setup.window.controls.seek_slider.isEnabled()
    panel = setup.bookmarks.panel
    assert panel is not None and panel._add_button.isEnabled() and panel._bookmarks == []


def test_a_file_that_cannot_be_played_also_resets_the_window(
    setup: Setup, tmp_path: Path, monkeypatch
) -> None:
    """The file it replaced is gone too: nothing of it may stay in the panels."""
    messages: list[str] = []
    monkeypatch.setattr(
        "tarkka.ui.main_window.QMessageBox.warning", lambda *args: messages.append(args[2])
    )
    setup.open()
    setup.bookmarks.add()
    broken = tmp_path / "videos" / "broken.mkv"
    broken.write_bytes(b"broken")
    setup.window.open_path(broken)
    setup.player.fail_loading("Could not play broken.mkv: the file format is not recognised.")
    assert messages == ["Could not play broken.mkv: the file format is not recognised."]
    assert setup.window.windowTitle() == APP_NAME
    assert not setup.window._close_action.isEnabled()
    assert setup.window.controls.seek_slider.markers() == []
    panel = setup.bookmarks.panel
    assert panel is not None and panel._bookmarks == [] and not panel._add_button.isEnabled()
    assert setup.window.subtitles.tracks == []
    assert setup.onscreen_choices() == [("Off", False)]
