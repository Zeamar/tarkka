# 0002. Python and PySide6 (Qt 6)

- Status: accepted
- Date: 2026-11-28

## Context

The heavy work (decoding, scaling, colour processing) happens inside libmpv
and on the GPU. The application's own code is UI, subtitle handling, search
and synchronisation logic. Features will be added over time, and a plugin
mechanism is wanted. Options considered: Python + Qt, C++ + Qt, Rust with a
native GUI toolkit.

## Decision

Use **Python 3.11+** with **PySide6** (the official Qt for Python, LGPL).

- Fastest to develop and iterate, which matters while requirements are still
  being discovered.
- Plugins are straightforward (Python modules).
- Qt provides dock widgets (movable, detachable, hideable panels),
  `QOpenGLWidget` for the video, and mature cross-platform support.
- Performance is not limited by Python here, because Python only coordinates.

## Consequences

- Release packages are larger (Qt, FFmpeg and mpv bundled: roughly
  100–200 MB) and need a bundler (PyInstaller/AppImage).
- Long-running work (subtitle extraction, later speech recognition) must run
  in background workers so the UI stays responsive.
- Only `PySide6-Essentials` is required, which keeps the installed size down.
