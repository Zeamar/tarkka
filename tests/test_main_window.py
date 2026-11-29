# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end check that the window loads a file and actually draws video frames.

Runs offscreen; the mpv render API draws into the OpenGL widget, whose
framebuffer is grabbed and inspected.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent, QImage

pytestmark = pytest.mark.integration

pytest.importorskip("mpv")

from PySide6.QtCore import QSettings  # noqa: E402

from tarkka.backends.mpv import MpvPlayer  # noqa: E402
from tarkka.ui.main_window import KEY_VOLUME, MainWindow  # noqa: E402

TIMEOUT_MS = 8000


@pytest.fixture
def window(qtbot, c_numeric_locale, tmp_path: Path) -> Iterator[MainWindow]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    win = MainWindow(MpvPlayer(audio_output="null"), settings=settings)
    qtbot.addWidget(win)
    win.resize(640, 480)
    win.show()
    qtbot.waitExposed(win)
    yield win
    win.close()


def colourful_pixels(image: QImage) -> int:
    """Number of sampled pixels that are clearly not black."""
    count = 0
    for y in range(0, image.height(), 8):
        for x in range(0, image.width(), 8):
            colour = image.pixelColor(x, y)
            if colour.red() + colour.green() + colour.blue() > 120:
                count += 1
    return count


def test_open_file_renders_video(qtbot, window: MainWindow, video_clip: Path) -> None:
    player = window._player
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(video_clip)
    assert video_clip.name in window.windowTitle()

    player.pause()
    player.seek(1.0)
    video_widget = window.video_area.video_widget

    def frame_is_drawn() -> bool:
        return colourful_pixels(video_widget.grabFramebuffer()) > 50

    qtbot.waitUntil(frame_is_drawn, timeout=TIMEOUT_MS)


def test_controls_follow_player(qtbot, window: MainWindow, video_clip: Path) -> None:
    player = window._player
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(video_clip)
    qtbot.waitUntil(lambda: window.controls._duration_label.text() == "00:03", timeout=TIMEOUT_MS)
    assert window.controls._seek_slider.isEnabled()


def test_drop_opens_file(qtbot, window: MainWindow, video_clip: Path) -> None:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(video_clip))])
    event = QDropEvent(
        QPointF(100, 100),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    with qtbot.waitSignal(window._player.file_loaded, timeout=TIMEOUT_MS):
        window.dropEvent(event)


def test_volume_is_saved_on_close(qtbot, c_numeric_locale, tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    win = MainWindow(MpvPlayer(video_output="null", audio_output="null"), settings=settings)
    qtbot.addWidget(win)
    win._player.set_volume(42)
    qtbot.waitUntil(lambda: win._player.volume == 42, timeout=TIMEOUT_MS)
    win.close()
    assert settings.value(KEY_VOLUME, type=int) == 42


def test_fullscreen_hides_and_restores_chrome(qtbot, c_numeric_locale, tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    win = MainWindow(MpvPlayer(video_output="null", audio_output="null"), settings=settings)
    qtbot.addWidget(win)
    win._hide_timer.setInterval(50)
    win.show()
    qtbot.waitExposed(win)

    win.enter_fullscreen()
    qtbot.waitUntil(win.isFullScreen, timeout=TIMEOUT_MS)
    assert not win.menuBar().isVisible()
    qtbot.waitUntil(lambda: not win.controls.isVisible(), timeout=TIMEOUT_MS)

    win.exit_fullscreen()
    qtbot.waitUntil(lambda: not win.isFullScreen(), timeout=TIMEOUT_MS)
    assert win.menuBar().isVisible()
    assert win.controls.isVisible()
    win.close()


def test_open_dialog_is_qt_dialog(qtbot, c_numeric_locale, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QFileDialog

    from tarkka.ui.main_window import KEY_LAST_DIR

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue(KEY_LAST_DIR, str(tmp_path))
    win = MainWindow(MpvPlayer(video_output="null", audio_output="null"), settings=settings)
    qtbot.addWidget(win)

    dialog = win.create_open_dialog()
    # The native (GTK) dialog could open hidden behind other windows; see ADR 0006.
    assert dialog.testOption(QFileDialog.Option.DontUseNativeDialog)
    assert dialog.fileMode() == QFileDialog.FileMode.ExistingFile
    assert Path(dialog.directory().absolutePath()) == tmp_path
    assert any(name.startswith("Video files") for name in dialog.nameFilters())
    assert any(url.toLocalFile() == str(tmp_path) for url in dialog.sidebarUrls())
    win.close()


def test_player_calls_after_shutdown_are_ignored(c_numeric_locale) -> None:
    player = MpvPlayer(video_output="null", audio_output="null")
    player.shutdown()
    # Each of these would touch a freed mpv handle without the guard.
    player.set_volume(50)
    player.set_muted(True)
    player.play()
    player.pause()
    player.stop()
    player.load(Path("nothing.mkv"))


def test_transcript_end_to_end(qtbot, c_numeric_locale, tmp_path: Path, subtitled_clip: Path):
    """Real engine, real FFmpeg: the panel lists the track, search jumps the video."""
    from tarkka.core.subtitles.store import SubtitleStore
    from tarkka.features.transcript import TranscriptFeature
    from tests.conftest import CUE_START, CUE_STEP

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = MpvPlayer(video_output="null", audio_output="null")
    feature = TranscriptFeature()
    win = MainWindow(player, settings=settings, subtitles=SubtitleStore(player), features=[feature])
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        win.open_path(subtitled_clip)
    panel = feature.panel
    qtbot.waitUntil(lambda: panel._cue_model.rowCount() == 4, timeout=TIMEOUT_MS)
    assert panel.track.language == "eng"  # the track mpv shows by default

    player.pause()
    panel.set_query("radio")
    assert len(panel.hits) == 1
    panel.set_pre_roll(0.5)
    panel.next_hit()
    target = CUE_START + 3 * CUE_STEP - 0.5
    qtbot.waitUntil(lambda: abs(player.position - target) < 0.05, timeout=TIMEOUT_MS)
    assert win.controls.seek_slider.markers() == [pytest.approx(CUE_START + 3 * CUE_STEP, abs=0.02)]
    win.close()


def _bright(image: QImage, x: int, y: int) -> bool:
    return image.pixelColor(x, y).value() > 128


def _grey_pixels(image: QImage, size: int) -> int:
    """Pixels in the centre square that are neither black nor white (interpolated)."""
    x0, y0 = image.width() // 2 - size // 2, image.height() // 2 - size // 2
    count = 0
    for y in range(y0, y0 + size):
        for x in range(x0, x0 + size):
            if 40 < image.pixelColor(x, y).value() < 215:
                count += 1
    return count


def test_zoom_renders_exact_pixels(qtbot, window: MainWindow, checker_clip: Path) -> None:
    """1:1 shows every video pixel once; sharp 4:1 shows clean 4x4 blocks, smooth does not."""
    from tarkka.core.picture import ScalingMode
    from tarkka.core.view import VideoView

    player = window._player
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(checker_clip)
    player.pause()
    qtbot.waitUntil(lambda: player.video_size == (320, 240), timeout=TIMEOUT_MS)
    widget = window.video_area.video_widget

    def grab(view: VideoView, mode: ScalingMode) -> QImage:
        player.set_scaling_mode(mode)
        player.set_video_view(view)
        widget.update()
        qtbot.wait(300)
        return widget.grabFramebuffer()

    image = grab(VideoView(1.0), ScalingMode.SHARP)
    cx, cy = image.width() // 2, image.height() // 2
    phase = _bright(image, cx, cy)
    for dy in range(-30, 30):
        for dx in range(-30, 30):
            expected = phase if (dx + dy) % 2 == 0 else not phase
            assert _bright(image, cx + dx, cy + dy) == expected, (dx, dy)
    # Exactly 320 video pixels across: over two rows, white pixels reach both edges.
    lit = [x for x in range(image.width()) if _bright(image, x, cy) or _bright(image, x, cy + 1)]
    assert lit[-1] - lit[0] + 1 == 320

    image = grab(VideoView(4.0), ScalingMode.SHARP)
    assert _grey_pixels(image, 64) == 0
    image = grab(VideoView(4.0), ScalingMode.SMOOTH)
    assert _grey_pixels(image, 64) > 100
