# Architecture

This document describes how Tarkka is put together and the rules that keep it
modular. It covers what exists now (phase 1) and the planned shape of the next
phases, so that early code does not paint later features into a corner.

## Overview

```
┌──────────────────────────── ui ─────────────────────────────┐
│  MainWindow ── ControlBar (play/stop, SeekSlider, volume)    │
│      │                                                       │
│      ├── VideoArea (hint overlay + backend's video widget)   │
│      └── [phase 2+] feature panels as dock widgets           │
└──────────────┬───────────────────────────────────────────────┘
               │ uses only the Player interface
┌──────────────▼──────────── core ────────────────────────────┐
│  Player (abstract)   timefmt   media   [subtitles, search]   │
└──────────────▲───────────────────────────────────────────────┘
               │ implements
┌──────────────┴──────────── backends ────────────────────────┐
│  mpv: MpvPlayer (libmpv via python-mpv)                      │
│       MpvVideoWidget (QOpenGLWidget + mpv render API)        │
└─────────────────────────────────────────────────────────────┘
```

Source layout (`src/tarkka/`):

| Package | Responsibility | May import |
|---------|----------------|------------|
| `core/` | UI-independent logic: the `Player` interface, time formatting, media file classification. Later: subtitle model, search, settings. | Python stdlib, `PySide6.QtCore` only |
| `backends/` | Implementations of `Player`. Currently only mpv. A backend also provides the widget that shows its video. | `core`, any Qt module, its engine library |
| `ui/` | Windows, controls and panels. Talks to the engine only through `Player`. | `core`, Qt widgets, `backends` only through `backends.create_player()` |
| `app.py` | Command line parsing, application setup. | everything |

### Dependency rules

- `core` never imports `QtWidgets` or `QtGui`. It may use `QtCore` for signals,
  because signals are the natural way to deliver engine events across threads.
  This keeps `core` testable without a display.
- `ui` never imports `mpv`. Anything the UI needs from the engine goes through
  the `Player` interface. This is what makes it possible to add another engine
  (for example GStreamer) without touching the UI.
- Engine-specific widgets are created by the backend
  (`Player.create_video_widget()`), so the UI does not know how the picture is
  drawn.

## Playback engine

libmpv does decoding (FFmpeg), hardware acceleration, audio output, subtitle
rendering (libass), scaling and colour adjustments on the GPU. Tarkka drives it
through [python-mpv](https://github.com/jaseg/python-mpv). See
[ADR 0001](decisions/0001-libmpv-as-playback-engine.md).

### Rendering

The picture is drawn with mpv's **render API** into a `QOpenGLWidget`
(`backends/mpv/video_widget.py`), not by giving mpv a native window ID. Window
embedding only works on X11 and Windows; the render API also works on Wayland
and macOS, and it lets Tarkka draw its own overlays later (zoom overview,
magnifier). See [ADR 0004](decisions/0004-mpv-render-api.md).

Flow of a frame:

1. mpv decodes a frame and calls the render context's update callback from one
   of its own threads.
2. The callback emits a Qt signal; Qt queues it to the GUI thread.
3. The GUI thread calls `QOpenGLWidget.update()`, which leads to `paintGL()`,
   where `MpvRenderContext.render()` draws into the widget's framebuffer.

No OpenGL calls happen outside the GUI thread.

### Threading and events

python-mpv runs an event thread. Property changes (`time-pos`, `duration`,
`pause`, `volume`, `mute`, `eof-reached`) and events (`file-loaded`,
`end-file`) arrive there. `MpvPlayer` does nothing on that thread except
forward the raw value through an internal signal with a queued connection.
In the GUI thread it then updates its state and emits the public `Player`
signals.

This is a contract of the `Player` interface: **public signals are emitted in
the GUI thread only.** Receivers, including plain Python callables connected
by future plugins, never run on an engine thread and need no locks. (An
earlier version emitted the public signals directly from the mpv thread; late
queued calls to already-deleted receivers then caused intermittent crashes.)

### Locale

libmpv refuses to start unless `LC_NUMERIC` is `C`. `QApplication` resets the
locale from the environment on start (on a Finnish system that means a decimal
comma), so `app.py` sets `LC_NUMERIC=C` again after creating the application
and before creating the player.

### Shutdown order

The render context must be freed (with the OpenGL context current) before the
mpv core is terminated. `MpvPlayer.shutdown()` does this in the right order and
is called from `MainWindow.closeEvent()`.

## User interface (phase 1)

- `MainWindow` owns the player, the `VideoArea` and the `ControlBar`, the
  actions with their keyboard shortcuts, drag and drop, fullscreen handling and
  persistent settings (`QSettings`: window geometry, volume, mute, last folder).
- `ControlBar` is engine-agnostic: it emits requests (`seek_requested`,
  `volume_changed`, …) and is updated through setters. It never calls the
  player itself.
- `SeekSlider` jumps to the clicked position and shows the time under the
  cursor. During dragging it requests fast (keyframe) seeks; on release an
  exact seek.
- Controls do not take keyboard focus, so window-level shortcuts such as
  `Space` and the arrow keys always reach the player.

## Planned: feature modules (phase 2 onwards)

Everything beyond basic playback is a **feature module**, and built-in
features use the same interface that third-party plugins would. Roughly:

```python
class Feature:
    id: str
    def activate(self, ctx: FeatureContext) -> None: ...
    def deactivate(self) -> None: ...

class FeatureContext:
    player: Player                 # playback control and events
    subtitles: SubtitleStore       # all tracks of the current media
    settings: Settings             # namespaced per feature
    commands: CommandRegistry      # actions and keyboard shortcuts
    def add_panel(self, widget, area, title) -> None: ...
    def add_seekbar_markers(self, source_id, times) -> None: ...
```

Panels are Qt dock widgets: they can be moved, hidden or detached into
separate windows, fullscreen hides them, and the layout is remembered.

## Planned: subtitle subsystem (phase 2)

```
sources                         model                       consumers
───────                         ─────                       ─────────
EmbeddedTrackSource (FFmpeg) ┐
ExternalFileSource (pysubs2) ├─► SubtitleTrack[Cue] ─► SubtitleStore ─► transcript panel
[OcrSource]                  │   (id, language,          │              search
[SpeechToTextSource]         ┘    title, cues)           └─► cache      seek bar markers
```

- `Cue`: start, end, original text, plain text (formatting tags removed).
- Embedded text tracks are extracted with FFmpeg in a background worker: the
  file is read through, but video is not decoded.
- Extracted tracks are cached as JSON in the user cache directory
  (`~/.cache/tarkka/` on Linux), keyed by file size, modification time and a
  hash of the first and last megabyte, with a size limit.
- Lookups by time use binary search over cue start times, so following the
  video is cheap regardless of track length.

## Diagnostics

`tarkka/diagnostics.py` is set up in `app.py` right after the application
object is created. It sends Python logging (including mpv's messages), Qt's
own messages and uncaught exceptions (also from Qt slots) to the terminal and
to a rotating log file. `faulthandler` writes the stacks of all threads to a
crash file on a hard crash, and on demand with `kill -USR1 <pid>` when the
program hangs. Problems can then be investigated even after the terminal is
closed.

Ctrl+C in the terminal closes the window cleanly (a second Ctrl+C kills the
process). The signal handler only schedules the close: Python runs signal
handlers between any two bytecodes of the main thread, for example in the
middle of painting a frame, and shutting mpv down there crashes.

## Desktop integration

`QGuiApplication.setDesktopFileName()` is not called yet. When it is set, Qt
registers the application with the desktop portal, which fails with a warning
unless a matching `tarkka.desktop` file is installed. Packaging will install
one, and then the name is set before the `QApplication` is created.

## Settings and data locations

| What | Where (Linux) |
|------|---------------|
| Settings | `~/.config/tarkka/tarkka.conf` (`QSettings`) |
| Log and crash files | `~/.local/state/tarkka/tarkka.log`, `crash.log` |
| Cache (phase 2) | `~/.cache/tarkka/` |

## Testing

- `tests/` uses pytest and pytest-qt with the Qt `offscreen` platform, so tests
  need no visible display.
- Unit tests cover `core`. Integration tests (marker `integration`) drive the
  real mpv backend against short clips that FFmpeg generates on the fly; no
  media files are stored in the repository.
- The `offscreen` platform cannot composite a `QOpenGLWidget` into its window,
  so tests check rendering with `QOpenGLWidget.grabFramebuffer()`. Checking the
  composited window needs a real display (`QT_QPA_PLATFORM=xcb`).
- `scripts/make_sample_media.py` generates longer sample videos with subtitle
  tracks for manual testing.
