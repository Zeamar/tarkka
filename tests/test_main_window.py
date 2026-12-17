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
#: Waiting for a freshly opened file's first frame. Without a GPU (CI runs on
#: Mesa's llvmpipe) mpv compiles its shaders on the CPU first, which has taken
#: longer than TIMEOUT_MS; a passing test does not wait longer for it.
FIRST_FRAME_TIMEOUT_MS = 30000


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

    qtbot.waitUntil(frame_is_drawn, timeout=FIRST_FRAME_TIMEOUT_MS)


@pytest.mark.parametrize("playing", [True, False], ids=["playing", "paused"])
def test_closing_the_file_leaves_a_black_picture(
    qtbot, window: MainWindow, video_clip: Path, playing: bool
) -> None:
    """The closed file's last frame must not stay behind the hint.

    mpv's last repaint request can come before it lets go of the frame; the
    widget then kept showing it, on a real display until the next resize.
    The widget must draw black at once, also while mpv still has the frame
    and, during playback, leaves its own framebuffer bound after rendering.
    """
    player = window._player
    widget = window.video_area.video_widget

    def frame_is_drawn() -> bool:
        return colourful_pixels(widget.grabFramebuffer()) > 50

    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(video_clip)
    qtbot.waitUntil(frame_is_drawn, timeout=FIRST_FRAME_TIMEOUT_MS)
    if not playing:
        player.pause()

    window.close_media()

    assert colourful_pixels(widget.grabFramebuffer()) == 0
    qtbot.wait(500)
    assert colourful_pixels(widget.grabFramebuffer()) == 0

    # The next file is drawn again.
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(video_clip)
    qtbot.waitUntil(frame_is_drawn, timeout=FIRST_FRAME_TIMEOUT_MS)


def test_opening_an_audio_file_does_not_keep_the_previous_frame(
    qtbot, window: MainWindow, video_clip: Path, audio_only_clip: Path
) -> None:
    """mpv asks for no repaint once it has no video; the last frame stayed.

    Only a real display shows the fault: grabFramebuffer() draws afresh, and
    mpv then draws black. So the widget must have switched to black itself.
    """
    player = window._player
    widget = window.video_area.video_widget

    def frame_is_drawn() -> bool:
        return colourful_pixels(widget.grabFramebuffer()) > 50

    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(video_clip)
    qtbot.waitUntil(frame_is_drawn, timeout=FIRST_FRAME_TIMEOUT_MS)

    assert not widget.blank

    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(audio_only_clip)
    qtbot.waitUntil(lambda: widget.blank, timeout=TIMEOUT_MS)
    qtbot.wait(500)
    assert widget.blank
    assert colourful_pixels(widget.grabFramebuffer()) == 0

    # A video opened next is drawn again.
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(video_clip)
    qtbot.waitUntil(lambda: not widget.blank, timeout=TIMEOUT_MS)
    qtbot.waitUntil(frame_is_drawn, timeout=FIRST_FRAME_TIMEOUT_MS)


def test_file_opened_right_after_show_gets_video(
    qtbot, c_numeric_locale, tmp_path: Path, h264_clip: Path, monkeypatch
) -> None:
    """A file opened before the video widget has its render context still shows video.

    Without shared OpenGL contexts (the tests do not set them; the app does) Qt
    recreates the widget's context while the window is first shown, so a file
    opened at once (as from the command line) meets no render context. The
    clip has no audio: without video output it would not play at all.
    """
    errors: list[str] = []
    monkeypatch.setattr(
        "tarkka.ui.main_window.QMessageBox.warning", lambda *args: errors.append(args[2])
    )
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = MpvPlayer(audio_output="null")
    win = MainWindow(player, settings=settings)
    qtbot.addWidget(win)
    win.resize(640, 480)
    win.show()
    try:
        with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
            win.open_path(h264_clip)
        qtbot.waitUntil(lambda: player.video_size == (640, 360), timeout=TIMEOUT_MS)
        player.pause()
        player.seek(1.0)
        widget = win.video_area.video_widget
        qtbot.waitUntil(
            lambda: colourful_pixels(widget.grabFramebuffer()) > 50,
            timeout=FIRST_FRAME_TIMEOUT_MS,
        )
        assert errors == []
    finally:
        win.close()


def test_load_without_a_shown_widget_still_opens_the_file(
    qtbot, c_numeric_locale, video_clip: Path, monkeypatch
) -> None:
    """A widget that is never shown never gets a render context: load anyway after a while."""
    import tarkka.backends.mpv.player as mpv_player

    monkeypatch.setattr(mpv_player, "RENDER_CONTEXT_WAIT_MS", 200)
    player = MpvPlayer(audio_output="null")
    player.create_video_widget()  # never shown
    try:
        with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
            player.load(video_clip)  # the clip has audio, so it opens without video
    finally:
        player.shutdown()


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
    from PySide6.QtWidgets import QComboBox, QFileDialog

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
    assert dialog.nameFilters()[0].startswith("Media files (")
    assert any(url.toLocalFile() == str(tmp_path) for url in dialog.sidebarUrls())
    # The type box shows the names only, so the extensions do not set the
    # dialog's width; the filters still use them.
    types = dialog.findChild(QComboBox, "fileTypeCombo")
    assert types.itemText(0) == "Media files"
    assert "*.mp3" in dialog.selectedNameFilter()
    assert dialog.minimumSizeHint().width() < 800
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


def test_subtitle_menus_and_transcript_follow_each_file(
    qtbot,
    c_numeric_locale,
    tmp_path: Path,
    image_subtitled_clip: Path,
    video_clip: Path,
    subtitled_clip: Path,
) -> None:
    """Image subtitles, none, text, none, then File → Close, as in the bug report.

    The DVD subtitle tracks stayed in the subtitle menus after a file without
    subtitles was opened, while the transcript panel said "No subtitles".
    """
    from tarkka.core.subtitles.store import IMAGE_MESSAGE, SubtitleStore
    from tarkka.features.transcript import TranscriptFeature
    from tarkka.ui.main_window import APP_NAME

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = MpvPlayer(video_output="null", audio_output="null")
    feature = TranscriptFeature()
    win = MainWindow(player, settings=settings, subtitles=SubtitleStore(player), features=[feature])
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    panel = feature.panel
    assert panel is not None

    def choices() -> list[str]:
        """The track choices behind the control bar's subtitles button."""
        menu = win.controls._subtitles_button.menu()
        return [action.text() for action in menu.actions() if not action.isSeparator()][:-1]

    def open_file(path: Path, tracks: list[str], transcript: str) -> None:
        with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
            win.open_path(path)
        qtbot.waitUntil(lambda: panel._message.text().startswith(transcript), timeout=TIMEOUT_MS)
        qtbot.waitUntil(lambda: choices() == ["Off", *tracks], timeout=TIMEOUT_MS)
        qtbot.wait(200)  # nothing later puts other tracks back
        assert choices() == ["Off", *tracks], path.name
        assert win.menu("Subtitles").actions()[1 : len(tracks) + 1] == win._subtitle_track_actions

    dvd_tracks = ["Track 1 (dan) [image]", "Track 2 (dut) [image]", "Track 3 (eng) [image]"]
    open_file(image_subtitled_clip, dvd_tracks, IMAGE_MESSAGE)
    open_file(video_clip, [], "No subtitles.")
    open_file(subtitled_clip, ["English", "Suomi (fin)"], "")
    open_file(video_clip, [], "No subtitles.")
    open_file(image_subtitled_clip, dvd_tracks, IMAGE_MESSAGE)

    win.video_area.video_widget.setFocus()
    qtbot.keyClick(win.video_area.video_widget, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: not player.has_media, timeout=TIMEOUT_MS)
    assert win.windowTitle() == APP_NAME
    assert choices() == ["Off"]
    assert panel._message.text().startswith("No subtitles.")
    qtbot.wait(300)  # mpv's last reports about the closed file change nothing
    assert choices() == ["Off"] and not player.has_media
    open_file(subtitled_clip, ["English", "Suomi (fin)"], "")
    assert not player.paused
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


#: Video area sizes for the zoom test. mpv's own layout stretched a cropped
#: picture by up to a pixel unless the size was a whole number of video
#: pixels at the scale: the CI runner's 640x431 and the dev machine's 640x428
#: were both affected at 3:1 or 4:1 (docs/decisions/0020).
ZOOM_TEST_SIZES = [(640, 428), (640, 431), (640, 435), (643, 433)]


def _checker_mismatches(image: QImage, scale: int, origin: tuple[int, int]) -> int:
    """Pixels that differ from :func:`checker_clip` magnified ``scale`` times.

    The picture's top-left corner is at ``origin``; outside the picture the
    view must be black. Pixels between black and white count as wrong.
    """
    from tests.conftest import CHECKER_SIZE

    image = image.convertToFormat(QImage.Format.Format_Grayscale8)
    width, height, stride = image.width(), image.height(), image.bytesPerLine()
    data = bytes(image.constBits())
    left, top = origin
    right, bottom = left + CHECKER_SIZE[0] * scale, top + CHECKER_SIZE[1] * scale
    # The checkerboard is white where the video pixel's x + y is odd.
    columns = [(x - left) // scale % 2 if left <= x < right else None for x in range(width)]
    wrong = 0
    for y in range(height):
        row = data[y * stride : y * stride + width]
        row_parity = (y - top) // scale % 2 if top <= y < bottom else None
        for value, column in zip(row, columns, strict=True):
            if column is None or row_parity is None:
                wrong += value > 40
            else:
                white = column != row_parity
                wrong += 40 < value < 215 or (value >= 215) != white
    return wrong


def test_zoom_renders_exact_pixels(qtbot, window: MainWindow, checker_clip: Path) -> None:
    """1:1 shows every video pixel once; sharp 2:1 to 4:1 show exact blocks at any size."""
    import math

    from tarkka.core.picture import ScalingMode
    from tarkka.core.view import VideoView, ViewGeometry

    player = window._player
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(checker_clip)
    player.pause()
    qtbot.waitUntil(lambda: player.video_size == (320, 240), timeout=TIMEOUT_MS)
    widget = window.video_area.video_widget

    def grab(view: VideoView, mode: ScalingMode) -> QImage:
        player.set_scaling_mode(mode)
        player.set_video_view(view)
        # Both are applied once mpv has taken the scaler, asynchronously
        # (ADR 0021); with libmpv 0.42 a new scaler takes a few hundred ms.
        qtbot.waitUntil(lambda: not player._render_options.busy, timeout=TIMEOUT_MS)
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

    image = grab(VideoView(4.0), ScalingMode.SMOOTH)
    assert _grey_pixels(image, 64) > 100

    # Every pixel of the view, centred and panned; the picture's corner is
    # where the view puts it, rounded to a whole pixel.
    extra_width = window.width() - widget.width()
    extra_height = window.height() - widget.height()
    for size in ZOOM_TEST_SIZES:
        window.resize(size[0] + extra_width, size[1] + extra_height)
        qtbot.waitUntil(lambda size=size: widget.output_size() == size, timeout=TIMEOUT_MS)
        geometry = ViewGeometry(320, 240, *size)
        for wanted in (
            VideoView(2.0),
            VideoView(3.0, 0.3, 0.7),
            VideoView(4.0),
            VideoView(4.0, 0.123, 0.871),
        ):
            view = geometry.clamp(wanted)
            image = grab(view, ScalingMode.SHARP)
            corner = geometry.view_point(view, (0.0, 0.0))
            origin = (math.floor(corner[0] + 0.5), math.floor(corner[1] + 0.5))
            assert _checker_mismatches(image, round(view.scale), origin) == 0, (size, view)


def _changed_box(first: QImage, second: QImage) -> tuple[int, int, int, int]:
    """Bounding box (left, top, right, bottom) of the pixels that differ between two images."""
    first = first.convertToFormat(QImage.Format.Format_Grayscale8)
    second = second.convertToFormat(QImage.Format.Format_Grayscale8)
    width, stride = first.width(), first.bytesPerLine()
    a, b = bytes(first.constBits()), bytes(second.constBits())
    xs, ys = [], []
    for y in range(first.height()):
        row = y * stride
        for x in range(width):
            if abs(a[row + x] - b[row + x]) > 30:
                xs.append(x)
                ys.append(y)
    assert xs, "the images are the same"
    return min(xs), min(ys), max(xs), max(ys)


def _zoomed_subtitles(qtbot, window: MainWindow, subtitled_clip: Path, size: tuple[int, int]):
    """Open the clip paused on an English line in a view of ``size``.

    Returns a function that shows a view and gives the bounding box of its
    subtitle: the pixels that change when the subtitle is hidden.
    """
    from tarkka.core.picture import ScalingMode
    from tarkka.core.view import VideoView
    from tests.conftest import CUE_START

    player = window._player
    _open_paused(qtbot, window, subtitled_clip, at=CUE_START + 0.5)
    # Nearest: unaffected by the six-weight scaler fault of libmpv < 0.42 with
    # software OpenGL (the picture is the same with and without subtitles anyway).
    player.set_scaling_mode(ScalingMode.SHARP)
    english = next(track for track in player.subtitle_tracks if track.language == "eng")
    player.select_subtitle_track(english.id)
    qtbot.waitUntil(lambda: player.subtitle_track_id == english.id, timeout=TIMEOUT_MS)
    widget = window.video_area.video_widget
    window.resize(
        size[0] + window.width() - widget.width(), size[1] + window.height() - widget.height()
    )
    qtbot.waitUntil(lambda: widget.output_size() == size, timeout=TIMEOUT_MS)

    def subtitle_box(view: VideoView) -> tuple[int, int, int, int]:
        player.set_video_view(view)
        player._set_property("sub_visibility", True)
        widget.update()
        qtbot.wait(300)
        shown = widget.grabFramebuffer()
        player._set_property("sub_visibility", False)
        widget.update()
        qtbot.wait(300)
        hidden = widget.grabFramebuffer()
        player._set_property("sub_visibility", True)
        return _changed_box(shown, hidden)

    return subtitle_box


def test_subtitles_keep_size_and_place_while_zoomed(
    qtbot, window: MainWindow, subtitled_clip: Path
) -> None:
    """Text subtitles drawn into a larger render target look as in the view (ADR 0020)."""
    from tarkka.backends.mpv.layout import render_layout
    from tarkka.core.view import VideoView, ViewGeometry

    # In 640x424, 4:1 of the 320x240 video is cropped at whole video pixels:
    # mpv draws it straight into the view.
    size = (640, 424)
    subtitle_box = _zoomed_subtitles(qtbot, window, subtitled_clip, size)
    geometry = ViewGeometry(320, 240, *size)
    reference = VideoView(4.0)
    assert render_layout(reference, (320, 240), size).target is None
    left, top, right, bottom = subtitle_box(reference)
    for wanted in (VideoView(4.0, 0.507, 0.493), VideoView(16.0), VideoView(16.0, 0.31, 0.62)):
        view = geometry.clamp(wanted)
        assert render_layout(view, (320, 240), size).target is not None
        box = subtitle_box(view)
        assert abs(box[3] - bottom) <= 2, (view, box)  # same bottom line
        assert abs((box[3] - box[1]) - (bottom - top)) <= 2, (view, box)  # same size
        assert abs((box[2] - box[0]) - (right - left)) <= 2, (view, box)
        # Centred to within a quarter block (four pixels at 16:1).
        assert abs((box[0] + box[2]) / 2 - (left + right) / 2) <= view.scale / 4 + 1, (view, box)


def test_subtitles_keep_their_size_while_a_tall_view_pans(
    qtbot, window: MainWindow, subtitled_clip: Path
) -> None:
    """In a view taller than the video, a taller target leaves the subtitles' size alone.

    mpv sizes text subtitles by the video fitted into the target, here by the
    target's width; a scale that followed the target's height made them grow
    and shrink while the view was dragged up or down (ADR 0020).
    """
    from tarkka.backends.mpv.layout import render_layout
    from tarkka.core.view import VideoView, ViewGeometry

    size = (640, 520)  # the 4:3 video fitted into it is 640x480
    subtitle_box = _zoomed_subtitles(qtbot, window, subtitled_clip, size)
    geometry = ViewGeometry(320, 240, *size)
    reference = VideoView(4.0)
    assert render_layout(reference, (320, 240), size).target is None
    left, top, right, bottom = subtitle_box(reference)
    heights = set()
    # 16:1 moves the target's bottom by a block of 16 rows every 16 rows of panning.
    for rows in (0, 5, 10, 15, 20):
        view = geometry.clamp(VideoView(16.0, 0.5, 0.45 + rows / (16 * 240)))
        target = render_layout(view, (320, 240), size).target
        assert target is not None
        heights.add(target.height)
        box = subtitle_box(view)
        assert abs((box[2] - box[0]) - (right - left)) <= 2, (view, box)
        assert abs((box[3] - box[1]) - (bottom - top)) <= 2, (view, box)
        assert abs(box[3] - bottom) <= 2, (view, box)
    assert len(heights) > 1


@pytest.mark.parametrize(
    "renderer", [None, "llvmpipe (LLVM 20.1.2, 256 bits)", "NVIDIA GeForce RTX 5060 Ti/PCIe/SSE2"]
)
def test_scalers_follow_the_renderer(
    qtbot, c_numeric_locale, tmp_path: Path, monkeypatch, renderer: str | None
) -> None:
    """Bilinear scaling with a software renderer and an affected libmpv (ADR 0019).

    None keeps the real renderer; the other names pretend to be that renderer.
    """
    from tarkka.backends.mpv.player import LUT_FREE_SCALER, needs_lut_free_scalers
    from tarkka.backends.mpv.video_widget import MpvVideoWidget
    from tarkka.core.picture import ScalingMode

    if renderer is not None:
        monkeypatch.setattr(MpvVideoWidget, "_read_renderer", lambda self: renderer)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = MpvPlayer(audio_output="null")
    defaults = (player._mpv.scale, player._mpv.dscale)
    win = MainWindow(player, settings=settings)
    qtbot.addWidget(win)
    win.resize(640, 480)
    win.show()
    try:
        widget = win.video_area.video_widget
        qtbot.waitUntil(lambda: widget.has_render_context, timeout=TIMEOUT_MS)
        assert widget.renderer
        if renderer is not None:
            assert widget.renderer == renderer
        if needs_lut_free_scalers(widget.renderer, player._mpv.mpv_version):
            expected = (LUT_FREE_SCALER, LUT_FREE_SCALER)
        else:
            expected = defaults
        assert (player._mpv.scale, player._mpv.dscale) == expected

        def settled() -> bool:
            # The scaler is set asynchronously (docs/decisions/0021).
            return not player._render_options.busy

        player.set_scaling_mode(ScalingMode.SHARP)
        qtbot.waitUntil(settled, timeout=TIMEOUT_MS)
        assert player._mpv.scale == "nearest"
        player.set_scaling_mode(ScalingMode.SMOOTH)
        qtbot.waitUntil(settled, timeout=TIMEOUT_MS)
        assert player._mpv.scale == expected[0]
    finally:
        win.close()


# -- screenshots (phase 4) -----------------------------------------------------


def _save(qtbot, player, path: Path, kind) -> QImage:
    with qtbot.waitSignal(player.screenshot_saved, timeout=TIMEOUT_MS) as blocker:
        player.save_screenshot(path, kind)
    assert blocker.args == [str(path)]
    image = QImage(str(path))
    assert not image.isNull()
    return image


def _mean_value(image: QImage) -> float:
    """Average of all colour channels."""
    values = [
        (colour.red() + colour.green() + colour.blue()) / 3
        for y in range(0, image.height(), 4)
        for x in range(0, image.width(), 4)
        for colour in (image.pixelColor(x, y),)
    ]
    return sum(values) / len(values)


def _max_difference(first: QImage, second: QImage) -> int:
    assert first.size() == second.size()
    first = first.convertToFormat(QImage.Format.Format_RGB888)
    second = second.convertToFormat(QImage.Format.Format_RGB888)
    worst = 0
    for y in range(0, first.height(), 2):
        for x in range(0, first.width(), 2):
            a, b = first.pixelColor(x, y), second.pixelColor(x, y)
            worst = max(
                worst, abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue())
            )
    return worst


def _open_paused(qtbot, window: MainWindow, path: Path, at: float = 1.0) -> None:
    player = window._player
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(path)
    player.pause()
    player.seek(at)
    qtbot.waitUntil(lambda: player.video_size is not None, timeout=TIMEOUT_MS)
    qtbot.waitUntil(lambda: abs(player.position - at) < 0.01, timeout=TIMEOUT_MS)
    qtbot.wait(300)


def test_view_screenshot_is_what_the_widget_shows(
    qtbot, window: MainWindow, video_clip: Path, tmp_path: Path
) -> None:
    from tarkka.core.picture import Adjustment, ScreenshotKind
    from tarkka.core.view import VideoView

    player = window._player
    _open_paused(qtbot, window, video_clip)
    player.set_adjustment(Adjustment.BRIGHTNESS, 40)
    player.set_video_view(VideoView(3.0, 0.3, 0.4))
    widget = window.video_area.video_widget
    widget.update()
    qtbot.wait(300)
    image = _save(qtbot, player, tmp_path / "shots" / "view.png", ScreenshotKind.VIEW)
    shown = widget.grabFramebuffer()
    assert image.size() == shown.size()
    assert _max_difference(image, shown) <= 1


def test_frame_screenshot_has_video_size_and_adjustments(
    qtbot, window: MainWindow, video_clip: Path, tmp_path: Path
) -> None:
    from tarkka.core.picture import Adjustment, ScreenshotKind
    from tarkka.core.view import VideoView

    player = window._player
    _open_paused(qtbot, window, video_clip)
    plain = _save(qtbot, player, tmp_path / "plain.png", ScreenshotKind.FRAME)
    assert (plain.width(), plain.height()) == (320, 240)

    # Zoom does not matter for the whole frame, and the view is kept.
    zoomed_view = VideoView(3.0, 0.3, 0.4)
    player.set_video_view(zoomed_view)
    zoomed = _save(qtbot, player, tmp_path / "zoomed.png", ScreenshotKind.FRAME)
    assert _max_difference(plain, zoomed) <= 1
    assert player.video_view == zoomed_view
    assert player._mpv.video_unscaled is True

    player.set_adjustment(Adjustment.BRIGHTNESS, 40)
    qtbot.waitUntil(lambda: player.adjustment(Adjustment.BRIGHTNESS) == 40, timeout=TIMEOUT_MS)
    brighter = _save(qtbot, player, tmp_path / "brighter.png", ScreenshotKind.FRAME)
    assert _mean_value(brighter) > _mean_value(plain) + 20


def test_frame_screenshot_leaves_out_subtitles(
    qtbot, window: MainWindow, subtitled_clip: Path, tmp_path: Path
) -> None:
    from tarkka.core.picture import ScreenshotKind
    from tests.conftest import CUE_START

    player = window._player
    _open_paused(qtbot, window, subtitled_clip, at=CUE_START + 0.5)
    english = next(track for track in player.subtitle_tracks if track.language == "eng")
    player.select_subtitle_track(english.id)
    qtbot.waitUntil(lambda: player.subtitle_track_id == english.id, timeout=TIMEOUT_MS)
    qtbot.wait(300)

    def white(image: QImage) -> int:
        return sum(
            1
            for y in range(image.height() * 2 // 3, image.height())
            for x in range(image.width())
            if image.pixelColor(x, y).value() > 240 and image.pixelColor(x, y).saturation() < 20
        )

    frame = _save(qtbot, player, tmp_path / "frame.png", ScreenshotKind.FRAME)
    view = _save(qtbot, player, tmp_path / "view.png", ScreenshotKind.VIEW)
    assert white(view) > 50  # the subtitle is on screen ...
    assert white(frame) < white(view) / 10  # ... but not in the frame
    assert player._mpv.sub_visibility is True


def test_screenshot_without_video_fails(qtbot, window: MainWindow, tmp_path: Path) -> None:
    from tarkka.core.picture import ScreenshotKind

    player = window._player
    with qtbot.waitSignal(player.screenshot_failed, timeout=TIMEOUT_MS) as blocker:
        player.save_screenshot(tmp_path / "none.png", ScreenshotKind.FRAME)
    assert blocker.args[0] == str(tmp_path / "none.png")
    assert not (tmp_path / "none.png").exists()


def test_screenshot_to_unwritable_place_fails(
    qtbot, window: MainWindow, video_clip: Path, tmp_path: Path
) -> None:
    from tarkka.core.picture import ScreenshotKind

    player = window._player
    _open_paused(qtbot, window, video_clip)
    blocker_file = tmp_path / "file"
    blocker_file.write_text("not a folder")
    target = blocker_file / "shot.png"
    with qtbot.waitSignal(player.screenshot_failed, timeout=TIMEOUT_MS) as blocker:
        player.save_screenshot(target, ScreenshotKind.VIEW)
    assert blocker.args[0] == str(target)


def test_frame_screenshot_with_hardware_decoding_matches_software(
    qtbot, c_numeric_locale, tmp_path: Path, h264_clip: Path
) -> None:
    """ADR 0005's method: several paused exact seeks, compared with software decoding."""
    from tarkka.core.picture import ScreenshotKind

    def shots(hwdec: str) -> list[QImage]:
        settings = QSettings(str(tmp_path / f"{hwdec}.ini"), QSettings.Format.IniFormat)
        player = MpvPlayer(audio_output="null", hardware_decoding=hwdec)
        # The same chroma scaler on both sides (ADR 0010); software decoding's
        # default would follow `scale` and differ at colour edges.
        player._mpv.cscale = "bilinear"
        win = MainWindow(player, settings=settings)
        qtbot.addWidget(win)
        win.resize(640, 480)
        win.show()
        qtbot.waitExposed(win)
        try:
            _open_paused(qtbot, win, h264_clip, at=0.2)
            images = []
            for number, at in enumerate((1.0, 2.2, 0.4, 1.6)):
                player.seek(at)
                qtbot.waitUntil(lambda at=at: abs(player.position - at) < 0.01, timeout=TIMEOUT_MS)
                qtbot.wait(200)
                path = tmp_path / f"{hwdec}-{number}.png"
                images.append(_save(qtbot, player, path, ScreenshotKind.FRAME))
            assert player._mpv.cscale == "bilinear"
            decoder = player._mpv.hwdec_current
            return images if hwdec == "no" or decoder not in (None, "", "no") else []
        finally:
            win.close()

    hardware = shots("auto-safe")
    if not hardware:
        pytest.skip("no hardware decoder available")
    software = shots("no")
    for number, (first, second) in enumerate(zip(hardware, software, strict=True)):
        assert _max_difference(first, second) <= 2, number


def test_audio_meter_and_media_information(
    qtbot, c_numeric_locale, tmp_path: Path, left_tone_clip: Path, no_audio_clip: Path
) -> None:
    from tarkka.features.audio_meter import AudioMeterFeature
    from tarkka.features.media_info import MediaInfoFeature

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    meter_feature, info_feature = AudioMeterFeature(), MediaInfoFeature()
    window = MainWindow(
        MpvPlayer(audio_output="null"), settings=settings, features=[meter_feature, info_feature]
    )
    qtbot.addWidget(window)
    window.resize(640, 480)
    window.show()
    qtbot.waitExposed(window)
    player = window._player
    meter = meter_feature.meter
    message = window.video_area.message_label

    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(left_tone_clip)
    player.set_muted(True)
    player.play()
    # Two channels: the tone on the left, silence on the right, although muted.
    qtbot.waitUntil(lambda: len(meter.channels) == 2, timeout=TIMEOUT_MS)
    qtbot.waitUntil(lambda: meter.channels[0].rms_db > -12, timeout=TIMEOUT_MS)
    assert meter.channels[1].rms_db == -60.0
    info_feature.show()
    qtbot.waitUntil(lambda: "320 × 240" in info_feature.dialog.text(), timeout=TIMEOUT_MS)

    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS):
        window.open_path(no_audio_clip)
    qtbot.waitUntil(lambda: meter.status == "no audio", timeout=TIMEOUT_MS)
    assert message.isVisible() and message.text() == "No audio track"
    assert "No audio track" in info_feature.dialog.text()
    window.close()
