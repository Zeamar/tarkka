# 0004. Draw video with the mpv render API

- Status: accepted
- Date: 2026-11-28

## Context

There are two ways to show libmpv's video inside a Qt window:

1. Give mpv the native window ID of a widget (`wid`) and let mpv create its own
   output inside it.
2. Use mpv's render API: the application owns an OpenGL context and asks mpv
   to render each frame into it.

The development machine runs X11, where option 1 works. It does not work on
Wayland or macOS, and with option 1 Qt cannot draw anything on top of the
video.

## Decision

Use the **render API** with a `QOpenGLWidget`
(`tarkka/backends/mpv/video_widget.py`).

## Consequences

- Works on X11, Wayland, Windows and macOS with the same code.
- Tarkka can draw its own overlays (zoom overview, magnifier, markers) in the
  same widget later.
- The application is responsible for repaint scheduling and for freeing the
  render context before terminating mpv (handled in `MpvPlayer.shutdown()`).
- Tests can render offscreen and grab the framebuffer to check that video is
  actually drawn.
