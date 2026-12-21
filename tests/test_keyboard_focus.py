# SPDX-License-Identifier: GPL-3.0-or-later
"""Clicks on the player's controls give the keys back to the player.

A panel's text field (the transcript's search field, the Words panel's
filter) keeps the keyboard focus after typing, so Space types a space
there. A click on the video, a transcript line, the waveform strip or the
control bar moves the focus to the video, where single-key shortcuts reach
the player.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.api import Feature, FeatureContext
from tarkka.features.transcript import TranscriptFeature
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer


class LaneFeature(Feature):
    """A feature with one lane that is always shown, so the strip is."""

    id = "lane"
    title = "Lane"

    def activate(self, context: FeatureContext) -> None:
        self.lane = context.add_timeline_lane(lambda *args: None)
        self.lane.set_visible(True)


@pytest.fixture
def window(qtbot, tmp_path: Path) -> Iterator[tuple[MainWindow, TranscriptFeature]]:
    player = FakePlayer()
    transcript = TranscriptFeature()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    win = MainWindow(
        player,
        settings=settings,
        subtitles=SubtitleStore(player, tools=None),
        features=[transcript, LaneFeature()],
    )
    qtbot.addWidget(win)
    win.resize(1000, 700)
    win.show()
    qtbot.waitExposed(win)
    player.finish_loading(Path("/videos/film.mkv"))  # enables the seek bar
    qtbot.waitUntil(win.timeline.isVisible)
    yield win, transcript
    win.close()


def text_fields(transcript: TranscriptFeature) -> list[QLineEdit]:
    assert transcript.panel is not None and transcript.words is not None
    return [transcript.panel._search, transcript.words._filter]


def click(widget: QWidget, button: Qt.MouseButton = Qt.MouseButton.LeftButton) -> None:
    """A click sent to the widget itself, wherever it is (also a hidden one)."""
    position = QPointF(5, widget.height() / 2)
    for kind, buttons in (
        (QEvent.Type.MouseButtonPress, button),
        (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
    ):
        event = QMouseEvent(
            kind, position, widget.mapToGlobal(position), button, buttons,
            Qt.KeyboardModifier.NoModifier,
        )  # fmt: skip
        QApplication.sendEvent(widget, event)


def test_the_window_starts_with_the_keys_on_the_video(window) -> None:
    win, _transcript = window
    assert win.focusWidget() is win.video_area.video_widget


@pytest.mark.parametrize("field", [0, 1], ids=["search", "words filter"])
def test_clicks_on_the_strip_and_the_control_bar_take_the_keys_from_a_text_field(
    window, field: int
) -> None:
    win, transcript = window
    video = win.video_area.video_widget
    controls = win.controls
    targets: list[QWidget] = [
        win.timeline,
        win.timeline._height_slider,
        controls.seek_slider,
        controls._play_button,
        controls._volume_slider,
        controls,  # the bar between its controls
    ]
    text = text_fields(transcript)[field]
    for target in targets:
        text.setFocus()
        assert win.focusWidget() is text
        click(target)
        assert win.focusWidget() is video, target
    # The right button too (it opens the strip's menu).
    text.setFocus()
    click(win.timeline, Qt.MouseButton.RightButton)
    assert win.focusWidget() is video


def test_a_real_click_on_the_seek_bar_takes_the_keys(window) -> None:
    win, transcript = window
    search = text_fields(transcript)[0]
    search.setFocus()
    slider = win.controls.seek_slider
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(20, slider.height() // 2))
    assert win.focusWidget() is win.video_area.video_widget


def test_other_clicks_leave_the_keys_in_the_text_field(window) -> None:
    win, transcript = window
    search = text_fields(transcript)[0]
    search.setFocus()
    assert transcript.panel is not None
    click(transcript.panel._options_button)  # a panel's own control
    assert win.focusWidget() is search


def test_a_feature_widget_in_the_control_bar_takes_the_keys(window) -> None:
    win, transcript = window
    indicator = QWidget()
    indicator.setFixedSize(20, 20)
    win.controls.add_feature_widget(indicator)
    indicator.show()
    search = text_fields(transcript)[0]
    search.setFocus()
    click(indicator)
    assert win.focusWidget() is win.video_area.video_widget
