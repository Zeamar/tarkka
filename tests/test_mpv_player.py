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


def test_seek_without_media_is_ignored(player: MpvPlayer) -> None:
    player.seek(10.0)
    player.seek_relative(5.0)
    player.add_subtitle_file(Path("missing.srt"))
