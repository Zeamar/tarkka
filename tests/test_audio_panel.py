# SPDX-License-Identifier: GPL-3.0-or-later
"""The Audio panel: clean-up filters and equalizer (with a fake player; ADR 0025, 0027)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QDockWidget

from tarkka.core.audio_cleanup import CLEANUP_OFF, AudioCleanup, NoiseReduction
from tarkka.core.equalizer import EQUALIZER_BANDS, EQUALIZER_PRESETS, FLAT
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


def test_presets_set_the_gains_and_show_which_one_is_in_use(window: MainWindow) -> None:
    panel = audio_feature(window).panel
    player = window.player
    box = panel.preset_box
    assert [box.itemText(i) for i in range(box.count())] == [p.name for p in EQUALIZER_PRESETS]
    assert box.currentText() == "Flat"
    assert box.focusPolicy() == Qt.FocusPolicy.NoFocus

    speech = [p.name for p in EQUALIZER_PRESETS].index("Clearer speech")
    preset = EQUALIZER_PRESETS[speech]
    box.activated.emit(speech)  # chosen from the list
    assert player.equalizer_gains == preset.gains
    assert panel.slider(0).value() == round(preset.gains[0])
    assert box.currentText() == "Clearer speech"
    assert box.itemData(speech, Qt.ItemDataRole.ToolTipRole) == preset.description

    # A moved slider: no preset's gains, so the box shows "Custom".
    panel.slider(ONE_K).setValue(3)
    assert box.currentIndex() == -1 and box.placeholderText() == "Custom"
    # Gains that happen to be a preset's show it.
    player.set_equalizer_gains(preset.gains)
    assert box.currentText() == "Clearer speech"
    panel.reset_button.click()
    assert box.currentText() == "Flat"


def test_clean_up_controls_set_the_filters_and_follow_the_player(window: MainWindow) -> None:
    panel = audio_feature(window).panel
    player = window.player
    rumble, hum, noise = panel.rumble_box, panel.hum_box, panel.noise_box
    assert not rumble.isChecked() and rumble.text() == "Cut below 80 Hz"
    assert [hum.itemText(i) for i in range(hum.count())] == ["Off", "50 Hz", "60 Hz"]
    assert [noise.itemText(i) for i in range(noise.count())] == ["Off", "Light", "Strong"]
    assert hum.currentText() == "Off" and noise.currentText() == "Off"
    for control in (rumble, hum, noise):
        assert control.focusPolicy() == Qt.FocusPolicy.NoFocus

    rumble.click()
    assert player.audio_cleanup == AudioCleanup(rumble=True)
    hum.activated.emit(2)
    noise.activated.emit(1)
    assert player.audio_cleanup == AudioCleanup(rumble=True, hum=60, noise=NoiseReduction.LIGHT)
    # The equalizer is left as it was.
    assert player.equalizer_gains == FLAT

    player.set_audio_cleanup(AudioCleanup(hum=50, noise=NoiseReduction.STRONG))
    assert not rumble.isChecked()
    assert hum.currentText() == "50 Hz" and noise.currentText() == "Strong"
    player.set_audio_cleanup(CLEANUP_OFF)
    assert hum.currentText() == "Off" and noise.currentText() == "Off"


def test_reset_equalizer_in_the_audio_menu(window: MainWindow) -> None:
    window.player.set_equalizer_gains((0, 0, 0, 6, 0, 0, 0))
    (action,) = [a for a in window.menu("Audio").actions() if a.text() == "Reset &equalizer"]
    action.trigger()
    assert window.player.equalizer_gains == FLAT


def test_a_brings_the_panel_forward_and_closing_it_shows_the_transcript(
    qtbot, window: MainWindow
) -> None:
    audio, transcript = dock(window, "Audio"), dock(window, "Transcript")
    tabs = [dock(window, "Words"), dock(window, "Bookmarks"), audio]
    assert window.tabifiedDockWidgets(transcript) == tabs
    assert in_front(transcript) and not in_front(audio)

    qtbot.keyClick(window.video_area.video_widget, Qt.Key.Key_A)
    assert in_front(audio)
    qtbot.keyClick(window.video_area.video_widget, Qt.Key.Key_A)
    assert audio.isHidden()
    # Back to the panel it is a tab of, not to Qt's neighbouring tab.
    assert in_front(transcript)
