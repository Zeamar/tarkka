# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for speech recognition in the user interface: service, panel and feature (ADR 0034)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QMessageBox, QPushButton

from tarkka.core.media_info import AudioTrackInfo, MediaInfo
from tarkka.core.speech import models
from tarkka.core.speech.cache import TranscriptCache
from tarkka.core.speech.manager import ModelManager
from tarkka.core.speech.recognition import GpuDevice
from tarkka.core.speech.service import TRACK_KEY, TRANSLATION_KEY, GpuDevices, SpeechService
from tarkka.core.subtitles.ffmpeg import CancelToken
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.api import FeatureSettings
from tarkka.features.speech import SpeechFeature
from tarkka.features.speech.dialogs import RecogniseDialog, SpeechModelsWindow, format_megabytes
from tarkka.features.transcript.panel import TranscriptPanel
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer, fake_whisper_ffmpeg, runs_fake_ffmpeg

LINES = [
    '{"start":12000,"end":14500,"text":"Hello there.","language":"en"}',
    '{"start":15000,"end":16000,"text":"How are you?","language":"en"}',
    '{"start":17000,"end":18000,"text":"Fine.","language":"en"}',
]


@pytest.fixture(autouse=True)
def no_blocking_warnings(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """A failure message would wait for a click that never comes; record it instead."""
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: shown.append(text))
    yield shown
    assert not shown, shown


def _served(tmp_path: Path, name: str, content: bytes) -> models.ModelFile:
    source = tmp_path / "server" / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)
    return models.ModelFile(
        name, len(content), hashlib.sha256(content).hexdigest(), source.as_uri()
    )


@pytest.fixture
def model_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> models.ModelStore:
    """A models folder with one small model and the voice model downloaded."""
    model = models.SpeechModel(
        "fast", "Fast", "A test model", _served(tmp_path, "m.bin", b"m" * 5000)
    )
    other = models.SpeechModel(
        "accurate", "Accurate", "Not downloaded", _served(tmp_path, "a.bin", b"a" * 9000)
    )
    monkeypatch.setattr(models, "VAD_MODEL", _served(tmp_path, "vad.bin", b"v" * 100))
    monkeypatch.setattr(models, "MODELS", (model, other))
    monkeypatch.setattr("tarkka.features.speech.dialogs.MODELS", (model, other))
    store = models.ModelStore(tmp_path / "models")
    store.download(model, CancelToken())
    return store


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def subtitles(player: FakePlayer, qapp) -> Iterator[SubtitleStore]:
    store = SubtitleStore(player, tools=None)
    yield store
    store.shutdown()


def _load(player: FakePlayer, path: Path, *, start_time: float = 0.0) -> None:
    if not path.exists():
        path.write_bytes(b"not really a film" * 100)
    track = AudioTrackInfo(id=1, codec="aac", language="eng", selected=True, stream_index=1)
    info = MediaInfo(path=path, duration=100.0, audio_tracks=(track,))
    player.finish_loading(path, duration=100.0, start_time=start_time, media_info=info)


@pytest.fixture
def make_service(player, subtitles, model_store, tmp_path: Path) -> Iterator:
    """Services that are shut down after the test, so no worker outlives it (ADR 0028)."""
    services: list[SpeechService] = []

    def make(tools) -> SpeechService:
        cache = TranscriptCache(tmp_path / "cache")
        service = SpeechService(player, subtitles, tools=tools, models=model_store, cache=cache)
        services.append(service)
        return service

    yield make
    for service in services:
        service.shutdown()


@runs_fake_ffmpeg
def test_recognised_lines_grow_a_track_that_is_kept(qtbot, tmp_path, player, make_service):
    tools = fake_whisper_ffmpeg(tmp_path, LINES, stderr="out_time_us=50000000\n", delay=0.05)
    service = make_service(tools)
    qtbot.waitUntil(lambda: service.available is True)
    film = tmp_path / "film.mkv"
    _load(player, film, start_time=10.0)

    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "", models.MODELS[0])
        track = service.track()
        assert track is not None and track.kind is TrackKind.GENERATED
        assert track.status is TrackStatus.READY and track.activity and track.stop is not None
        assert track.title == "Speech" and service.running
    track = service.track()
    assert track is not None
    assert [(c.start, c.end, c.plain) for c in track.cues] == [
        (2.0, 4.5, "Hello there."), (5.0, 6.0, "How are you?"), (7.0, 8.0, "Fine."),
    ]  # fmt: skip
    assert track.title == "Speech (English)"
    assert not track.activity and track.stop is None and not service.running
    qtbot.waitUntil(lambda: next((tmp_path / "cache").glob("*.speech.json"), None) is not None)

    _load(player, film, start_time=10.0)  # opened again
    qtbot.waitUntil(lambda: service.track() is not None)
    again = service.track()
    assert again is not None and again.title == "Speech (English)"
    assert [c.start for c in again.cues] == [2.0, 5.0, 7.0]


@runs_fake_ffmpeg
def test_a_model_with_beam_search_has_it_passed_on(qtbot, tmp_path, player, make_service):
    tools = fake_whisper_ffmpeg(tmp_path, LINES)
    service = make_service(tools)
    qtbot.waitUntil(lambda: service.available is True)
    _load(player, tmp_path / "film.mkv")
    thorough = dataclasses.replace(models.MODELS[0], beam_size=5)
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "fi", thorough)
    args = json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))["args"]
    assert ":beam_size=5" in args[args.index("-af") + 1]


RUSSIAN = [line.replace('"en"', '"ru"') for line in LINES]


@runs_fake_ffmpeg
def test_a_translation_is_a_track_of_its_own(qtbot, tmp_path, player, make_service):
    tools = fake_whisper_ffmpeg(tmp_path, RUSSIAN, delay=0.05)
    service = make_service(tools)
    qtbot.waitUntil(lambda: service.available is True)
    film = tmp_path / "film.mkv"
    _load(player, film)
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "", models.MODELS[0])
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "", models.MODELS[0], translate=True)
        translation = service.track(translated=True)
        assert translation is not None and translation.key == TRANSLATION_KEY
        assert translation.title == "Speech (translated into English)"
        assert translation.activity == "Translating speech"
    graphs = [_graph(run) for run in _runs(tmp_path) if "-af" in run["args"]]
    assert ["translate=1" in graph for graph in graphs] == [False, True]

    # The translation does not replace the transcript in the spoken language.
    spoken, translation = service.tracks()
    assert (spoken.key, spoken.title, spoken.language) == (TRACK_KEY, "Speech (Russian)", "")
    assert translation.title == "Speech (Russian → English)" and translation.language == "en"
    cache = tmp_path / "cache"
    qtbot.waitUntil(lambda: len(list(cache.glob("*.json"))) == 2)
    assert {path.name.split(".", 1)[1] for path in cache.glob("*.json")} == {
        "speech.json", "speech-en.json",
    }  # fmt: skip

    _load(player, film)  # opened again: both come back
    qtbot.waitUntil(lambda: len(service.tracks()) == 2)
    assert [track.title for track in service.tracks()] == [
        "Speech (Russian)", "Speech (Russian → English)",
    ]  # fmt: skip
    assert service.track(translated=True).language == "en"

    # Stopped, a translation says so too.
    with qtbot.waitSignal(service.changed, timeout=10000):
        service.start(1, "ru", models.MODELS[0], translate=True)
    qtbot.waitUntil(lambda: bool(service.track(translated=True).cues))
    service.stop()
    assert service.track(translated=True).title == "Speech (Russian → English, stopped)"
    assert service.track().title == "Speech (Russian)"


def test_a_model_that_cannot_translate_is_not_asked_to(qtbot, tmp_path, player, make_service):
    service = make_service(None)
    turbo = dataclasses.replace(models.MODELS[0], translates=False)
    with pytest.raises(ValueError, match="cannot translate"):
        service.start(1, "ru", turbo, translate=True)


@runs_fake_ffmpeg
def test_stopping_keeps_the_lines_so_far(qtbot, tmp_path, player, make_service):
    tools = fake_whisper_ffmpeg(tmp_path, LINES * 30, delay=0.05)
    service = make_service(tools)
    _load(player, tmp_path / "film.mkv")
    service.start(1, "fi", models.MODELS[0])
    track = service.track()
    assert track is not None and track.title == "Speech (Finnish)"
    qtbot.waitUntil(lambda: len(track.cues) >= 2)
    assert track.stop is not None
    track.stop()
    assert not service.running and track.title == "Speech (Finnish, stopped)"
    count = len(track.cues)
    qtbot.wait(200)
    assert len(track.cues) == count  # nothing arrives after stopping
    assert not list((tmp_path / "cache").glob("*.speech.json"))


@runs_fake_ffmpeg
def test_a_failure_is_reported_and_an_empty_track_removed(qtbot, tmp_path, player, make_service):
    tools = fake_whisper_ffmpeg(tmp_path, [], stderr="Could not open the model\n", code=1)
    service = make_service(tools)
    _load(player, tmp_path / "film.mkv")
    with qtbot.waitSignal(service.failed, timeout=10000) as blocker:
        service.start(1, "en", models.MODELS[0])
    assert "Could not open the model" in blocker.args[0]
    assert service.track() is None and not service.running


@runs_fake_ffmpeg
def test_opening_another_file_stops_recognition(qtbot, tmp_path, player, make_service):
    tools = fake_whisper_ffmpeg(tmp_path, LINES * 30, delay=0.05)
    service = make_service(tools)
    _load(player, tmp_path / "film.mkv")
    service.start(1, "en", models.MODELS[0])
    assert service.running
    _load(player, tmp_path / "other.mkv")
    assert not service.running and service.track() is None


def test_without_the_filter_recognition_is_unavailable(qtbot, tmp_path, player, subtitles):
    service = SpeechService(player, subtitles, tools=None, models=models.ModelStore(tmp_path))
    assert service.available is False
    service.shutdown()


# -- on screen ---------------------------------------------------------------------


def test_a_generated_track_is_offered_for_the_screen(
    qtbot, tmp_path, player, subtitles, monkeypatch
):
    monkeypatch.setattr("tarkka.core.subtitles.store.SCREEN_UPDATE_MS", 1000)
    _load(player, tmp_path / "film.mkv")
    track = SubtitleTrack(
        key=TRACK_KEY, kind=TrackKind.GENERATED, title="Speech (English)",
        status=TrackStatus.READY, activity="Recognising speech",
    )  # fmt: skip
    subtitles.add_track(track)
    qtbot.wait(50)
    assert TRACK_KEY not in player.generated_srt  # no lines yet

    track.add_cues([Cue(1.0, 2.0, "One", "One")])
    subtitles.track_changed(TRACK_KEY)
    qtbot.wait(100)
    assert TRACK_KEY not in player.generated_srt  # while it grows, every few seconds
    qtbot.waitUntil(lambda: TRACK_KEY in player.generated_srt, timeout=3000)
    (info,) = [t for t in player.subtitle_tracks if t.generated_key == TRACK_KEY]
    assert info.title == "Speech (English)"
    assert "00:00:01,000 --> 00:00:02,000\nOne" in player.generated_srt[TRACK_KEY]
    assert [t.key for t in subtitles.tracks] == [TRACK_KEY]  # not listed twice
    assert track.engine_id == info.id
    assert subtitles.track_for_engine_id(info.id) is track

    track.add_cues([Cue(3.0, 4.0, "Two", "Two")])
    track.activity = ""
    subtitles.track_changed(TRACK_KEY)
    qtbot.waitUntil(lambda: "Two" in player.generated_srt[TRACK_KEY], timeout=300)  # at once

    subtitles.remove_track(TRACK_KEY)
    qtbot.waitUntil(lambda: TRACK_KEY not in player.generated_srt, timeout=300)
    assert not player.subtitle_tracks


def test_a_cleared_track_that_was_on_screen_is_shown_again(qtbot, tmp_path, player, subtitles):
    """Starting recognition again keeps the transcript on screen (ADR 0035)."""
    _load(player, tmp_path / "film.mkv")
    srt = tmp_path / "film.en.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nFrom the file\n", encoding="utf-8")
    player.add_subtitle_file(srt)
    (file_info,) = player.subtitle_tracks

    def speech(cues: list[Cue]) -> SubtitleTrack:
        track = SubtitleTrack(
            key=TRACK_KEY, kind=TrackKind.GENERATED, title="Speech", status=TrackStatus.READY
        )
        track.set_cues(cues)
        return track

    def on_screen() -> int | None:
        return next((t.id for t in player.subtitle_tracks if t.generated_key == TRACK_KEY), None)

    subtitles.add_track(speech([Cue(1.0, 2.0, "One", "One")]))
    qtbot.waitUntil(lambda: on_screen() is not None, timeout=1000)
    player.select_subtitle_track(on_screen())

    subtitles.add_track(speech([]))  # recognition starts again
    qtbot.waitUntil(lambda: on_screen() is None, timeout=1000)
    assert player.subtitle_track_id is None
    subtitles.add_track(speech([Cue(3.0, 4.0, "Two", "Two")]))
    qtbot.waitUntil(lambda: player.subtitle_track_id is not None, timeout=1000)
    assert player.subtitle_track_id == on_screen()
    assert "Two" in player.generated_srt[TRACK_KEY]

    # Chosen meanwhile, another track stays.
    subtitles.add_track(speech([]))
    qtbot.waitUntil(lambda: on_screen() is None, timeout=1000)
    player.select_subtitle_track(file_info.id)
    subtitles.add_track(speech([Cue(5.0, 6.0, "Three", "Three")]))
    qtbot.waitUntil(lambda: on_screen() is not None, timeout=1000)
    qtbot.wait(50)
    assert player.subtitle_track_id == file_info.id

    # A track that was not on screen is not put there.
    subtitles.add_track(speech([]))
    qtbot.waitUntil(lambda: on_screen() is None, timeout=1000)
    subtitles.add_track(speech([Cue(7.0, 8.0, "Four", "Four")]))
    qtbot.waitUntil(lambda: on_screen() is not None, timeout=1000)
    qtbot.wait(50)
    assert player.subtitle_track_id == file_info.id


@runs_fake_ffmpeg
def test_starting_recognition_shows_its_track_in_the_panel(
    qtbot, tmp_path, player, subtitles, make_service
):
    tools = fake_whisper_ffmpeg(tmp_path, LINES, delay=0.05)
    service = make_service(tools)
    qtbot.waitUntil(lambda: service.available is True)
    _load(player, tmp_path / "film.mkv")
    srt = tmp_path / "film.en.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nFrom the file\n", encoding="utf-8")
    player.add_subtitle_file(srt)
    settings = FeatureSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), "t")
    panel = TranscriptPanel(player, subtitles, settings)
    qtbot.addWidget(panel)
    assert panel.track is not None and panel.track.kind is TrackKind.EXTERNAL

    for _run in range(2):  # the first time, and again with the transcript shown
        with qtbot.waitSignal(service.finished, timeout=10000) as done:
            service.start(1, "", models.MODELS[0])
            assert panel.track is service.track()
            assert panel._tracks_combo.currentData() == TRACK_KEY
        assert panel.track is service.track()
        assert [c.plain for c in panel.track.cues] == [
            "Hello there.", "How are you?", "Fine.",
        ]  # fmt: skip
        assert done.args[0] > 0  # how long it took
    assert not settings.value("panel_language", "", str)  # not the user's choice of language
    panel.shutdown()


def test_the_subtitles_menu_offers_the_transcript(qtbot, tmp_path, player, subtitles):
    from tarkka.ui.main_window import MainWindow

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(player, settings=settings, subtitles=subtitles, features=[])
    qtbot.addWidget(window)
    menu = window.menu("Subtitles")

    def choice(text: str):
        return next((a for a in menu.actions() if a.text() == text), None)

    _load(player, tmp_path / "film.mkv")
    track = SubtitleTrack(
        key=TRACK_KEY, kind=TrackKind.GENERATED, title="Speech (English)",
        status=TrackStatus.READY, cues=[Cue(1.0, 2.0, "One", "One")],
    )  # fmt: skip
    subtitles.add_track(track)
    qtbot.waitUntil(lambda: choice("Speech (English)") is not None, timeout=1000)
    action = choice("Speech (English)")
    action.trigger()
    (info,) = player.subtitle_tracks
    assert player.subtitle_track_id == info.id and action.isChecked()

    track.add_cues([Cue(3.0, 4.0, "Two", "Two")])
    track.title = "Speech (English), stopped"
    subtitles.track_changed(TRACK_KEY)
    qtbot.waitUntil(lambda: choice("Speech (English), stopped") is not None, timeout=1000)
    assert choice("Speech (English), stopped") is action  # the menu is updated, not rebuilt
    assert action.isChecked()


@runs_fake_ffmpeg
def test_a_cached_transcript_is_offered_when_the_file_opens_again(
    qtbot, tmp_path, player, make_service
):
    service = make_service(fake_whisper_ffmpeg(tmp_path, LINES))
    film = tmp_path / "film.mkv"
    _load(player, film)
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "en", models.MODELS[0])
    qtbot.waitUntil(lambda: TRACK_KEY in player.generated_srt, timeout=1000)
    qtbot.waitUntil(lambda: next((tmp_path / "cache").glob("*.speech.json"), None) is not None)

    _load(player, film)  # opened again: the player has forgotten the track
    assert not player.subtitle_tracks and not player.generated_srt
    qtbot.waitUntil(lambda: TRACK_KEY in player.generated_srt, timeout=3000)
    assert "Fine." in player.generated_srt[TRACK_KEY]


# -- transcript panel --------------------------------------------------------------


def test_the_panel_shows_a_growing_track_with_progress_and_stop(qtbot, tmp_path, player, subtitles):
    stopped: list[bool] = []
    track = SubtitleTrack(
        key=TRACK_KEY, kind=TrackKind.GENERATED, title="Speech", status=TrackStatus.READY,
        activity="Recognising speech", progress=0.0, stop=lambda: stopped.append(True),
    )  # fmt: skip
    player.finish_loading(Path("/videos/film.mkv"))
    subtitles.add_track(track)
    settings = FeatureSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), "t")
    panel = TranscriptPanel(player, subtitles, settings)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    assert panel._message.text() == "Recognising speech… 0 %"
    assert panel._activity_bar.isVisible() and panel._stop_button.isVisible()

    resets: list[int] = []
    inserted: list[int] = []
    panel._cue_model.modelReset.connect(lambda: resets.append(1))
    panel._cue_model.rowsInserted.connect(lambda _parent, first, last: inserted.append(last))
    track.add_cues([Cue(1.0, 2.0, "One", "One")])
    track.progress = 0.25
    subtitles.track_changed(TRACK_KEY)
    assert panel._cue_model.rowCount() == 1
    track.add_cues([Cue(3.0, 4.0, "Two", "Two"), Cue(5.0, 6.0, "Three", "Three")])
    subtitles.track_changed(TRACK_KEY)
    assert panel._cue_model.rowCount() == 3 and inserted == [2]  # appended, not reset
    assert len(resets) == 1  # the first line replaced the message
    assert panel._activity_label.text() == "Recognising speech… 25 %"
    assert "recognising speech… 25 %" in panel._tracks_combo.currentText()

    qtbot.mouseClick(panel._stop_button, Qt.MouseButton.LeftButton)
    assert stopped == [True]
    track.activity, track.stop, track.progress = "", None, None
    subtitles.track_changed(TRACK_KEY)
    assert not panel._activity_bar.isVisible()
    panel.shutdown()


# -- graphics card (ADR 0037) ------------------------------------------------------

CARDS = ("0 = Built In (radv) | uma: 1 | fp16: 1", "1 = Big Card (NVIDIA) | uma: 0 | fp16: 1")


def _runs(tmp_path: Path) -> list[dict]:
    """FFmpeg's runs apart from looking at its filter's options."""
    path = tmp_path / "runs.jsonl"
    runs = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [run for run in runs if "-h" not in run["args"]]


def _graph(run: dict) -> str:
    return run["args"][run["args"].index("-af") + 1]


@runs_fake_ffmpeg
def test_a_failure_on_the_card_runs_again_on_the_processor(qtbot, tmp_path, player, make_service):
    # whisper.cpp could not set up the card and would have gone on with the processor.
    tools = fake_whisper_ffmpeg(tmp_path, LINES, vulkan=True, gpu_fails="init")
    service = make_service(tools)
    qtbot.waitUntil(lambda: service.available is True)
    _load(player, tmp_path / "film.mkv", start_time=10.0)
    fell_back: list[str] = []
    gpu_failed: list[str] = []
    service.fell_back.connect(fell_back.append)
    service.gpu_failed.connect(gpu_failed.append)

    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "", models.MODELS[0], GpuDevice(0, "Fake Card"))
    track = service.track()
    assert track is not None
    # The card's lines are dropped, not doubled.
    assert [c.plain for c in track.cues] == ["Hello there.", "How are you?", "Fine."]
    assert len(fell_back) == 1 and fell_back[0].startswith("Fake Card could not be used")
    assert gpu_failed == fell_back
    first, second = _runs(tmp_path)
    assert first["ggml"] is not None and ":use_gpu=true:" in _graph(first)
    assert second["ggml"] is None and ":use_gpu=false:" in _graph(second)


@runs_fake_ffmpeg
def test_every_failure_on_the_card_and_the_time_taken_are_logged(
    qtbot, tmp_path, player, make_service, caplog
):
    tools = fake_whisper_ffmpeg(tmp_path, LINES)  # no Vulkan backend next to it
    service = make_service(tools)
    qtbot.waitUntil(lambda: service.available is True)
    _load(player, tmp_path / "film.mkv")

    with (
        caplog.at_level(logging.INFO, logger="tarkka.core.speech.service"),
        qtbot.waitSignal(service.finished, timeout=10000),
    ):
        service.start(1, "en", models.MODELS[0], GpuDevice(0, "Fake Card"))
    logged = [r.getMessage() for r in caplog.records if r.name == "tarkka.core.speech.service"]
    assert logged[:2] == [
        "Recognising speech with the Fast model on Fake Card, language: English",
        "Speech recognition on Fake Card failed: this FFmpeg has no Vulkan backend",
    ]
    assert re.fullmatch(
        r"Speech recognised in \d+\.\d s with the Fast model on the processor", logged[2]
    )


@runs_fake_ffmpeg
def test_when_the_processor_fails_too_the_card_is_not_blamed(qtbot, tmp_path, player, make_service):
    tools = fake_whisper_ffmpeg(
        tmp_path, [], code=1, stderr="Invalid data found when processing input\n",
        vulkan=True, gpu_fails="crash",
    )  # fmt: skip
    service = make_service(tools)
    qtbot.waitUntil(lambda: service.available is True)
    _load(player, tmp_path / "film.mkv")
    fell_back: list[str] = []
    gpu_failed: list[str] = []
    service.fell_back.connect(fell_back.append)
    service.gpu_failed.connect(gpu_failed.append)

    with qtbot.waitSignal(service.failed, timeout=10000) as failure:
        service.start(1, "", models.MODELS[0], GpuDevice(0, "Fake Card"))
    assert "Invalid data found" in failure.args[0]
    assert len(fell_back) == 1 and gpu_failed == []
    assert len(_runs(tmp_path)) == 2


def _gpu_dialog(qtbot, model_store, gpu: GpuDevices, **kwargs) -> RecogniseDialog:
    manager = ModelManager(model_store)
    track = AudioTrackInfo(id=1, codec="aac", selected=True, stream_index=1)
    dialog = RecogniseDialog(
        [track], manager, lambda _over: None, last_model="fast", gpu=gpu, **kwargs
    )
    qtbot.addWidget(dialog)
    return dialog


def _combo_texts(dialog: RecogniseDialog) -> list[str]:
    combo = dialog._gpu_combo
    return [combo.itemText(index) for index in range(combo.count())]


@pytest.fixture
def translating_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> models.ModelStore:
    """Fast and Accurate downloaded, Thorough not; Accurate cannot translate."""
    fast, accurate, thorough = (
        models.SpeechModel(id, id.title(), "", _served(tmp_path, f"{id}.bin", id.encode() * 100))
        for id in ("fast", "accurate", "thorough")
    )
    accurate = dataclasses.replace(accurate, translates=False)
    monkeypatch.setattr(models, "VAD_MODEL", _served(tmp_path, "vad.bin", b"v" * 100))
    monkeypatch.setattr(models, "MODELS", (fast, accurate, thorough))
    monkeypatch.setattr("tarkka.features.speech.dialogs.MODELS", (fast, accurate, thorough))
    store = models.ModelStore(tmp_path / "models")
    store.download(fast, CancelToken())
    store.download(accurate, CancelToken())
    return store


def _models_offered(dialog: RecogniseDialog) -> list[tuple[str, bool]]:
    combo = dialog._model_combo
    items = combo.model()
    return [(combo.itemText(i), items.item(i).isEnabled()) for i in range(combo.count())]


def test_the_dialog_translates_only_with_models_that_can(qtbot, translating_store):
    manager = ModelManager(translating_store)
    track = AudioTrackInfo(id=1, codec="aac", language="rus", selected=True, stream_index=1)
    dialog = RecogniseDialog([track], manager, lambda _over: None, last_model="accurate")
    qtbot.addWidget(dialog)
    start = dialog._buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert dialog.language == "ru" and not dialog.translate
    assert dialog._text_combo.currentText() == "The spoken language"
    assert dialog.model is not None and dialog.model.id == "accurate"

    dialog._text_combo.setCurrentIndex(1)  # English (translated)
    assert dialog.translate
    assert _models_offered(dialog) == [
        ("Fast", True), ("Accurate (does not translate)", False),
        ("Thorough (not downloaded)", False),
    ]  # fmt: skip
    assert dialog.model is not None and dialog.model.id == "fast" and start.isEnabled()
    assert dialog._hint.text() == (
        "For translating, the Thorough model is suggested: Fast translates loosely."
    )

    dialog._text_combo.setCurrentIndex(0)  # back: the model chosen stays
    assert not dialog.translate and dialog.model.id == "fast"
    assert ("Accurate", True) in _models_offered(dialog)

    # English needs no translation into English.
    dialog._text_combo.setCurrentIndex(1)
    dialog._language_combo.setCurrentIndex(dialog._language_combo.findData("en"))
    assert not dialog._text_combo.isEnabled() and not dialog.translate
    assert ("Accurate", True) in _models_offered(dialog)
    dialog._language_combo.setCurrentIndex(dialog._language_combo.findData("ru"))
    assert dialog._text_combo.isEnabled() and dialog.translate


def test_without_a_model_that_translates_the_dialog_says_which_can(qtbot, translating_store):
    translating_store.delete(models.MODELS[0])  # only Accurate is left
    manager = ModelManager(translating_store)
    track = AudioTrackInfo(id=1, codec="aac", selected=True, stream_index=1)
    dialog = RecogniseDialog([track], manager, lambda _over: None)
    qtbot.addWidget(dialog)
    start = dialog._buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert start.isEnabled()
    dialog._text_combo.setCurrentIndex(1)
    assert dialog.model is None and not start.isEnabled()
    assert dialog._hint.text() == (
        "Translating needs the Fast or Thorough model: download one in Speech models…."
    )


@runs_fake_ffmpeg
def test_cards_are_looked_for_only_when_the_card_is_chosen(qtbot, tmp_path, model_store):
    tools = fake_whisper_ffmpeg(tmp_path, [], vulkan=True, devices=CARDS)
    gpu = GpuDevices(tools)
    dialog = _gpu_dialog(qtbot, model_store, gpu)
    box = dialog._gpu_box
    start = dialog._buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert box.isVisibleTo(dialog) and not box.isChecked() and start.isEnabled()
    assert dialog.gpu_device is None and _runs(tmp_path) == []  # no Vulkan driver touched

    box.setChecked(True)
    assert gpu.searching and not start.isEnabled()
    assert _combo_texts(dialog) == ["Looking for graphics cards…"]
    qtbot.waitUntil(lambda: gpu.devices is not None)
    assert _combo_texts(dialog) == [
        "Big Card", "Built In (integrated, can be slower than the processor)"
    ]  # fmt: skip
    assert dialog.gpu_device == GpuDevice(1, "Big Card") and start.isEnabled()

    box.setChecked(False)
    assert dialog.gpu_device is None
    box.setChecked(True)
    assert len(_runs(tmp_path)) == 1  # looked for once a session
    gpu.shutdown()


@runs_fake_ffmpeg
def test_the_chosen_card_is_offered_again(qtbot, tmp_path, model_store):
    tools = fake_whisper_ffmpeg(tmp_path, [], vulkan=True, devices=CARDS)
    gpu = GpuDevices(tools)
    dialog = _gpu_dialog(qtbot, model_store, gpu, use_gpu=True, gpu_name="Built In")
    assert dialog._gpu_box.isChecked() and gpu.searching
    qtbot.waitUntil(lambda: gpu.devices is not None)
    assert dialog.gpu_device == GpuDevice(0, "Built In", integrated=True)
    gpu.shutdown()


@runs_fake_ffmpeg
def test_without_a_card_the_choice_is_turned_off(qtbot, tmp_path, model_store):
    tools = fake_whisper_ffmpeg(tmp_path, [], vulkan=True, devices=())
    gpu = GpuDevices(tools)
    dialog = _gpu_dialog(qtbot, model_store, gpu, use_gpu=True)
    assert not dialog._gpu_hint.isVisibleTo(dialog)
    qtbot.waitUntil(lambda: gpu.devices is not None)
    assert not dialog._gpu_box.isChecked() and not dialog._gpu_box.isEnabled()
    assert dialog.gpu_device is None
    assert dialog._gpu_hint.isVisibleTo(dialog)
    assert dialog._gpu_hint.text() == "No graphics card that Vulkan can use was found."
    gpu.shutdown()


def test_without_the_backend_the_card_is_not_offered(qtbot, tmp_path, model_store):
    tools = fake_whisper_ffmpeg(tmp_path, [])  # an FFmpeg run from source
    for gpu in (GpuDevices(tools), GpuDevices(None)):
        assert not gpu.supported and gpu.devices == []
        dialog = _gpu_dialog(qtbot, model_store, gpu, use_gpu=True)
        assert not dialog._gpu_box.isVisibleTo(dialog) and not dialog.use_gpu
        assert dialog.gpu_device is None


@runs_fake_ffmpeg
def test_the_feature_remembers_the_card_until_it_fails(
    qtbot, tmp_path, model_store, monkeypatch, no_blocking_warnings
):
    tools = fake_whisper_ffmpeg(tmp_path, LINES, vulkan=True, devices=CARDS, gpu_fails="init")
    feature = SpeechFeature(tools=tools, models=model_store, cache=None)
    player = FakePlayer()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("features/speech/model", "fast")
    window = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(window)
    _load(player, tmp_path / "film.mkv")

    def choose_the_card(dialog: RecogniseDialog) -> int:
        dialog._gpu_box.setChecked(True)
        qtbot.waitUntil(lambda: dialog.gpu_device is not None)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(RecogniseDialog, "exec", choose_the_card)
    service = feature.service
    assert service is not None
    with qtbot.waitSignal(service.finished, timeout=10000):
        feature.open_recognise_dialog()
        assert settings.value("features/speech/use_gpu", type=bool) is True
        assert settings.value("features/speech/gpu_device") == "Big Card"
    looking, on_the_card, on_the_processor = _runs(tmp_path)
    assert _graph(looking) == "whisper" and _graph(on_the_card).endswith(":gpu_device=1")
    assert on_the_processor["ggml"] is None
    assert settings.value("features/speech/use_gpu", type=bool) is False
    assert len(no_blocking_warnings) == 1
    assert "processor instead" in no_blocking_warnings[0]
    no_blocking_warnings.clear()
    window.close()


# -- feature -----------------------------------------------------------------------


@runs_fake_ffmpeg
def test_the_feature_saves_the_transcript_as_srt(qtbot, tmp_path, model_store, monkeypatch):
    tools = fake_whisper_ffmpeg(tmp_path, LINES)
    feature = SpeechFeature(tools=tools, models=model_store, cache=None)
    player = FakePlayer()
    store = SubtitleStore(player, tools=None)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(player, settings=settings, subtitles=store, features=[feature])
    qtbot.addWidget(window)
    menu = next(
        a.menu() for a in window.menuBar().actions() if a.text().replace("&", "") == "Subtitles"
    )
    texts = [action.text().replace("&", "") for action in menu.actions()]
    assert "Recognise speech…" in texts and "Speech models…" in texts
    assert not feature.save_action.isEnabled() and not feature.recognise_action.isEnabled()

    film = tmp_path / "film.mkv"
    _load(player, film)
    assert feature.recognise_action.isEnabled()
    assert feature.service is not None
    with qtbot.waitSignal(feature.service.finished, timeout=10000):
        feature.service.start(1, "en", models.MODELS[0])
        assert feature.stop_action.isEnabled() and not feature.recognise_action.isEnabled()
    assert feature.save_action.isEnabled()

    target = tmp_path / "film.en.srt"
    monkeypatch.setattr(feature, "ask_save_path", lambda suggestion: target)
    feature.save_transcript()
    assert target.read_text(encoding="utf-8").startswith(
        "1\n00:00:12,000 --> 00:00:14,500\nHello there.\n\n2\n"
    )
    window.close()


@runs_fake_ffmpeg
def test_the_feature_translates_and_asks_which_transcript_to_save(
    qtbot, tmp_path, model_store, monkeypatch
):
    tools = fake_whisper_ffmpeg(tmp_path, RUSSIAN)
    feature = SpeechFeature(tools=tools, models=model_store, cache=None)
    player = FakePlayer()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(window)
    film = tmp_path / "film.mkv"
    _load(player, film)
    service = feature.service
    assert service is not None
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(1, "ru", models.MODELS[0])
    saved: list[Path] = []
    monkeypatch.setattr(feature, "ask_save_path", lambda suggestion: saved.append(suggestion))
    feature.save_transcript()  # one transcript: nothing to ask
    assert saved == [tmp_path / "film.srt"]

    def translate(dialog: RecogniseDialog) -> int:
        assert dialog.language == "en" and not dialog._text_combo.isEnabled()  # the track's tag
        dialog._language_combo.setCurrentIndex(dialog._language_combo.findData("ru"))
        dialog._text_combo.setCurrentIndex(1)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(RecogniseDialog, "exec", translate)
    shown: list[str] = []
    monkeypatch.setattr(window.video_area, "show_message", lambda text, *_a: shown.append(text))
    with qtbot.waitSignal(service.finished, timeout=10000):
        feature.open_recognise_dialog()
    assert ":translate=1:" in _graph(_runs(tmp_path)[-1])
    assert shown[0].startswith("Translating speech into English: the lines appear")
    assert shown[-1].startswith("Speech translated into English in ")

    asked: list[list[str]] = []

    def answer(tracks: list[SubtitleTrack]) -> SubtitleTrack:
        asked.append([track.title for track in tracks])
        return tracks[1]

    monkeypatch.setattr(feature, "ask_which_transcript", answer)
    target = tmp_path / "chosen.srt"
    monkeypatch.setattr(
        feature, "ask_save_path", lambda suggestion: saved.append(suggestion) or target
    )
    feature.save_transcript()
    assert asked == [["Speech (Russian)", "Speech (Russian → English)"]]
    assert saved[-1] == tmp_path / "film.en.srt"  # beside the transcript's film.srt
    assert "Hello there." in target.read_text(encoding="utf-8")
    window.close()


def test_the_models_window_downloads_and_deletes(qtbot, model_store, monkeypatch):
    manager = ModelManager(model_store)
    window = SpeechModelsWindow(manager)
    qtbot.addWidget(window)
    accurate = models.MODELS[1]
    assert window._rows["fast"][2].text() == "Delete"
    assert window._rows["accurate"][2].text() == "Download"
    assert "The models take" in window._usage.text()

    window._rows["accurate"][2].click()
    assert manager.downloading is accurate
    qtbot.waitUntil(lambda: manager.downloading is None and manager.is_installed(accurate))
    assert window._rows["accurate"][2].text() == "Delete"

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window._rows["fast"][2].click()
    window._rows["accurate"][2].click()
    assert manager.installed() == [] and model_store.vad_path is None
    assert window._rows["fast"][2].text() == "Download"
    assert not window._open_button.isEnabled()  # the folder is gone
    manager.shutdown()


def test_without_the_filter_the_message_tells_how_to_run_from_source(qtbot, tmp_path, monkeypatch):
    feature = SpeechFeature(tools=None, models=models.ModelStore(tmp_path / "models"), cache=None)
    player = FakePlayer()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(window)
    _load(player, tmp_path / "film.mkv")
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda _parent, _title, text: shown.append(text)
    )
    feature.open_recognise_dialog()
    assert len(shown) == 1 and "whisper filter" in shown[0]
    assert "first on PATH" in shown[0]  # the tests run from source
    window.close()


def test_the_models_window_opens_on_top_of_the_recognise_dialog(qtbot, tmp_path, model_store):
    feature = SpeechFeature(tools=None, models=model_store, cache=None)
    player = FakePlayer()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(
        player, settings=settings, subtitles=SubtitleStore(player, tools=None), features=[feature]
    )
    qtbot.addWidget(window)
    track = AudioTrackInfo(id=1, codec="aac", selected=True, stream_index=1)
    assert feature.manager is not None
    dialog = RecogniseDialog([track], feature.manager, feature.open_models_window, parent=window)
    qtbot.addWidget(dialog)
    seen: list[object] = []

    def look_and_close() -> None:
        modal = QApplication.activeModalWidget()
        seen.append(modal)
        if isinstance(modal, SpeechModelsWindow):
            seen.append(modal.parent())
            modal.reject()  # the Close button

    QTimer.singleShot(0, look_and_close)
    button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Speech models…")
    button.click()  # returns when the models window is closed
    assert isinstance(seen[0], SpeechModelsWindow) and seen[1] is dialog
    window.close()


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (0, "0.0 MB"),
        (20_000, "0.1 MB"),  # something is never shown as nothing
        (412_345, "0.4 MB"),
        (7_865_732, "7.9 MB"),
        (9_960_000, "10 MB"),
        (147_951_465, "148 MB"),
        (1_081_140_203, "1.1 GB"),
    ],
)
def test_sizes_keep_a_decimal_below_ten_megabytes(size: int, text: str) -> None:
    assert format_megabytes(size) == text
