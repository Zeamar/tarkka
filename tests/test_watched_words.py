# SPDX-License-Identifier: GPL-3.0-or-later
"""Watched words in the transcript panel and the window (ADR 0040, fake player)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QAction, QColor

from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.core.subtitles.watch import WordWatcher, parse_watch_list
from tarkka.features import builtin_features
from tarkka.features.api import FeatureSettings
from tarkka.features.transcript import TranscriptFeature
from tarkka.features.transcript.delegates import WATCH_COLOUR
from tarkka.features.transcript.feature import KEY_WATCH_ENABLED, KEY_WATCH_LIST
from tarkka.features.transcript.panel import TranscriptPanel
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer

LINE_COUNT = 60
STEP = 5.0  # line n runs from n * STEP + 1 for 3 seconds


def make_track(key: str, language: str, words: dict[int, str]) -> SubtitleTrack:
    cues = [
        Cue.from_markup(n * STEP + 1, n * STEP + 4, words.get(n, f"{language} line {n}"))
        for n in range(LINE_COUNT)
    ]
    return SubtitleTrack(
        key=key, kind=TrackKind.EMBEDDED, language=language, status=TrackStatus.READY, cues=cues
    )


def start(n: int) -> float:
    return n * STEP + 1


# -- the panel -------------------------------------------------------------------


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def store(player: FakePlayer, qapp) -> Iterator[SubtitleStore]:
    store = SubtitleStore(player, tools=None)
    yield store
    store.shutdown()


@pytest.fixture
def make_panel(qtbot, player, store, tmp_path: Path):
    settings = FeatureSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), "t")

    def make(entries: str, *tracks: SubtitleTrack, width: int = 320):
        watcher = WordWatcher(store, store)
        watcher.set_entries(parse_watch_list(entries))
        player.finish_loading(Path("/videos/film.mkv"))
        for track in tracks:
            store.add_track(track)
        panel = TranscriptPanel(player, store, settings, watcher=watcher)
        qtbot.addWidget(panel)
        panel.resize(width, 480)
        panel.show()
        qtbot.waitExposed(panel)
        qtbot.waitUntil(lambda: not watcher.busy)
        return panel, watcher

    return make


def test_the_row_names_only_the_entries_found(qtbot, make_panel) -> None:
    english = make_track("en", "eng", {3: "an Amiga", 8: "AMIGA", 20: "a computer"})
    panel, watcher = make_panel("Commodore 64\ncomputer\nAmiga\nSpectrum", english)
    row = panel._watch_row
    assert row.isVisible()
    assert [(item.entry.label, item.lines) for item in row.found] == [
        ("Amiga", 2),  # most lines first
        ("computer", 1),
    ]
    assert row.shown_count == 2 and not row.more_button.isVisible()
    assert "Amiga</a> (2)" in row._label.text()

    watcher.set_enabled(False)
    assert not row.isVisible()  # nothing found while watching is off


def test_the_row_stays_one_line_and_the_rest_is_in_a_menu(qtbot, make_panel) -> None:
    words = {n: f"word{n:02d}" for n in range(12)}
    entries = "\n".join(f"word{n:02d}" for n in range(12))
    panel, _watcher = make_panel(entries, make_track("en", "eng", words), width=260)
    row = panel._watch_row
    assert 0 < row.shown_count < 12
    button = row.more_button
    assert button.isVisible()
    assert button.text() == f"+{12 - row.shown_count} more"
    menu = button.menu()
    assert [action.text() for action in menu.actions()] == [f"word{n:02d} (1)" for n in range(12)]
    assert row.height() < 2 * row.fontMetrics().height() + 12

    panel.resize(2000, 480)
    qtbot.waitUntil(lambda: row.shown_count == 12)
    assert not button.isVisible()


def test_clicking_an_entry_searches_for_it(qtbot, make_panel) -> None:
    english = make_track("en", "eng", {3: "the art of it", 9: "the party"})
    finnish = make_track("fi", "fin", {4: "Art"})
    panel, _watcher = make_panel('"art"\nparty', english, finnish)
    panel.select_track("en")
    row = panel._watch_row
    assert [item.entry.text for item in row.found] == ['"art"', "party"]

    row._on_link("1")  # party: only in the panel's track
    assert panel._search.text() == "party"
    assert [hit.cue_index for hit in panel.hits] == [9]
    assert not panel._search_all

    row._on_link("0")  # "art" is also in the Finnish track: search them all
    assert panel._search.text() == '"art"'
    assert [(hit.track.key, hit.cue_index) for hit in panel.hits] == [("en", 3), ("fi", 4)]
    assert panel._search_all

    row.more_button.menu().actions()[1].trigger()
    assert panel._search.text() == "party"


def test_lines_with_watched_words_are_marked(qtbot, make_panel) -> None:
    english = make_track("en", "eng", {2: "computer and Amiga", 5: "nothing"})
    finnish = make_track("fi", "fin", {7: "amiga"})
    panel, _watcher = make_panel("Amiga\ncomputer", english, finnish)
    panel.select_track("en")
    model = panel._cue_model
    assert model.watch_label(2) == "Amiga, computer"
    assert model.watch_label(5) == ""
    assert "Watched: Amiga, computer" in model.index(2).data(3)  # ToolTipRole

    panel.select_track("fi")
    assert model.watch_label(7) == "Amiga" and model.watch_label(2) == ""

    view = panel._cue_view
    view.scrollTo(model.index(7))
    rect = view.visualRect(model.index(7))
    image = view.viewport().grab().toImage()
    ratio = image.devicePixelRatio()
    edge = image.pixelColor(round((rect.right() - 1) * ratio), round(rect.center().y() * ratio))
    assert edge == WATCH_COLOUR
    plain = image.pixelColor(round((rect.right() - 1) * ratio), round(rect.top() * ratio) - 4)
    assert plain != WATCH_COLOUR  # the line above has no bar


def test_next_and_previous_watched_word_visit_every_track(qtbot, make_panel, player) -> None:
    english = make_track("en", "eng", {10: "amiga", 30: "amiga"})
    finnish = make_track("fi", "fin", {20: "amiga"})
    panel, _watcher = make_panel("amiga", english, finnish)
    pre_roll = panel.pre_roll
    player.report_position(0.0)
    assert panel.next_watched()
    assert player.seeks[-1] == (start(10) - pre_roll, True)
    assert panel.next_watched()  # right after the jump
    assert player.seeks[-1] == (start(20) - pre_roll, True)
    assert panel.previous_watched()
    assert player.seeks[-1] == (start(10) - pre_roll, True)
    assert panel.previous_watched()  # wraps around
    assert player.seeks[-1] == (start(30) - pre_roll, True)


def test_nothing_to_visit_without_watched_words(qtbot, make_panel, player) -> None:
    panel, _watcher = make_panel("", make_track("en", "eng", {}))
    assert not panel.next_watched()
    assert not panel._watch_row.isVisible()
    assert player.seeks == []


def test_a_panel_without_a_watcher_shows_no_row(qtbot, player, store, tmp_path) -> None:
    settings = FeatureSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), "t")
    panel = TranscriptPanel(player, store, settings)
    qtbot.addWidget(panel)
    assert not panel._watch_row.isVisibleTo(panel)
    assert not panel.next_watched()


# -- the window ------------------------------------------------------------------


@pytest.fixture
def window(qtbot, tmp_path: Path) -> Iterator[tuple[MainWindow, FakePlayer, QSettings]]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue(f"features/transcript/{KEY_WATCH_LIST}", "Commodore 64\ntietokone")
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
    yield win, player, settings
    win.close()


def feature_of(win: MainWindow) -> TranscriptFeature:
    (feature,) = [f for f in win.features if isinstance(f, TranscriptFeature)]
    return feature


def action(win: MainWindow, text: str) -> QAction:
    return next(a for a in win.menu("Subtitles").actions() if a.text().replace("&", "") == text)


def message(win: MainWindow) -> str:
    label = win.video_area.message_label
    return label.text() if label.isVisible() else ""


def open_film(win: MainWindow, player: FakePlayer, name: str, *tracks: SubtitleTrack) -> None:
    path = Path("/videos") / name
    player.finish_loading(path)
    for track in tracks:  # as the embedded tracks arrive with the extraction
        win.subtitles.add_track(track)


def test_watched_words_are_marked_and_announced_once(qtbot, window) -> None:
    win, player, _settings = window
    track = make_track("fi", "fin", {4: "Commodore 64:llä", 9: "tietokone", 12: "Tietokoneita"})
    open_film(win, player, "film.mkv", track)
    qtbot.waitUntil(lambda: message(win) != "")
    assert message(win) == "Watched words: tietokone (2), Commodore 64 (1)"
    slider = win.controls.seek_slider
    assert slider.markers("transcript:watch") == [start(4), start(9), start(12)]
    assert slider.marker_colour("transcript:watch") == QColor(WATCH_COLOUR)

    win.video_area.message_label.hide()
    win.subtitles.add_track(make_track("en", "eng", {1: "tietokone"}))
    qtbot.waitUntil(lambda: len(slider.markers("transcript:watch")) == 4)
    assert message(win) == ""  # announced once per file

    open_film(win, player, "other.mkv", make_track("en", "eng", {}))
    qtbot.wait(50)
    assert message(win) == ""  # nothing found: nothing said
    assert slider.markers("transcript:watch") == []


def test_the_menu_switches_watching_off_and_keeps_the_list(qtbot, window) -> None:
    win, player, settings = window
    open_film(win, player, "film.mkv", make_track("fi", "fin", {4: "tietokone"}))
    slider = win.controls.seek_slider
    qtbot.waitUntil(lambda: slider.markers("transcript:watch") == [start(4)])
    mark = action(win, "Mark watched words")
    assert mark.isCheckable() and mark.isChecked()
    mark.trigger()
    assert slider.markers("transcript:watch") == []
    assert settings.value(f"features/transcript/{KEY_WATCH_ENABLED}") in (False, "false")
    assert "tietokone" in str(settings.value(f"features/transcript/{KEY_WATCH_LIST}"))

    win.video_area.message_label.hide()
    action(win, "Next watched word").trigger()
    assert "Mark watched words" in message(win)
    mark.trigger()
    qtbot.waitUntil(lambda: slider.markers("transcript:watch") == [start(4)])


def test_keys_visit_the_watched_words(qtbot, window) -> None:
    win, player, _settings = window
    next_watched = action(win, "Next watched word")
    previous_watched = action(win, "Previous watched word")
    assert next_watched.shortcut().toString() == "Ctrl+F3"
    assert previous_watched.shortcut().toString() == "Ctrl+Shift+F3"
    open_film(win, player, "film.mkv", make_track("fi", "fin", {7: "tietokone"}))
    qtbot.waitUntil(lambda: win.controls.seek_slider.markers("transcript:watch") != [])
    player.report_position(0.0)
    next_watched.trigger()
    panel = feature_of(win).panel
    assert panel is not None
    assert player.seeks[-1] == (start(7) - panel.pre_roll, True)


def test_the_dialog_edits_the_list(qtbot, window, monkeypatch) -> None:
    win, _player, settings = window
    feature = feature_of(win)
    asked: list[tuple[str, bool]] = []

    def answer(text: str, enabled: bool) -> tuple[str, bool]:
        asked.append((text, enabled))
        return 'Amiga\n"ST"', True

    monkeypatch.setattr(feature, "ask_watch_list", answer)
    action(win, "Watched words…").trigger()
    assert asked == [("Commodore 64\ntietokone", True)]
    assert settings.value(f"features/transcript/{KEY_WATCH_LIST}") == 'Amiga\n"ST"'
    assert feature.watcher is not None
    assert [entry.label for entry in feature.watcher.entries] == ["Amiga", "ST"]

    monkeypatch.setattr(feature, "ask_watch_list", lambda text, enabled: None)  # cancelled
    action(win, "Watched words…").trigger()
    assert [entry.label for entry in feature.watcher.entries] == ["Amiga", "ST"]


def test_the_dialog_returns_the_text_and_the_switch(qtbot) -> None:
    from tarkka.features.transcript.watch import WatchListDialog

    dialog = WatchListDialog("Amiga\n", True)
    qtbot.addWidget(dialog)
    assert dialog.text == "Amiga" and dialog.enabled
    dialog.set_text("C64\n\n")
    dialog.set_enabled(False)
    assert dialog.text == "C64" and not dialog.enabled
