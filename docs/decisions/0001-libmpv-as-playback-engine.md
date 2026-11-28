# 0001. libmpv as the playback engine

- Status: accepted
- Date: 2026-11-28

## Context

Tarkka needs to play practically any video and subtitle format, seek quickly
and precisely, scale the picture with selectable algorithms, adjust brightness
and contrast live, and zoom into any part of the frame. Writing codecs is out
of the question. Candidates were libmpv, libVLC, GStreamer and using FFmpeg
directly.

## Decision

Use **libmpv** through python-mpv.

- Decoding is FFmpeg, so format support is as wide as it gets.
- Exact seeking (`hr-seek`) and fast keyframe seeking are both available.
- GPU rendering with selectable scalers (`nearest`, `ewa_lanczossharp`, …),
  `video-zoom` / `video-pan-x` / `video-pan-y`, and `brightness` /
  `contrast` / `gamma` / `saturation` are built in. These cover most of
  phase 3 without our own image processing.
- Custom GLSL shaders can be loaded at runtime, which is the natural place for
  our own enhancement filters later.
- The render API lets the application draw the video into its own OpenGL
  widget (see [0004](0004-mpv-render-api.md)).

## Consequences

- libmpv is GPL-2.0-or-later in typical builds, which drives the license
  choice ([0003](0003-license-gpl-3.0-or-later.md)).
- libmpv must be available at runtime: a system package on Linux, bundled in
  release packages.
- The UI talks only to the `Player` interface in `core`, so another engine
  could be added as a second backend if libmpv ever became unsuitable.
- mpv does not expose a whole subtitle track as text, so subtitle extraction
  for search is done separately with FFmpeg (phase 2).
