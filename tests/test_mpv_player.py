# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests for the libmpv backend, with null video and audio outputs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.conftest import CLIP_SECONDS

pytestmark = pytest.mark.integration

mpv = pytest.importorskip("mpv")

from tarkka.backends.mpv import MpvPlayer  # noqa: E402

TIMEOUT_MS = 5000


@pytest.fixture
def player(c_numeric_locale) -> Iterator[MpvPlayer]:
    instance = MpvPlayer(video_output="null", audio_output="null")
    yield instance
    instance.shutdown()


def load(qtbot, player: MpvPlayer, path: Path) -> None:
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS) as blocker:
        player.load(path)
    assert blocker.args == [str(path)]


def test_load_reports_duration(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    load(qtbot, player, video_clip)
    qtbot.waitUntil(lambda: player.duration > 0, timeout=TIMEOUT_MS)
    assert player.has_media
    assert player.duration == pytest.approx(CLIP_SECONDS, abs=0.2)


def test_precise_seek(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    load(qtbot, player, video_clip)
    player.pause()
    player.seek(1.5, precise=True)
    qtbot.waitUntil(lambda: abs(player.position - 1.5) < 0.05, timeout=TIMEOUT_MS)


def test_stop_pauses_and_returns_to_start(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    load(qtbot, player, video_clip)
    player.seek(2.0)
    qtbot.waitUntil(lambda: player.position > 1.9, timeout=TIMEOUT_MS)
    player.stop()
    qtbot.waitUntil(lambda: player.paused and player.position < 0.05, timeout=TIMEOUT_MS)
    assert player.has_media


def test_end_of_file_keeps_media_and_play_restarts(
    qtbot, player: MpvPlayer, video_clip: Path
) -> None:
    load(qtbot, player, video_clip)
    with qtbot.waitSignal(player.end_reached, timeout=TIMEOUT_MS):
        player.seek(CLIP_SECONDS - 0.2)
        player.play()
    assert player.has_media
    player.play()
    qtbot.waitUntil(lambda: not player.paused and player.position < 1.0, timeout=TIMEOUT_MS)


def test_volume_and_mute(qtbot, player: MpvPlayer) -> None:
    player.set_volume(35)
    qtbot.waitUntil(lambda: player.volume == 35, timeout=TIMEOUT_MS)
    player.set_volume(150)  # clamped to the maximum
    qtbot.waitUntil(lambda: player.volume == 100, timeout=TIMEOUT_MS)
    player.set_muted(True)
    qtbot.waitUntil(lambda: player.muted, timeout=TIMEOUT_MS)


def test_signals_arrive_in_gui_thread(qtbot, player: MpvPlayer) -> None:
    from PySide6.QtCore import QThread

    threads: list[QThread] = []
    player.volume_changed.connect(lambda _v: threads.append(QThread.currentThread()))
    player.set_volume(21)
    qtbot.waitUntil(lambda: player.volume == 21, timeout=TIMEOUT_MS)
    assert threads
    assert all(thread is player.thread() for thread in threads)


def test_unplayable_file_reports_error(qtbot, player: MpvPlayer, not_media_file: Path) -> None:
    with qtbot.waitSignal(player.error_occurred, timeout=TIMEOUT_MS) as blocker:
        player.load(not_media_file)
    assert not_media_file.name in blocker.args[0]
    assert not player.has_media


@pytest.mark.parametrize(
    ("hwdec", "bilinear_chroma"), [("no", False), ("auto-safe", True), ("nvdec", True)]
)
def test_hardware_decoding_scales_chroma_bilinearly(
    c_numeric_locale, hwdec: str, bilinear_chroma: bool
) -> None:
    # mpv's default chroma scaler corrupted hardware-decoded frames (ADR 0010).
    instance = MpvPlayer(video_output="null", audio_output="null", hardware_decoding=hwdec)
    try:
        assert (instance._mpv.cscale == "bilinear") is bilinear_chroma
    finally:
        instance.shutdown()


def test_seek_without_media_is_ignored(player: MpvPlayer) -> None:
    player.seek(10.0)
    player.seek_relative(5.0)
    player.add_subtitle_file(Path("missing.srt"))


def test_track_list_conversion() -> None:
    from tarkka.backends.mpv.player import subtitle_tracks_from_track_list

    tracks = subtitle_tracks_from_track_list(
        [
            {"id": 1, "type": "video", "ff-index": 0},
            {"id": 1, "type": "sub", "ff-index": 2, "lang": "eng", "title": "English",
             "codec": "subrip", "default": True},
            {"id": 2, "type": "sub", "ff-index": 0, "external": True,
             "external-filename": "/videos/film.fi.srt", "lang": "fi", "image": False},
            {"id": 3, "type": "sub", "ff-index": 4, "codec": "hdmv_pgs_subtitle", "image": True},
        ]
    )  # fmt: skip
    english, external, image = tracks
    assert (english.id, english.stream_index, english.language, english.default) == (
        1, 2, "eng", True,
    )  # fmt: skip
    assert external.external and external.path == Path("/videos/film.fi.srt")
    assert external.stream_index is None  # an external file's numbering means nothing here
    assert image.image_based


def test_subtitle_tracks_and_selection(qtbot, player: MpvPlayer, subtitled_clip: Path) -> None:
    load(qtbot, player, subtitled_clip)
    qtbot.waitUntil(lambda: len(player.subtitle_tracks) == 2, timeout=TIMEOUT_MS)
    english, finnish = player.subtitle_tracks
    assert (english.language, english.stream_index, english.title) == ("eng", 2, "English")
    assert (finnish.language, finnish.stream_index, finnish.codec) == ("fin", 3, "ass")
    # mpv shows the track flagged as default by itself.
    qtbot.waitUntil(lambda: player.subtitle_track_id == english.id, timeout=TIMEOUT_MS)
    player.select_subtitle_track(finnish.id)
    qtbot.waitUntil(lambda: player.subtitle_track_id == finnish.id, timeout=TIMEOUT_MS)
    with qtbot.waitSignal(player.subtitle_track_changed, timeout=TIMEOUT_MS) as blocker:
        player.select_subtitle_track(None)
    assert blocker.args == [None]
    assert player.subtitle_track_id is None


def test_external_subtitle_file_appears_in_tracks(
    qtbot, player: MpvPlayer, video_clip: Path, tmp_path: Path
) -> None:
    from tests.conftest import ENGLISH_LINES, srt_text

    srt = tmp_path / "extra.srt"
    srt.write_text(srt_text(ENGLISH_LINES), encoding="utf-8")
    load(qtbot, player, video_clip)
    player.add_subtitle_file(srt)
    qtbot.waitUntil(lambda: any(t.external for t in player.subtitle_tracks), timeout=TIMEOUT_MS)
    (track,) = player.subtitle_tracks
    assert track.path == srt
    qtbot.waitUntil(lambda: player.subtitle_track_id == track.id, timeout=TIMEOUT_MS)


def test_start_time_of_offset_file(qtbot, player: MpvPlayer, offset_clip: Path) -> None:
    load(qtbot, player, offset_clip)
    assert player.start_time == pytest.approx(10.0, abs=0.05)
    qtbot.waitUntil(lambda: player.duration > 0, timeout=TIMEOUT_MS)
    assert player.position < 1.0  # the engine's timeline starts at zero
