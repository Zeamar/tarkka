# SPDX-License-Identifier: GPL-3.0-or-later
"""The transcript panel: following, scrolling, scrub mode, search and hit navigation."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtWidgets import QAbstractSlider

from tarkka.core.player import SubtitleTrackInfo
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import IMAGE_MESSAGE, SubtitleStore
from tarkka.features.api import FeatureSettings
from tarkka.features.transcript import panel as panel_module
from tarkka.features.transcript.panel import (
    KEY_LANGUAGE,
    KEY_PRE_ROLL,
    SCRUB_SETTLE_MS,
    TranscriptPanel,
)
from tests.fakes import FakePlayer

LINE_COUNT = 120
STEP = 5.0  # line n runs from n * STEP + 1 for 3 seconds


def make_track(key: str, language: str, words: dict[int, str] | None = None, **kwargs):
    words = words or {}
    cues = [
        Cue.from_markup(n * STEP + 1, n * STEP + 4, words.get(n, f"{language} line {n}"))
        for n in range(LINE_COUNT)
    ]
    return SubtitleTrack(
        key=key, kind=TrackKind.EMBEDDED, language=language, status=TrackStatus.READY,
        cues=cues, **kwargs,
    )  # fmt: skip


@pytest.fixture
def settings(tmp_path: Path) -> FeatureSettings:
    return FeatureSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), "t")


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def store(player: FakePlayer, qapp, tmp_path: Path) -> Iterator[SubtitleStore]:
    store = SubtitleStore(player, tools=None)
    yield store
    store.shutdown()


@pytest.fixture
def make_panel(qtbot, player, store, settings):
    def make(*tracks: SubtitleTrack) -> TranscriptPanel:
        player.finish_loading(Path("/videos/film.mkv"))
        for track in tracks:
            store.add_track(track)
        panel = TranscriptPanel(player, store, settings)
        qtbot.addWidget(panel)
        panel.resize(320, 480)
        panel.show()
        qtbot.waitExposed(panel)
        return panel

    return make


def centre_row(panel: TranscriptPanel) -> int:
    view = panel._cue_view
    viewport = view.viewport()
    return view.indexAt(QPoint(viewport.width() // 2, viewport.height() // 2)).row()


def test_follows_and_centres_the_current_line(qtbot, make_panel, player) -> None:
    panel = make_panel(make_track("en", "eng"))
    player.report_position(60 * STEP + 2)
    assert panel._cue_model.current_row == 60
    qtbot.waitUntil(lambda: centre_row(panel) == 60)
    # Between lines the next line is centred, but not marked as playing.
    player.report_position(70 * STEP + 4.5)
    assert panel._cue_model.current_row is None
    qtbot.waitUntil(lambda: centre_row(panel) == 71)


def test_scrolling_by_hand_pauses_following(qtbot, make_panel, player) -> None:
    panel = make_panel(make_track("en", "eng"))
    player.report_position(50 * STEP + 2)
    qtbot.waitUntil(lambda: centre_row(panel) == 50)

    panel._cue_view.verticalScrollBar().triggerAction(
        QAbstractSlider.SliderAction.SliderPageStepAdd
    )
    assert not panel.following
    assert panel._resume_button.isVisible()
    scrolled_to = centre_row(panel)
    assert scrolled_to > 50

    player.report_position(52 * STEP + 2)  # playback goes on; the list stays put
    assert centre_row(panel) == scrolled_to
    assert panel._cue_model.current_row == 52  # but the playing line is still marked

    qtbot.mouseClick(panel._resume_button, Qt.MouseButton.LeftButton)
    assert panel.following
    assert not panel._resume_button.isVisible()
    qtbot.waitUntil(lambda: centre_row(panel) == 52)


def test_clicking_a_line_seeks_with_pre_roll(qtbot, make_panel, player, settings) -> None:
    settings.set_value(KEY_PRE_ROLL, 2.0)
    panel = make_panel(make_track("en", "eng"))
    player.report_position(30 * STEP + 2)
    qtbot.waitUntil(lambda: centre_row(panel) == 30)
    panel._cue_view.verticalScrollBar().triggerAction(
        QAbstractSlider.SliderAction.SliderSingleStepAdd
    )
    assert not panel.following

    view = panel._cue_view
    index = panel._cue_model.index(centre_row(panel) + 1)
    cue = panel._cue_model.cue(index.row())
    qtbot.mouseClick(
        view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center()
    )
    assert player.seeks[-1] == (cue.start - 2.0, True)
    assert panel.following  # a jump from the panel resumes following


def test_scrub_mode_seeks_while_scrolling(qtbot, make_panel, player) -> None:
    panel = make_panel(make_track("en", "eng"))
    panel.set_scrub_mode(True)
    player.report_position(40 * STEP + 2)
    qtbot.waitUntil(lambda: centre_row(panel) == 40)
    player.seeks.clear()

    panel._cue_view.verticalScrollBar().triggerAction(
        QAbstractSlider.SliderAction.SliderPageStepAdd
    )
    row = centre_row(panel)
    assert row > 40
    assert player.seeks == [(panel._cue_model.cue(row).start, False)]  # fast keyframe seek
    assert panel.following  # scrubbing is not "scrolling away"

    qtbot.wait(SCRUB_SETTLE_MS + 150)
    assert player.seeks[-1] == (panel._cue_model.cue(row).start, True)  # then exact, no pre-roll
    assert centre_row(panel) == row  # the list does not jump after the exact seek


def test_search_lists_hits_and_navigates(qtbot, make_panel, player) -> None:
    words = {10: "Talossa oli valo.", 40: "Kaksi taloa", 90: "TALO"}
    panel = make_panel(make_track("fi", "fin", words))
    markers: list[list[float]] = []
    panel.hits_changed.connect(markers.append)

    panel.set_query("talo")
    assert [hit.cue_index for hit in panel.hits] == [10, 40, 90]
    assert panel._hit_view.isVisible()
    assert panel._hit_label.text() == "3 hits"
    assert markers[-1] == [10 * STEP + 1, 40 * STEP + 1, 90 * STEP + 1]
    assert panel._cue_model.is_hit_row(40)

    pre_roll = panel.pre_roll
    player.report_position(0.0)
    panel.next_hit()
    assert player.seeks[-1] == (10 * STEP + 1 - pre_roll, True)
    panel.next_hit()  # right after the jump: the position is before the hit's line
    assert player.seeks[-1] == (40 * STEP + 1 - pre_roll, True)
    assert panel._hit_label.text() == "2 / 3"
    panel.previous_hit()
    assert player.seeks[-1] == (10 * STEP + 1 - pre_roll, True)
    panel.previous_hit()  # wraps around to the last hit
    assert player.seeks[-1] == (90 * STEP + 1 - pre_roll, True)

    panel.set_query("")
    assert not panel._hit_view.isVisible()
    assert markers[-1] == []


def test_hits_beyond_the_list_limit_are_announced(qtbot, make_panel, player, monkeypatch):
    monkeypatch.setattr(panel_module, "MAX_LISTED_HITS", 3)
    words = {n: "fog" for n in (10, 20, 30, 40, 50)}
    panel = make_panel(make_track("en", "eng", words))
    panel.set_query("fog")
    assert len(panel.hits) == 5
    model = panel._hit_model
    assert (model.listed_count, model.unlisted_count, model.rowCount()) == (3, 2, 4)
    note = model.index(3)
    assert "2 more hits are not listed" in note.data()
    assert not note.flags() & Qt.ItemFlag.ItemIsSelectable

    view = panel._hit_view
    view.scrollTo(note)
    seeks = len(player.seeks)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(note).center())
    assert len(player.seeks) == seeks  # clicking the note does nothing

    player.report_position(45 * STEP)
    panel.next_hit()  # navigation still reaches the hits that are not listed
    assert player.seeks[-1] == (50 * STEP + 1 - panel.pre_roll, True)
    assert not view.selectionModel().hasSelection()

    panel.set_query("fog fog")  # fewer hits than the limit: no note
    assert panel._hit_model.unlisted_count == 0


def test_clicking_a_hit_jumps_there(qtbot, make_panel, player) -> None:
    panel = make_panel(make_track("en", "eng", {77: "the red box"}))
    panel.set_query("red box")
    view = panel._hit_view
    index = panel._hit_model.index(0)
    qtbot.mouseClick(
        view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center()
    )
    assert player.seeks[-1] == (77 * STEP + 1 - panel.pre_roll, True)
    qtbot.waitUntil(lambda: centre_row(panel) == 77)


def test_search_scope_is_the_panel_track_or_all_tracks(make_panel) -> None:
    english = make_track("en", "eng", {5: "boat"})
    finnish = make_track("fi", "fin", {6: "boat"})
    panel = make_panel(english, finnish)
    panel.select_track("en")
    panel.set_query("boat")
    assert [hit.track.key for hit in panel.hits] == ["en"]
    assert not panel._hit_model.show_track

    panel.set_search_all_tracks(True)
    assert [hit.track.key for hit in panel.hits] == ["en", "fi"]
    assert panel._hit_model.show_track  # the results show each hit's language


def test_track_choice_and_language_preference(make_panel, player, settings) -> None:
    english = make_track("en", "eng", stream_index=2)
    finnish = make_track("fi", "fin", stream_index=3)
    panel = make_panel(english, finnish)
    player.set_tracks(
        [
            SubtitleTrackInfo(id=1, stream_index=2, language="eng"),
            SubtitleTrackInfo(id=2, stream_index=3, language="fin"),
        ]
    )
    player.select_subtitle_track(2)
    # No preference yet: the panel shows the track that is on screen.
    assert panel.track is finnish

    panel.select_track("en")
    assert settings.value(KEY_LANGUAGE) == "eng"
    player.select_subtitle_track(2)  # from now on the on-screen choice does not move the panel
    assert panel.track is english


def test_preferred_language_wins(make_panel, settings) -> None:
    settings.set_value(KEY_LANGUAGE, "fin")
    panel = make_panel(make_track("en", "eng"), make_track("fi", "fin"))
    assert panel.track.key == "fi"


def test_tracks_without_text_show_a_message(make_panel, store) -> None:
    image = SubtitleTrack(
        key="pgs", kind=TrackKind.EMBEDDED, status=TrackStatus.IMAGE, message=IMAGE_MESSAGE
    )
    loading = SubtitleTrack(key="mkv", kind=TrackKind.EMBEDDED, progress=0.42)
    panel = make_panel(image, loading)
    panel.select_track("pgs")
    assert panel._pages.currentWidget() is panel._message
    assert "not searchable" in panel._tracks_combo.currentText()
    assert panel._message.text() == IMAGE_MESSAGE

    panel.select_track("mkv")
    assert "42 %" in panel._message.text()
    store.set_track_cues("mkv", [Cue.from_markup(1, 2, "Ready now")])
    assert panel._pages.currentWidget() is panel._cue_view
    assert panel._cue_model.rowCount() == 1


def test_no_subtitles_message(make_panel) -> None:
    panel = make_panel()
    assert "No subtitles" in panel._message.text()
    assert not panel._tracks_combo.isEnabled()


def test_search_field_keys(qtbot, make_panel, player) -> None:
    panel = make_panel(make_track("en", "eng", {3: "fog", 8: "fog"}))
    panel.focus_search()
    qtbot.keyClicks(panel._search, "fog")
    qtbot.waitUntil(lambda: len(panel.hits) == 2)
    qtbot.keyClick(panel._search, Qt.Key.Key_Return)
    assert player.seeks[-1][0] == pytest.approx(3 * STEP + 1 - panel.pre_roll)
    qtbot.keyClick(panel._search, Qt.Key.Key_Down)
    assert player.seeks[-1][0] == pytest.approx(8 * STEP + 1 - panel.pre_roll)
    qtbot.keyClick(panel._search, Qt.Key.Key_Escape)
    assert panel._search.text() == ""
    assert not panel._search.hasFocus()


def test_pre_roll_setting_is_saved(make_panel, settings) -> None:
    panel = make_panel(make_track("en", "eng"))
    panel.set_pre_roll(3.0)
    assert settings.value(KEY_PRE_ROLL, value_type=float) == 3.0
    checked = [a.data() for a in panel._pre_roll_group.actions() if a.isChecked()]
    assert checked == [3.0]
