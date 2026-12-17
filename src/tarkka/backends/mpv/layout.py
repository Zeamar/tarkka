# SPDX-License-Identifier: GPL-3.0-or-later
"""How mpv draws a view so that a zoomed picture keeps its exact scale.

mpv lays a zoomed picture out with whole numbers (``video/out/aspect.c`` in
mpv 0.37): it truncates the magnified size, places the picture with
``video-pan``, and where the picture sticks out of the render target it
crops the source to whole video pixels and stretches that crop over the
target. Unless both edges of the target fall on video pixel edges, the
stretch changes the scale: 4:1 in a 431 pixel high view became 3.99:1, so
sharp blocks were three or four pixels high and edges were blurred.

The layout here avoids that (docs/decisions/0020). The picture's position
is rounded to whole output pixels, and when it is cropped, mpv draws into a
render target slightly larger than the view whose edges lie on video pixel
edges. The view shows the part of that target it covers, pixel for pixel.
Without cropping, mpv's own layout is exact and it draws into the view.

mpv lays text subtitles out for the whole target. ``sub-scale`` and
``sub-pos`` give them the size and height they have in the view, and the
target is centred horizontally on the view to within a quarter block. mpv
sizes them by the height the video has when fitted into the target, whatever
the zoom, so a target only taller than the view leaves a wide video's
subtitles as they are.

Pure arithmetic, without Qt; the video widget draws the target.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from tarkka.core.view import VideoView

#: Added to ``video-zoom`` when the video or view size is not known yet
#: (see :func:`render_layout`). mpv multiplies the video size by 2**zoom in
#: single precision and truncates, so an exact scale could come out one pixel
#: short without it.
ZOOM_EPSILON = 1e-5

#: Largest number of output pixels that show a whole number of video pixels
#: for which the render target is aligned to video pixels. Integer scales up
#: to 32:1 need at most 32 (one video pixel); 1.5:1 needs 3 (two video
#: pixels). Scales such as 2**0.25 have no small block; their picture cannot
#: be cut at whole video pixels anyway and is drawn as mpv lays it out.
MAX_BLOCK = 64

#: Gap between bottom subtitles and the bottom edge, as a fraction of the
#: height: mpv's ``sub-margin-y`` (22, in units of a 720 pixel high window).
#: ``sub-pos`` moves them by a percentage of their distance from the top.
SUBTITLE_MARGIN = 22 / 720


@dataclass(frozen=True)
class RenderTarget:
    """The rectangle mpv draws into, in output pixels relative to the view.

    It covers the whole view: ``x`` and ``y`` are zero or negative, and the
    far edges are at or beyond the view's edges.
    """

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class RenderLayout:
    """The mpv options and render target for one view."""

    unscaled: bool = False
    zoom: float = 0.0
    pan_x: float = 0.0
    pan_y: float = 0.0
    #: Where mpv draws; ``None``: straight into the view.
    target: RenderTarget | None = None
    #: mpv's ``sub-scale`` and ``sub-pos``, which put text subtitles drawn
    #: in a larger target where they are in the view.
    subtitle_scale: float = 1.0
    subtitle_position: float = 100.0


#: mpv's own fit, exact to the pixel, drawn into the view.
FIT_LAYOUT = RenderLayout()


@dataclass(frozen=True)
class _Axis:
    start: int
    size: int
    pan: float


def render_layout(
    view: VideoView,
    video_size: tuple[int, int] | None,
    output_size: tuple[int, int] | None,
) -> RenderLayout:
    """Lay out ``view`` for a video of ``video_size`` in a view of ``output_size``.

    Sizes are in pixels: the video's display size and the view's size in
    output pixels. The magnified picture's top-left corner is put at
    ``output / 2 - centre * size`` (as in :class:`tarkka.core.view.ViewGeometry`),
    rounded to a whole output pixel.
    """
    if view.scale is None:
        return FIT_LAYOUT
    if video_size is None or output_size is None or min(*video_size, *output_size) <= 0:
        # mpv centres the picture itself, close to but not exactly as below.
        return RenderLayout(
            True, math.log2(view.scale) + ZOOM_EPSILON, 0.5 - view.center_x, 0.5 - view.center_y
        )
    video_width, video_height = video_size
    output_width, output_height = output_size
    # mpv truncates the magnified size, computed in single precision. Half a
    # pixel more on the longer side (less on the other) gives every exact size
    # with a wide margin for rounding errors.
    factor = view.scale + 0.5 / max(video_width, video_height)
    x = _layout_axis(video_width, output_width, factor, view.center_x, centred=True)
    y = _layout_axis(video_height, output_height, factor, view.center_y, centred=False)
    zoom = math.log2(factor)
    if (x.start, y.start, x.size, y.size) == (0, 0, output_width, output_height):
        return RenderLayout(True, zoom, x.pan, y.pan)
    # Text subtitles sit at the target's bottom and are sized by the video
    # fitted into it.
    below = y.start + y.size - output_height
    scale = _fitted_height(video_size, output_size) / _fitted_height(video_size, (x.size, y.size))
    return RenderLayout(
        True,
        zoom,
        x.pan,
        y.pan,
        RenderTarget(x.start, y.start, x.size, y.size),
        subtitle_scale=scale,
        subtitle_position=100 - 100 * below / (y.size * (1 - SUBTITLE_MARGIN)),
    )


def _fitted_height(video_size: tuple[int, int], area: tuple[int, int]) -> float:
    """The height of the video fitted into an area, keeping its aspect ratio."""
    video_width, video_height = video_size
    width, height = area
    return min(height, width * video_height / video_width)


def _layout_axis(video: int, output: int, factor: float, center: float, *, centred: bool) -> _Axis:
    """The render target along one axis and the ``video-pan`` that places the picture.

    ``centred`` keeps the target's centre within a quarter block of the
    view's centre (text subtitles are centred in the target).
    """
    # The magnified size as mpv computes it (at least one pixel).
    displayed = max(1, math.floor(video * factor))
    # The picture's first output pixel, so that video pixel edges fall on
    # output pixel edges.
    origin = math.floor(output / 2 - center * displayed + 0.5)
    # The fewest output pixels that show a whole number of video pixels.
    block = displayed // math.gcd(displayed, video)
    cropped = origin < 0 or origin + displayed > output
    if not cropped or block > MAX_BLOCK:
        start, size = 0, output
    else:
        # mpv crops exactly when the target's edges are whole blocks away
        # from the picture's edges: start in (-block, 0], end at or beyond
        # the view's end, or at the view's end when the picture ends inside.
        start = -(-origin % block)
        if origin + displayed <= output:
            end = output
        else:
            end = start + block * -(-(output - start) // block)
        size = end - start
        if centred:
            # A block more at the start moves the centre half a block back,
            # a block more at the end half a block on.
            blocks = round((2 * start + size - output) / block)
            if blocks > 0:
                start -= blocks * block
            size += abs(blocks) * block
    # mpv puts the picture at int((size - displayed) / 2 + pan * displayed),
    # truncated towards zero; aim at the middle of the wanted pixel.
    first = origin - start
    aim = first + 0.5 if first > 0 else first - 0.5
    pan = (aim - (size - displayed) / 2) / displayed
    return _Axis(start, size, pan)
