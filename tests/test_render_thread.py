# SPDX-License-Identifier: GPL-3.0-or-later
"""The GUI thread as mpv's render thread: no stalls during playback (ADR 0021).

mpv's software renderer stands in for the video widget, so these tests need
libmpv and FFmpeg but no GPU. A stall shows as mpv's verbose message
:data:`STALLED`: mpv waited 200 ms for a frame to be rendered, because the
render thread was itself waiting for mpv.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer

from tests.conftest import _run_ffmpeg

pytestmark = pytest.mark.integration

mpv = pytest.importorskip("mpv")

from tarkka.backends.mpv import MpvPlayer  # noqa: E402
from tarkka.core.picture import Adjustment, ScalingMode  # noqa: E402
from tarkka.core.view import FIT, VideoView  # noqa: E402
from tests.software_render import SoftwareVideoOutput  # noqa: E402

TIMEOUT_MS = 10_000
STALLED = "mpv_render_context_render() not being called or stuck"
UNDERRUN = "Audio device underrun detected"
#: The first libmpv that makes its core wait for the video output thread when
#: a renderer option changes (mpv commit 531868fe0).
WAITS_FOR_RENDERER_OPTIONS = (0, 38)
#: A call into the player taking longer than this has waited for mpv.
SLOW_CALL_S = 0.1


@pytest.fixture(scope="module")
def long_clip(media_dir: Path) -> Path:
    """Ten seconds of video and audio: enough to play through a test."""
    path = media_dir / "long.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=10",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=10",
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "flac",
        str(path),
    )  # fmt: skip
    return path


def log_verbosely(player: MpvPlayer, caplog) -> None:
    """Pass mpv's verbose messages to the log, where mpv reports a stall.

    Not those of the ``memory`` stream: opening a ``memory://`` subtitle
    logs its whole text there, a message per line (ADR 0035), about 9 000
    for each replacement of a two-hour transcript. The program asks mpv only
    for warnings and never gets them. Here python-mpv's event thread would
    handle each one while a replacement is timed, competing with it for the
    GIL and the CPU; on one shared core a replacement took 1.7 times as long.
    ``terminal-default`` takes the levels from ``msg-level``, so mpv does not
    write those messages at all.
    """
    player._mpv["msg-level"] = "all=v,memory=warn"
    player._mpv.set_loglevel("terminal-default")
    caplog.set_level(logging.DEBUG, logger="tarkka.backends.mpv.player")


@pytest.fixture
def playing(qtbot, caplog, c_numeric_locale, long_clip: Path) -> Iterator[MpvPlayer]:
    """A player rendering on the GUI thread, playing ``long_clip``."""
    player = MpvPlayer(video_output="libmpv", audio_output="null")
    log_verbosely(player, caplog)
    output = SoftwareVideoOutput(player._mpv)
    try:
        with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
            player.load(long_clip)
        player.play()
        qtbot.waitUntil(lambda: output.frames >= 10, timeout=TIMEOUT_MS)
        caplog.clear()
        yield player
    finally:
        player.pause()
        output.free()
        player.shutdown()


def mpv_messages(caplog, text: str) -> int:
    return sum(text in record.getMessage() for record in caplog.records)


def libmpv_version(player: MpvPlayer) -> tuple[int, int]:
    match = re.search(r"(\d+)\.(\d+)", str(player._mpv.mpv_version))
    assert match is not None
    return int(match[1]), int(match[2])


def drive(
    qtbot,
    actions: Iterable[Callable[[], object]],
    *,
    interval_ms: int = 15,
    stop: Callable[[], bool] = lambda: False,
) -> list[float]:
    """Run the actions one by one from the event loop, like user input.

    Returns how long each took. Ends early when ``stop()`` becomes true.
    """
    pending = iter(actions)
    durations: list[float] = []
    finished: list[bool] = []
    timer = QTimer()
    timer.setInterval(interval_ms)

    def step() -> None:
        action = None if stop() else next(pending, None)
        if action is None:
            timer.stop()
            finished.append(True)
            return
        start = time.perf_counter()
        action()
        durations.append(time.perf_counter() - start)

    timer.timeout.connect(step)
    timer.start()
    qtbot.waitUntil(lambda: bool(finished), timeout=60_000)
    return durations


def test_waiting_for_mpv_on_the_render_thread_stalls_playback(qtbot, caplog, playing) -> None:
    """The stand-in reproduces what render.h warns about.

    Reading ``focused`` makes mpv's core ask the video output thread, which
    waits for the next frame to be rendered: by this thread, which waits
    for the core. mpv breaks the wait after 200 ms.
    """
    durations = drive(
        qtbot,
        [lambda: playing._mpv.focused] * 50,
        stop=lambda: mpv_messages(caplog, STALLED) > 0,
    )
    assert mpv_messages(caplog, STALLED) > 0
    assert max(durations) > SLOW_CALL_S


def test_a_synchronous_renderer_option_change_stalls_from_mpv_0_38(qtbot, caplog, playing) -> None:
    """The cause of ADR 0021: mpv 0.38 and newer stall, mpv 0.37 does not."""
    waits = libmpv_version(playing) >= WAITS_FOR_RENDERER_OPTIONS
    values = iter(range(-50, 50, 2))

    def set_synchronously() -> None:
        playing._mpv.brightness = next(values)

    drive(qtbot, [set_synchronously] * 50, stop=lambda: mpv_messages(caplog, STALLED) > 0)
    assert (mpv_messages(caplog, STALLED) > 0) is waits


def test_a_synchronous_call_during_a_core_wait_stalls(qtbot, caplog, playing) -> None:
    """``current-window-scale`` makes the core wait for the video output thread.

    It stands in for a renderer option on every libmpv version, here and in
    the next test.
    """

    def change_then_read() -> None:
        playing._render_options.set("current-window-scale", 1.0)
        playing._mpv.volume  # noqa: B018 - a synchronous call while it is under way

    drive(qtbot, [change_then_read] * 50, stop=lambda: mpv_messages(caplog, STALLED) > 0)
    assert mpv_messages(caplog, STALLED) > 0


def test_dragging_sliders_and_zooming_do_not_stall_playback(qtbot, caplog, playing) -> None:
    """Adjustments, scaler and zoom changes during playback, with the level meter on."""
    levels: list[object] = []
    playing.audio_levels_changed.connect(levels.append)
    playing.set_audio_metering(True)
    views = [VideoView(2.0, 0.4, 0.4), VideoView(4.0, 0.6, 0.5), FIT]

    def zoom(step: int) -> None:
        playing.set_video_view(views[step % len(views)])

    def scaler_then_zoom(step: int) -> None:
        # The zoom code sets the scaler when the scale crosses the Auto
        # threshold; the next wheel step follows while it is under way.
        playing.set_scaling_mode(ScalingMode.SHARP if step % 2 else ScalingMode.SMOOTH)
        zoom(step)

    def core_wait_then_zoom(step: int) -> None:
        # The same with a change that makes the core wait for the video
        # output thread on every libmpv version, as renderer options do from
        # mpv 0.38 on.
        playing._render_options.set("current-window-scale", 1.0)
        zoom(step)

    def actions() -> Iterator[Callable[[], object]]:
        for step in range(150):
            yield lambda step=step: playing.set_adjustment(Adjustment.BRIGHTNESS, step % 60 - 30)
            if step % 3 == 0:
                yield lambda step=step: core_wait_then_zoom(step)
            if step % 10 == 0:
                yield lambda step=step: scaler_then_zoom(step)
            if step % 50 == 25:
                for kind in Adjustment:
                    yield lambda kind=kind: playing.set_adjustment(kind, 0.0)

    durations = drive(qtbot, actions(), interval_ms=10)
    playing.set_adjustment(Adjustment.GAMMA, 7.0)
    qtbot.waitUntil(lambda: playing.adjustment(Adjustment.GAMMA) == 7.0, timeout=TIMEOUT_MS)
    assert mpv_messages(caplog, STALLED) == 0
    assert mpv_messages(caplog, UNDERRUN) == 0
    assert max(durations) < SLOW_CALL_S
    assert playing.adjustment(Adjustment.BRIGHTNESS) == 149 % 60 - 30
    assert levels, "the level meter stopped while options were changing"


def test_replacing_a_long_generated_subtitle_track_does_not_stall_playback(
    qtbot, caplog, playing
) -> None:
    """A growing transcript of two hours, shown and replaced while the video plays (ADR 0035)."""
    from tarkka.core.subtitles.model import Cue
    from tarkka.core.subtitles.srt import format_srt

    lines = [
        Cue(i * 3.0, i * 3.0 + 2.5, f"Line {i}, a sentence of ordinary length.", "")
        for i in range(2400)
    ]
    texts = [format_srt(lines[: 2000 + step * 20]) for step in range(20)]

    def shown() -> bool:
        tracks = [t for t in playing.subtitle_tracks if t.generated_key == "speech"]
        return bool(tracks) and playing.subtitle_track_id == tracks[-1].id

    playing.set_generated_subtitles("speech", "Speech", texts[0])
    qtbot.waitUntil(
        lambda: any(t.generated_key for t in playing.subtitle_tracks), timeout=TIMEOUT_MS
    )
    playing.select_subtitle_track(playing.subtitle_tracks[-1].id)
    qtbot.waitUntil(shown, timeout=TIMEOUT_MS)
    caplog.clear()

    def replace(text: str) -> None:
        playing.set_generated_subtitles("speech", "Speech", text)

    durations = drive(
        qtbot, [lambda text=text: replace(text) for text in texts[1:]], interval_ms=150
    )
    qtbot.waitUntil(lambda: not playing._generated_busy and shown(), timeout=TIMEOUT_MS)
    assert mpv_messages(caplog, STALLED) == 0
    assert mpv_messages(caplog, UNDERRUN) == 0
    assert max(durations) < SLOW_CALL_S


def test_closing_during_playback_does_not_stall_and_the_next_file_plays(
    qtbot, caplog, c_numeric_locale, long_clip: Path, video_clip: Path
) -> None:
    """File → Close during playback, then the next file from the same render context.

    Closing without pausing first runs the audio dry, but only a real audio
    device reports that; ``test_unload_pauses_before_stopping`` checks the order.
    """
    player = MpvPlayer(video_output="libmpv", audio_output="null")
    log_verbosely(player, caplog)
    output = SoftwareVideoOutput(player._mpv)
    try:
        with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
            player.load(long_clip)
        player.play()
        qtbot.waitUntil(lambda: output.frames >= 10, timeout=TIMEOUT_MS)
        caplog.clear()
        player.set_adjustment(Adjustment.BRIGHTNESS, 10)  # a change under way
        player.unload()
        qtbot.wait(800)
        assert mpv_messages(caplog, STALLED) == 0
        assert player._get_property("idle_active")
        assert mpv_messages(caplog, UNDERRUN) == 0

        frames = output.frames
        with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
            player.load(video_clip)
        qtbot.waitUntil(lambda: output.frames >= frames + 10, timeout=TIMEOUT_MS)
        # mpv may report one stall while a new video output starts (as for
        # the first file); after that the file plays smoothly.
        caplog.clear()
        position = player.position
        qtbot.wait(500)
        assert not player.paused and player.position > position + 0.3
        assert mpv_messages(caplog, STALLED) == 0
        assert mpv_messages(caplog, UNDERRUN) == 0
    finally:
        player.pause()
        output.free()
        player.shutdown()
