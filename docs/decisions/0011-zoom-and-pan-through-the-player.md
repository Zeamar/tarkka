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
