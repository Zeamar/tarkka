# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for editing recognised text (ADR 0041): edits, undo, keeping them, the panel."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtWidgets import QApplication, QWidget

from tarkka.core.ocr.cache import RecognisedTextCache, RecognisedTrack
from tarkka.core.ocr.manager import TextModelManager
from tarkka.core.ocr.service import TextRecognitionService, recognised_key
from tarkka.core.speech import models
from tarkka.core.speech.cache import Transcript, TranscriptCache
from tarkka.core.speech.service import TRACK_KEY, SpeechService
from tarkka.core.subtitles.cache import cache_key
from tarkka.core.subtitles.edits import (
    EditHistory,
    EditStep,
    OrderedWriter,
    content_key,
    matched_case,
    with_line_text,
    with_spans_replaced,
    without_lines,
)
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.search import jump_target, query_text, search
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features import builtin_features
from tarkka.features.api import FeatureSettings
from tarkka.features.transcript import TranscriptFeature
from tarkka.features.transcript.editing import ReplaceDialog
from tarkka.features.transcript.panel import TranscriptPanel
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer, fake_whisper_ffmpeg, runs_fake_ffmpeg
from tests.test_ocr_feature import store as ocr_models  # noqa: F401  (a fixture)
from tests.test_speech_feature import LINES, model_store  # noqa: F401  (a fixture)


def _cue(start: float, text: str) -> Cue:
    return Cue(start, start + 1.0, text, text)


def _texts(cues: list[Cue]) -> list[str]:
    return [cue.plain for cue in cues]


# -- edits and their history -------------------------------------------------------


def test_a_line_gets_new_text_and_an_emptied_text_deletes_it() -> None:
    cues = [_cue(1, "One"), _cue(2, "Too"), _cue(3, "Three")]
    edited = with_line_text(cues, 1, "  Two \n\n  lines ")
    assert _texts(edited) == ["One", "Two\nlines", "Three"]
    assert edited[0] is cues[0] and edited[2] is cues[2]  # untouched cues are kept as they are
    assert (edited[1].start, edited[1].end) == (2, 3)
    # Markup-like text is the user's text: recognised tracks hold plain text.
    assert with_line_text(cues, 0, "<i>One</i>")[0].plain == "<i>One</i>"
    assert _texts(with_line_text(cues, 1, " \n ")) == ["One", "Three"]
    assert _texts(without_lines(cues, [0, 2])) == ["Too"]


def test_hits_are_replaced_as_typed_and_a_line_left_empty_is_deleted() -> None:
    track = SubtitleTrack("speech", TrackKind.GENERATED, status=TrackStatus.READY)
    texts = ["I told Sean that", "sean", "Seanna came", "Sean, Sean\nand SEAN."]
    track.set_cues(_cue(index, text) for index, text in enumerate(texts))

    def replaced(query: str, text: str) -> list[Cue]:
        spans = {hit.cue_index: hit.spans for hit in search([track], query)}
        return with_spans_replaced(track.cues, spans, text)

    shaun = replaced('"Sean"', "Shaun")
    assert _texts(shaun) == [
        "I told Shaun that",
        "Shaun",
        "Seanna came",
        "Shaun, Shaun\nand Shaun.",
    ]
    assert shaun[2] is track.cues[2]  # untouched
    # The doubled space is joined, and the line left empty is deleted.
    assert _texts(replaced('"sean"', "")) == ["I told that", "Seanna came", ",\nand ."]
    assert _texts(replaced("anna | ann", "")) == [*texts[:2], "Se came", *texts[3:]]
    assert query_text('"Sean" | "Shawn"') == "Sean" and query_text(" “Sean” ") == "Sean"
    assert query_text("Sea") == "Sea"


def test_a_replacement_can_take_the_capitals_of_each_hit() -> None:
    assert matched_case("Sean", "shaun") == "Shaun"  # a sentence's first word
    assert matched_case("sean", "shaun") == "shaun"
    assert matched_case("SEAN", "shaun") == "SHAUN"  # a track in capitals
    assert matched_case("sean", "Shaun") == "Shaun"  # a name keeps its capital
    assert matched_case("Sean", "mcDonald") == "McDonald"  # the rest as typed
    assert matched_case("I", "we") == "We" and matched_case("Sean", "'shaun") == "'Shaun"
    assert matched_case("Sean", "42") == "42" and matched_case("ÄLÄ", "älä") == "ÄLÄ"
    cues = [_cue(0, "Sean is late"), _cue(1, "Ask sean"), _cue(2, "SEAN!")]
    spans = {0: [(0, 4)], 1: [(4, 8)], 2: [(0, 4)]}
    assert _texts(with_spans_replaced(cues, spans, "shaun", match_case=True)) == [
        "Shaun is late",
        "Ask shaun",
        "SHAUN!",
    ]
    assert _texts(with_spans_replaced(cues, spans, "shaun")) == [
        "shaun is late",
        "Ask shaun",
        "shaun!",
    ]


def test_the_replace_dialog_matches_the_capitals_unless_told_not_to(qtbot) -> None:
    dialog = ReplaceDialog("Speech (English)", 4, 3, "Sean")
    qtbot.addWidget(dialog)
    assert dialog.text == "Sean" and dialog.match_case
    dialog._match_case.setChecked(False)
    assert not dialog.match_case


def test_the_history_undoes_and_redoes_in_order_and_forgets_a_track() -> None:
    first, second = SubtitleTrack("a", TrackKind.GENERATED), SubtitleTrack("b", TrackKind.GENERATED)
    history = EditHistory()
    assert not history.can_undo and history.undo() is None
    history.push(EditStep(first, "Edit line", [], [_cue(1, "a")]))
    history.push(EditStep(second, "Delete line", [], []))
    assert history.undo_label == "Delete line"
    step = history.undo()
    assert step is not None and step.track is second
    assert history.redo_label == "Delete line" and history.undo_label == "Edit line"
    history.push(EditStep(first, "Edit line", [], []))  # a new edit: nothing left to redo
    assert not history.can_redo
    assert history.forget(first) and not history.can_undo
    assert not history.forget(first) and not history.clear()


def test_the_writer_runs_jobs_one_after_another_in_order() -> None:
    writer = OrderedWriter("test-writer")
    done: list[int] = []
    threads: set[str] = set()

    def job(number: int) -> None:
        time.sleep(0.01 if number == 0 else 0)  # the first is the slowest
        threads.add(threading.current_thread().name)
        done.append(number)

    for number in range(5):
        writer.submit(lambda n=number: job(n))
    writer.submit(lambda: 1 / 0)  # logged; later jobs still run
    writer.submit(lambda: job(5))
    assert writer.flush(5)
    assert done == [0, 1, 2, 3, 4, 5] and threads == {"test-writer"}


def test_edited_transcripts_and_text_keep_the_recognised_lines(tmp_path: Path) -> None:
    cache = TranscriptCache(tmp_path)
    recognised = [_cue(1, "Sean said so.")]
    edited = Transcript(
        2, "en", "fast", [_cue(1, "Shaun said so.")], recognised=recognised, stopped=True
    )
    cache.save("key", edited)
    assert cache.load("key") == edited
    plain = Transcript(2, "en", "fast", recognised)
    cache.save("plain", plain)
    assert (
        cache.load("plain") == plain
        and "recognised" not in (tmp_path / "plain.speech.json").read_text()
    )
    cache.delete("key")
    assert cache.load("key") is None
    cache.delete("key")  # nothing to delete

    text = RecognisedTextCache(tmp_path)
    tracks = [
        RecognisedTrack(3, "fin", [_cue(1, "Hei")], recognised=[_cue(1, "Hel")], stopped=True),
        RecognisedTrack(5, "fin", [_cue(1, "Moi")]),
    ]
    for track in tracks:
        text.save("key", track)
    assert text.load("key") == tracks
    text.delete("key", 3)
    assert text.load("key") == tracks[1:]
    text.delete("key", 5)
    assert not (tmp_path / "key.text.json").exists()


# -- the store ----------------------------------------------------------------------


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def subtitles(player: FakePlayer, qapp) -> Iterator[SubtitleStore]:
    store = SubtitleStore(player, tools=None)
    yield store
    store.shutdown()


def _recognised_track(key: str = "speech", count: int = 4) -> tuple[SubtitleTrack, list[str]]:
    """A complete generated track that can be edited, and the titles its feature gave it."""
    track = SubtitleTrack(key, TrackKind.GENERATED, title="Speech", status=TrackStatus.READY)
    track.set_cues(_cue(index * 2, f"Line {index}") for index in range(count))
    named: list[str] = []

    def on_edit(edited: SubtitleTrack) -> None:
        edited.title = "Speech (edited)" if edited.edited else "Speech"
        named.append(edited.title)

    track.allow_editing(on_edit)
    return track, named


def test_an_editable_track_is_edited_undone_and_redone(qtbot, player, subtitles) -> None:
    player.finish_loading(Path("film.mkv"))
    track, named = _recognised_track()
    subtitles.add_track(track)
    recognised = track.cues
    with qtbot.waitSignals([subtitles.track_updated, subtitles.history_changed]):
        assert subtitles.edit_track("speech", without_lines(track.cues, [1]), "Delete line")
    assert _texts(track.cues) == ["Line 0", "Line 2", "Line 3"]
    assert track.edited and named == ["Speech (edited)"]
    assert subtitles.can_undo and subtitles.undo_label == "Delete line"
    assert not subtitles.edit_track("speech", track.cues, "Edit line")  # nothing changed

    subtitles.undo()
    assert track.cues == recognised and not track.edited and named[-1] == "Speech"
    assert not subtitles.can_undo and subtitles.redo_label == "Delete line"
    subtitles.redo()
    assert _texts(track.cues) == ["Line 0", "Line 2", "Line 3"] and track.edited

    subtitles.add_track(_recognised_track()[0])  # recognised again: the old edits go
    assert not subtitles.can_undo and not subtitles.can_redo


def test_only_a_complete_track_its_feature_allows_is_edited(player, subtitles) -> None:
    player.finish_loading(Path("film.mkv"))
    plain = SubtitleTrack("file", TrackKind.EXTERNAL, status=TrackStatus.READY)
    plain.set_cues([_cue(1, "Text")])
    growing, _named = _recognised_track()
    growing.activity = "Recognising speech"
    for track in (plain, growing):
        subtitles.add_track(track)
        assert not track.editable
        assert not subtitles.edit_track(track.key, [], "Delete line")
        assert _texts(track.cues) != []


def test_opening_a_file_forgets_the_edits_to_undo(player, subtitles) -> None:
    player.finish_loading(Path("film.mkv"))
    track, _named = _recognised_track()
    subtitles.add_track(track)
    subtitles.edit_track("speech", without_lines(track.cues, [0]), "Delete line")
    player.finish_loading(Path("other.mkv"))
    assert not subtitles.can_undo
    subtitles.undo()  # nothing happens
    assert len(track.cues) == 3


# -- keeping the edits: speech ------------------------------------------------------


@pytest.fixture
def make_speech(player, subtitles, model_store, tmp_path: Path) -> Iterator:  # noqa: F811
    services: list[SpeechService] = []

    def make(tools) -> SpeechService:
        service = SpeechService(
            player, subtitles, tools=tools, models=model_store,
            cache=TranscriptCache(tmp_path / "cache"), edits=TranscriptCache(tmp_path / "edits"),
        )  # fmt: skip
        services.append(service)
        return service

    yield make
    for service in services:
        service.shutdown()


def _load(player: FakePlayer, path: Path, *, start_time: float = 10.0) -> None:
    if not path.exists():
        path.write_bytes(b"not really a film" * 100)
    player.finish_loading(path, duration=100.0, start_time=start_time)


def _saved(service: SpeechService | TextRecognitionService) -> None:
    assert service._writer.flush(5)


@runs_fake_ffmpeg
def test_an_edited_transcript_is_kept_and_opens_instead_of_the_recognised_one(
    qtbot, tmp_path, player, subtitles, make_speech
) -> None:
    service = make_speech(fake_whisper_ffmpeg(tmp_path, LINES))
    qtbot.waitUntil(lambda: service.available is True)
    film = tmp_path / "film.mkv"
    _load(player, film)
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "", models.MODELS[0])
    track = service.track()
    assert track is not None and track.editable and not service.edited()
    subtitles.edit_track(TRACK_KEY, with_line_text(track.cues, 0, "Hi there."), "Edit line")
    assert track.title == "Speech (English, edited)" and service.edited()
    _saved(service)
    edits = TranscriptCache(tmp_path / "edits")
    kept = edits.load(content_key(film))
    assert kept is not None and kept.cues[0] == Cue(12.0, 14.5, "Hi there.", "Hi there.")
    assert kept.recognised is not None and kept.recognised[0].text == "Hello there."
    # The cache still has the recognised transcript; the edited one wins.
    assert TranscriptCache(tmp_path / "cache").load(cache_key(film)) is not None

    _load(player, film)  # opened again
    qtbot.waitUntil(lambda: service.track() is not None)
    again = service.track()
    assert again is not None and again.title == "Speech (English, edited)"
    assert _texts(again.cues) == ["Hi there.", "How are you?", "Fine."]
    assert [cue.start for cue in again.cues] == [2.0, 5.0, 7.0]
    assert again.editable and again.edited

    # Back to the recognised text: nothing to keep any more.
    subtitles.edit_track(TRACK_KEY, again.recognised, "Edit line")
    assert again.title == "Speech (English)" and not service.edited()
    _saved(service)
    assert edits.load(content_key(film)) is None


@runs_fake_ffmpeg
def test_recognising_again_deletes_the_edits(qtbot, tmp_path, player, subtitles, make_speech):
    service = make_speech(fake_whisper_ffmpeg(tmp_path, LINES))
    qtbot.waitUntil(lambda: service.available is True)
    film = tmp_path / "film.mkv"
    _load(player, film)
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "", models.MODELS[0])
    track = service.track()
    assert track is not None
    subtitles.edit_track(TRACK_KEY, without_lines(track.cues, [2]), "Delete line")
    _saved(service)
    edits = TranscriptCache(tmp_path / "edits")
    assert edits.load(content_key(film)) is not None
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "", models.MODELS[0])
        assert not subtitles.can_undo  # the edited track is gone
    _saved(service)
    assert edits.load(content_key(film)) is None
    new = service.track()
    assert new is not None and len(new.cues) == 3 and new.title == "Speech (English)"


def test_an_edited_stopped_transcript_opens_with_both_notes(
    qtbot, tmp_path, player, subtitles, make_speech
) -> None:
    service = make_speech(None)
    film = tmp_path / "film.mkv"
    film.write_bytes(b"not really a film" * 100)
    recognised = [_cue(12, "Hello there.")]
    TranscriptCache(tmp_path / "edits").save(
        content_key(film),
        Transcript(1, "en", "fast", [_cue(12, "Hi.")], recognised=recognised, stopped=True),
    )
    _load(player, film)
    qtbot.waitUntil(lambda: service.track() is not None)
    track = service.track()
    assert track is not None and track.title == "Speech (English, stopped, edited)"
    assert track.recognised == [Cue(2.0, 3.0, "Hello there.", "Hello there.")]
    subtitles.edit_track(TRACK_KEY, track.recognised, "Edit line")
    assert track.title == "Speech (English, stopped)"


# -- keeping the edits: recognised text ---------------------------------------------


def test_edited_recognised_text_opens_instead_of_the_cached_text(
    qtbot,
    tmp_path,
    player,
    subtitles,
    ocr_models,  # noqa: F811
) -> None:
    manager = TextModelManager(ocr_models)
    edits = RecognisedTextCache(tmp_path / "edits")
    cache = RecognisedTextCache(tmp_path / "cache")
    service = TextRecognitionService(
        player, subtitles, manager, tools=None, cache=cache, edits=edits
    )
    try:
        film = tmp_path / "film.mkv"
        film.write_bytes(b"not really a film" * 100)
        cache.save(cache_key(film), RecognisedTrack(3, "fin", [_cue(1, "Hel")], title="Suomi"))
        cache.save(cache_key(film), RecognisedTrack(4, "swe", [_cue(1, "Hej")]))
        edits.save(
            content_key(film),
            RecognisedTrack(3, "fin", [_cue(1, "Hei")], title="Suomi", recognised=[_cue(1, "Hel")]),
        )
        _load(player, film, start_time=0.0)
        qtbot.waitUntil(lambda: subtitles.track(recognised_key("stream:4")) is not None)
        finnish = subtitles.track(recognised_key("stream:3"))
        assert finnish is not None and finnish.title == "Recognised text: Suomi, edited"
        assert _texts(finnish.cues) == ["Hei"] and service.edited("stream:3")
        assert not service.edited("stream:4")
        subtitles.edit_track(finnish.key, finnish.recognised, "Edit line")
        assert finnish.title == "Recognised text: Suomi"
        _saved(service)
        assert edits.load(content_key(film)) == []
    finally:
        service.shutdown()
        manager.shutdown()


# -- the panel ------------------------------------------------------------------------


@pytest.fixture
def panel(qtbot, player, subtitles, tmp_path: Path) -> TranscriptPanel:
    settings = FeatureSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), "t")
    panel = TranscriptPanel(player, subtitles, settings)
    qtbot.addWidget(panel)
    panel.resize(400, 300)
    panel.show()
    qtbot.waitExposed(panel)
    return panel


def _double_click(qtbot, widget: QWidget, pos: QPoint) -> None:
    """Press, release, double-click and release, as the window system sends them.

    ``mouseDClick`` alone sends only the double-click event, which Qt's views
    take as a first press.
    """
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.mouseDClick(widget, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=pos)


def test_a_line_is_corrected_and_deleted_while_the_list_keeps_its_rows(
    qtbot, player, subtitles, panel, monkeypatch
) -> None:
    player.finish_loading(Path("film.mkv"))
    track, _named = _recognised_track(count=30)
    subtitles.add_track(track)
    panel.select_track("speech")
    model = panel._cue_model
    resets: list[bool] = []
    model.modelReset.connect(lambda: resets.append(True))
    answers = iter(["Line ten", None, ""])
    asked: list[str] = []

    def ask(cue: Cue) -> str | None:
        asked.append(cue.text)
        return next(answers)

    monkeypatch.setattr(panel, "ask_line_text", ask)
    panel.edit_line(10)
    assert model.cue(10).plain == "Line ten" and model.rowCount() == 30
    panel.edit_line(11)  # cancelled
    assert model.cue(11).plain == "Line 11"
    panel.edit_line(12)  # emptied: deleted
    assert model.rowCount() == 29 and model.cue(12).plain == "Line 13"
    panel.delete_line(0)
    assert model.rowCount() == 28 and model.cue(0).plain == "Line 1"
    assert asked == ["Line 10", "Line 11", "Line 12"]
    assert subtitles.undo_label == "Delete line"
    subtitles.undo()
    subtitles.undo()
    assert model.rowCount() == 30 and model.cue(12).plain == "Line 12"
    assert [model.cue(row).plain for row in range(30)] == _texts(track.cues)
    assert not resets  # rows were changed, not the whole list


def test_a_double_click_opens_the_line_only_on_an_editable_track(
    qtbot, player, subtitles, panel, monkeypatch
) -> None:
    player.finish_loading(Path("film.mkv"))
    track, _named = _recognised_track()
    track.activity = "Recognising speech"  # still growing
    subtitles.add_track(track)
    panel.select_track("speech")
    asked: list[str] = []
    monkeypatch.setattr(panel, "ask_line_text", lambda cue: asked.append(cue.text) or "New")
    view = panel._cue_view
    centre = view.visualRect(panel._cue_model.index(1)).center()
    _double_click(qtbot, view.viewport(), centre)
    QApplication.processEvents()
    assert not asked
    track.activity = ""
    subtitles.track_changed("speech")
    _double_click(qtbot, view.viewport(), centre)
    qtbot.waitUntil(lambda: asked == ["Line 1"])
    assert track.cues[1].plain == "New"


def test_a_double_click_opens_the_line_pressed_first_though_the_list_centres_it(
    qtbot, player, subtitles, panel, monkeypatch
) -> None:
    player.finish_loading(Path("film.mkv"))
    track, _named = _recognised_track(count=30)
    subtitles.add_track(track)
    panel.select_track("speech")
    asked: list[str] = []
    monkeypatch.setattr(panel, "ask_line_text", lambda cue: asked.append(cue.text) or None)
    view = panel._cue_view
    below = view.visualRect(panel._cue_model.index(4)).center()
    assert view.indexAt(below).row() == 4
    _double_click(qtbot, view.viewport(), below)
    # The first click jumped to the line and centred it, so the second press
    # landed on another row; the double-click still belongs to line 4.
    assert view.indexAt(below).row() != 4
    qtbot.waitUntil(lambda: asked == ["Line 4"])
    assert player.position == pytest.approx(jump_target(track.cues[4].start, panel._pre_roll))


def _sean_tracks(subtitles: SubtitleStore) -> SubtitleTrack:
    """An editable speech track and a file's track, both with "Sean" in them."""
    track, _named = _recognised_track()
    texts = ["Sean is late", "Ask sean", "Seanna", "Sean and Sean"]
    track.set_cues(_cue(index * 2, text) for index, text in enumerate(texts))
    track.allow_editing(lambda _track: None)
    other = SubtitleTrack("stream:2", TrackKind.EMBEDDED, status=TrackStatus.READY)
    other.set_cues([_cue(0, "Sean")])
    subtitles.add_track(track)
    subtitles.add_track(other)
    return track


def test_hits_of_the_panels_track_are_replaced_and_deleted_one_step_each(
    qtbot, player, subtitles, panel, monkeypatch
) -> None:
    player.finish_loading(Path("film.mkv"))
    track = _sean_tracks(subtitles)
    other = subtitles.track("stream:2")
    panel.select_track("speech")
    panel.set_search_all_tracks(True)  # the hits elsewhere stay as they are
    panel.set_query('"sean"')
    assert panel.can_edit_hits() and len(panel.hits) == 4
    asked: list[tuple[str, int, int, str]] = []

    def ask(track: SubtitleTrack, hits: int, lines: int, text: str) -> tuple[str, bool]:
        asked.append((track.key, hits, lines, text))
        return "shaun", True  # with each hit's capitals

    monkeypatch.setattr(panel, "ask_replacement", ask)
    panel.replace_hits()
    assert asked == [("speech", 4, 3, "sean")]
    assert _texts(track.cues) == ["Shaun is late", "Ask shaun", "Seanna", "Shaun and Shaun"]
    assert _texts(other.cues) == ["Sean"] and subtitles.undo_label == "Replace hits"
    assert not panel.can_edit_hits()  # the search found only the other track's line now

    subtitles.undo()
    answers = iter([False, True])
    monkeypatch.setattr(panel, "confirm_deleting_lines", lambda track, lines: next(answers))
    panel.delete_lines_with_hits()  # declined
    assert len(track.cues) == 4
    panel.delete_lines_with_hits()
    assert _texts(track.cues) == ["Seanna"] and subtitles.undo_label == "Delete lines with hits"
    subtitles.undo()
    assert len(track.cues) == 4

    track.activity = "Recognising speech"  # no longer complete: nothing is offered
    subtitles.track_changed("speech")
    panel.replace_hits()
    assert len(asked) == 1 and not panel.can_edit_hits()


def test_restoring_takes_back_every_edit_as_one_step(qtbot, player, subtitles, panel, monkeypatch):
    player.finish_loading(Path("film.mkv"))
    track, named = _recognised_track()
    subtitles.add_track(track)
    panel.select_track("speech")
    assert not panel.can_restore()
    panel.delete_line(0)
    monkeypatch.setattr(panel, "ask_line_text", lambda cue: "Changed")
    panel.edit_line(0)
    assert panel.can_restore() and named[-1] == "Speech (edited)"
    answers = iter([False, True])
    monkeypatch.setattr(panel, "confirm_restoring", lambda track: next(answers))
    panel.restore_recognised_text()  # declined
    assert track.edited
    panel.restore_recognised_text()
    assert _texts(track.cues) == ["Line 0", "Line 1", "Line 2", "Line 3"]
    assert not track.edited and named[-1] == "Speech" and not panel.can_restore()
    assert subtitles.undo_label == "Restore recognised text"
    subtitles.undo()
    assert _texts(track.cues) == ["Changed", "Line 2", "Line 3"]


# -- Undo and Redo in the window ------------------------------------------------------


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


def test_undo_and_redo_keys_take_edits_back_but_not_in_the_search_field(qtbot, window) -> None:
    (feature,) = [f for f in window.features if isinstance(f, TranscriptFeature)]
    assert feature.panel is not None and feature.undo_action is not None
    store = window.subtitles
    window.player.finish_loading(Path("film.mkv"))
    track, _named = _recognised_track()
    store.add_track(track)
    feature.panel.select_track("speech")
    assert not feature.undo_action.isEnabled() and feature.undo_action.text() == "&Undo edit"
    feature.panel.delete_line(0)
    assert feature.undo_action.isEnabled() and feature.undo_action.text() == "&Undo delete line"

    window.activateWindow()
    qtbot.waitUntil(lambda: window.isActiveWindow())
    qtbot.keyClick(window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert len(track.cues) == 4 and feature.redo_action is not None
    assert feature.redo_action.text() == "R&edo delete line"
    qtbot.keyClick(window, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert len(track.cues) == 3

    search = feature.panel._search
    search.setFocus()
    qtbot.waitUntil(search.hasFocus)
    qtbot.keyClicks(search, "Line")
    qtbot.keyClick(search, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert search.text() == "" and len(track.cues) == 3  # the field's typing was undone


def test_ctrl_h_replaces_the_hits_typed_in_the_search_field(qtbot, window, monkeypatch) -> None:
    (feature,) = [f for f in window.features if isinstance(f, TranscriptFeature)]
    panel = feature.panel
    assert panel is not None and feature.replace_action is not None
    assert feature.delete_hits_action is not None
    window.player.finish_loading(Path("film.mkv"))
    track = _sean_tracks(window.subtitles)
    panel.select_track("speech")
    assert not feature.replace_action.isEnabled()
    monkeypatch.setattr(panel, "ask_replacement", lambda track, hits, lines, text: ("Shaun", False))

    window.activateWindow()
    qtbot.waitUntil(lambda: window.isActiveWindow())
    search = panel._search
    search.setFocus()
    qtbot.waitUntil(search.hasFocus)
    qtbot.keyClicks(search, '"Sean"')
    qtbot.waitUntil(feature.replace_action.isEnabled)  # searched after a pause in the typing
    assert feature.delete_hits_action.isEnabled()
    qtbot.keyClick(search, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    assert _texts(track.cues) == ["Shaun is late", "Ask Shaun", "Seanna", "Shaun and Shaun"]
    assert search.text() == '"Sean"' and not feature.replace_action.isEnabled()
