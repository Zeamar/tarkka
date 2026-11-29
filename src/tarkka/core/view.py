# SPDX-License-Identifier: GPL-3.0-or-later
"""Zoom and pan of the video picture, independent of the engine and the UI.

Two coordinate systems are used:

- *Frame* coordinates are fractions of the video frame: (0, 0) is its top-left
  corner, (1, 1) its bottom-right corner.
- *View* coordinates are output pixels of the area the video is drawn in, with
  (0, 0) at the top-left. Output pixels are physical screen pixels; Qt's
  logical pixels must be multiplied by the device pixel ratio first.

A :class:`VideoView` says what the engine should show: either the whole frame
fitted into the view, or the frame magnified by an exact factor around a
chosen point. :class:`ViewGeometry` does the arithmetic for one combination of
video size and view size: zooming towards a point, panning, keeping the
picture inside the view, and working out which part of the frame is visible.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

#: Largest magnification: output pixels per video pixel.
MAX_SCALE = 32.0

#: Two scales closer than this (as a fraction) are treated as equal, so that
#: zooming back and forth in fixed steps lands exactly on "fit" and "1:1".
SCALE_TOLERANCE = 1e-6


@dataclass(frozen=True)
class VideoView:
    """What part of the frame the engine shows, and how large.

    ``scale`` is the number of output pixels per video pixel, or ``None`` to
    fit the whole frame into the view (keeping the aspect ratio). ``center_x``
    and ``center_y`` are the frame point shown at the centre of the view; they
    are ignored while the frame fits.
    """

    scale: float | None = None
    center_x: float = 0.5
    center_y: float = 0.5

    @property
    def fits(self) -> bool:
        return self.scale is None


#: The whole frame, fitted into the view.
FIT = VideoView()


def _same_scale(a: float, b: float) -> bool:
    return abs(a - b) <= SCALE_TOLERANCE * max(abs(a), abs(b))


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class ViewGeometry:
    """Zoom and pan arithmetic for a video of one size in a view of one size.

    ``video_width`` and ``video_height`` are the video's display size in
    pixels (after aspect ratio correction and rotation); ``view_width`` and
    ``view_height`` are the view's size in output pixels.
    """

    video_width: float
    video_height: float
    view_width: float
    view_height: float

    @property
    def valid(self) -> bool:
        return min(self.video_width, self.video_height, self.view_width, self.view_height) > 0

    # -- scales ----------------------------------------------------------------

    @property
    def fit_scale(self) -> float:
        """Scale at which the whole frame just fits into the view."""
        if not self.valid:
            return 1.0
        return min(self.view_width / self.video_width, self.view_height / self.video_height)

    @property
    def min_scale(self) -> float:
        """Smallest allowed scale: fitted, or 1:1 when the video is smaller than the view."""
        return min(self.fit_scale, 1.0)

    @property
    def max_scale(self) -> float:
        return max(MAX_SCALE, self.fit_scale)

    def scale_of(self, view: VideoView) -> float:
        """The scale a view is actually shown at."""
        return self.fit_scale if view.scale is None else view.scale

    def displayed_size(self, view: VideoView) -> tuple[float, float]:
        """Size of the whole (magnified) frame in output pixels."""
        scale = self.scale_of(view)
        return self.video_width * scale, self.video_height * scale

    # -- changing the view -------------------------------------------------------

    def clamp(self, view: VideoView) -> VideoView:
        """The nearest valid view.

        The scale is kept between :attr:`min_scale` and :attr:`max_scale`; a
        scale equal to the fit scale becomes :data:`FIT`. Along each axis, a
        picture larger than the view may not leave an empty edge, and a
        picture smaller than the view is centred.
        """
        if view.scale is None or not self.valid:
            return FIT
        scale = _clamp(view.scale, self.min_scale, self.max_scale)
        if _same_scale(scale, self.fit_scale):
            return FIT
        if _same_scale(scale, 1.0):
            scale = 1.0
        return VideoView(
            scale,
            self._clamp_center(view.center_x, self.view_width, self.video_width * scale),
            self._clamp_center(view.center_y, self.view_height, self.video_height * scale),
        )

    @staticmethod
    def _clamp_center(center: float, view_size: float, displayed: float) -> float:
        if displayed <= view_size:
            return 0.5
        half = view_size / displayed / 2
        return _clamp(center, half, 1.0 - half)

    def with_scale(
        self, view: VideoView, scale: float | None, anchor: tuple[float, float] | None = None
    ) -> VideoView:
        """Change the scale, keeping the frame point under ``anchor`` in place.

        ``anchor`` is a view point (output pixels), by default the view's
        centre. ``scale=None`` fits the whole frame.
        """
        if scale is None or not self.valid:
            return FIT
        scale = _clamp(scale, self.min_scale, self.max_scale)
        if anchor is None:
            anchor = (self.view_width / 2, self.view_height / 2)
        frame_x, frame_y = self.frame_point(view, anchor)
        center_x = frame_x - (anchor[0] - self.view_width / 2) / (self.video_width * scale)
        center_y = frame_y - (anchor[1] - self.view_height / 2) / (self.video_height * scale)
        return self.clamp(VideoView(scale, center_x, center_y))

    def zoom(
        self, view: VideoView, factor: float, anchor: tuple[float, float] | None = None
    ) -> VideoView:
        """Multiply the scale by ``factor`` (above 1 zooms in) towards ``anchor``."""
        return self.with_scale(view, self.scale_of(view) * factor, anchor)

    def pan(self, view: VideoView, dx: float, dy: float) -> VideoView:
        """Move the picture by (dx, dy) output pixels, as when dragging it."""
        if view.scale is None or not self.valid:
            return FIT
        width, height = self.displayed_size(view)
        return self.clamp(
            replace(view, center_x=view.center_x - dx / width, center_y=view.center_y - dy / height)
        )

    def centered_on(self, view: VideoView, frame_x: float, frame_y: float) -> VideoView:
        """Show the frame point (frame_x, frame_y) at the centre, keeping the scale."""
        if view.scale is None:
            return FIT
        return self.clamp(replace(view, center_x=frame_x, center_y=frame_y))

    # -- mapping -------------------------------------------------------------------

    def _center(self, view: VideoView) -> tuple[float, float]:
        return (0.5, 0.5) if view.scale is None else (view.center_x, view.center_y)

    def frame_point(self, view: VideoView, point: tuple[float, float]) -> tuple[float, float]:
        """Frame coordinates of a view point (may lie outside 0..1)."""
        width, height = self.displayed_size(view)
        center_x, center_y = self._center(view)
        return (
            center_x + (point[0] - self.view_width / 2) / width,
            center_y + (point[1] - self.view_height / 2) / height,
        )

    def view_point(self, view: VideoView, frame: tuple[float, float]) -> tuple[float, float]:
        """View coordinates (output pixels) of a frame point."""
        width, height = self.displayed_size(view)
        center_x, center_y = self._center(view)
        return (
            self.view_width / 2 + (frame[0] - center_x) * width,
            self.view_height / 2 + (frame[1] - center_y) * height,
        )

    def visible_region(self, view: VideoView) -> tuple[float, float, float, float]:
        """The part of the frame inside the view: (x, y, width, height) in frame coordinates."""
        left, top = self.frame_point(view, (0.0, 0.0))
        right, bottom = self.frame_point(view, (self.view_width, self.view_height))
        left, right = max(0.0, left), min(1.0, right)
        top, bottom = max(0.0, top), min(1.0, bottom)
        return left, top, max(0.0, right - left), max(0.0, bottom - top)

    def is_cropped(self, view: VideoView) -> bool:
        """True when part of the frame lies outside the view."""
        width, height = self.displayed_size(view)
        tolerance = 0.5  # pixels: rounding must not count as cropping
        return width > self.view_width + tolerance or height > self.view_height + tolerance


def zoom_steps(steps: float, steps_per_doubling: int = 4) -> float:
    """Zoom factor for a number of wheel steps (negative zooms out)."""
    return math.pow(2.0, steps / steps_per_doubling)
