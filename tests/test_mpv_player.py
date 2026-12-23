# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests for the libmpv backend, with null video and audio outputs."""

from __future__ import annotations

import logging
import math
import time
import zipfile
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
            # mpv 0.37 reports "image" as False for picture subtitles: the
            # flag is about cover art. The codec tells.
            {"id": 3, "type": "sub", "ff-index": 4, "codec": "hdmv_pgs_subtitle", "image": False},
            {"id": 4, "type": "sub", "external": True, "external-filename": "/videos/film.idx",
             "codec": "dvd_subtitle"},
        ]
    )  # fmt: skip
    english, external, image, vobsub = tracks
    assert (english.id, english.stream_index, english.language, english.default) == (
        1, 2, "eng", True,
    )  # fmt: skip
    assert external.external and external.path == Path("/videos/film.fi.srt")
    assert external.stream_index is None  # an external file's numbering means nothing here
    assert image.image_based and vobsub.image_based
    assert not english.image_based and not external.image_based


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


def test_generated_subtitles_are_listed_shown_and_replaced(
    qtbot, player: MpvPlayer, offset_clip: Path
) -> None:
    from tarkka.core.subtitles.model import Cue
    from tarkka.core.subtitles.srt import format_srt

    def srt(text: str) -> str:  # times on the player's timeline, which starts at 0
        return format_srt([Cue(0.5, 2.5, text, text)])

    def generated() -> list:
        return [t for t in player.subtitle_tracks if t.generated_key == "speech"]

    def sub_text() -> str:
        return str(player._mpv.sub_text or "")

    load(qtbot, player, offset_clip)  # its timestamps start at 10 s
    player.pause()
    qtbot.waitUntil(lambda: len(player.subtitle_tracks) == 2, timeout=TIMEOUT_MS)
    player.select_subtitle_track(None)
    qtbot.waitUntil(lambda: player.subtitle_track_id is None, timeout=TIMEOUT_MS)

    player.set_generated_subtitles("speech", "Speech (English)", srt("Hello"), "en")
    qtbot.waitUntil(lambda: len(generated()) == 1, timeout=TIMEOUT_MS)
    (track,) = generated()
    assert track.title == "Speech (English)" and track.external and track.path is None
    assert track.language == "en"
    assert player.subtitle_track_id is None  # listed, not shown

    player.select_subtitle_track(track.id)
    player.seek(1.5)
    qtbot.waitUntil(lambda: sub_text() == "Hello", timeout=TIMEOUT_MS)

    def replaced() -> bool:  # mpv has reported the new track and the old one gone
        return len(player.subtitle_tracks) == 3 and generated()[-1].id != first.id

    first = track
    shown: list[object] = []
    player.subtitle_track_changed.connect(shown.append)
    player.set_generated_subtitles("speech", "Speech (English)", srt("Hello again"))
    qtbot.waitUntil(lambda: sub_text() == "Hello again", timeout=TIMEOUT_MS)
    qtbot.waitUntil(replaced, timeout=TIMEOUT_MS)
    (track,) = generated()
    qtbot.waitUntil(lambda: player.subtitle_track_id == track.id, timeout=TIMEOUT_MS)
    assert None not in shown  # never a moment without subtitles

    # Changes in quick succession wait for mpv to report the one before.
    player.set_generated_subtitles("speech", "Speech (English)", srt("One"))
    player.set_generated_subtitles("speech", "Speech (English)", srt("Two"))
    qtbot.waitUntil(lambda: sub_text() == "Two", timeout=TIMEOUT_MS)
    qtbot.waitUntil(
        lambda: (
            len(player.subtitle_tracks) == 3
            and player.subtitle_track_id == generated()[-1].id
            and not player._generated_busy
        ),
        timeout=TIMEOUT_MS,
    )
    assert None not in shown

    player.set_generated_subtitles("speech", "Speech (English), stopped", srt("Two"))
    qtbot.waitUntil(lambda: generated()[-1].title.endswith("stopped"), timeout=TIMEOUT_MS)
    qtbot.waitUntil(lambda: len(player.subtitle_tracks) == 3, timeout=TIMEOUT_MS)

    player.set_generated_subtitles("speech", "Speech (English)", srt("Three"))
    player.remove_generated_subtitles("speech")
    qtbot.waitUntil(lambda: len(player.subtitle_tracks) == 2, timeout=TIMEOUT_MS)
    assert not generated()


def test_a_cleared_transcript_returns_to_the_screen(
    qtbot, player: MpvPlayer, offset_clip: Path
) -> None:
    """Recognition started again keeps its transcript on screen (the store with real mpv)."""
    from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
    from tarkka.core.subtitles.store import SubtitleStore

    def speech(text: str) -> SubtitleTrack:
        track = SubtitleTrack(
            key="speech", kind=TrackKind.GENERATED, title="Speech", status=TrackStatus.READY
        )
        track.set_cues([Cue(0.5, 2.5, text, text)] if text else [])
        return track

    def generated() -> list:
        return [t for t in player.subtitle_tracks if t.generated_key == "speech"]

    store = SubtitleStore(player, tools=None)
    try:
        load(qtbot, player, offset_clip)
        player.pause()
        qtbot.waitUntil(lambda: len(player.subtitle_tracks) == 2, timeout=TIMEOUT_MS)
        store.add_track(speech("Hello"))
        qtbot.waitUntil(lambda: len(generated()) == 1, timeout=TIMEOUT_MS)
        player.select_subtitle_track(generated()[0].id)
        qtbot.waitUntil(lambda: player.subtitle_track_id == generated()[0].id, timeout=TIMEOUT_MS)

        store.add_track(speech(""))  # recognition starts again
        qtbot.waitUntil(lambda: not generated(), timeout=TIMEOUT_MS)
        qtbot.waitUntil(lambda: player.subtitle_track_id is None, timeout=TIMEOUT_MS)
        qtbot.wait(100)
        assert player.subtitle_track_id is None  # mpv shows no other track meanwhile

        store.add_track(speech("Again"))
        qtbot.waitUntil(
            lambda: bool(generated()) and player.subtitle_track_id == generated()[0].id,
            timeout=TIMEOUT_MS,
        )
        player.seek(1.5)
        qtbot.waitUntil(lambda: str(player._mpv.sub_text or "") == "Again", timeout=TIMEOUT_MS)
    finally:
        store.shutdown()


def test_external_image_subtitles_are_image_based(
    qtbot, player: MpvPlayer, video_clip: Path, tmp_path: Path
) -> None:
    from tests.vobsub import write_vobsub

    index = write_vobsub(tmp_path / "extra", [(0.5, 1.0)], size=(320, 240))
    load(qtbot, player, video_clip)
    player.add_subtitle_file(index)
    qtbot.waitUntil(lambda: len(player.subtitle_tracks) == 1, timeout=TIMEOUT_MS)
    (track,) = player.subtitle_tracks
    assert track.external and track.codec == "dvd_subtitle" and track.image_based


#: Subtitle tracks of the clips as (codec, image-based, language).
SUBTITLE_TRACKS_OF = {
    "image_subtitled_clip": [
        ("dvd_subtitle", True, language) for language in ("dan", "dut", "eng")
    ],
    "subtitled_clip": [("subrip", False, "eng"), ("ass", False, "fin")],
    "video_clip": [],
}


def describe_tracks(tracks: list) -> list[tuple[str, bool, str]]:
    return [(track.codec, track.image_based, track.language) for track in tracks]


@pytest.mark.parametrize(
    "clips",
    [
        [
            "image_subtitled_clip",
            "video_clip",
            "subtitled_clip",
            "video_clip",
            "image_subtitled_clip",
        ],
        ["video_clip", "subtitled_clip", "image_subtitled_clip", "subtitled_clip", "video_clip"],
    ],
    ids=["image-none-text-none-image", "none-text-image-text-none"],
)
def test_every_file_reports_its_subtitle_tracks(
    qtbot, request, player: MpvPlayer, clips: list[str]
) -> None:
    """Also a file without subtitles after one with: the old tracks must not stay in the menus.

    The empty list was not reported then (it was set without a signal when
    the next file was opened, so the new file's empty list was no change).
    """
    reported: list[list] = []
    player.subtitle_tracks_changed.connect(reported.append)
    for name in clips:
        expected = SUBTITLE_TRACKS_OF[name]
        load(qtbot, player, request.getfixturevalue(name))
        qtbot.waitUntil(
            lambda expected=expected: describe_tracks(player.subtitle_tracks) == expected,
            timeout=TIMEOUT_MS,
        )
        qtbot.wait(100)  # reports still on their way
        last_report = reported[-1] if reported else []  # nothing yet: no tracks
        assert describe_tracks(last_report) == expected, name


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


@pytest.mark.parametrize("compression", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_media_inside_a_zip_archive_plays(
    qtbot, player: MpvPlayer, video_clip: Path, tmp_path: Path, compression: int
) -> None:
    """mpv opens media inside archives through libarchive (ADR 0033), here a
    ZIP file named like a video."""
    archive = tmp_path / "clip-in-a-zip.mov"
    with zipfile.ZipFile(archive, "w", compression) as zipped:
        zipped.write(video_clip, "clip.mkv")
    load(qtbot, player, archive)
    qtbot.waitUntil(lambda: player.duration > 0, timeout=TIMEOUT_MS)
    assert player.duration == pytest.approx(CLIP_SECONDS, abs=0.2)
    qtbot.waitUntil(lambda: player.video_size == (320, 240), timeout=TIMEOUT_MS)


def test_video_size_is_reported(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    with qtbot.waitSignal(player.video_size_changed, timeout=TIMEOUT_MS) as blocker:
        player.load(video_clip)
    assert blocker.args == [(320, 240)]
    assert player.video_size == (320, 240)


def test_video_view_maps_to_mpv_properties(c_numeric_locale, player: MpvPlayer) -> None:
    import math

    from tarkka.backends.mpv.layout import ZOOM_EPSILON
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


@pytest.mark.parametrize(("hwdec", "chroma"), [("no", None), ("auto-safe", "bilinear")])
def test_scaling_mode_changes_only_the_upscaler(
    qtbot, c_numeric_locale, hwdec: str, chroma: str | None
) -> None:
    from tarkka.core.picture import ScalingMode

    instance = MpvPlayer(video_output="null", audio_output="null", hardware_decoding=hwdec)
    try:
        default_scaler = instance._mpv.scale
        if chroma is None:  # unset, following scale: '' before libmpv 0.42, 0 since
            chroma = instance._mpv.cscale
        # The scaler is set asynchronously (ADR 0021).
        instance.set_scaling_mode(ScalingMode.SHARP)
        assert instance.scaling_mode is ScalingMode.SHARP
        qtbot.waitUntil(lambda: not instance._render_options.busy, timeout=TIMEOUT_MS)
        assert instance._mpv.scale == "nearest"
        # Chroma follows the upscaler with software decoding and must stay
        # bilinear with hardware decoding (ADR 0010).
        assert instance._mpv.cscale == chroma
        instance.set_scaling_mode(ScalingMode.SMOOTH)
        qtbot.waitUntil(lambda: not instance._render_options.busy, timeout=TIMEOUT_MS)
        assert instance._mpv.scale == default_scaler
        assert instance._mpv.cscale == chroma
    finally:
        instance.shutdown()


# -- software OpenGL renderers (ADR 0019) ------------------------------------------


@pytest.mark.parametrize(
    ("renderer", "software"),
    [
        ("llvmpipe (LLVM 20.1.2, 256 bits)", True),
        ("softpipe", True),
        ("Software Rasterizer", True),
        ("D3D12 (Microsoft Basic Render Driver)", True),
        (None, True),
        ("", True),
        ("NVIDIA GeForce RTX 5060 Ti/PCIe/SSE2", False),
        ("AMD Radeon RX 7600 (radeonsi, navi33, LLVM 19.1.1, DRM 3.61)", False),
        ("Mesa Intel(R) UHD Graphics 630 (CFL GT2)", False),
        ("virgl (NVIDIA GeForce RTX 5060 Ti)", False),
    ],
)
def test_software_renderer_detection(renderer: str | None, software: bool) -> None:
    from tarkka.backends.mpv.player import is_software_renderer

    assert is_software_renderer(renderer) is software


@pytest.mark.parametrize(
    ("text", "version"),
    [
        ("mpv 0.37.0", (0, 37)),
        ("mpv v0.42.0", (0, 42)),
        ("mpv v0.41.0-305-g72d43dc9c9", (0, 41)),
        ("mpv 1.0.0", (1, 0)),
        ("", (0, 0)),
        ("mpv", (0, 0)),
    ],
)
def test_libmpv_version(text: str, version: tuple[int, int]) -> None:
    from tarkka.backends.mpv.player import libmpv_version

    assert libmpv_version(text) == version


@pytest.mark.parametrize(
    ("renderer", "mpv_version", "needed"),
    [
        ("llvmpipe (LLVM 20.1.2, 256 bits)", "mpv 0.37.0", True),
        ("llvmpipe (LLVM 20.1.2, 256 bits)", "mpv v0.41.0-305-g72d43dc9c9", True),
        ("llvmpipe (LLVM 20.1.2, 256 bits)", "mpv v0.42.0", False),
        ("NVIDIA GeForce RTX 5060 Ti/PCIe/SSE2", "mpv 0.37.0", False),
        (None, "", True),
    ],
)
def test_lut_free_scalers_only_where_needed(
    renderer: str | None, mpv_version: str, needed: bool
) -> None:
    from tarkka.backends.mpv.player import needs_lut_free_scalers

    assert needs_lut_free_scalers(renderer, mpv_version) is needed


@pytest.mark.parametrize("hwdec", ["no", "auto-safe"])
def test_lut_free_scalers_keep_sharp_nearest(qtbot, c_numeric_locale, hwdec: str) -> None:
    from tarkka.core.picture import ScalingMode

    instance = MpvPlayer(video_output="null", audio_output="null", hardware_decoding=hwdec)

    def set_scaling_mode(mode: ScalingMode) -> None:
        # The scaler is set asynchronously (docs/decisions/0021).
        instance.set_scaling_mode(mode)
        qtbot.waitUntil(lambda: not instance._render_options.busy, timeout=TIMEOUT_MS)

    try:
        chroma = instance._mpv.cscale
        set_scaling_mode(ScalingMode.SHARP)
        instance._use_lut_free_scalers()
        assert instance._mpv.scale == "nearest"
        assert instance._mpv.dscale == "bilinear"
        set_scaling_mode(ScalingMode.SMOOTH)
        assert instance._mpv.scale == "bilinear"
        # Chroma still follows the upscaler, or stays bilinear (ADR 0010).
        assert instance._mpv.cscale == chroma
        set_scaling_mode(ScalingMode.SHARP)
        assert instance._mpv.scale == "nearest"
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


def test_quick_adjustments_are_merged(qtbot, monkeypatch, player: MpvPlayer) -> None:
    """A dragged slider sends one change at a time, and the latest value wins (ADR 0021)."""
    from tarkka.core.picture import Adjustment

    sent: list[tuple[str, ...]] = []
    command_async = mpv.MPV.command_async

    def counting(self, name, *args, **kwargs):
        sent.append((name, *map(str, args)))
        return command_async(self, name, *args, **kwargs)

    monkeypatch.setattr(mpv.MPV, "command_async", counting)
    for value in range(1, 51):
        player.set_adjustment(Adjustment.SATURATION, value)
    player.set_adjustment(Adjustment.CONTRAST, -10)
    # Nothing waits for mpv: only the first change has gone out yet.
    assert sent == [("set", "saturation", "1.0")]
    qtbot.waitUntil(lambda: player.adjustment(Adjustment.CONTRAST) == -10, timeout=TIMEOUT_MS)
    qtbot.waitUntil(lambda: player.adjustment(Adjustment.SATURATION) == 50, timeout=TIMEOUT_MS)
    assert sent == [
        ("set", "saturation", "1.0"),
        ("set", "saturation", "50.0"),
        ("set", "contrast", "-10.0"),
    ]


def test_view_waits_for_a_renderer_option_change(qtbot, player: MpvPlayer) -> None:
    """Zoom and pan are set synchronously, so never while a scaler change is under way."""
    from tarkka.core.picture import ScalingMode
    from tarkka.core.view import VideoView

    player.set_scaling_mode(ScalingMode.SHARP)
    assert player._render_options.busy
    player.set_video_view(VideoView(2.0, 0.5, 0.5))
    player.set_video_view(VideoView(4.0, 0.25, 0.75))
    assert player.video_view == VideoView(4.0, 0.25, 0.75)
    qtbot.waitUntil(lambda: not player._render_options.busy, timeout=TIMEOUT_MS)
    assert player._mpv.scale == "nearest"
    assert player._mpv.video_unscaled is True
    assert player._mpv.video_zoom == pytest.approx(2.0, abs=1e-3)
    assert player._mpv.video_pan_x == pytest.approx(0.25)


def test_relayout_waits_for_a_renderer_option_change(qtbot, player: MpvPlayer, monkeypatch) -> None:
    """A new video or widget size lays the view out again, but not during a scaler change."""
    from tarkka.core.picture import ScalingMode
    from tarkka.core.view import VideoView

    player.set_video_view(VideoView(2.0, 0.5, 0.5))
    busy_when_applied: list[bool] = []
    set_layout_options = player._set_layout_options

    def record(layout) -> None:
        busy_when_applied.append(player._render_options.busy)
        set_layout_options(layout)

    monkeypatch.setattr(player, "_set_layout_options", record)
    player.set_scaling_mode(ScalingMode.SHARP)
    assert player._render_options.busy
    # As from paintGL when the widget's size changed, twice before mpv answers.
    player._relayout_video_view()
    player._relayout_video_view()
    assert busy_when_applied == []
    qtbot.waitUntil(lambda: not player._render_options.busy, timeout=TIMEOUT_MS)
    assert busy_when_applied == [False]


def test_subtitles_keep_their_size_when_zoomed(player: MpvPlayer) -> None:
    # With mpv's default they shrink to a few pixels while zoomed (ADR 0011).
    assert player._mpv.sub_scale_with_window is False


def test_text_subtitles_have_tarkkas_style_with_any_libmpv(player: MpvPlayer) -> None:
    """mpv 0.42's defaults draw them a third smaller than 0.37's (ADR 0011)."""
    from tarkka.backends.mpv.player import SUBTITLE_STYLE

    for name, value in SUBTITLE_STYLE.items():
        assert player._mpv[name.replace("_", "-")] == pytest.approx(value), name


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


def test_pipewire_is_asked_for_a_short_audio_buffer(player: MpvPlayer) -> None:
    """A shorter audio dropout where the loop jumps back (ADR 0026).

    The dropout itself can only be measured with a sound server and a
    recording of its output (scripts/measure_loop_gap.py); null outputs do
    not model PipeWire's periods.
    """
    from tarkka.backends.mpv.library import supported_options
    from tarkka.backends.mpv.player import PIPEWIRE_BUFFER_MS

    if not supported_options(("pipewire-buffer",), str(PIPEWIRE_BUFFER_MS)):
        pytest.skip("this libmpv has no PipeWire audio output")
    assert player._mpv["pipewire-buffer"] == PIPEWIRE_BUFFER_MS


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


# -- media information and audio levels ------------------------------------------


def media_info(qtbot, player: MpvPlayer, ready=lambda info: True):
    """The player's media information, once ``ready(info)`` holds."""
    qtbot.waitUntil(
        lambda: player.media_info is not None and bool(ready(player.media_info)),
        timeout=TIMEOUT_MS,
    )
    return player.media_info


def picture_known(info) -> bool:
    return info.video is not None and bool(info.video.pixel_format)


def test_media_info_of_a_video_with_audio(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    from tarkka.core.media_info import AudioStatus

    assert player.media_info is None
    load(qtbot, player, video_clip)
    # Valid when the file is reported loaded; the picture format follows.
    assert player.media_info is not None
    info = media_info(qtbot, player, picture_known)
    assert info.path == video_clip
    assert info.container == "Matroska"
    assert info.file_size == video_clip.stat().st_size
    assert info.duration == pytest.approx(CLIP_SECONDS, abs=0.1)
    assert info.bitrate == pytest.approx(info.file_size * 8 / info.duration)
    video = info.video
    assert (video.codec, video.stored_size, video.display_size) == ("mpeg4", (320, 240), (320, 240))
    assert video.fps == 25.0
    assert (video.pixel_format, video.bit_depth) == ("yuv420p", 8)
    assert video.color_matrix and video.primaries and video.transfer
    assert video.decodable
    # mpv may report the audio format before it names the audio output; the
    # information is updated again when the output is known.
    info = media_info(
        qtbot,
        player,
        lambda i: i.audio is not None and i.audio.channel_layout and i.audio_output,
    )
    audio = info.audio
    assert (audio.codec, audio.channels, audio.sample_rate) == ("flac", 1, 44100)
    assert audio.channel_layout == "mono"
    assert audio.decodable
    assert info.audio_status is AudioStatus.PLAYING
    assert info.audio_output == "null"


def test_media_info_of_anamorphic_10_bit_video(
    qtbot, player: MpvPlayer, anamorphic_clip: Path
) -> None:
    from tests.conftest import ANAMORPHIC_DISPLAY_SIZE, ANAMORPHIC_SIZE

    load(qtbot, player, anamorphic_clip)
    info = media_info(qtbot, player, picture_known)
    assert info.container == "MP4"
    video = info.video
    assert video.codec == "h264"
    assert video.stored_size == ANAMORPHIC_SIZE
    assert video.display_size == ANAMORPHIC_DISPLAY_SIZE
    assert video.bit_depth == 10
    audio = media_info(qtbot, player, lambda i: i.audio is not None).audio
    assert (audio.codec, audio.channels, audio.sample_rate) == ("aac", 2, 48000)


def test_media_info_without_audio(qtbot, player: MpvPlayer, no_audio_clip: Path) -> None:
    from tarkka.core.media_info import AudioStatus

    load(qtbot, player, no_audio_clip)
    info = media_info(qtbot, player, picture_known)
    assert info.audio_tracks == ()
    assert info.audio_status is AudioStatus.NO_TRACK


def test_media_info_with_undecodable_audio(
    qtbot, player: MpvPlayer, undecodable_audio_clip: Path
) -> None:
    from tarkka.core.media_info import AudioStatus

    load(qtbot, player, undecodable_audio_clip)
    info = media_info(qtbot, player, picture_known)
    assert info.audio_status is AudioStatus.CANNOT_DECODE
    (track,) = info.audio_tracks
    assert track.decodable is False
    assert not track.selected
    assert track.sample_rate == 44100


def test_media_info_is_cleared_and_renewed_on_load(
    qtbot, player: MpvPlayer, video_clip: Path, no_audio_clip: Path
) -> None:
    load(qtbot, player, video_clip)
    media_info(qtbot, player, picture_known)
    with qtbot.waitSignal(player.media_info_changed, timeout=TIMEOUT_MS):
        player.load(no_audio_clip)
    load(qtbot, player, no_audio_clip)
    info = media_info(qtbot, player, picture_known)
    assert info.path == no_audio_clip
    assert info.audio_tracks == ()


def test_failed_audio_device_is_reported(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    load(qtbot, player, video_clip)
    media_info(qtbot, player)
    # What mpv logs when it cannot open the audio device (it then deselects
    # the audio track, which a null output never does).
    player._on_log("error", "cplayer", "Could not open/initialize audio device -> no sound.")
    info = media_info(qtbot, player, lambda i: i.audio_output_failed)
    assert info.audio_output_failed


def test_routine_decoder_errors_are_logged_for_debugging_only(
    player: MpvPlayer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="tarkka.backends.mpv.player")
    player._on_log("error", "ffmpeg/video", "h264: mmco: unref short failure\n")
    player._on_log("error", "ffmpeg/video", "h264: something else\n")
    levels = {record.getMessage(): record.levelno for record in caplog.records}
    assert levels["mpv/ffmpeg/video: h264: mmco: unref short failure"] == logging.DEBUG
    assert levels["mpv/ffmpeg/video: h264: something else"] == logging.ERROR


def test_the_text_of_memory_subtitles_is_not_logged(
    player: MpvPlayer, caplog: pytest.LogCaptureFixture
) -> None:
    """At its verbose level mpv logs a memory:// track's whole text, line by line (ADR 0035)."""
    caplog.set_level(logging.DEBUG, logger="tarkka.backends.mpv.player")
    player._on_log("v", "memory", "Opening memory://1\n")
    player._on_log("v", "memory", "00:00:00,000 --> 00:00:02,500\n")
    player._on_log("error", "memory", "something failed\n")
    assert [record.getMessage() for record in caplog.records] == ["mpv/memory: something failed"]


def collect_levels(qtbot, player: MpvPlayer, seconds: float) -> list:
    levels: list = []
    player.audio_levels_changed.connect(levels.append)
    qtbot.wait(round(seconds * 1000))
    player.audio_levels_changed.disconnect(levels.append)
    return levels


def test_levels_are_measured_before_volume_and_mute(
    qtbot, player: MpvPlayer, left_tone_clip: Path
) -> None:
    player.set_volume(0)
    player.set_muted(True)
    player.set_audio_metering(True)
    assert player.audio_metering
    load(qtbot, player, left_tone_clip)
    player.play()
    levels = collect_levels(qtbot, player, 1.0)
    assert len(levels) >= 3
    latest = levels[-1]
    left, right = latest.channels
    assert left.peak_db == pytest.approx(-6.0, abs=0.5)
    assert left.rms_db == pytest.approx(-9.0, abs=0.5)
    assert right.peak_db == -math.inf


def test_surround_levels_arrive_in_channel_order(
    qtbot, player: MpvPlayer, surround_clip: Path
) -> None:
    """Six channels, each at its own level, in FFmpeg's 5.1 order (L R C LFE Ls Rs)."""
    from tests.conftest import SURROUND_PEAKS

    player.set_audio_metering(True)
    load(qtbot, player, surround_clip)
    player.play()
    levels = collect_levels(qtbot, player, 1.0)
    assert levels
    latest = levels[-1]
    assert len(latest.channels) == 6
    for channel, peak in zip(latest.channels, SURROUND_PEAKS, strict=True):
        assert channel.peak_db == pytest.approx(peak, abs=0.5)
        assert channel.rms_db == pytest.approx(peak - 3.0, abs=0.5)
    info = media_info(qtbot, player, lambda i: i.audio is not None)
    assert info.audio.channels == 6
    assert info.audio.channel_layout.startswith("5.1")
    assert info.audio.codec == "ac3"


def test_every_due_level_reading_is_passed_on(player: MpvPlayer) -> None:
    """A late timer must not drop readings: each audio frame's levels are emitted."""
    from tarkka.core.media_info import AudioLevels, ChannelLevel

    readings = [AudioLevels((ChannelLevel(-float(db), -float(db) - 3),)) for db in (30, 20, 30)]
    old = time.monotonic() - 10.0
    player._level_queue.extend((old, reading) for reading in readings)
    emitted: list = []
    player.audio_levels_changed.connect(emitted.append)
    player._poll_levels()
    assert emitted == readings
    assert not player._level_queue


def test_no_levels_while_paused_or_without_audio(
    qtbot, player: MpvPlayer, left_tone_clip: Path, no_audio_clip: Path
) -> None:
    player.set_audio_metering(True)
    load(qtbot, player, left_tone_clip)
    player.play()
    qtbot.waitSignal(player.audio_levels_changed, timeout=TIMEOUT_MS).wait()
    player.pause()
    qtbot.waitUntil(lambda: player.paused, timeout=TIMEOUT_MS)
    assert collect_levels(qtbot, player, 0.4) == []

    load(qtbot, player, no_audio_clip)
    player.play()
    assert collect_levels(qtbot, player, 0.6) == []


def test_metering_can_be_switched_off(qtbot, player: MpvPlayer, left_tone_clip: Path) -> None:
    from tarkka.backends.mpv.player import LEVEL_FILTER_LABEL

    def labels() -> list:
        return [entry.get("label") for entry in player._get_property("af", [])]

    player.set_audio_metering(True)
    load(qtbot, player, left_tone_clip)
    player.play()
    qtbot.waitSignal(player.audio_levels_changed, timeout=TIMEOUT_MS).wait()
    assert LEVEL_FILTER_LABEL in labels()
    player.set_audio_metering(False)
    assert LEVEL_FILTER_LABEL not in labels()
    assert collect_levels(qtbot, player, 0.4) == []


# -- equalizer (ADR 0025) -------------------------------------------------------


def filter_rms(player: MpvPlayer) -> float | None:
    """The left channel's RMS in the level filter's latest result (no delay, no dedup)."""
    from tarkka.backends.mpv.player import LEVEL_PROPERTY

    metadata = player._get_property(LEVEL_PROPERTY, None) or {}
    value = metadata.get("lavfi.astats.1.RMS_level")
    return float(value) if value is not None else None


def wait_for_rms(qtbot, player: MpvPlayer, expected: float) -> None:
    def near() -> bool:
        value = filter_rms(player)
        return value is not None and abs(value - expected) < 0.3

    qtbot.waitUntil(near, timeout=TIMEOUT_MS)


def test_the_equalizer_changes_the_level_live_and_keeps_it_across_seeks_and_files(
    qtbot, player: MpvPlayer, kilohertz_tone_clip: Path
) -> None:
    from tarkka.backends.mpv import equalizer
    from tarkka.backends.mpv.player import LEVEL_FILTER_LABEL
    from tarkka.core.equalizer import EQUALIZER_BANDS, FLAT

    def labels() -> list:
        return [entry.get("label") for entry in player._get_property("af", [])]

    band_labels = [equalizer.label(index) for index in range(len(EQUALIZER_BANDS))]
    one_k = [band.label for band in EQUALIZER_BANDS].index("1k")
    flat = -23.0  # a sine at -20 dBFS peak
    changes: list = []
    player.equalizer_changed.connect(changes.append)

    player.set_audio_metering(True)
    load(qtbot, player, kilohertz_tone_clip)
    player.play()
    wait_for_rms(qtbot, player, flat)
    assert labels() == [LEVEL_FILTER_LABEL]  # a flat equalizer is not in the chain

    gains = list(FLAT)
    gains[one_k] = 6.0
    player.set_equalizer_gains(gains)
    assert player.equalizer_gains == tuple(gains)
    assert changes == [tuple(gains)]
    # In front of the level meter, which measures after them.
    assert labels() == [*band_labels, LEVEL_FILTER_LABEL]
    wait_for_rms(qtbot, player, flat + 6)

    gains[one_k] = -6.0  # while playing
    player.set_equalizer_gains(gains)
    wait_for_rms(qtbot, player, flat - 6)

    # mpv recreates the filters from the af text after a seek, and an A-B
    # loop seeks every time round: the text has the current gains.
    player.seek(1.0)
    qtbot.wait(500)
    assert filter_rms(player) == pytest.approx(flat - 6, abs=0.3)
    player.set_ab_loop(player.position + 0.2, player.position + 0.7)
    qtbot.wait(1500)  # round the loop twice
    assert filter_rms(player) == pytest.approx(flat - 6, abs=0.3)
    player.set_ab_loop(None, None)

    # So does a new file.
    load(qtbot, player, kilohertz_tone_clip)
    player.play()
    qtbot.waitUntil(lambda: player.position > 0.5, timeout=TIMEOUT_MS)
    assert filter_rms(player) == pytest.approx(flat - 6, abs=0.3)
    assert player.equalizer_gains == tuple(gains)

    player.set_audio_metering(False)
    assert labels() == band_labels
    player.set_audio_metering(True)
    wait_for_rms(qtbot, player, flat - 6)

    player.set_equalizer_gains(FLAT)
    assert labels() == [LEVEL_FILTER_LABEL]
    wait_for_rms(qtbot, player, flat)


def test_equalizer_gains_are_clamped_and_rounded(player: MpvPlayer) -> None:
    player.set_equalizer_gains((-40, -0.4, 2.6, 0, 0, 0, 99))
    assert player.equalizer_gains == (-12.0, 0.0, 3.0, 0.0, 0.0, 0.0, 12.0)
    with pytest.raises(ValueError):
        player.set_equalizer_gains((1.0, 2.0))


def test_the_clean_up_filters_work_live_before_the_equalizer_and_stay_across_files(
    qtbot, player: MpvPlayer, hum_clip: Path
) -> None:
    from tarkka.backends.mpv import cleanup, equalizer
    from tarkka.backends.mpv.player import LEVEL_FILTER_LABEL
    from tarkka.core.audio_cleanup import CLEANUP_OFF, AudioCleanup, NoiseReduction
    from tarkka.core.equalizer import EQUALIZER_BANDS, FLAT

    def labels() -> list:
        return [entry.get("label") for entry in player._get_property("af", [])]

    both, tone = -20.0, -23.0  # RMS of the hum and the tone together, of the tone alone
    changes: list = []
    player.audio_cleanup_changed.connect(changes.append)
    player.set_audio_metering(True)
    load(qtbot, player, hum_clip)
    player.play()
    wait_for_rms(qtbot, player, both)

    hum = AudioCleanup(hum=50)
    player.set_audio_cleanup(hum)
    assert player.audio_cleanup == hum and changes == [hum]
    assert labels() == [cleanup.HUM_LABEL, LEVEL_FILTER_LABEL]
    wait_for_rms(qtbot, player, tone)

    # Notches at 60 Hz and its multiples leave a 50 Hz hum.
    player.set_audio_cleanup(AudioCleanup(hum=60))
    wait_for_rms(qtbot, player, both)

    # The rumble filter takes the 50 Hz tone down by 16 dB: -22.9 dB in all.
    player.set_audio_cleanup(AudioCleanup(rumble=True))
    wait_for_rms(qtbot, player, tone)

    # Everything on, and the equalizer: the clean-up comes first. The noise
    # reduction finds no noise in two pure tones and leaves them as they are.
    everything = AudioCleanup(rumble=True, hum=50, noise=NoiseReduction.STRONG)
    player.set_audio_cleanup(everything)
    gains = list(FLAT)
    gains[[band.label for band in EQUALIZER_BANDS].index("1k")] = 6.0
    player.set_equalizer_gains(gains)
    band_labels = [equalizer.label(index) for index in range(len(EQUALIZER_BANDS))]
    assert labels() == [
        cleanup.RUMBLE_LABEL,
        cleanup.HUM_LABEL,
        cleanup.NOISE_LABEL,
        *band_labels,
        LEVEL_FILTER_LABEL,
    ]
    wait_for_rms(qtbot, player, tone + 6)

    # A new file rebuilds the chain from the af text, with the same filters.
    load(qtbot, player, hum_clip)
    player.play()
    qtbot.waitUntil(lambda: player.position > 0.5, timeout=TIMEOUT_MS)
    wait_for_rms(qtbot, player, tone + 6)
    assert player.audio_cleanup == everything

    player.set_equalizer_gains(FLAT)
    player.set_audio_cleanup(CLEANUP_OFF)
    assert labels() == [LEVEL_FILTER_LABEL]
    wait_for_rms(qtbot, player, both)


def test_noise_reduction_strength_changes_without_recreating_the_filter(
    qtbot, player: MpvPlayer, noise_clip: Path
) -> None:
    from tarkka.backends.mpv import cleanup
    from tarkka.core.audio_cleanup import AudioCleanup, NoiseReduction

    def noise_entry() -> dict:
        entries = player._get_property("af", [])
        (entry,) = [e for e in entries if e.get("label") == cleanup.NOISE_LABEL]
        return entry

    def wait_for_level(expected: float) -> None:
        def near() -> bool:
            value = filter_rms(player)
            return value is not None and abs(value - expected) < 1.0

        qtbot.waitUntil(near, timeout=TIMEOUT_MS)

    noise = -40.0
    player.set_audio_metering(True)
    load(qtbot, player, noise_clip)
    player.play()
    wait_for_level(noise)

    player.set_audio_cleanup(AudioCleanup(noise=NoiseReduction.LIGHT))
    wait_for_level(noise - 6)
    light = noise_entry()
    # Strong: the same filter, which keeps the noise it has learnt; only
    # its strength changes.
    player.set_audio_cleanup(AudioCleanup(noise=NoiseReduction.STRONG))
    assert noise_entry() == light
    wait_for_level(noise - 15)
    # A seek recreates the filter from the text (light); it gets the
    # strength again and learns the noise anew.
    player.seek(5.0)
    qtbot.wait(300)
    wait_for_level(noise - 15)
    # The equalizer's entries change around it; the noise filter stays.
    player.set_equalizer_gains((0, 0, 0, 0, 0, 0, 3))
    assert noise_entry() == light


# -- closing the media ----------------------------------------------------------


def idle(player: MpvPlayer) -> bool:
    """mpv has no file open."""
    return bool(player._get_property("idle_active", False))


def test_unload_clears_and_reports_the_file_state(
    qtbot, player: MpvPlayer, subtitled_clip: Path
) -> None:
    load(qtbot, player, subtitled_clip)
    player.set_ab_loop(1.0, 2.0)
    qtbot.waitUntil(
        lambda: (
            player.ab_loop == (1.0, 2.0)
            and len(player.subtitle_tracks) == 2
            and player.subtitle_track_id is not None
            and player.video_size is not None
            and player.duration > 0
            and player.media_info is not None
        ),
        timeout=TIMEOUT_MS,
    )
    reported: list[tuple] = []
    for name in (
        "duration_changed",
        "subtitle_tracks_changed",
        "subtitle_track_changed",
        "video_size_changed",
        "ab_loop_changed",
        "media_info_changed",
        "media_closed",
        "file_loaded",
        "position_changed",
    ):
        getattr(player, name).connect(lambda *args, name=name: reported.append((name, *args)))

    player.unload()

    # Reported at once, the media closed last.
    assert reported == [
        ("duration_changed", 0.0),
        ("subtitle_tracks_changed", []),
        ("subtitle_track_changed", None),
        ("video_size_changed", None),
        ("ab_loop_changed", None, None),
        ("media_info_changed",),
        ("media_closed",),
    ]
    assert not player.has_media and player.position == 0.0 and player.media_info is None
    # mpv pauses and unloads; what it still reports about the file is ignored.
    qtbot.waitUntil(lambda: idle(player) and player.paused, timeout=TIMEOUT_MS)
    qtbot.wait(200)
    assert reported[-1] == ("media_closed",)
    assert player._mpv.ab_loop_a == "no" and player._mpv.ab_loop_b == "no"
    assert not player.has_media and player.duration == 0.0 and player.subtitle_tracks == []


def test_unload_pauses_before_stopping(
    qtbot, player: MpvPlayer, video_clip: Path, monkeypatch
) -> None:
    """Audio still playing while mpv tears down the video output runs dry (CLAUDE.md)."""
    load(qtbot, player, video_clip)
    player.play()
    qtbot.waitUntil(lambda: not player.paused, timeout=TIMEOUT_MS)
    calls: list[tuple] = []
    set_property, command = player._set_property, player._command
    monkeypatch.setattr(
        player, "_set_property", lambda *args: (calls.append(args), set_property(*args))
    )
    monkeypatch.setattr(player, "_command", lambda *args: (calls.append(args), command(*args)))
    player.unload()
    assert calls[0] == ("pause", True)
    assert calls[-1] == ("stop",)


def test_the_next_file_plays_after_unload(
    qtbot, player: MpvPlayer, video_clip: Path, subtitled_clip: Path
) -> None:
    load(qtbot, player, video_clip)
    player.unload()
    qtbot.waitUntil(lambda: idle(player) and player.paused, timeout=TIMEOUT_MS)
    load(qtbot, player, subtitled_clip)
    assert player.has_media
    qtbot.waitUntil(lambda: not player.paused and player.position > 0.3, timeout=TIMEOUT_MS)
    qtbot.waitUntil(lambda: len(player.subtitle_tracks) == 2, timeout=TIMEOUT_MS)
    assert player.duration > 0


def test_unload_while_a_file_is_opening(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    loaded: list[str] = []
    player.file_loaded.connect(loaded.append)
    with qtbot.waitSignal(player.media_closed, timeout=TIMEOUT_MS):
        player.load(video_clip)
        player.unload()
    qtbot.waitUntil(lambda: idle(player), timeout=TIMEOUT_MS)
    qtbot.wait(300)
    assert loaded == [] and not player.has_media and player.duration == 0.0


def test_unload_twice_or_without_media(qtbot, player: MpvPlayer, video_clip: Path) -> None:
    closed: list[bool] = []
    player.media_closed.connect(lambda: closed.append(True))
    player.unload()  # nothing open: closes nothing more, but says so
    assert closed == [True]
    load(qtbot, player, video_clip)
    player.unload()
    player.unload()
    assert closed == [True, True]


def test_unload_waits_for_a_renderer_option_change(
    qtbot, player: MpvPlayer, video_clip: Path
) -> None:
    """The state is closed at once; mpv is told once no change is under way (ADR 0021)."""
    from tarkka.core.picture import ScalingMode

    load(qtbot, player, video_clip)
    player.set_scaling_mode(ScalingMode.SHARP)
    assert player._render_options.busy
    with qtbot.waitSignal(player.media_closed, timeout=TIMEOUT_MS):
        player.unload()
    assert not player.has_media
    assert player._render_options.busy  # mpv not told yet
    qtbot.waitUntil(lambda: idle(player), timeout=TIMEOUT_MS)


def test_load_right_after_unload_opens_the_file(
    qtbot, player: MpvPlayer, video_clip: Path, subtitled_clip: Path
) -> None:
    """A stop still waiting for a renderer option change must not end the next file."""
    from tarkka.core.picture import ScalingMode

    load(qtbot, player, video_clip)
    player.set_scaling_mode(ScalingMode.SHARP)
    player.unload()
    load(qtbot, player, subtitled_clip)
    qtbot.waitUntil(lambda: not player._render_options.busy, timeout=TIMEOUT_MS)
    qtbot.wait(300)
    assert player.has_media and not idle(player)
    qtbot.waitUntil(lambda: player.position > 0.3, timeout=TIMEOUT_MS)


def test_a_file_that_fails_to_open_closes_the_media(
    qtbot, player: MpvPlayer, subtitled_clip: Path, not_media_file: Path
) -> None:
    load(qtbot, player, subtitled_clip)
    qtbot.waitUntil(lambda: player.duration > 0, timeout=TIMEOUT_MS)
    order: list[str] = []
    player.media_closed.connect(lambda: order.append("closed"))
    player.error_occurred.connect(lambda _message: order.append("error"))
    with qtbot.waitSignal(player.error_occurred, timeout=TIMEOUT_MS):
        player.load(not_media_file)
    assert order == ["closed", "error"]
    assert not player.has_media and player.duration == 0.0
    assert player.subtitle_tracks == [] and player.media_info is None
