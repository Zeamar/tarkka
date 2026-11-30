# SPDX-License-Identifier: GPL-3.0-or-later
"""The audio level meter: ballistics, widget and feature, with a fake player."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt

from tarkka.core.media_info import AudioLevels, ChannelLevel
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.audio_meter import AudioMeterFeature
from tarkka.features.audio_meter.ballistics import (
    FLOOR_DB,
    PEAK_HOLD_SECONDS,
    RELEASE_DB_PER_SECOND,
    MeterBallistics,
    clamp_db,
)
from tarkka.features.audio_meter.feature import PROBLEM_MESSAGE_MS, channel_names
from tarkka.features.audio_meter.meter import (
    GREEN,
    METER_WIDTH,
    PEAK,
    LevelMeter,
    dimmed,
    fraction,
)
from tarkka.ui.main_window import MainWindow
from tests.fakes import DEFAULT_AUDIO_TRACK, FakePlayer, default_media_info

STEREO = AudioLevels((ChannelLevel(-6.0, -9.0), ChannelLevel(-math.inf, -math.inf)))


def levels(*pairs: tuple[float, float]) -> AudioLevels:
    return AudioLevels(tuple(ChannelLevel(peak, rms) for peak, rms in pairs))


# -- ballistics ------------------------------------------------------------------


def test_clamp_db() -> None:
    assert clamp_db(-math.inf) == FLOOR_DB
    assert clamp_db(-100.0) == FLOOR_DB
    assert clamp_db(-12.5) == -12.5
    assert clamp_db(3.0) == 0.0
    assert clamp_db(math.nan) == FLOOR_DB


def test_bars_rise_at_once_and_fall_steadily() -> None:
    ballistics = MeterBallistics()
    assert ballistics.idle
    ballistics.feed(STEREO, now=10.0)
    left, right = ballistics.channels
    assert (left.rms_db, left.peak_db, left.hold_db) == (-9.0, -6.0, -6.0)
    assert (right.rms_db, right.peak_db, right.hold_db) == (FLOOR_DB, FLOOR_DB, FLOOR_DB)
    assert not ballistics.idle

    # A quieter reading does not pull the bars down at once.
    ballistics.feed(levels((-30.0, -30.0), (-60.0, -60.0)), now=10.1)
    left = ballistics.channels[0]
    assert left.rms_db == pytest.approx(-9.0 - RELEASE_DB_PER_SECOND * 0.1)
    assert left.peak_db == pytest.approx(-6.0 - RELEASE_DB_PER_SECOND * 0.1)
    # The mark stays at the highest peak ...
    assert left.hold_db == -6.0
    ballistics.advance(10.0 + PEAK_HOLD_SECONDS)
    assert ballistics.channels[0].hold_db == -6.0
    # ... and then falls at the same rate, never below the peak bar.
    ballistics.advance(10.0 + PEAK_HOLD_SECONDS + 0.5)
    left = ballistics.channels[0]
    assert left.hold_db == pytest.approx(-6.0 - RELEASE_DB_PER_SECOND * 0.5)
    assert left.hold_db >= left.peak_db >= left.rms_db
    ballistics.advance(20.0)
    assert ballistics.idle


def test_a_short_sound_between_quiet_readings_shows() -> None:
    """Every reading counts: a beep in one audio frame raises bars and mark."""
    ballistics = MeterBallistics()
    quiet, beep = levels((-34.4, -37.5)), levels((-21.0, -29.0))
    for index, reading in enumerate([quiet, quiet, beep, quiet, quiet]):
        ballistics.feed(reading, now=index * 0.023)
    (mono,) = ballistics.channels
    assert mono.hold_db == -21.0
    assert mono.peak_db == pytest.approx(-21.0 - RELEASE_DB_PER_SECOND * 0.046)
    assert mono.rms_db == pytest.approx(-29.0 - RELEASE_DB_PER_SECOND * 0.046)


def test_a_new_channel_count_starts_afresh() -> None:
    ballistics = MeterBallistics()
    ballistics.feed(STEREO, now=0.0)
    ballistics.feed(levels((-20.0, -24.0)), now=0.04)
    (mono,) = ballistics.channels
    assert (mono.rms_db, mono.peak_db) == (-24.0, -20.0)
    ballistics.clear()
    assert ballistics.channels == []


# -- widget ----------------------------------------------------------------------


def test_meter_widget_draws_bars_and_status(qtbot) -> None:
    meter = LevelMeter()
    qtbot.addWidget(meter)
    meter.resize(meter.sizeHint())
    assert meter.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert fraction(FLOOR_DB) == 0.0 and fraction(0.0) == 1.0
    meter.show_levels(STEREO, now=1.0)
    assert len(meter.channels) == 2
    assert meter.animating
    assert not meter.grab().isNull()  # paints bars
    meter.advance(100.0)
    assert not meter.animating  # nothing moves any more
    meter.set_status("no audio")
    assert meter.channels == []
    assert not meter.grab().isNull()  # paints the text

    with qtbot.waitSignal(meter.clicked, timeout=1000):
        qtbot.mouseClick(meter, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))


def test_six_bars_are_equally_thick(qtbot) -> None:
    """5.1 audio: six bars of whole, equal pixel heights, in channel order."""
    meter = LevelMeter()
    qtbot.addWidget(meter)
    meter.resize(METER_WIDTH, 30)
    meter.show_levels(levels(*((peak, peak - 3) for peak in (-12, -18, -24, -30, -36, -42))))
    image = meter.grab().toImage()
    x = 6  # inside every bar
    runs: list[int] = []
    previous = False
    for y in range(image.height()):
        lit = image.pixelColor(x, y) == GREEN
        if lit and not previous:
            runs.append(0)
        if lit:
            runs[-1] += 1
        previous = lit
    assert len(runs) == 6
    assert len(set(runs)) == 1


def test_peak_mark_touches_the_peak_bar(qtbot) -> None:
    """The mark sits at the end of the dim peak bar, the bright RMS bar is shorter."""
    meter = LevelMeter()
    qtbot.addWidget(meter)
    meter.resize(METER_WIDTH, 24)
    meter.show_levels(levels((-30.0, -36.0)), now=1.0)
    image = meter.grab().toImage()
    y = image.height() // 2
    row = [image.pixelColor(x, y) for x in range(image.width())]
    mark = [x for x, c in enumerate(row) if c == PEAK]
    assert mark, "no peak mark"
    # Right before the mark: the dim peak bar, no gap of background.
    assert row[mark[0] - 1] == dimmed(GREEN)
    # Further left: the bright RMS bar.
    assert row[mark[0] - 12] == GREEN


# -- feature ---------------------------------------------------------------------


@pytest.fixture
def setup(qtbot, tmp_path: Path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    feature = AudioMeterFeature()
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    yield win, player, feature, settings
    win.close()


def message(win: MainWindow) -> str:
    label = win.video_area.message_label
    return label.text() if label.isVisible() else ""


def open_file(player: FakePlayer, name: str = "film.mkv", **changes):
    path = Path("/videos") / name
    player.load(path)
    info = replace(default_media_info(path, 60.0, (640, 360), []), **changes)
    player.finish_loading(path, media_info=info)
    return info


def test_meter_sits_on_the_control_bar_and_measures(setup) -> None:
    win, player, feature, _settings = setup
    meter = feature.meter
    assert meter.parent() is win.controls
    assert meter.isVisible()
    assert player.audio_metering
    layout = win.controls.layout()
    assert layout.indexOf(meter) == layout.indexOf(win.controls._volume_slider) + 1

    open_file(player)
    assert meter.status == ""
    player.report_audio_levels(STEREO)
    assert [c.rms_db for c in meter.channels] == [-9.0, FLOOR_DB]
    assert message(win) == ""  # nothing to say about audio that plays


def test_file_without_audio_is_announced(setup) -> None:
    win, player, feature, _settings = setup
    open_file(player, audio_tracks=())
    assert feature.meter.status == "no audio"
    assert message(win) == "No audio track"
    assert win.video_area.message_label._timer.interval() == PROBLEM_MESSAGE_MS

    # Announced once per file, not on every change of the information.
    win.video_area.message_label.hide()
    player.report_media_info(replace(player.media_info, container="MP4"))
    assert message(win) == ""
    # The next file without audio is announced again.
    open_file(player, "other.mkv", audio_tracks=())
    assert message(win) == "No audio track"
    # A file with audio clears the status.
    open_file(player, "third.mkv")
    assert feature.meter.status == ""


def test_audio_that_turns_out_undecodable_is_announced(setup) -> None:
    win, player, feature, _settings = setup
    info = open_file(player)
    assert message(win) == ""
    # The engine deselects the track once its decoder fails.
    failed = replace(DEFAULT_AUDIO_TRACK, selected=False, decodable=False, codec="")
    player.report_media_info(replace(info, audio_tracks=(failed,)))
    assert feature.meter.status == "can't decode"
    assert message(win) == "Audio cannot be decoded: unknown codec"


def test_failed_audio_device(setup) -> None:
    win, player, feature, _settings = setup
    deselected = replace(DEFAULT_AUDIO_TRACK, selected=False, decodable=True)
    open_file(player, audio_tracks=(deselected,), audio_output="", audio_output_failed=True)
    assert feature.meter.status == "no output"
    assert message(win) == "No audio output: the audio device could not be opened"


def test_view_menu_hides_the_meter_and_stops_measuring(setup, qtbot) -> None:
    win, player, feature, settings = setup
    action = next(a for a in win.menu("View").actions() if a.text() == "Audio &level meter")
    assert action.isCheckable() and action.isChecked()
    action.trigger()
    assert not feature.meter.isVisible()
    assert not player.audio_metering
    assert settings.value("features/audio_meter/visible", type=bool) is False
    action.trigger()
    assert feature.meter.isVisible()
    assert player.audio_metering


def test_meter_starts_hidden_when_it_was_hidden(qtbot, tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("features/audio_meter/visible", False)
    player = FakePlayer()
    feature = AudioMeterFeature()
    win = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(win)
    win.show()
    assert not feature.meter.isVisible()
    assert not player.audio_metering
    win.close()


def test_clicking_the_meter_explains_it(setup, qtbot) -> None:
    win, player, feature, _settings = setup
    open_file(player)
    player.play()
    feature.explain()
    assert message(win) == "Audio level: silent"
    player.report_audio_levels(STEREO)
    player.set_muted(True)
    qtbot.mouseClick(feature.meter, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert message(win) == "Audio level (RMS): L -9 dB · R silent – Tarkka is muted"
    player.set_muted(False)
    player.set_volume(0)
    feature.explain()
    assert message(win).endswith("– Tarkka's volume is 0")

    open_file(player, "silent.mkv", audio_tracks=())
    win.video_area.message_label.hide()
    feature.explain()
    assert message(win) == "No audio track"


def test_channel_names() -> None:
    assert channel_names(1) == ["Mono"]
    assert channel_names(2) == ["L", "R"]
    assert channel_names(6) == ["1", "2", "3", "4", "5", "6"]


def test_meter_is_cleared_when_another_file_opens(setup) -> None:
    _win, player, feature, _settings = setup
    open_file(player)
    player.report_audio_levels(STEREO)
    player.load(Path("/videos/next.mkv"))
    assert feature.meter.channels == []


def test_deactivating_stops_measuring(setup) -> None:
    _win, player, feature, _settings = setup
    feature.deactivate()
    assert not player.audio_metering
