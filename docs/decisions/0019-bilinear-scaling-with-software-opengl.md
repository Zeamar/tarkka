# 0019. Bilinear scaling with software OpenGL and libmpv before 0.42

- Status: accepted
- Date: 2026-11-30

## Context

The release builds (ADR 0018) run the whole test suite on GitHub's
`ubuntu-24.04` runner under Xvfb, where OpenGL is Mesa's llvmpipe, a
software rasterizer. Two pixel tests failed there that pass with a GPU: the
full-frame screenshot came out completely black, and the smooth/sharp zoom
test found the wrong pixels.

Forcing llvmpipe on the development machine reproduced it, both on the real
display and in a nested X server (Xephyr). In about half of the runs the
picture was black, or had black rows and columns across it. This was not
limited to screenshots: the video widget itself showed it. mpv logged no
error, and mpv's own software screenshot of the same frame was correct.

The cause is in libmpv. Separable scalers such as `lanczos` (mpv's default
for `scale` and so for `cscale`, and Tarkka's smooth mode), `spline36` and
`hermite` (the default `dscale`) read their weights from a table texture in
RGBA16F, four weights per texel. A kernel of 6 weights takes two texels per
row, and before 0.42 the last two floats of each row are left uninitialised
(`reinit_scaler` in `video/out/gpu/video.c` allocates the table with
`talloc_array` and fills only the real weights). The shader never uses
those lanes. With llvmpipe, a NaN or Inf in them spoils the weights that are
used. The affected output rows and columns come out black, and where every
pixel hits a spoiled row (the chroma table at exactly 2:1, for example) the
whole picture does. The heap contents differ from run to run, hence the
randomness. Lanczos and spline36 have 6 weights when enlarging; hermite has
6 when reducing by a factor between 2 and 3.

The evidence, with libmpv 0.37 and Mesa 25.2 (llvmpipe):

- `scale` and `dscale` bilinear (no weight table): correct in every run.
  Kernels of 4 or 8 weights (`lanczos` with radius 2, `spline64`): correct
  in every run. `spline36` (6 weights): broken like `lanczos`. A video
  reduced 2.56 times with the default `hermite`: black in every run.
- The padding lanes were overwritten just before upload, by wrapping
  `glTexImage2D` in the widget's `get_proc_address` callback. With NaN or Inf
  the picture was black in every run, and with zeros it was correct in every
  run. On the development machine's NVIDIA GPU the picture stayed correct
  with NaN or Inf in the padding.
- mpv fixed it in commit 72d43dc ("vo_gpu: fill the padding of the scaler
  LUT", mpv issue 18540, which reports black pictures with Windows' WARP
  software renderer). The fix is first released in mpv 0.42.0. The bug dates
  from 2017.

Everyone without a working GPU driver is affected (virtual machines without
3D acceleration, some remote sessions, WSL without GPU support) if their
libmpv is older than 0.42. That includes Ubuntu 24.04's 0.37 and the Linux
AppImage, which bundles that libmpv (ADR 0018). The Windows zip bundles 0.42
and is not affected.

## Decision

When the video widget's OpenGL renderer is a software rasterizer and libmpv
is older than 0.42, `MpvPlayer` uses `bilinear` for `scale` in smooth mode
and for `dscale`. Sharp mode stays `nearest`, which mpv draws with a
two-weight table that has no padding. `cscale` follows `scale`, or is
bilinear with hardware decoding (ADR 0010), so no 6-weight table is left.

A renderer counts as software by its `GL_RENDERER` string, as mpv itself
decides (`llvmpipe`, `softpipe`, "Software Rasterizer", "Mesa X11", "Apple
Software Renderer"; an unknown renderer counts too). Windows' "Microsoft
Basic Render Driver" (WARP) is added. The widget reads the renderer when it
creates the mpv render context, and the player chooses the scalers then,
before a file is opened. It logs the choice at info level.

With a GPU, or with libmpv 0.42 or later, nothing changes.

## Consequences

- With software OpenGL the picture and the screenshots are correct.
- Smooth zoom with software OpenGL is bilinear: softer than lanczos when
  enlarged, and with some aliasing when reduced. On a CPU it is also much
  cheaper to draw.
- Builds of mpv from Git between 0.41 and 0.42 are treated as affected,
  even when they contain the fix. That costs nothing but sharpness.
- Tests check the detection, the version check and the scalers chosen for a
  software and a GPU renderer. The full-frame screenshot test passes under
  llvmpipe.
- The sharp part of `test_zoom_renders_exact_pixels` has a second, separate
  cause, on any renderer: mpv crops the visible part of a magnified video to
  whole source pixels and stretches it over the widget. At "4:1" in a widget
  428 or 431 pixels high it shows 108 source rows, so the vertical scale is
  3.96 or 3.99. Blocks are then 3 or 4 rows high, and where a sample falls on
  a texel edge mpv's `nearest`, a box kernel, averages two rows. The test
  fails when the widget is 429, 431 or 435 pixels high (431 on the CI runner,
  428 on the development machine). This decision does not address it.
- It does not explain the bands with hardware decoding in ADR 0010: the
  NVIDIA GPU draws correctly with NaN in the padding.
- The check can go when the oldest supported libmpv is 0.42.
- To try software rendering on a machine with the NVIDIA driver:
  `__GLX_VENDOR_LIBRARY_NAME=mesa
  __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
  LIBGL_ALWAYS_SOFTWARE=1`.
