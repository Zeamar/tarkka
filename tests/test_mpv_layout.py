# SPDX-License-Identifier: GPL-3.0-or-later
"""Layout of zoomed views for mpv (tarkka.backends.mpv.layout), checked against mpv's arithmetic.

Only arithmetic, but importing the mpv backend package loads libmpv.
"""

from __future__ import annotations

import math
import random
import struct

import pytest

pytestmark = pytest.mark.integration

pytest.importorskip("mpv")

from tarkka.backends.mpv.layout import (  # noqa: E402
    FIT_LAYOUT,
    MAX_BLOCK,
    ZOOM_EPSILON,
    RenderTarget,
    render_layout,
)
from tarkka.core.view import FIT, VideoView, ViewGeometry  # noqa: E402


def _f32(value: float) -> float:
    """Round to single precision, as mpv's float options and arithmetic do."""
    return struct.unpack("f", struct.pack("f", value))[0]


def mpv_axis(video: int, target: int, zoom: float, pan: float) -> tuple[int, int, int, int, int]:
    """mpv 0.37's layout along one axis with video-unscaled (src_dst_split_scaling in aspect.c).

    Returns the magnified size and the source range drawn onto the target
    range: (displayed, src_start, src_end, dst_start, dst_end).
    """
    displayed = max(1, int(_f32(video * _f32(2.0 ** _f32(zoom)))))
    dst_start = int(_f32(_f32((target - displayed) * 0.5) + _f32(_f32(pan) * displayed)))
    dst_end = dst_start + displayed
    src_start, src_end = 0, video
    src_size, dst_size = src_end - src_start, dst_end - dst_start
    if dst_start < 0:
        src_start += -dst_start * src_size // dst_size
        dst_start = 0
    if dst_end > target:
        src_end -= (dst_end - target) * src_size // dst_size
        dst_end = target
    return displayed, src_start, src_end, dst_start, dst_end


def check_axis(video: int, output: int, scale: float, center: float, layout, axis: int) -> None:
    """mpv draws the axis at exactly ``scale``, with the picture where the view puts it."""
    target = layout.target or RenderTarget(0, 0, *(output, output))
    start, size = (target.x, target.width) if axis == 0 else (target.y, target.height)
    pan = layout.pan_x if axis == 0 else layout.pan_y
    assert start <= 0
    assert start + size >= output
    displayed, src_start, src_end, dst_start, dst_end = mpv_axis(video, size, layout.zoom, pan)
    assert displayed == round(video * scale)
    # The source range fills the destination range at exactly the scale...
    assert (dst_end - dst_start) * video == (src_end - src_start) * displayed
    # ...and the picture's corner is the view's, rounded to a whole pixel.
    origin = math.floor(output / 2 - center * displayed + 0.5)
    assert (start + dst_start) * video == origin * video + src_start * displayed


def test_fit_is_mpvs_own_fit() -> None:
    assert render_layout(FIT, (320, 240), (640, 431)) == FIT_LAYOUT
    assert FIT_LAYOUT.target is None
    assert not FIT_LAYOUT.unscaled


def test_without_sizes_mpv_places_the_picture() -> None:
    layout = render_layout(VideoView(4.0, 0.25, 0.75), None, None)
    assert layout.unscaled
    assert layout.zoom == pytest.approx(2.0 + ZOOM_EPSILON)
    assert (layout.pan_x, layout.pan_y) == (pytest.approx(0.25), pytest.approx(-0.25))
    assert layout.target is None


def test_four_to_one_in_a_view_of_431_rows() -> None:
    # mpv alone drew 108 source rows over 431 output rows (scale 3.99).
    video, output = (320, 240), (640, 431)
    layout = render_layout(VideoView(4.0), video, output)
    # The width is 160 source pixels exactly; the height needs a larger target.
    assert layout.target is not None
    assert (layout.target.x, layout.target.width) == (0, 640)
    assert layout.target.y <= 0 < layout.target.y + 4
    assert layout.target.height % 4 == 0
    for axis in (0, 1):
        check_axis(video[axis], output[axis], 4.0, 0.5, layout, axis)


def test_one_to_one_and_uncropped_views_are_drawn_into_the_view() -> None:
    assert render_layout(VideoView(1.0, 0.3, 0.6), (1920, 1080), (1001, 777)).target is None
    # 2:1 of 320x240 is 640x480, inside a 700x500 view.
    assert render_layout(VideoView(2.0), (320, 240), (700, 500)).target is None


VIDEOS = [(320, 240), (1920, 1080), (3840, 2160), (7680, 4320), (720, 576), (853, 480)]
SCALES = [1, 2, 3, 4, 5, 7, 8, 12, 16, 31, 32, 0.5, 0.25, 1.5, 2.5]


@pytest.mark.parametrize("video", VIDEOS)
def test_exact_scales_are_exact_for_any_view(video: tuple[int, int]) -> None:
    rng = random.Random(sum(video))
    checked = 0
    for scale in SCALES:
        if any(abs(size * scale - round(size * scale)) > 1e-9 for size in video):
            continue  # no whole number of output pixels (853 at 1.5:1)
        for _ in range(30):
            output = (rng.randint(160, 2600), rng.randint(90, 1500))
            geometry = ViewGeometry(*video, *output)
            view = geometry.clamp(VideoView(float(scale), rng.random(), rng.random()))
            if view.scale != scale:
                continue  # below the smallest scale for this view
            layout = render_layout(view, video, output)
            check_axis(video[0], output[0], scale, view.center_x, layout, 0)
            check_axis(video[1], output[1], scale, view.center_y, layout, 1)
            checked += 1
    assert checked > 100


def test_scales_without_a_small_block_are_drawn_into_the_view() -> None:
    # 2**0.25 of 1920 pixels: 2283 output pixels for 1920 video pixels have
    # no common block of at most MAX_BLOCK pixels.
    scale = 2**0.25
    assert 2283 // math.gcd(2283, 1920) > MAX_BLOCK
    view = ViewGeometry(1920, 1080, 1280, 720).clamp(VideoView(scale, 0.4, 0.6))
    layout = render_layout(view, (1920, 1080), (1280, 720))
    assert layout.target is None
    # The picture is still placed as the view says, to within a pixel.
    displayed, _src0, _src1, dst_start, _dst1 = mpv_axis(1920, 1280, layout.zoom, layout.pan_x)
    assert displayed == 2283
    assert abs(dst_start - (640 - view.center_x * displayed)) <= 1 or dst_start == 0


def test_subtitles_are_scaled_by_the_video_fitted_into_the_target() -> None:
    """mpv sizes text subtitles by the video fitted into the target (ADR 0020, follow-up)."""
    # A view taller than the video's shape: the fitted video is as wide as the
    # target, so a target that is only taller leaves the subtitles alone.
    video, output = (1280, 720), (1000, 708)
    targets, scales = set(), set()
    for rows in range(40):
        layout = render_layout(VideoView(16.0, 0.5, 0.4 + rows / (16 * 720)), video, output)
        assert layout.target is not None
        targets.add((layout.target.width, layout.target.height))
        scales.add(layout.subtitle_scale)
    assert len(targets) > 1
    assert scales == {562.5 / 576}  # fitted heights in the view and in the 1024 wide target
    # A view wider than the video's shape: the fitted video is as high as the target.
    video, output = (320, 240), (640, 424)
    layout = render_layout(VideoView(16.0, 0.31, 0.62), video, output)
    assert layout.target is not None
    assert layout.subtitle_scale == pytest.approx(424 / layout.target.height)
