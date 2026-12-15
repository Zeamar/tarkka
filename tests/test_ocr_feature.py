# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for text recognition in the user interface: service, panel and feature (ADR 0038)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox

from tarkka.core.ocr import models
from tarkka.core.ocr.cache import RecognisedTextCache
from tarkka.core.ocr.manager import TextModelManager
from tarkka.core.ocr.service import TextRecognitionService, recognised_key
from tarkka.core.subtitles.ffmpeg import CancelToken, StreamInfo
from tarkka.core.subtitles.model import TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.features.ocr import TextRecognitionFeature
from tarkka.features.ocr.dialogs import RecogniseTextDialog, TextModelsWindow
from tarkka.features.transcript import TranscriptFeature
from tarkka.ui.main_window import MainWindow, onscreen_track_label
from tests.fakes import FakePlayer, fake_ocr_ffmpeg, runs_fake_ffmpeg

FRAMES = [(12.0, "Hei!"), (14.0, ""), (15.0, "Mitä\nnyt?"), (15.5, "Mitä\nnyt?"), (17.0, "")]
IMAGE_KEY = "stream:2"
TEXT_KEY = recognised_key(IMAGE_KEY)


@pytest.fixture(autouse=True)
def no_blocking_messages(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """A message box would wait for a click that never comes; record it instead."""
    shown: list[str] = []
    for kind in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, kind, lambda _parent, _title, text: shown.append(text))
    yield shown
    assert not shown, shown


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> models.TextModelStore:
    """A models folder with the Finnish model; Swedish can be downloaded."""
    server = tmp_path / "server"
    server.mkdir()
    table = {}
    for code, content in {"fin": b"f" * 3000, "swe": b"s" * 200_000}.items():
        (server / f"{code}.traineddata").write_bytes(content)
        table[code] = (len(content), hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(models, "_TESSDATA", server.as_uri() + "/")
    monkeypatch.setattr(models, "_MODELS", table)
    offered = {"fin": "Finnish", "swe": "Swedish"}
    monkeypatch.setattr("tarkka.features.ocr.dialogs.LANGUAGES", offered)
    store = models.TextModelStore(tmp_path / "models" / "tessdata")
    store.download("fin", CancelToken())
    return store


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def subtitles(player: FakePlayer, qapp) -> Iterator[SubtitleStore]:
    subtitles = SubtitleStore(player, tools=None)
    yield subtitles
    subtitles.shutdown()


def _load(player: FakePlayer, subtitles: SubtitleStore, path: Path, start_time: float = 0.0):
    """Open a "film" with a Finnish DVD track and a DVB track without a language."""
    if not path.exists():
        path.write_bytes(b"not really a film" * 100)
    player.finish_loading(path, duration=100.0, start_time=start_time)
    subtitles._on_probed(
        [StreamInfo(2, "dvd_subtitle", "fin", "Suomi"), StreamInfo(3, "dvb_subtitle")]
    )


@pytest.fixture
def make_service(player, subtitles, store, tmp_path: Path) -> Iterator:
    """Services that are shut down after the test, so no worker outlives it (ADR 0028)."""
    made: list[tuple[TextRecognitionService, TextModelManager]] = []

    def make(tools) -> TextRecognitionService:
        manager = TextModelManager(store)
        cache = RecognisedTextCache(tmp_path / "cache")
        service = TextRecognitionService(player, subtitles, manager, tools=tools, cache=cache)
        made.append((service, manager))
        return service

    yield make
    for service, manager in made:
        service.shutdown()
        manager.shutdown()


def _texts(track) -> list[tuple[float, float, str]]:
    return [(cue.start, cue.end, cue.plain) for cue in track.cues]


@runs_fake_ffmpeg
def test_recognised_subtitles_grow_a_track_that_is_kept(
    qtbot, tmp_path, player, subtitles, make_service
):
    service = make_service(fake_ocr_ffmpeg(tmp_path, FRAMES, delay=0.05))
    qtbot.waitUntil(lambda: service.available is True)
    film = tmp_path / "film.mkv"
    _load(player, subtitles, film, start_time=10.0)
    assert [track.key for track in service.image_tracks()] == ["stream:2", "stream:3"]

    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(IMAGE_KEY, "fin")
        track = subtitles.track(TEXT_KEY)
        assert track is not None and track.kind is TrackKind.GENERATED and service.running
        assert track.activity == "Recognising text" and track.stop is not None
        assert track.title == "Recognised text: Suomi" and track.language == "fin"
    track = subtitles.track(TEXT_KEY)
    assert track is not None and not track.activity and track.stop is None
    assert _texts(track) == [(2.0, 4.0, "Hei!"), (5.0, 7.0, "Mitä\nnyt?")]
    assert not service.running and service.language == ""
    args = json.loads((tmp_path / "record.json").read_text())["args"]
    assert "-canvas_size" not in args  # a DVD track has its size
    assert f"datapath={store_path(service)}" in args[args.index("-filter_complex") + 1]
    qtbot.waitUntil(lambda: next((tmp_path / "cache").glob("*.text.json"), None) is not None)

    _load(player, subtitles, film, start_time=10.0)  # opened again
    qtbot.waitUntil(lambda: subtitles.track(TEXT_KEY) is not None)
    again = subtitles.track(TEXT_KEY)
    assert again is not None and again.title == "Recognised text: Suomi"
    assert again.language == "fin" and _texts(again) == _texts(track)


def store_path(service: TextRecognitionService) -> str:
    return service.manager.store.directory.as_posix().replace(":", "\\\\:")


@runs_fake_ffmpeg
def test_a_dvb_track_is_drawn_on_its_display_size(qtbot, tmp_path, player, subtitles, make_service):
    display = bytes.fromhex("0f140001000500077f0437")  # 1920x1080
    service = make_service(fake_ocr_ffmpeg(tmp_path, FRAMES, display=display))
    _load(player, subtitles, tmp_path / "film.ts")
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start("stream:3", "fin")
        track = subtitles.track("text:stream:3")
        assert track.title == "Recognised text" and track.language == "fin"  # as chosen
    args = json.loads((tmp_path / "record.json").read_text())["args"]
    assert args[args.index("-canvas_size") + 1] == "1920x1080"


@runs_fake_ffmpeg
def test_a_missing_model_is_downloaded_first(qtbot, tmp_path, player, subtitles, make_service):
    service = make_service(fake_ocr_ffmpeg(tmp_path, FRAMES))
    _load(player, subtitles, tmp_path / "film.mkv")
    with qtbot.waitSignal(service.finished, timeout=10000):
        service.start(IMAGE_KEY, "swe")
        track = subtitles.track(TEXT_KEY)
        assert track is not None and track.activity == "Downloading the Swedish model"
        assert service.language == "swe" and service.manager.is_pending("swe")
    assert service.manager.is_installed("swe")
    assert [cue.plain for cue in subtitles.track(TEXT_KEY).cues] == ["Hei!", "Mitä\nnyt?"]


@runs_fake_ffmpeg
def test_stopping_keeps_the_subtitles_so_far(qtbot, tmp_path, player, subtitles, make_service):
    frames = [(float(n), f"Rivi {n}" if n % 2 else "") for n in range(1, 60)]
    service = make_service(fake_ocr_ffmpeg(tmp_path, frames, delay=0.05))
    _load(player, subtitles, tmp_path / "film.mkv")
    service.start(IMAGE_KEY, "fin")
    qtbot.waitUntil(lambda: len(subtitles.track(TEXT_KEY).cues) >= 2, timeout=10000)
    service.stop()
    track = subtitles.track(TEXT_KEY)
    assert not service.running and track.title == "Recognised text: Suomi, stopped"
    assert not track.activity and len(track.cues) >= 2


@runs_fake_ffmpeg
def test_stopping_a_download_takes_the_empty_track_away(
    qtbot, tmp_path, player, subtitles, make_service
):
    service = make_service(fake_ocr_ffmpeg(tmp_path, FRAMES))
    _load(player, subtitles, tmp_path / "film.mkv")
    service.start(IMAGE_KEY, "swe")
    service.stop()
    assert subtitles.track(TEXT_KEY) is None and not service.running
    qtbot.waitUntil(lambda: not service.manager.downloading, timeout=5000)
    assert not service.manager.is_installed("swe")


@runs_fake_ffmpeg
def test_a_failure_is_reported_and_an_empty_track_removed(
    qtbot, tmp_path, player, subtitles, make_service, no_blocking_messages
):
    tools = fake_ocr_ffmpeg(tmp_path, code=1, stderr="Failed loading language 'fin'\n")
    service = make_service(tools)
    _load(player, subtitles, tmp_path / "film.mkv")
    with qtbot.waitSignal(service.failed, timeout=10000) as failed:
        service.start(IMAGE_KEY, "fin")
    assert "Failed loading language 'fin'" in failed.args[0]
    assert subtitles.track(TEXT_KEY) is None and not service.running


@runs_fake_ffmpeg
def test_opening_another_file_stops_recognition(qtbot, tmp_path, player, subtitles, make_service):
    frames = [(float(n), f"Rivi {n}" if n % 2 else "") for n in range(1, 60)]
    service = make_service(fake_ocr_ffmpeg(tmp_path, frames, delay=0.05))
    _load(player, subtitles, tmp_path / "film.mkv")
    service.start(IMAGE_KEY, "fin")
    _load(player, subtitles, tmp_path / "other.mkv")
    assert not service.running and subtitles.track(TEXT_KEY) is None


# -- the window ----------------------------------------------------------------------


@pytest.fixture
def window(qtbot, tmp_path, player, subtitles, store) -> Iterator:
    """A main window with the transcript and text recognition."""

    def make(tools) -> tuple[MainWindow, TextRecognitionFeature, TranscriptFeature]:
        transcript = TranscriptFeature()
        feature = TextRecognitionFeature(
            tools=tools, models=store, cache=RecognisedTextCache(tmp_path / "cache")
        )
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = MainWindow(
            player, settings=settings, subtitles=subtitles, features=[transcript, feature]
        )
        qtbot.addWidget(window)
        made.append(window)
        return window, feature, transcript

    made: list[MainWindow] = []
    yield make
    for window in made:
        window.close()


class _Answer:
    """Stands in for the Recognise text dialog, answering with a track and a language."""

    def __init__(self, image_key: str, language: str) -> None:
        self.image_key, self.language = image_key, language
        self.asked: list[tuple[str, str]] = []

    def __call__(self, tracks, manager, image_key, last_language):
        self.asked.append((image_key, last_language))
        return self

    def exec(self) -> QDialog.DialogCode:
        return QDialog.DialogCode.Accepted


@runs_fake_ffmpeg
def test_the_panel_offers_recognition_for_an_image_track(qtbot, tmp_path, player, window):
    _window, feature, transcript = window(fake_ocr_ffmpeg(tmp_path, FRAMES))
    panel = transcript.panel
    qtbot.waitUntil(lambda: feature.service.available is True)
    _load(player, feature.service._subtitles, tmp_path / "film.mkv")
    panel.select_track(IMAGE_KEY)
    assert panel._pages.currentWidget() is panel._message_page
    ((_action, button),) = panel._action_buttons
    assert button.text() == "Recognise text…" and not button.isHidden()

    answer = _Answer(IMAGE_KEY, "fin")
    feature.make_recognise_dialog = answer
    with qtbot.waitSignal(feature.service.finished, timeout=10000):
        button.click()
        assert panel.track.key == TEXT_KEY  # the panel follows the new track
    assert answer.asked == [(IMAGE_KEY, "")]
    assert [cue.plain for cue in panel.track.cues] == ["Hei!", "Mitä\nnyt?"]
    assert feature._context.settings.value("language", "", str) == "fin"

    panel.select_track(TEXT_KEY)
    assert panel._pages.currentWidget() is panel._cue_view
    target = tmp_path / "saved.srt"
    seen: list[Path] = []
    panel.ask_save_path = lambda suggestion: seen.append(suggestion) or target
    panel._save_action.trigger()
    assert seen == [tmp_path / "film.fin.srt"]
    assert "00:00:12,000 --> 00:00:14,000\nHei!" in target.read_text(encoding="utf-8")


@runs_fake_ffmpeg
def test_without_the_filter_the_user_is_told(qtbot, tmp_path, player, window, no_blocking_messages):
    _window, feature, _transcript = window(fake_ocr_ffmpeg(tmp_path, has_filter=False))
    qtbot.waitUntil(lambda: feature.service.available is False)
    _load(player, feature.service._subtitles, tmp_path / "film.mkv")
    feature.open_recognise_dialog(IMAGE_KEY)
    assert no_blocking_messages and "ocr filter" in no_blocking_messages.pop()


@runs_fake_ffmpeg
def test_the_menu_starts_with_the_track_on_screen(qtbot, tmp_path, player, window):
    _win, feature, _transcript = window(fake_ocr_ffmpeg(tmp_path, FRAMES))
    _load(player, feature.service._subtitles, tmp_path / "film.mkv")
    feature._context.settings.set_value("language", "swe")
    answer = _Answer("stream:3", "fin")
    feature.make_recognise_dialog = answer
    assert feature.recognise_action.isEnabled() and not feature.stop_action.isEnabled()
    with qtbot.waitSignal(feature.service.finished, timeout=10000):
        feature.recognise_action.trigger()
        assert feature.stop_action.isEnabled() and not feature.recognise_action.isEnabled()
    assert answer.asked == [("", "swe")]  # nothing on screen; the last language


# -- dialogs -------------------------------------------------------------------------


def test_the_dialog_chooses_the_tracks_language(qtbot, tmp_path, player, subtitles, store):
    _load(player, subtitles, tmp_path / "film.mkv")
    tracks = [subtitles.track("stream:2"), subtitles.track("stream:3")]
    manager = TextModelManager(store)
    dialog = RecogniseTextDialog(tracks, manager, selected="stream:2", last_language="swe")
    qtbot.addWidget(dialog)
    start = dialog._buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert dialog.image_key == "stream:2" and dialog.language == "fin"
    assert start.text() == "Recognise" and dialog._hint.isHidden()
    assert dialog._track_combo.itemText(0) == "1: Suomi (fin), DVD"
    assert dialog._track_combo.itemText(1) == "2: DVB"

    dialog._track_combo.setCurrentIndex(1)  # no language: the last one chosen
    assert dialog.image_key == "stream:3" and dialog.language == "swe"
    assert start.text() == "Download and recognise"
    assert "does not say its language" in dialog._hint.text()
    assert "Swedish model (0.2 MB) is downloaded first from GitHub" in dialog._hint.text()
    assert dialog._language_combo.currentText() == "Swedish (0.2 MB download)"
    manager.shutdown()


def test_the_models_window_downloads_and_deletes(qtbot, store, monkeypatch):
    manager = TextModelManager(store)
    in_use = ""
    window = TextModelsWindow(manager, lambda: in_use)
    qtbot.addWidget(window)
    listed = [window._list.item(i).text() for i in range(window._list.count())]
    assert listed == ["Finnish — 0.1 MB"]
    assert window._language_combo.currentData() == "swe"
    with qtbot.waitSignal(manager.finished, timeout=5000):
        window._download_button.click()
        assert not window._progress_row.isHidden()
    assert manager.installed() == ["fin", "swe"] and window._language_combo.count() == 0
    assert window._progress_row.isHidden()

    window._list.setCurrentRow(1)
    in_use = "swe"
    window.refresh()
    assert not window._delete_button.isEnabled()  # recognising with it
    in_use = ""
    window.refresh()
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.StandardButton.Yes)
    window._delete_button.click()
    assert manager.installed() == ["fin"]
    manager.shutdown()


def test_the_image_track_stays_without_text(qtbot, tmp_path, player, subtitles):
    _load(player, subtitles, tmp_path / "film.mkv")
    track = subtitles.track(IMAGE_KEY)
    assert track is not None and track.status is TrackStatus.IMAGE and not track.cues


@runs_fake_ffmpeg
def test_a_track_without_text_is_not_kept(qtbot, tmp_path, player, subtitles, make_service):
    service = make_service(fake_ocr_ffmpeg(tmp_path, [(12.0, "")]))
    _load(player, subtitles, tmp_path / "film.mkv")
    with qtbot.waitSignal(service.finished, timeout=10000) as finished:
        service.start(IMAGE_KEY, "fin")
    assert finished.args[1] == 0
    assert subtitles.track(TEXT_KEY) is None and not service.running
    assert not list((tmp_path / "cache").glob("*.text.json"))


@runs_fake_ffmpeg
def test_the_menu_names_recognised_tracks_by_language(
    qtbot, tmp_path, player, subtitles, make_service
):
    service = make_service(fake_ocr_ffmpeg(tmp_path, FRAMES))
    _load(player, subtitles, tmp_path / "film.mkv")
    subtitles._on_probed(
        [StreamInfo(2, "dvd_subtitle", "fin"), StreamInfo(3, "dvd_subtitle", "swe")]
    )
    for image_key, language in (("stream:2", "fin"), ("stream:3", "swe")):
        with qtbot.waitSignal(service.finished, timeout=10000):
            service.start(image_key, language)
    qtbot.waitUntil(lambda: len([i for i in player.subtitle_tracks if i.generated_key]) == 2)
    names = sorted(onscreen_track_label(i) for i in player.subtitle_tracks if i.generated_key)
    assert names == ["Recognised text (fin)", "Recognised text (swe)"]
