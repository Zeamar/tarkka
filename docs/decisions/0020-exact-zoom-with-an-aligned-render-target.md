# 0020. Exact zoom with a render target aligned to video pixels

- Status: accepted
- Date: 2026-11-30

## Context

An explicit scale maps to `video-unscaled=yes`, `video-zoom` and
`video-pan-x/y` ([ADR 0011](0011-zoom-and-pan-through-the-player.md)).
When the magnified picture is larger than the render target, mpv 0.37
(`video/out/aspect.c`) truncates its position to whole pixels, crops the
source to whole video pixels (truncating again) and stretches that crop
over the whole target. The scale is only exact when both edges of the
target fall on video pixel edges, that is when the view's size happens to
be a whole number of video pixels at that scale.

Measured with the 320×240 one-pixel checkerboard of the tests at sharp
4:1: in a 640×431 view mpv logged `Video display: (80, 66) 160x108 ->
(0, 0) 640x431`, a vertical scale of 3.99; in 640×428 it was 3.96. Blocks
were three or four pixels high, and where a sample fell on a texel edge
mpv's `nearest` (a box kernel of radius 0.5, drawn through its weight
table) averaged two video pixels into grey rows. 3:1 was wrong at every
size tried, since 640 is not a multiple of 3. At 32:1 a 431 pixel high
view showed 14 or 15 video rows stretched, a scale of 29 to 31. A CI runner
(Xvfb, 640×431 view) failed the zoom test; the dev machine (640×428)
passed only because the test looked at the centre, where the rows happened
to be even.

mpv's rectangles are whole numbers and no option takes a fractional crop,
so a target of the view's own size cannot be exact in general. Other
options do not help: `video-margin-ratio-*` only shrinks the video area
inside the target (the partly visible video pixels at the edges would be
black), and `video-crop` crops the source before the same layout.

## Decision

- **The backend lays the view out for the widget's size**
  (`tarkka.backends.mpv.layout.render_layout`, pure arithmetic). The
  picture's top-left corner is where `ViewGeometry` puts it (view centre
  minus centre × magnified size), rounded to a whole output pixel, so video
  pixel edges fall on output pixel edges. `video-pan` is computed so that
  mpv's truncation lands on exactly that pixel (aimed at its middle).
  `video-zoom` is `log2(scale + 0.5 / longer side)`: mpv's truncated size
  is then the exact size with half a pixel to spare for single-precision
  rounding. This replaces the constant 1e-5 of ADR 0011, which made 32:1 of
  an 8K video one pixel too large.
- **A cropped picture is drawn into a target aligned to video pixels.**
  Along each axis the *block* is the fewest output pixels that show a whole
  number of video pixels (4 at 4:1, 3 at 1.5:1). Where the picture is
  cropped, mpv draws into a target that starts less than one block before
  the view and ends less than one block after it, its edges whole blocks
  away from the picture's edges; mpv's crop is then exact. `MpvVideoWidget`
  renders into an offscreen framebuffer object of that size and copies the
  part the view covers into its own framebuffer with `glBlitFramebuffer`
  (nearest, one to one). Without cropping (fit, 1:1, or a picture inside
  the view) mpv draws straight into the widget, as before.
- **Scales without a small block** (no block of at most 64 pixels, such as
  most `2**0.25` wheel steps) cannot be cut at whole video pixels; they are
  drawn straight into the view as mpv lays them out. Their blocks are
  uneven in any case.
- **Text subtitles** are laid out by mpv for the whole target. `sub-scale`
  is set to the view's height over the target's (corrected in the
  follow-up of 2026-12-17: the height of the video fitted into each), and
  `sub-pos` lifts them
  by the target's rows below the view (`sub-pos` moves them by a percentage
  of their distance from the top; mpv's default `sub-margin-y` puts them
  22/720 of the height above the bottom). Horizontally the target is
  centred on the view to within a quarter block: one more block before the
  view moves its centre half a block back, one more after it half a block
  on.
- **When the layout is made:** whenever the view or the video size
  changes, and when the widget is about to be drawn at a new size
  (`MpvVideoWidget.output_size_changed`, emitted from `paintGL` and
  connected directly, so the same drawing uses the new layout).

## Consequences

- Sharp 2:1, 3:1 and 4:1 are exact at every view size. Checked with
  `grabFramebuffer()` against the expected checkerboard on every pixel at
  heights 428–436 and widths 637–645, centred and panned (corners
  included), 1:1 to 8:1, with the NVIDIA driver (130 drawings) and with
  Mesa's llvmpipe, the CI runner's renderer (24 drawings): no wrong pixel.
  Before, 3:1 was wrong at every size and 4:1 at most.
  `tests/test_mpv_layout.py` checks the layout against an emulation of
  mpv's arithmetic (single precision and truncation included) for videos
  from 320×240 to 8K, scales 1/4 to 32 and random view sizes and pans.
  `test_zoom_renders_exact_pixels` compares every pixel at four view sizes,
  including the CI runner's 640×431.
- The widget's output size is its framebuffer's size as Qt computes it
  (`QSize` times the device pixel ratio, rounded with `qRound`). Python's
  `round()` rounds halves to even and was one pixel short at sizes such as
  643 × 1.5, which left a row or column undrawn; with that fixed, 2:1 to 4:1
  were exact at a scale factor of 1.5 as well.
- The scale is exact in smooth mode too, and the picture is where
  `ViewGeometry` says to within half an output pixel, so the overview inset
  and pointer positions match what is shown. `ViewGeometry` and
  `VideoView` are unchanged.
- The view screenshot is still the widget's own framebuffer, exactly what
  is shown ([ADR 0014](0014-screenshots-through-the-render-api.md)); the
  frame screenshot draws a fitted view and is not affected.
- Cost while a zoomed picture is cropped: one framebuffer object at most
  about three blocks larger than the view along each axis, and one blit
  per frame.
- Text subtitles keep their size and bottom line to within a pixel at
  4:1, 16:1 and 32:1 (measured). Horizontally they can be off centre by up
  to a quarter block (1 pixel at 4:1, 4 at 16:1, 8 at 32:1) and move by
  that much while panning. mpv applies `sub-scale` to styled ASS
  subtitles only when their style is overridden, so those can be drawn up
  to about two blocks per view height larger while zoomed in.
- mpv applies changed zoom and pan options from its own thread; a drawing
  right after a change uses them at once only when the target's size
  changes too. A resize that moves the picture by whole blocks within a
  target of the same size can show one frame at the old position before
  mpv asks for a redraw. Changes of the view itself are drawn after the
  event loop has run, as before.
- The layout follows mpv 0.37's `aspect.c` (truncation, `video-align` 0,
  `video-scale` 1). A newer mpv that changes that arithmetic needs
  `render_layout` checked again: `test_mpv_layout.py` documents the
  arithmetic it relies on, and `test_zoom_renders_exact_pixels` checks the
  real drawing.

## Follow-up 2026-12-17: subtitles sized by the fitted video

Dragging a zoomed view up or down made text subtitles grow and shrink a
little at the exact scales. The cause was `sub-scale`. mpv does not size
text subtitles by the render target's height, as assumed above, but by the
height of the video fitted into the target, whatever the zoom. A wide video
in a view taller than its shape fits the target's width, so a target that
is only taller leaves the subtitles as they are. Scaling them by the view's
height over the target's then changed their size each time the target
gained or lost a block of rows while panning: by about 2 % at 16:1 and 4 %
at 32:1 for a 1280x720 video in a 1000x708 view. The earlier measurements
used a 4:3 video in a view wider than that, where the fitted height is the
target's height and the old scale was right.

`sub-scale` is now the height of the video fitted into the view over its
height fitted into the target (`render_layout`). With a 1280x720 video, in
a 1000x708 view and in a 1500x508 one, text subtitles kept their width to
the pixel at 2:1, 3:1, 4:1, 8:1, 16:1 and 32:1 while panning across and up
and down, and their height and bottom line to within a pixel, with libmpv
0.37 and 0.42 (measured). `test_subtitles_keep_their_size_while_a_tall_view_pans`
checks the drawing in a view taller than the video's shape; without the
change it found the subtitles 4 % narrower.

The horizontal offset of up to a quarter block remains (Consequences
above): the target can be centred on the view only to within a quarter
block, and panning across moves the subtitles by that much.
