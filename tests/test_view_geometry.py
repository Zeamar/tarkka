# SPDX-License-Identifier: GPL-3.0-or-later
"""Zoom and pan arithmetic (tarkka.core.view)."""

from __future__ import annotations

import pytest

from tarkka.core.view import FIT, MAX_SCALE, VideoView, ViewGeometry, zoom_steps

# A 1280x720 video in a 640x480 view: fitted at scale 0.5 (640x360, letterboxed).
GEOMETRY = ViewGeometry(1280, 720, 640, 480)


def test_fit_and_limits() -> None:
    assert GEOMETRY.fit_scale == 0.5
    assert GEOMETRY.min_scale == 0.5
    assert GEOMETRY.max_scale == MAX_SCALE
    assert GEOMETRY.displayed_size(FIT) == (640, 360)
    assert not GEOMETRY.is_cropped(FIT)


def test_small_video_may_zoom_out_to_one_to_one() -> None:
    small = ViewGeometry(320, 240, 1280, 960)  # fitted at 4x
    assert small.fit_scale == 4.0
    assert small.min_scale == 1.0
    assert small.clamp(VideoView(0.25)) == VideoView(1.0)


def test_clamp_turns_fit_scale_into_fit() -> None:
    assert GEOMETRY.clamp(VideoView(0.5, 0.2, 0.9)) == FIT
    assert GEOMETRY.clamp(VideoView(0.1)) == FIT  # below the minimum
    assert GEOMETRY.clamp(VideoView(1000.0)).scale == MAX_SCALE


def test_clamp_keeps_the_picture_covering_the_view() -> None:
    # At 1:1 the picture is 1280x720 in 640x480: half the width, two thirds
    # of the height are visible.
    view = GEOMETRY.clamp(VideoView(1.0, 0.0, 1.0))
    assert view.center_x == pytest.approx(0.25)
    assert view.center_y == pytest.approx(1 - 240 / 720)
    x, y, w, h = GEOMETRY.visible_region(view)
    assert (x, w) == (pytest.approx(0.0), pytest.approx(0.5))
    assert (y + h) == pytest.approx(1.0)


def test_axis_smaller_than_the_view_is_centred() -> None:
    # Scale 0.6: 768x432 in 640x480, wider than the view but not as tall.
    view = GEOMETRY.clamp(VideoView(0.6, 0.9, 0.1))
    assert view.center_y == 0.5
    assert view.center_x == pytest.approx(1 - 640 / 768 / 2)


def test_zoom_keeps_the_point_under_the_cursor() -> None:
    view = GEOMETRY.with_scale(VideoView(2.0), 2.0)  # centred 2:1
    anchor = (100.0, 300.0)
    before = GEOMETRY.frame_point(view, anchor)
    zoomed = GEOMETRY.zoom(view, 1.5, anchor)
    assert zoomed.scale == 3.0
    assert GEOMETRY.frame_point(zoomed, anchor) == pytest.approx(before)


def test_zoom_from_fit_towards_a_point() -> None:
    anchor = (480.0, 240.0)  # right half of the view, vertical centre
    zoomed = GEOMETRY.zoom(FIT, 4.0, anchor)
    assert zoomed.scale == 2.0
    assert GEOMETRY.frame_point(zoomed, anchor) == pytest.approx((0.75, 0.5))


def test_zooming_out_in_steps_returns_exactly_to_fit_and_one_to_one() -> None:
    view = FIT
    for _ in range(5):
        view = GEOMETRY.zoom(view, zoom_steps(1), (10.0, 10.0))
    for _ in range(5):
        view = GEOMETRY.zoom(view, zoom_steps(-1), (10.0, 10.0))
    assert view == FIT
    one = GEOMETRY.with_scale(FIT, 1.0)
    stepped = GEOMETRY.zoom(GEOMETRY.zoom(one, zoom_steps(3)), zoom_steps(-3))
    assert stepped.scale == 1.0


def test_pan_moves_the_picture_with_the_drag() -> None:
    view = GEOMETRY.with_scale(FIT, 2.0)  # 2560x1440
    moved = GEOMETRY.pan(view, 256.0, -144.0)  # drag right and up
    assert moved.center_x == pytest.approx(0.5 - 0.1)
    assert moved.center_y == pytest.approx(0.5 + 0.1)
    assert GEOMETRY.pan(FIT, 50.0, 50.0) == FIT


def test_pan_stops_at_the_edge() -> None:
    view = GEOMETRY.with_scale(FIT, 2.0)
    moved = GEOMETRY.pan(view, 10_000.0, 0.0)
    x, _y, _w, _h = GEOMETRY.visible_region(moved)
    assert x == pytest.approx(0.0)


def test_mapping_round_trip() -> None:
    view = GEOMETRY.clamp(VideoView(3.0, 0.3, 0.6))
    point = (123.0, 456.0)
    assert GEOMETRY.view_point(view, GEOMETRY.frame_point(view, point)) == pytest.approx(point)
    # Fitted, the frame's corners are at the letterboxed picture's corners.
    assert GEOMETRY.view_point(FIT, (0.0, 0.0)) == pytest.approx((0.0, 60.0))
    assert GEOMETRY.view_point(FIT, (1.0, 1.0)) == pytest.approx((640.0, 420.0))


def test_centered_on() -> None:
    view = GEOMETRY.with_scale(FIT, 4.0)
    assert GEOMETRY.centered_on(view, 0.4, 0.6) == VideoView(4.0, 0.4, 0.6)
    assert GEOMETRY.centered_on(FIT, 0.4, 0.6) == FIT


def test_invalid_sizes_give_fit() -> None:
    empty = ViewGeometry(0, 0, 640, 480)
    assert empty.clamp(VideoView(2.0)) == FIT
    assert empty.zoom(FIT, 2.0) == FIT
    assert empty.pan(VideoView(2.0), 5, 5) == FIT


def test_zoom_steps() -> None:
    assert zoom_steps(4) == pytest.approx(2.0)
    assert zoom_steps(-4) == pytest.approx(0.5)
    assert zoom_steps(0.5) == pytest.approx(2 ** (1 / 8))
