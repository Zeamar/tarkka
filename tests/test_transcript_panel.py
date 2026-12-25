# SPDX-License-Identifier: GPL-3.0-or-later
"""The transcript panel: following, scrolling, scrub mode, search and hit navigation."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QPalette, QRegion, QWheelEvent
from PySide6.QtWidgets import QAbstractSlider, QApplication

from tarkka.core.player import SubtitleTrackInfo
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import IMAGE_MESSAGE, SubtitleStore
from tarkka.features.api import FeatureSettings
from tarkka.features.transcript import panel as panel_module
from tarkka.features.transcript.panel import (
    KEY_LANGUAGE,
    KEY_PRE_ROLL,
    KEY_SCRUB_BY_LINE,
    SCRUB_SETTLE_MS,
    TranscriptPanel,
)
from tests.fakes import FakePlayer, default_media_info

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
    # Between lines the next line is centred, but not marked as playing;
    # the line before keeps a mark, so the list still shows where playback is.
    player.report_position(70 * STEP + 4.5)
    assert panel._cue_model.current_row is None
    assert panel._cue_model.previous_row == 70
    qtbot.waitUntil(lambda: centre_row(panel) == 71)
    player.report_position(71 * STEP + 2)
    assert (panel._cue_model.current_row, panel._cue_model.previous_row) == (71, None)


def test_between_lines_the_line_before_keeps_its_accent_bar(qtbot, make_panel, player) -> None:
    panel = make_panel(make_track("en", "eng"))
    player.report_position(0.5)  # before the first line: nothing to mark
    assert (panel._cue_model.current_row, panel._cue_model.previous_row) == (None, None)
    player.report_position(LINE_COUNT * STEP + 10)  # after the last line
    assert panel._cue_model.previous_row == LINE_COUNT - 1

    player.report_position(30 * STEP + 2)
    qtbot.waitUntil(lambda: centre_row(panel) == 30)
    player.report_position(30 * STEP + 4.5)
    view = panel._cue_view
    image = view.viewport().grab().toImage()
    palette = view.palette()
    accent = palette.color(QPalette.ColorRole.Highlight)
    base = palette.color(QPalette.ColorRole.Base)
    rect = view.visualRect(panel._cue_model.index(30))
    y = rect.center().y()
    assert QColor(image.pixel(1, y)) == accent  # the accent bar
    assert QColor(image.pixel(rect.width() - 2, y)) == base  # but no tinted background


def test_the_first_and_last_lines_reach_the_middle(qtbot, make_panel, player) -> None:
    panel = make_panel(make_track("en", "eng"))
    view = panel._cue_view
    middle = view.viewport().height() // 2
    player.report_position(0.0)
    qtbot.waitUntil(lambda: centre_row(panel) == 0)
    assert abs(view.visualRect(panel._cue_model.index(0)).center().y() - middle) <= 1
    player.report_position(LINE_COUNT * STEP)
    qtbot.waitUntil(lambda: centre_row(panel) == LINE_COUNT - 1)
    last = view.visualRect(panel._cue_model.index(LINE_COUNT - 1))
    assert abs(last.center().y() - middle) <= 1

    # Scrub mode goes to the line in the middle, so it reaches both ends too.
    panel.set_scrub_mode(True)
    bar = view.verticalScrollBar()
    bar.triggerAction(QAbstractSlider.SliderAction.SliderToMinimum)
    assert player.seeks[-1] == (panel._cue_model.cue(0).start, False)
    bar.triggerAction(QAbstractSlider.SliderAction.SliderToMaximum)
    assert player.seeks[-1] == (panel._cue_model.cue(LINE_COUNT - 1).start, False)


def test_a_short_transcript_does_not_lay_itself_out_again_and_again(
    qtbot, make_panel, player
) -> None:
    # Fewer lines than fill the list, but enough that the room above and
    # below makes it scroll. QListView hid the scroll bar by its own shorter
    # range on every layout and the room brought it back; each change of
    # width laid the rows out again and centred the line again, without end.
    # The panel hung as soon as such a transcript came up.
    cues = [
        Cue.from_markup(n * STEP + 1, n * STEP + 4, f"Line {n}, long enough to wrap in the list")
        for n in range(3)
    ]
    track = SubtitleTrack(
        key="speech", kind=TrackKind.EMBEDDED, language="fin", status=TrackStatus.READY, cues=cues
    )
    panel = make_panel(track)
    view = panel._cue_view
    resizes = 0

    def count() -> None:
        nonlocal resizes
        resizes += 1
        if resizes > 100:  # break the loop, so that a failure does not hang the tests
            view.resized.disconnect(panel._on_cue_view_resized)
            view.resized.disconnect(count)

    view.resized.connect(count)
    for n in range(len(cues)):
        player.report_position(n * STEP + 2)
        qtbot.wait(50)
    assert resizes <= 2
    assert view.verticalScrollBar().isVisible()
    assert centre_row(panel) == len(cues) - 1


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


def test_scrubbing_audio_seeks_exactly_at_once(qtbot, make_panel, player) -> None:
    # Without a moving picture an exact seek is as quick as a keyframe seek.
    # The exact seek when scrolling stopped went back to a start that
    # playback had already left, and its first syllable was heard twice.
    panel = make_panel(make_track("en", "eng"))
    player.report_media_info(default_media_info(Path("/audio/book.mp3"), 600.0, None, []))
    panel.set_scrub_mode(True)
    player.report_position(40 * STEP + 2)
    qtbot.waitUntil(lambda: centre_row(panel) == 40)
    player.seeks.clear()

    panel._cue_view.verticalScrollBar().triggerAction(
        QAbstractSlider.SliderAction.SliderPageStepAdd
    )
    row = centre_row(panel)
    assert row > 40
    start = panel._cue_model.cue(row).start
    assert player.seeks == [(start, True)]
    player.report_position(start + 0.2)  # playback goes on from the line's start

    qtbot.wait(SCRUB_SETTLE_MS + 150)
    assert player.seeks == [(start, True)]  # and is not sent back to it
    player.report_position(start + 0.4)
    assert panel._cue_model.current_row == row
    assert centre_row(panel) == row

    # With a moving picture: a keyframe seek, and the exact one when scrolling stops.
    player.report_media_info(default_media_info(Path("/videos/film.mkv"), 600.0, (640, 360), []))
    player.seeks.clear()
    panel._cue_view.verticalScrollBar().triggerAction(
        QAbstractSlider.SliderAction.SliderPageStepAdd
    )
    row = centre_row(panel)
    start = panel._cue_model.cue(row).start
    assert player.seeks == [(start, False)]
    qtbot.wait(SCRUB_SETTLE_MS + 150)
    assert player.seeks == [(start, False), (start, True)]


def land_keyframe_seeks_early(player: FakePlayer, seconds: float = 4.5) -> None:
    """Make keyframe seeks land this much before their target, as with a real file.

    A line starting at ``n * STEP + 1`` then lands inside line ``n - 1``.
    """

    def seek(target: float, *, precise: bool = True) -> None:
        player.seeks.append((target, precise))
        player.report_position(max(0.0, target if precise else target - seconds))

    player.seek = seek  # type: ignore[method-assign]


def test_scrubbing_marks_the_line_in_the_middle(qtbot, make_panel, player) -> None:
    panel = make_panel(make_track("en", "eng"))
    panel.set_scrub_mode(True)
    land_keyframe_seeks_early(player)
    player.report_position(40 * STEP + 2)
    qtbot.waitUntil(lambda: centre_row(panel) == 40)
    player.seeks.clear()
    bar = panel._cue_view.verticalScrollBar()

    bar.triggerAction(QAbstractSlider.SliderAction.SliderPageStepAdd)
    row = centre_row(panel)
    assert player.seeks == [(panel._cue_model.cue(row).start, False)]
    # The keyframe seek landed in the line before; the aimed line stays marked.
    assert player.position < panel._cue_model.cue(row).start
    assert panel._cue_model.current_row == row
    assert panel._cue_model.previous_row is None

    # Scrolling a few pixels within the same line sends no new seek.
    bar.setValue(bar.value() + 2)
    assert centre_row(panel) == row
    assert player.seeks == [(panel._cue_model.cue(row).start, False)]
    assert panel._cue_model.current_row == row

    qtbot.wait(SCRUB_SETTLE_MS + 150)
    assert player.seeks[-1] == (panel._cue_model.cue(row).start, True)
    assert panel._cue_model.current_row == row

    # A pause and another small scroll in the same line: the video stays.
    bar.setValue(bar.value() + 2)
    qtbot.wait(SCRUB_SETTLE_MS + 150)
    assert len(player.seeks) == 2
    assert panel._cue_model.current_row == row


def is_centred(panel: TranscriptPanel, row: int) -> bool:
    view = panel._cue_view
    middle = view.viewport().height() // 2
    return abs(view.visualRect(panel._cue_model.index(row)).center().y() - middle) <= 1


def turn_wheel(panel: TranscriptPanel, delta: int) -> None:
    viewport = panel._cue_view.viewport()
    position = QPointF(viewport.width() / 2, viewport.height() / 2)
    event = QWheelEvent(
        position, viewport.mapToGlobal(position), QPoint(), QPoint(0, delta),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )  # fmt: skip
    QApplication.sendEvent(viewport, event)


def test_scrubbing_line_by_line(qtbot, make_panel, player, settings) -> None:
    panel = make_panel(make_track("en", "eng"))
    assert not panel._scrub_by_line_action.isEnabled()  # only in scrub mode
    panel.set_scrub_mode(True)
    assert panel._scrub_by_line_action.isEnabled()
    panel.set_scrub_by_line(True)
    assert settings.value(KEY_SCRUB_BY_LINE, value_type=bool)
    player.report_position(40 * STEP + 2)
    qtbot.waitUntil(lambda: centre_row(panel) == 40)
    player.seeks.clear()

    def start(row: int) -> float:
        return panel._cue_model.cue(row).start

    turn_wheel(panel, -120)  # a notch down: the next line, exactly in the middle
    assert centre_row(panel) == 41 and is_centred(panel, 41)
    assert player.seeks == [(start(41), False)]
    assert panel._cue_model.current_row == 41
    turn_wheel(panel, 240)  # two notches up
    assert centre_row(panel) == 39 and is_centred(panel, 39)
    assert player.seeks[-1] == (start(39), False)

    # A fine-grained wheel moves a line once its steps add up to a notch.
    turn_wheel(panel, -60)
    assert centre_row(panel) == 39
    turn_wheel(panel, -60)
    assert centre_row(panel) == 40 and is_centred(panel, 40)

    # The scroll bar's arrows move a line too.
    bar = panel._cue_view.verticalScrollBar()
    bar.triggerAction(QAbstractSlider.SliderAction.SliderSingleStepAdd)
    assert centre_row(panel) == 41 and is_centred(panel, 41)

    # Dragging the scroll bar or paging rests on whole lines.
    bar.setSliderDown(True)
    bar.setValue(bar.value() + 160)
    row = centre_row(panel)
    assert row > 41 and is_centred(panel, row)
    bar.setSliderDown(False)
    bar.triggerAction(QAbstractSlider.SliderAction.SliderPageStepAdd)
    paged = centre_row(panel)
    assert paged > row and is_centred(panel, paged)
    assert player.seeks[-1] == (start(paged), False)
    assert panel.following

    qtbot.wait(SCRUB_SETTLE_MS + 150)
    assert player.seeks[-1] == (start(paged), True)

    # Without scrub mode the wheel scrolls the list as before.
    panel.set_scrub_mode(False)
    value = bar.value()
    turn_wheel(panel, -120)
    assert bar.value() > value
    assert not panel.following


class PaintRecorder(QObject):
    """Records the regions that a list view's paints cover."""

    def __init__(self, view) -> None:
        super().__init__(view)
        self.regions: list[QRegion] = []
        view.viewport().installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint:
            self.regions.append(QRegion(event.region()))
        return False


def test_the_paint_after_a_scroll_marks_the_line_it_reached(qtbot, make_panel, player) -> None:
    # A scroll is drawn by moving the drawn picture and painting only the strip
    # it uncovers. The newly marked line must be in that same paint, or the
    # list shows the old line marked for a frame (it did while scrubbing).
    panel = make_panel(make_track("en", "eng"))
    panel.set_scrub_mode(True)
    panel.set_scrub_by_line(True)
    player.report_position(40 * STEP + 2)
    qtbot.waitUntil(lambda: centre_row(panel) == 40)
    view, model = panel._cue_view, panel._cue_model
    recorder = PaintRecorder(view)
    qtbot.wait(50)
    bar = view.verticalScrollBar()
    step = view.visualRect(model.index(40)).height() * 3 // 2
    bar.setSliderDown(True)
    pressed_at = bar.value()
    for drag in range(1, 6):
        row = model.current_row
        recorder.regions.clear()
        bar.setValue(pressed_at + step * drag)  # a drag sets the value from where it began
        assert model.current_row != row
        qtbot.waitUntil(lambda: bool(recorder.regions))
        marked = QRegion(view.visualRect(model.index(model.current_row)))
        assert marked.subtracted(recorder.regions[0]).isEmpty()
    bar.setSliderDown(False)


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


def test_the_count_names_the_lines_when_a_line_has_more_than_one_hit(
    qtbot, make_panel, player
) -> None:
    """A hit is each place the word occurs; F3 goes from line to line."""
    words = {10: "Look. - I won't look", 40: "Look, he came", 90: "Outlook"}
    panel = make_panel(make_track("en", "eng", words))
    panel.set_query('"look"')
    assert panel._hit_label.text() == "3 hits in 2 lines"
    assert panel._hit_label.toolTip() == ""
    player.report_position(0.0)
    panel.next_hit()
    assert panel._hit_label.text() == "1 / 2"
    assert panel._hit_label.toolTip() == "Line 1 of the 3 hits in 2 lines"
    panel.set_query("look")
    assert panel._hit_label.text() == "4 hits in 3 lines"
    panel.set_query("he came")
    assert panel._hit_label.text() == "1 hit"


def test_hits_text() -> None:
    assert panel_module.hits_text(1, 1) == "1 hit"
    assert panel_module.hits_text(3, 3) == "3 hits"
    assert panel_module.hits_text(2, 1) == "2 hits in 1 line"
    assert panel_module.hits_text(9, 8) == "9 hits in 8 lines"


def test_hits_beyond_the_list_limit_are_announced(qtbot, make_panel, player, monkeypatch):
    monkeypatch.setattr(panel_module, "MAX_LISTED_HITS", 3)
    words = {n: "fog" for n in (10, 20, 30, 40, 50)}
    panel = make_panel(make_track("en", "eng", words))
    panel.set_query("fog")
    assert len(panel.hits) == 5
    model = panel._hit_model
    assert (model.listed_count, model.unlisted_count, model.rowCount()) == (3, 2, 4)
    note = model.index(3)
    assert "2 more lines with hits are not listed" in note.data()
    assert panel._hit_label.toolTip() == "The first 3 of 5 lines are listed"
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
    assert panel._pages.currentWidget() is panel._message_page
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
