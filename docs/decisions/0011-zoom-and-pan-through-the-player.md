# 0011. Zoom and pan through the Player interface

- Status: accepted
- Date: 2026-11-29

## Context

Phase 3 zooms into any point of the frame (P3.1), shows 1:1 exactly
(P3.5) and switches between smooth and sharp scaling (P3.3). mpv does the
scaling from the original video pixels; the UI and features must not import
`mpv`. mpv 0.37 offers `video-zoom` (a power of two on top of the fitted
size), `video-pan-x/y` (the picture's centre moved by fractions of its
magnified size) and `video-unscaled` (one video pixel per output pixel).

## Decision

- **Engine-neutral view.** `tarkka.core.view.VideoView` is either "fit"
  (`scale=None`) or an exact scale in output pixels per video pixel, plus
  the frame point at the centre of the view. `Player.set_video_view()`
  applies it; `Player.video_size` reports the size at 1:1.
- **Arithmetic in `core`.** `ViewGeometry` (pure Python) zooms towards a
  point, pans, clamps and computes the visible region. The scale stays
  between min(fit, 1:1) and 32:1. Along each axis a picture larger than the
  view may not leave an empty edge; a smaller one is centred. A scale equal
  to the fit scale becomes "fit".
- **mpv mapping.** Fit uses mpv's own fit (`video-unscaled=no`, zoom and
  pan 0), which is exact to the pixel. An explicit scale uses
  `video-unscaled=yes` and `video-zoom=log2(scale)`, so 1:1 is exactly one
  video pixel per screen pixel; `video-pan = 0.5 − centre`. A tiny constant
  (1e-5) is added to the zoom because mpv computes the size in single
  precision and truncates; measured widths were exact without it, so it is
  a safeguard.
- **Video size** comes from `video-out-params` (`dw`/`dh`, with width and
  height swapped for 90°/270° rotation, which the render API applies
  itself). mpv does not report the property again when the next file has
  the same parameters, so it is also read on `playback-restart`.
- **Scaling modes** change only `scale`: `nearest` for sharp pixels, mpv's
  default (`lanczos`) for smooth. `cscale` follows `scale` with software
  decoding and stays bilinear with hardware decoding (ADR 0010).
- **Subtitles:** `sub-scale-with-window=no`. With mpv's default, text
  subtitles shrank to a few pixels while zoomed (4:1: unreadable); with
  this setting they keep their size at the bottom of the window at every
  zoom (checked at fit, 1.5, 2, 4, 16 times and 1:1).

## Consequences

- The UI and features zoom without knowing the engine; another backend
  implements `set_video_view()` and `video_size`.
- With black bars above and below the picture, text subtitles are now sized
  relative to the picture, slightly smaller than before. Without bars
  nothing changes.
- Image-based subtitles (PGS, VobSub) are part of the picture and zoom with
  it.
- Verified with the method of ADR 0005 on the real display: after eight
  paused exact seeks per run, zoomed views at sharp 3:1 and smooth 2:1 with
  NVDEC matched software decoding with the same chroma scaler to within
  1/255. (Software decoding's default chroma scaler follows `scale`, so a
  comparison must set the same `cscale` on both sides.)
- A test renders a one-pixel checkerboard and checks that 1:1 shows every
  video pixel exactly once, sharp 4:1 gives clean blocks and smooth 4:1
  interpolates.

## Follow-up (2026-11-30)

The mpv mapping above was not exact when the magnified picture was cropped:
mpv crops the source to whole video pixels and stretches the crop over the
whole target, so sharp 4:1 came out as 3.96:1 to 3.99:1 at most view sizes.
[ADR 0020](0020-exact-zoom-with-an-aligned-render-target.md) lays the view
out for the widget's size instead (rounded position, computed pan, zoom with
half a pixel to spare instead of the 1e-5 constant) and draws a cropped
picture into a render target aligned to video pixels. The rest of this
decision is unchanged.

## Follow-up (2026-12-23): the same subtitle style with every libmpv

Text subtitles in the packages were about a third smaller than in a run
from source. Both are sized relative to the fitted picture, as decided
above, but Tarkka left the style to mpv, whose defaults changed after
0.37: font size 55 became 38, the outline 3 became 1.65, the bottom
margin 22 became 34 and the side margin 25 became 19 (mpv's scaled pixels,
1/720 of the picture's height). The packages bundle libmpv 0.42; running
from source uses the system's, 0.37 on the development machine. In a
720-pixel-high view a one-line subtitle was 884 × 41 pixels with 0.37 and
611 × 28 with 0.42.

Three styles were drawn over a frame of *Tears of Steel* with its
subtitles: 0.42's defaults, 0.37's and one between them. The new defaults
were small, with an outline too thin over a light picture; the old ones
were easy to read but covered the most of the picture, and long Finnish
lines fill it quickly. The maintainer chose the middle:

- **`MpvPlayer` sets the style** (`SUBTITLE_STYLE`): font size 46, outline
  2.3 (`sub-border-size`, which later versions keep as an alias of
  `sub-outline-size`), bottom margin 28 and side margin 22. Both libraries
  now draw the same subtitle to the pixel: 740 × 34 in the view above.
- Styled subtitles (ASS) keep their own styles, as before.
- A setting for the size is P5.5, an idea for later.
