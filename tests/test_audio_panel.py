# SPDX-License-Identifier: GPL-3.0-or-later
"""The Audio panel and its equalizer sliders (with a fake player; ADR 0025)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QDockWidget

from tarkka.core.equalizer import EQUALIZER_BANDS, FLAT
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features import builtin_features
from tarkka.features.audio import AudioFeature
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer

ONE_K = [band.label for band in EQUALIZER_BANDS].index("1k")


@pytest.fixture
def window(qtbot, tmp_path: Path) -> Iterator[MainWindow]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    win = MainWindow(
        player,
        settings=settings,
        subtitles=SubtitleStore(player, tools=None),
        features=builtin_features(),
    )
    qtbot.addWidget(win)
    win.resize(1000, 700)
    win.show()
    qtbot.waitExposed(win)
    yield win
    win.close()


def audio_feature(window: MainWindow) -> AudioFeature:
    (feature,) = [f for f in window.features if isinstance(f, AudioFeature)]
    assert feature.panel is not None
    return feature


def dock(window: MainWindow, title: str) -> QDockWidget:
    (found,) = [d for d in window.panels if d.windowTitle() == title]
    return found


def in_front(dock: QDockWidget) -> bool:
    QApplication.processEvents()
    return dock.isVisible() and not dock.visibleRegion().isEmpty()


def test_sliders_set_the_gains_and_follow_the_player(window: MainWindow) -> None:
    panel = audio_feature(window).panel
    player = window.player
    assert [panel.value_text(i) for i in range(7)] == ["0"] * 7
    assert not panel.reset_button.isEnabled()

    panel.slider(ONE_K).setValue(5)
    assert player.equalizer_gains[ONE_K] == 5.0
    assert panel.value_text(ONE_K) == "+5"
    assert panel.reset_button.isEnabled()

    # Values the player reports (another feature, a preset) move the sliders.
    player.set_equalizer_gains((-12, 0, 0, 0, 0, 0, 3))
    assert panel.slider(0).value() == -12 and panel.value_text(0) == "-12"
    assert panel.slider(6).value() == 3
    assert panel.slider(ONE_K).value() == 0

    panel.reset_button.click()
    assert player.equalizer_gains == FLAT
    assert [panel.slider(i).value() for i in range(7)] == [0] * 7
    assert not panel.reset_button.isEnabled()


def test_bass_and_treble_are_the_outer_sliders(window: MainWindow) -> None:
    panel = audio_feature(window).panel
    first, last = panel.slider(0), panel.slider(len(EQUALIZER_BANDS) - 1)
    assert first.toolTip().startswith("Bass: below about 100 Hz")
    assert last.toolTip().startswith("Treble: above about 8 kHz")
    assert (first.minimum(), first.maximum()) == (-12, 12)
    assert first.orientation() == Qt.Orientation.Vertical
    # Panel controls never take the keyboard from the player.
    assert first.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert panel.reset_button.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_reset_equalizer_in_the_audio_menu(window: MainWindow) -> None:
    window.player.set_equalizer_gains((0, 0, 0, 6, 0, 0, 0))
    (action,) = [a for a in window.menu("Audio").actions() if a.text() == "Reset &equalizer"]
    action.trigger()
    assert window.player.equalizer_gains == FLAT


def test_a_brings_the_panel_forward_and_closing_it_shows_the_transcript(
    qtbot, window: MainWindow
) -> None:
    audio, transcript = dock(window, "Audio"), dock(window, "Transcript")
    assert window.tabifiedDockWidgets(transcript) == [dock(window, "Bookmarks"), audio]
    assert in_front(transcript) and not in_front(audio)

    qtbot.keyClick(window.video_area.video_widget, Qt.Key.Key_A)
    assert in_front(audio)
    qtbot.keyClick(window.video_area.video_widget, Qt.Key.Key_A)
    assert audio.isHidden()
    # Back to the panel it is a tab of, not to Qt's neighbouring tab.
    assert in_front(transcript)
