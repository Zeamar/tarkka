# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests for the libmpv backend, with null video and audio outputs."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise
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


# -- picture: video size, zoom and pan, scaling, adjustments ----------------------


def test_display_size_from_video_params() -> None:
    from tarkka.backends.mpv.player import display_size_from_video_params

    assert display_size_from_video_params(None) is None
    assert display_size_from_video_params({"dw": 640, "dh": 240, "rotate": 0}) == (640, 240)
    # The render API rotates by itself and reports the rotation separately.
    assert display_size_from_video_params({"dw": 320, "dh": 240, "rotate": 270}) == (240, 320)
    assert display_size_from_video_params({"dw": 0, "dh": 0}) is None


def test_video_size_is_reported(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    with qtbot.waitSignal(player.video_size_changed, timeout=TIMEOUT_MS) as blocker:
        player.load(video_clip)
    assert blocker.args == [(320, 240)]
    assert player.video_size == (320, 240)


def test_video_view_maps_to_mpv_properties(c_numeric_locale, player: MpvPlayer) -> None:
    import math

    from tarkka.backends.mpv.player import ZOOM_EPSILON
    from tarkka.core.view import FIT, VideoView

    player.set_video_view(VideoView(4.0, 0.25, 0.75))
    assert player.video_view == VideoView(4.0, 0.25, 0.75)
    assert player._mpv.video_unscaled is True
    assert player._mpv.video_zoom == pytest.approx(math.log2(4.0) + ZOOM_EPSILON)
    assert player._mpv.video_pan_x == pytest.approx(0.25)
    assert player._mpv.video_pan_y == pytest.approx(-0.25)

    player.set_video_view(FIT)
    assert player._mpv.video_unscaled is False
    assert (player._mpv.video_zoom, player._mpv.video_pan_x, player._mpv.video_pan_y) == (0, 0, 0)


@pytest.mark.parametrize(("hwdec", "chroma"), [("no", ""), ("auto-safe", "bilinear")])
def test_scaling_mode_changes_only_the_upscaler(c_numeric_locale, hwdec: str, chroma: str) -> None:
    from tarkka.core.picture import ScalingMode

    instance = MpvPlayer(video_output="null", audio_output="null", hardware_decoding=hwdec)
    try:
        default_scaler = instance._mpv.scale
        instance.set_scaling_mode(ScalingMode.SHARP)
        assert instance.scaling_mode is ScalingMode.SHARP
        assert instance._mpv.scale == "nearest"
        # Chroma follows the upscaler with software decoding and must stay
        # bilinear with hardware decoding (ADR 0010).
        assert instance._mpv.cscale == chroma
        instance.set_scaling_mode(ScalingMode.SMOOTH)
        assert instance._mpv.scale == default_scaler
        assert instance._mpv.cscale == chroma
    finally:
        instance.shutdown()


def test_adjustments(qtbot, player: MpvPlayer) -> None:
    from tarkka.core.picture import Adjustment

    with qtbot.waitSignal(player.adjustment_changed, timeout=TIMEOUT_MS) as blocker:
        player.set_adjustment(Adjustment.GAMMA, 35)
    assert blocker.args == [Adjustment.GAMMA, 35.0]
    assert player.adjustment(Adjustment.GAMMA) == 35.0
    assert player._mpv.gamma == 35.0
    player.set_adjustment(Adjustment.BRIGHTNESS, -250)  # clamped
    qtbot.waitUntil(lambda: player.adjustment(Adjustment.BRIGHTNESS) == -100, timeout=TIMEOUT_MS)
    assert player.adjustment(Adjustment.CONTRAST) == 0.0


def test_subtitles_keep_their_size_when_zoomed(player: MpvPlayer) -> None:
    # With mpv's default they shrink to a few pixels while zoomed (ADR 0011).
    assert player._mpv.sub_scale_with_window is False


def test_reopening_reports_the_video_size_again(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    load(qtbot, player, video_clip)
    qtbot.waitUntil(lambda: player.video_size == (320, 240), timeout=TIMEOUT_MS)
    with qtbot.waitSignal(
        player.video_size_changed, timeout=TIMEOUT_MS, check_params_cb=lambda s: s is not None
    ) as blocker:
        player.load(video_clip)
    assert blocker.args == [(320, 240)]


# -- phase 4: frame step, speed, A–B loop -------------------------------------

FRAME = 1 / 25  # the test clips run at 25 frames per second


def test_frame_steps(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    load(qtbot, player, video_clip)
    player.pause()
    player.seek(1.0)
    qtbot.waitUntil(lambda: abs(player.position - 1.0) < 0.005, timeout=TIMEOUT_MS)
    player.step_frame()
    qtbot.waitUntil(lambda: abs(player.position - (1.0 + FRAME)) < 0.005, timeout=TIMEOUT_MS)
    player.step_frame(forward=False)
    qtbot.waitUntil(lambda: abs(player.position - 1.0) < 0.005, timeout=TIMEOUT_MS)
    player.step_frame(forward=False)
    qtbot.waitUntil(lambda: abs(player.position - (1.0 - FRAME)) < 0.005, timeout=TIMEOUT_MS)
    assert player.paused


def test_frame_step_pauses_playback(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    load(qtbot, player, video_clip)
    player.play()
    qtbot.waitUntil(lambda: not player.paused, timeout=TIMEOUT_MS)
    player.step_frame()
    qtbot.waitUntil(lambda: player.paused, timeout=TIMEOUT_MS)


def test_speed(qtbot, player: MpvPlayer) -> None:
    assert player.speed == 1.0
    with qtbot.waitSignal(player.speed_changed, timeout=TIMEOUT_MS) as blocker:
        player.set_speed(0.25)
    assert blocker.args == [0.25]
    assert player.speed == 0.25
    player.set_speed(0)  # clamped
    qtbot.waitUntil(lambda: player.speed == 0.01, timeout=TIMEOUT_MS)


def test_loop_point_conversion() -> None:
    from tarkka.backends.mpv.player import loop_point_from_property

    assert loop_point_from_property("no") is None
    assert loop_point_from_property(None) is None
    assert loop_point_from_property(False) is None
    assert loop_point_from_property(1.5) == 1.5
    assert loop_point_from_property(2) == 2.0


def test_ab_loop_repeats_and_is_cleared_on_load(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    load(qtbot, player, video_clip)
    with qtbot.waitSignal(player.ab_loop_changed, timeout=TIMEOUT_MS):
        player.set_ab_loop(0.5, 1.0)
    qtbot.waitUntil(lambda: player.ab_loop == (0.5, 1.0), timeout=TIMEOUT_MS)
    player.seek(0.6)
    player.play()
    positions: list[float] = []
    player.position_changed.connect(positions.append)
    # Back from the end to the start: the position drops while playing on.
    qtbot.waitUntil(
        lambda: any(a > 0.9 and b < 0.7 for a, b in pairwise(positions)),
        timeout=TIMEOUT_MS,
    )
    assert max(positions) < 1.1
    player.pause()
    load(qtbot, player, video_clip)
    qtbot.waitUntil(lambda: player.ab_loop == (None, None), timeout=TIMEOUT_MS)


def test_inspection_calls_without_media_are_ignored(player: MpvPlayer) -> None:
    player.step_frame()
    player.step_frame(forward=False)


def test_held_frame_step_key_builds_no_backlog(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    """Key repeat faster than the frame rate must not leave mpv playing after release."""
    import time

    load(qtbot, player, video_clip)
    player.pause()
    player.seek(1.0)  # on a frame (25 per second)
    qtbot.waitUntil(lambda: abs(player.position - 1.0) < 0.005, timeout=TIMEOUT_MS)
    for _ in range(30):  # a burst of repeats while the first step is under way
        player.step_frame()
    released = time.monotonic()
    qtbot.waitUntil(lambda: player.paused and player.position > 1.02, timeout=TIMEOUT_MS)
    qtbot.wait(300)  # a backlog of 29 steps would play on for over a second
    assert player.paused
    assert time.monotonic() - released < 1.0
    assert abs(player.position - (1.0 + FRAME)) < 0.005  # exactly one frame

    # Once a step has finished, the next one goes through.
    player.step_frame()
    qtbot.waitUntil(
        lambda: abs(player.position - (1.0 + 2 * FRAME)) < 0.005 and player.paused,
        timeout=TIMEOUT_MS,
    )
