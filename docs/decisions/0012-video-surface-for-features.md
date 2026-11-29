# 0012. Video surface in the feature context

- Status: accepted
- Date: 2026-11-29

## Context

Zoom and pan need the mouse over the video, the overview inset is drawn on
top of the video, and panning changes the cursor. ADR 0007 expected the
feature interface to grow for this. Features must not reach into the main
window or the backend's video widget.

## Decision

`FeatureContext.video` is a `VideoSurface` (`tarkka.features.api`), using
Qt types only:

- `size()` and `device_pixel_ratio()`: the video area in logical pixels and
  the factor to output pixels (the unit of `tarkka.core.view`).
- `install_event_filter(obj)`: the video area's mouse, wheel and resize
  events through a standard Qt event filter; returning True consumes the
  event. Filters installed later see events first.
- `add_overlay(widget, corner, margin=12)`: a widget above the video in a
  corner, moved back there when it or the area is resized.
- `set_cursor(shape)`: the cursor over the video. While fullscreen hides the
  cursor, the window keeps it hidden and restores the feature's shape later.

`VideoArea` implements the behaviour; `WindowVideoSurface` in
`ui/feature_host.py` hands it to features.

## Consequences

- The picture feature uses nothing else; a test feature in
  `tests/test_features.py` exercises the same calls as a plugin would.
- Overlays are ordinary widgets over the `QOpenGLWidget`. Qt composites them
  on the real display; the `offscreen` platform does not, so tests check
  their geometry and state, not the composited picture.
- A feature that consumes double-clicks takes them from the window's
  fullscreen toggle; the built-in picture feature does not.
