# 0014. Screenshots drawn through the render API

- Status: accepted
- Date: 2026-11-29

## Context

P4.4 asks for screenshots "including of the zoomed and adjusted region".
mpv has screenshot commands (`screenshot-to-file <file> window|video|subtitles`).
With the default `screenshot-sw=no` they ask the video output to draw the
picture, which would include the zoom and the image adjustments.

Measured with libmpv 0.37 and Tarkka's render API widget (ADR 0004): every
mode logs "Falling back to software screenshot". The result is the decoded
frame converted in software, without brightness, contrast, gamma or
saturation and without zoom or pan. In `window` mode that frame is even
stretched to the window's size, ignoring the aspect ratio. The render API
video output (`vo=libmpv`) does not draw screenshots itself in this
version.

## Decision

Tarkka draws screenshots itself through the render API, in the backend's
video widget, and offers two kinds (`tarkka.core.picture.ScreenshotKind`):

- **View:** the widget's framebuffer (`QOpenGLWidget.grabFramebuffer()`),
  exactly what the video area shows: zoom, pan, scaling, adjustments and
  subtitles, in output pixels. Tarkka's own overlays (overview, messages)
  are separate widgets and not included.
- **Frame:** the whole frame at its display size with the adjustments but
  without subtitles. The player sets the fitted view and
  `sub-visibility=no`, draws once into an offscreen framebuffer object of
  the video's size, and restores both at once. A fitted view in a target
  of the video's own size shows every video pixel once. mpv reads these
  options when it draws, so the change applies to that one drawing; the
  widget is not repainted in between, so nothing flickers.

`Player.save_screenshot(path, kind)` returns at once. The PNG is encoded and
written in a worker thread (`tarkka.backends.screenshot.ScreenshotWriter`,
through `QSaveFile`, so a half-written file never appears) and the result
is reported with `screenshot_saved` or `screenshot_failed`. Closing waits
for pending files.

## Consequences

- Screenshots show what Tarkka shows, adjustments included, and the full
  frame has its real size.
- The frame screenshot goes through the same GPU path as the display, with
  the same chroma scaler: with hardware decoding it is bilinear (ADR 0010).
  A test takes frame screenshots after several paused exact seeks with
  NVDEC (`auto-safe`) and with software decoding (both with bilinear
  chroma) and finds them equal to within 2/255.
- Compared with mpv's own software conversion of the same frame, colour
  edges differ slightly (mean 2/255), because the chroma is upsampled by
  mpv's GPU scaler rather than by swscale. This is the picture as Tarkka
  shows it.
- If a later libmpv draws screenshots through the render API, the mpv
  commands could replace the offscreen drawing; the `Player` interface
  would not change.
