# Architecture

This document describes how Tarkka is put together and the rules that keep it
modular. It covers what exists now (phases 1 to 4) and points out where later
phases plug in.

## Overview

```
┌──────────────────────────── ui ─────────────────────────────┐
│  MainWindow ── ControlBar (play/stop, SeekSlider, speed,     │
│      │                     volume, feature indicators)       │
│      ├── VideoArea (hint, overlays, messages + video widget) │
│      ├── TimelineStrip (feature lanes, marks, zoom)          │
│      └── WindowFeatureContext ──► feature panels (docks)     │
└──────────────┬──────────────────────────────┬────────────────┘
               │ Player interface             │ FeatureContext
               │                ┌─────────────▼──── features ──┐
               │                │  transcript (panel, search)  │
               │                │  picture (zoom, adjustments) │
               │                │  loop (A–B)   screenshot     │
               │                │  bookmarks (panel, notes)    │
               │                │  media_info   audio_meter    │
               │                │  audio (clean-up, equalizer) │
               │                │  waveform (timeline lane)    │
               │                └─────────────┬────────────────┘
┌──────────────▼──────────── core ────────────▼────────────────┐
│  Player (abstract)   media_info   timefmt   media   view      │
│  picture   speed   equalizer   audio_cleanup                  │
│  subtitles: model, srt, ffmpeg, cache, store, search, watch   │
│  bookmarks: files next to the video, BookmarkStore            │
│  loudness: levels, ffmpeg, cache, LoudnessStore               │
│  speech: models, recognition, cache, SpeechService            │
│  ocr: models, recognition, cache, TextRecognitionService      │
└──────────────▲───────────────────────────────────────────────┘
               │ implements
┌──────────────┴──────────── backends ────────────────────────┐
│  mpv: MpvPlayer (libmpv via python-mpv), media_info (mpv     │
│       properties → MediaInfo, astats → AudioLevels)          │
│       MpvVideoWidget (QOpenGLWidget + mpv render API)        │
│  screenshot: ScreenshotWriter (PNG in a worker thread)       │
└─────────────────────────────────────────────────────────────┘
```

Source layout (`src/tarkka/`):

| Package | Responsibility | May import |
|---------|----------------|------------|
| `core/` | UI-independent logic: the `Player` interface, media information and audio level types (`media_info`), time formatting, media file classification, zoom and pan arithmetic (`view`), scaling, adjustment and screenshot types (`picture`), speed steps (`speed`), subtitles (model, FFmpeg extraction, cache, store, search, watched words, word statistics), bookmarks (files, store), the loudness of a whole audio track (`loudness`: measuring, cache, store), speech recognition (`speech`: models, the whisper filter, transcripts), text recognition of image subtitles (`ocr`: models, the ocr filter, recognised text), downloading models (`downloads`), running from a release build (`bundle`). | Python stdlib, `PySide6.QtCore`, `snowballstemmer` (word statistics) only |
| `backends/` | Implementations of `Player`. Currently only mpv. A backend also provides the widget that shows its video. `backends/screenshot.py` writes screenshots for any backend. | `core`, any Qt module, its engine library |
| `features/` | Feature modules and their interface (`features/api.py`). Built-in: `transcript`, `speech`, `ocr`, `picture`, `loop`, `screenshot`, `bookmarks`, `media_info`, `audio_meter`, `audio`, `waveform`. | `core`, Qt widgets, `features.api`; not `ui` or `backends` |
| `ui/` | Windows and controls; hosts the features (`ui/feature_host.py`). Talks to the engine only through `Player`. | `core`, `features`, Qt widgets, `backends` only through `backends.create_player()` |
| `app.py` | Command line parsing, application setup. `system_info.py`: `--system-info`, and the same report for Help → System information, which `app.py` hands to the main window (`ui` does not import the backend). `garbage_collector.py`: cyclic garbage collection on the GUI thread only. | everything |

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
- Features reach the program only through their `FeatureContext` (see
  below), never through the main window or other features directly.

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

mpv can open video output only while the render context exists. The widget
creates it in `initializeGL()`, when it is first shown; without
`AA_ShareOpenGLContexts` Qt even recreates the widget's OpenGL context
during the first show, so the render context briefly disappears again.
`MpvPlayer.load()` therefore holds a file back until the widget reports
`render_context_ready` (and the context still exists), so a file opened
right after the window is shown still gets video. A widget that is never
shown would hold the file forever, so after 3 s it is opened anyway,
without video output.

### Threading and events

python-mpv runs an event thread. Property changes (`time-pos`, `duration`,
`pause`, `volume`, `mute`, `eof-reached`, `track-list`, `sid`,
`video-out-params`, `speed`, `ab-loop-a`, `ab-loop-b`, the four image
adjustments, and `video-params`, `audio-params`, `aid`, `vid` and
`current-ao`, which only trigger a fresh read of the media information)
and events (`file-loaded`,
`end-file`, `playback-restart`) arrive there. `MpvPlayer` does nothing on that thread except
forward the raw value through an internal signal with a queued connection.
In the GUI thread it then updates its state and emits the public `Player`
signals.

This is a contract of the `Player` interface: **public signals are emitted in
the GUI thread only.** Receivers, including plain Python callables connected
by future plugins, never run on an engine thread and need no locks. (An
earlier version emitted the public signals directly from the mpv thread; late
queued calls to already-deleted receivers then caused intermittent crashes.)

The GUI thread is also mpv's **render thread**, and it must not wait for mpv
while mpv waits for a frame to be rendered. Since mpv 0.38 a change of a
renderer option (the image adjustments, the scaler) makes mpv's core wait for
the video output thread, which waits for the render thread; a synchronous
change then stalls playback for 200 ms. `MpvPlayer` therefore changes these
options asynchronously through `AsyncPropertySetter`
(`backends/mpv/async_setter.py`): one change at a time, a newer value
replacing a waiting one. While a change is under way, work that needs
synchronous calls (zoom and pan, screenshots, level meter readings, media
information) waits until mpv has answered. See
[ADR 0021](decisions/0021-renderer-options-without-waiting.md).

Python code also runs on threads other than the GUI thread: python-mpv's
event thread and the workers (subtitles, word counts, bookmarks,
screenshots, system information). Python's cyclic garbage collector would run on whichever of
them is busy when a collection falls due, and a Qt object freed there can
deadlock the GUI thread (its destructor holds a Qt mutex while PySide waits
for the GIL). `app.py` therefore turns the automatic collection off and
collects from a timer on the GUI thread (`garbage_collector.py`); the tests
do the same. See
[ADR 0028](decisions/0028-garbage-collection-on-the-gui-thread.md).

### Locale

libmpv refuses to start unless `LC_NUMERIC` is `C`. `QApplication` resets the
locale from the environment on start (on a Finnish system that means a decimal
comma), so `app.py` sets `LC_NUMERIC=C` again after creating the application
and before creating the player.

### Shutdown order

The render context must be freed (with the OpenGL context current) before the
mpv core is terminated. `MpvPlayer.shutdown()` does this in the right order and
is called from `MainWindow.closeEvent()`.

### Closing the media

File → Close calls `Player.unload()`. The player clears what belonged to the
file and reports it with the usual signals (duration, subtitle tracks and
the shown track, video size, A–B loop, media information), then emits
`media_closed`. The window and the features go back to their state after
start-up on that signal; a file that fails to open emits it too, before
`error_occurred`. `MpvPlayer` pauses and sends `stop` once no renderer
option change is under way, ignores mpv's remaining reports about the file
until the next `load()`, and unpauses for that next file. The render context
stays, so the next file opens at once. The video widget shows black until
the next file is loaded: mpv's last repaint request can come before it lets
go of the last frame, and the widget draws only when mpv asks or when its
size changes. See
[ADR 0022](decisions/0022-closing-the-media.md).

### Subtitle tracks and the timeline

`Player.subtitle_tracks` lists the engine's subtitle tracks as
`SubtitleTrackInfo` (id, language, title, codec, external file path, FFmpeg
stream index, image-based flag); `select_subtitle_track()` chooses what is
shown on screen. `MpvPlayer` tells image-based tracks by their codec
(`IMAGE_CODECS`, FFmpeg's names, which mpv uses too); the `image` flag in
mpv's track list marks cover art. Every change of the list is reported,
also the empty list when a file is opened, so menus never keep the previous
file's tracks. `Player.start_time` is the file timestamp the engine shows
as position 0.0 (mpv: `demuxer-start-time`). Text read from the file directly
must have it subtracted to line up with `position`.

### Zoom, scaling and adjustments

`Player.set_video_view()` takes a `VideoView` (`core/view.py`): the whole
frame fitted into the view, or an exact scale in output pixels per video
pixel around a chosen frame point. `ViewGeometry` does the arithmetic
(zoom towards a point, pan, clamping, visible region) without Qt or mpv.
The mpv backend maps a fitted view to mpv's own fit and an explicit scale
to `video-unscaled=yes` plus `video-zoom`, so 1:1 is exact, and the centre
to `video-pan-x/y` ([ADR 0011](decisions/0011-zoom-and-pan-through-the-player.md)).
`backends/mpv/layout.py` computes these for the video widget's size: the
picture's corner is rounded to a whole output pixel, and a cropped picture
is drawn into an offscreen target aligned to video pixels, which the widget
copies pixel for pixel, so every integer scale is exact at any view size
([ADR 0020](decisions/0020-exact-zoom-with-an-aligned-render-target.md)).
`Player.video_size` is the size at 1:1 (aspect ratio and rotation applied).
`set_scaling_mode()` switches mpv's `scale` between `nearest` and its
default; `cscale` is left alone (bilinear with hardware decoding,
[ADR 0010](decisions/0010-bilinear-chroma-with-hardware-decoding.md)).
`set_adjustment()` sets brightness, contrast, gamma or saturation (−100 to
100); `adjustment_changed` reports changes. Text subtitles are sized
relative to the fitted picture (`sub-scale-with-window=no`), so they keep
their size while zoomed.

### Frame stepping, speed and the A–B loop

`Player.step_frame(forward)` shows the next or previous frame and pauses
(mpv `frame-step` / `frame-back-step`; stepping back is an exact seek from
the previous keyframe). mpv counts forward steps, so `MpvPlayer` sends one
only after the previous one has moved the position; presses in between
(key repeat) are dropped and a held key leaves no backlog. `set_speed()` sets the playback speed
(`speed_changed` reports it); `tarkka.core.speed` has the steps the UI
offers. `set_ab_loop(start, end)` loops between two times (mpv
`ab-loop-a/b`, reported by `ab_loop_changed`); `load()` clears the loop,
because mpv would keep it for the next file. In a video file mpv lets the
audio run dry at each jump back to A; `MpvPlayer` asks PipeWire for a 20 ms
latency (`pipewire-buffer`) so that the dropout is short
([ADR 0026](decisions/0026-a-b-loop-audio-gap.md)).

### Screenshots

`Player.save_screenshot(path, kind)` writes a PNG of the view as drawn or
of the whole frame at its display size with the adjustments
(`ScreenshotKind.VIEW` / `FRAME`). mpv 0.37's own screenshot commands fall
back to the decoded image with the render API, so the mpv backend draws
screenshots itself: the view is the widget's framebuffer, the frame an
offscreen drawing at the video's size with the fitted view and subtitles
hidden for that one drawing
([ADR 0014](decisions/0014-screenshots-through-the-render-api.md)).
`ScreenshotWriter` encodes and writes in a worker thread and reports
`screenshot_saved` or `screenshot_failed` in the GUI thread.

### Media information and audio levels

`Player.media_info` is a `MediaInfo` snapshot (`core/media_info.py`): the
container, size, duration and overall bitrate, each video track (stored
and display size, rotation, frame rate, pixel format and bit depth, colour
matrix, primaries, transfer, range), each audio track (codec, channels,
sample rate, language, whether it plays and whether a decoder exists), the
subtitle tracks and the audio output. `media_info_changed` reports changes;
the information is valid from `file_loaded` on, and the picture format
follows once decoding starts. `MediaInfo.audio_status` says whether the
file has no audio track, audio that cannot be decoded, audio whose output
device could not be opened, or audio that plays; `audio_problem()` puts
that into words.

The mpv backend reads `track-list`, `video-params`, `audio-params`,
`file-format`, `file-size`, `current-ao` and (once) `decoder-list` afresh
when one of the observed inputs changes, coalescing a burst into one
update; `backends/mpv/media_info.py` translates them. A track mpv
deselected has failed; `decoder-list` tells a missing decoder from a
failing one, and mpv's log message about the audio device marks an output
failure.

`set_audio_metering(True)` puts FFmpeg's `astats` filter, labelled
`@tarkka-level`, at the end of mpv's user audio filter chain, after the
equalizer and before volume and mute. While audio plays, the backend reads its per-channel peak
and RMS every 10 ms (the property holds only the latest audio frame's
result, and frames pass every 20–25 ms) and emits
`audio_levels_changed(AudioLevels)` for each reading, delayed by mpv's
`audio-buffer` (0.2 s), because the filter sees audio before it is heard ([ADR 0018](decisions/0017-media-information-and-audio-meter.md)).

The equalizer (`Player.set_equalizer_gains()`, bands in
`core/equalizer.py`) is one FFmpeg biquad per band in the same chain,
labelled `@tarkka-eq-<n>` (`backends/mpv/equalizer.py`). The backend sets
the whole chain with one `af set` whenever a gain, a clean-up filter or the
meter changes (a flat equalizer is not in the chain). mpv recreates only
the entries whose text changed, and it recreates every filter from the
text after a seek and for a new file, so the text always holds the current
gains ([ADR 0025](decisions/0025-audio-equalizer.md),
[ADR 0027](decisions/0027-audio-clean-up-and-equalizer-presets.md)).

The clean-up filters (`Player.set_audio_cleanup()`, settings in
`core/audio_cleanup.py`, entries in `backends/mpv/cleanup.py`) come first
in the chain: `@tarkka-rumble` (a 4th-order high-pass at 80 Hz),
`@tarkka-hum` (notches at 50 or 60 Hz and multiples, in double precision)
and `@tarkka-noise` (`afwtdn`). The noise filter learns the noise as it
plays, so its strength is changed with `af-command` and its text kept;
the backend sends the strength again after every playback restart and
`audio-reconfig`, when mpv has recreated the filter from that text.

## User interface

- `MainWindow` owns the player, the `VideoArea` and the `ControlBar`, the
  actions with their keyboard shortcuts, drag and drop, fullscreen handling and
  persistent settings (`QSettings`: window geometry and dock layout, volume,
  mute, last folder). It activates the features and implements their context.
- The Subtitles menu, and the control bar's subtitles button (the menu bar is
  hidden in fullscreen), choose the on-screen track. The transcript panel
  chooses its own track independently.
- `ControlBar` is engine-agnostic: it emits requests (`seek_requested`,
  `volume_changed`, `speed_requested`, …) and is updated through setters.
  It never calls the player itself. The position shows milliseconds while
  paused (for frame stepping) and whole seconds while playing; the speed
  button shows the speed and offers the steps. Features add small
  indicators (the level meter) after the volume slider
  (`add_feature_widget()`); they take no keyboard focus.
- `SeekSlider` jumps to the clicked position. During dragging it requests
  fast (keyframe) seeks; on release an exact seek. It takes clicks over the
  control bar's whole height (the bar has no vertical margin). The time
  under the cursor, and the labels of marks there, are shown in a
  `HoverTimeLabel` above the bar: a child widget that ignores the mouse,
  not a tooltip window, which near the screen's bottom edge covered the
  cursor and swallowed clicks. Marks have a colour per source; ranges are
  translucent bands.
- `TimelineStrip` (`ui/timeline_strip.py`) is a time axis for features
  ([ADR 0029](decisions/0029-waveform-overview-on-a-timeline-strip.md)).
  Features add lanes with `FeatureContext.add_timeline_lane()`; the window
  shows the strip while media is open and a lane is visible. Under a moving
  picture it shares a vertical `QSplitter` with the `VideoArea`, so the
  user drags its height (remembered as `timeline/height`), and hides with
  the controls in fullscreen. For media without one (an audio file,
  perhaps with cover art) it is the `VideoArea`'s cover
  (`VideoArea.set_cover()`): it fills the picture area on top of the video
  widget, which stays in place and keeps its size, because mpv needs the
  render context to open a file; there a slider at the strip's right edge
  sets how much of the height the lanes take (`timeline/lane_height`). The
  strip mirrors the seek bar's marks and
  ranges (the feature host sends them to both), draws the playhead, seeks on
  a click, and zooms like the picture: the wheel zooms towards the cursor,
  a drag pans, a double-click shows everything, an overview lane appears
  while zoomed, and with Follow playback on (its own item in the
  right-click menu, `timeline/follow`) a zoomed view turns a page when
  playback runs off it. Lane pictures are cached per view, so moving the
  playhead redraws only the marks.
- The Playback menu has the transport commands: seek steps, frame steps
  (`.`, `,`) and speed (`C`, `X`, `Z`). Opening a file returns to normal
  speed.
- `VideoArea.show_message()` shows a short message in the top left corner
  of the video (speed changes, and features' messages through their
  context).
- Controls do not take keyboard focus, so window-level shortcuts such as
  `Space` and the arrow keys always reach the player. The exceptions are
  the panels' text fields (the transcript's search field, the Words
  panel's filter). A click on the video, a transcript line, the timeline
  strip or the control bar takes the focus away from them again: the
  strip and the bar emit `pressed` for a mouse press on them or on any of
  their controls, and the window puts the focus on the video, where it
  also starts.
- Fullscreen hides all panels and restores them afterwards.
- Besides the dock layout, the window saves which panels the layout knows
  (`window/panels`). A panel added as a tab but unknown to a saved layout
  (one saved before the panel existed) is put back into its tab.
- View → "Resize window to video when opening" (off by default) sizes the
  window so that a newly opened video shows at 1:1, within the screen's
  available area (`MainWindow.resize_to_video()`).

## Feature modules

Everything beyond basic playback is a **feature module**, and built-in
features use the same interface that third-party plugins would
([ADR 0007](decisions/0007-feature-module-interface.md)):

```python
class Feature(ABC):                       # tarkka/features/api.py
    id: ClassVar[str]
    title: ClassVar[str]
    def activate(self, context: FeatureContext) -> None: ...
    def deactivate(self) -> None: ...

class FeatureContext(ABC):
    player: Player                 # playback control and events
    subtitles: SubtitleStore       # all tracks of the current media
    settings: FeatureSettings      # namespaced under features/<id>/
    parent_widget: QWidget         # for dialogs
    def add_action(self, text, callback, *, menu, shortcuts=(), checkable=False) -> QAction
    def add_panel(self, panel_id, widget, title, area=PanelArea.RIGHT, *,
                  shortcut="", tabbed=False) -> QDockWidget
    def set_seekbar_markers(self, times, *, group="", color=None, labels=None) -> None
    def set_seekbar_range(self, start, end, *, group="", color=None) -> None
    def show_message(self, text, *, timeout_ms=2000) -> None
    def add_control_bar_widget(self, widget) -> None   # after the volume slider
    def add_timeline_lane(self, paint) -> TimelineLane  # set_visible(), update(), set_menu_actions()
    video: VideoSurface            # the video area (below)

class VideoSurface(ABC):          # logical pixels; device_pixel_ratio() to output pixels
    def size(self) -> QSize
    def device_pixel_ratio(self) -> float
    def install_event_filter(self, obj: QObject) -> None   # mouse, wheel, resize events
    def add_overlay(self, widget, corner: Corner, *, margin=12) -> None
    def set_cursor(self, shape: Qt.CursorShape | None) -> None
```

`MainWindow` implements the context in `ui/feature_host.py`. Panels are Qt
dock widgets: they can be moved, hidden or detached into separate windows,
fullscreen hides them, and the layout is remembered (`window/state`). New
menus are inserted before Help. A feature that fails to activate is logged
and skipped.

Help → Keyboard shortcuts (`ui/shortcuts_window.py`) is read from the menu
bar's actions and the window's own actions each time it opens, so a
feature's action with a shortcut is listed without further work. Keys of
the window that are in no menu must therefore be `QAction`s with a text
(added with `addAction()`), not `QShortcut`s; they are listed under
"Other".

The built-in **transcript** feature (`features/transcript/`) consists of the
`TranscriptPanel` widget (track choice, search field, results list, transcript
list, options menu), list models and painting delegates. It adds the
Transcript panel (`T`), Find in subtitles (`Ctrl+F`) and Next/Previous hit
(`F3`/`Shift+F3`), and marks hits on the seek bar. It also owns the watched
words ([ADR 0040](decisions/0040-watched-words-and-word-statistics.md)): a
`WordWatcher` (below) with the list from its settings (`watch_list`,
`watch_enabled`), violet seek bar marks labelled with the entries (group
`watch`), the panel's `WatchRow` under the search field (the entries found,
one line, the rest behind "+N more"; a click searches for one), a bar at
the right edge of transcript lines with watched words (`CueListModel`'s
watch rows, still a `MarksRole` change), Next/Previous watched word
(`Ctrl+F3`/`Ctrl+Shift+F3`), Mark watched words, the Watched words dialog,
and a message once per file on the first `settled` after `file_loaded`
when anything was found.

The same feature adds the **Words panel** (`features/transcript/words.py`,
P5.21), a tab beside the Transcript panel. `WordsPanel` follows the
Transcript panel's track (its `track_changed` signal and the store's
`track_updated`) and has it counted by a `WordCounter` (below) only while
it is on screen: a dock that is a tab behind another stays visible to Qt,
so the panel checks its visible region, and the dock's
`visibilityChanged` tells it when its tab is chosen. A track that is
still growing is counted again once no lines have come for 2 s; progress
reports alone do not put the count off. `WordListModel` filters and sorts
the entries (by count or alphabetically; the header's
`InitialSortOrderRole` makes a first click on Count sort from the most
common). Its switches and hidden words are in the feature's settings
(`words_group`, `words_show_common`, `words_hidden`, `words_sort_*`). A
click emits `search_requested`, which the feature answers with
`TranscriptPanel.set_query()` and by raising the Transcript dock; Add to
watched words goes to the feature's `watch_word()`, which extends the
watch list with `set_watch_list()`.

The built-in **picture** feature (`features/picture/`) uses the video
surface ([ADR 0012](decisions/0012-video-surface-for-features.md)):

- `ZoomController` is an event filter on the video area. It keeps the
  current `VideoView`, zooms towards the cursor on the wheel, pans while the
  left button drags, fits on the middle button, keeps the visible part of
  the frame (or 1:1) when the area is resized, returns to fit when a file
  opens, and chooses the scaling mode (Auto: sharp from 3:1 on).
- `OverviewInset` is an overlay in the top right corner, shown while part
  of the frame is hidden; clicking it centres the view there.
- `PicturePanel` (`P`, docked under the transcript) has the zoom readout,
  Fit and 1:1, the scaling choice and the four adjustment sliders. Values
  the player reports late are ignored while a newer value is on its way,
  so a dragged slider does not jump back.
- The Picture menu repeats the commands with their shortcuts (`+`/`=`, `-`,
  `0`, `1`). Defaults are in [ADR 0013](decisions/0013-picture-feature-defaults.md).

Phase 4 added three features
([ADR 0015](decisions/0015-inspection-tool-defaults.md)):

- **loop** (`features/loop/`) adds the A–B loop commands to the Playback
  menu (`L` cycles: set A, set B, clear), jumps back to A when B is set so
  the loop starts at once, shows the loop as a green band on the seek bar
  and reports the points on screen.
- **screenshot** (`features/screenshot/`) adds "Save screenshot of the
  view" (`Ctrl+S`) and "…of the whole frame" (`Ctrl+Shift+S`) to the
  Picture menu, picks the file name (`<video>_HH-MM-SS.mmm.png`, never
  overwriting) in the chosen folder (default `~/Pictures/Tarkka`) and
  reports the result.
- **bookmarks** (`features/bookmarks/`) has the Bookmarks panel (`Ctrl+B`,
  a tab behind the transcript), the Bookmarks menu (`B`, `Shift+B` with a
  note, `PgDown`/`PgUp`, Export) and blue seek bar marks labelled with the
  notes. Jumps are exact. Storage is `tarkka.core.bookmarks` (below).

Two more show what is in the file
([ADR 0018](decisions/0017-media-information-and-audio-meter.md)):

- **media_info** (`features/media_info/`) opens and closes the media
  information window with `I` (View menu). `report.py` turns `MediaInfo`
  into sections of labelled values (and plain text for Copy) without Qt;
  `MediaInfoDialog` shows them as a tree, opens without taking the
  keyboard and follows `media_info_changed`.
- **audio_meter** (`features/audio_meter/`) puts a `LevelMeter` on the
  control bar: per channel a bright RMS bar, a dim peak bar beyond it and a
  mark at the highest peak, moved by `MeterBallistics` (instant rise,
  20 dB/s fall, mark held 1.5 s, -60 to 0 dBFS), or a status text ("no
  audio", "can't decode", "no output"). It announces the problem on the
  video once per file, explains itself when clicked, and switches metering
  off when hidden (View → Audio level meter).
- **audio** (`features/audio/`) has the Audio panel (`A`, a tab with
  Transcript and Bookmarks): the clean-up filters (a checkbox and two
  lists), the equalizer's presets, one vertical slider per band, the gains
  in dB and Reset, also in the Audio menu. It follows `equalizer_changed`
  and `audio_cleanup_changed`.
- **waveform** (`features/waveform/`) draws the loudness of the whole file
  on a timeline lane: from the centre line outwards on a dB scale (-60 to
  0 dBFS), the peak lighter and the RMS level darker (in one tone in low
  lanes, fading to two as the lane grows; ADR 0029), with the measuring
  progress or the reason for no levels at the top right. The lane is
  visible for media without a moving picture, and under videos when View →
  Waveform (`W`, remembered) is on. Its `LoudnessStore` measures only while
  the lane is visible.
- **speech** (`features/speech/`) adds Recognise speech, Stop, Speech
  models and Save transcript as SRT to the Subtitles menu, with the dialog
  that chooses the audio track, language, a translation into English,
  model and graphics card, and the Speech models window. It remembers the
  model and the card, and turns the card off when it fails. The work is
  done by `SpeechService` and `ModelManager` in `core/speech` (below).
- **ocr** (`features/ocr/`) adds Recognise text in image subtitles, Stop
  and Text recognition models to the Subtitles menu, and Recognise text…
  to the transcript panel for image tracks (a `TrackAction`), with the
  dialog that chooses the track and language and the models window. It
  remembers the language last chosen. The work is done by
  `TextRecognitionService` and `TextModelManager` in `core/ocr` (below).
- **transcript** also saves the panel's track as SRT (its options menu).

The picture feature shows the resolution when 1:1 is chosen
(`ZoomController.actual_size_shown`).

## Bookmarks

`tarkka.core.bookmarks` keeps a video's bookmarks in `<video
name>.tarkka.json` next to the video, written atomically, created with the
first bookmark and removed with the last
([ADR 0016](decisions/0016-bookmarks-next-to-the-video.md)). The file
records a content fingerprint (size and a hash of the first and last
megabyte, without the modification time). `locate()` reads the video's own
file; failing that, a file in the same folder with the same fingerprint
whose video is gone (the video was renamed), which it renames; failing
that, the fallback in `~/.local/share/tarkka/bookmarks/<fingerprint>.json`,
used when the video's folder cannot be written to. A file that cannot be
read is never overwritten. `BookmarkStore` runs these file operations in
one worker thread, in order, and posts results through a queued signal; a
generation number drops results for a video that is no longer open.
The format is specified in [bookmark-format.md](bookmark-format.md).
Fields Tarkka does not know are kept when it rewrites a file: top-level
and `video` fields in `BookmarkFile`/`Located.extra` and `video_extra`, a
bookmark's own in `Bookmark.extra`, so they stay with their bookmark
([ADR 0023](decisions/0023-bookmark-file-compatibility.md)).

## Loudness of a whole track

`tarkka.core.loudness` measures the loudness of an audio track for the
waveform ([ADR 0029](decisions/0029-waveform-overview-on-a-timeline-strip.md)).
`ffmpeg.measure()` runs FFmpeg on the stream mpv plays
(`AudioTrackInfo.stream_index`, mpv's `ff-index`): resampled to 48 kHz,
cut into 20 ms blocks of 960 samples, with `astats` reporting each block's
peak and RMS level over all channels. Timestamps are kept with `-copyts`,
read as whole samples (`pts`; `pts_time` loses precision past 10 000 s)
and shifted by `Player.start_time`, as for subtitles. Each frame takes the
block after the previous frame's; its timestamp moves it only when it is a
whole block or more away (a gap in the audio), because smaller differences
are timestamp jitter, as at Ogg Vorbis block switches. `Levels`
(`levels.py`) holds one byte per block and level, in 0.5 dB steps from
-100 dB (0 means silence or no data), and answers the loudest block in a
time range, which is what one pixel column shows.

`LoudnessStore` follows the player like `SubtitleStore`: for each file and
selected audio track it reads the cache or measures in a worker thread,
which posts batches of blocks through a queued signal with a generation
number. Results of an earlier file or track are dropped. External audio
tracks are not measured, and neither is anything without FFmpeg; the
store's status and message say why. `LoudnessCache` keeps the levels
compressed in `~/.cache/tarkka/loudness/`, under the subtitle cache's key
plus the stream number, and trims to 50 MB, least recently used first.

## Speech recognition

`tarkka.core.speech` makes transcripts with FFmpeg's `whisper` filter
([ADR 0034](decisions/0034-speech-recognition.md)). `models.py` lists the
models Tarkka offers, pinned to a Hugging Face revision with their SHA-256,
and `ModelStore` downloads (through a `.part` file, checked before it is
used) and deletes them in `~/.local/share/tarkka/models/`; `ModelManager`
runs one download at a time in a worker. `recognition.recognise()` runs
FFmpeg on one audio stream (`AudioTrackInfo.stream_index`) with `-copyts`,
the Silero voice model and JSON output on standard output, at a low
priority with two logical processors left free, in FFmpeg's own folder
(ggml also looks for backends in the current folder), and reads progress
from `-progress` on standard error. FFmpeg's time there stands still while
whisper.cpp recognises a piece of speech, so `ProgressEstimate` goes on at
the run's pace between its steps and stays below 100 % until FFmpeg
reports the end. It counts from FFmpeg's first report, since that time
does not follow `-copyts` (ADR 0034, follow-ups). `SpeechService` puts the lines into a
generated track of the `SubtitleStore` (key `speech`) as they come,
shifted by `Player.start_time`; the track is `READY` with an `activity`,
`progress` and `stop`, so the transcript panel lists and searches it while
it grows and offers Stop. Starting again replaces the track in its place
and asks for it with `SubtitleStore.request_track()`, which the transcript
panel follows. A finished transcript goes to `TranscriptCache`
(`<key>.speech.json` in the subtitle cache folder) and is added again when
the file is opened. The bundled FFmpeg's whisper filter has a patch that
skips audio without speech and one that adds beam search
(`packaging/patches/`); the Thorough model asks for beam search through
`SpeechModel.beam_size`, and an FFmpeg without that option decodes
greedily (ADR 0036). Like every generated
track, the store also gives the transcript to the player, which lists it
in the Subtitles menu for showing on the video (below).

Whisper can also translate the speech into English
([ADR 0039](decisions/0039-translating-speech-into-english.md)): the filter
gets `translate=1`, and only models whose `SpeechModel.translates` is set
are offered for it (large-v3-turbo writes the spoken language instead). The
translation is a track of its own (key `speech:en`, language tag `en`)
beside the transcript, cached apart from it (`<key>.speech-en.json`), so
that neither replaces the other; the filter still reports the spoken
language, which the track's title names.

Recognition can run on a graphics card with ggml's Vulkan backend
([ADR 0037](decisions/0037-speech-recognition-on-the-graphics-card.md)).
The packages bundle it in a `ggml-vulkan` folder next to FFmpeg, where ggml
does not look by itself; `recognition.vulkan_backend()` finds it, and only
a run on the card names it in `GGML_BACKEND_PATH` (removed from every other
run), relative to FFmpeg's folder, which is the run's current folder, so
that the path is ASCII wherever Tarkka lies. `GpuDevices`, owned by `SpeechService`, lists the cards once a
session when first asked: `find_gpu_devices()` runs FFmpeg with the backend
and without a model, and `parse_devices()` reads ggml's `ggml_vulkan: N =`
lines. A run on the card passes `use_gpu=true` and `gpu_device=N`.
whisper.cpp silently uses the processor when it cannot use the card, so
`recognise()` checks ggml's start-up lines on standard error when FFmpeg
first reports progress (the Vulkan backend loaded, the card listed under
the same number and name, no `whisper_backend_init_gpu` failure) and stops
FFmpeg with `GpuFailed` if anything is wrong; a failed exit on the card is
a `GpuFailed` too. `SpeechService` then drops the lines so far, runs again
on the processor (`fell_back`) and, if that works, reports `gpu_failed`.

## Text recognition

`tarkka.core.ocr` reads the text of image subtitle tracks with FFmpeg's
`ocr` filter, which the packages' FFmpeg has with Tesseract built in
([ADR 0038](decisions/0038-text-recognition-of-image-subtitles.md)).
`languages.py` lists the languages offered and maps track tags to model
names; `models.py` pins tessdata_fast's models to a commit with their
SHA-256, and `TextModelStore` keeps them in the speech models' folder under
`tessdata`, the filter's `datapath`. Downloads go through
`tarkka.core.downloads` (shared with the speech models), and
`TextModelManager` runs them one at a time with a queue, so that the models
window and a recognition never write the same file. `recognition.py` runs
one FFmpeg per track with `-copyts`: sub2video frames of the stream,
`premultiply,format=gray,negate`, `ocr` with an empty `whitelist`, then
`settb=AVTB` and `metadata=mode=print` to standard output, read by
`FrameReader` (times in microseconds; `pts_time` is too coarse far into a
recording). `CueBuilder` makes one cue of the frames with the same text,
ended by the next frame with other text. DVB tracks get `-canvas_size`
from the display definition segment in their first packets, or 720x576
(`canvas_size()`). Only the exit code tells a failure: FFmpeg reports
harmless errors for frames that share a time.
`TextRecognitionService` runs one track at a time into a generated track
keyed `text:<image track key>`, `READY` with an activity, progress and
Stop like the speech transcript; while a missing model downloads, the
activity says so. A finished track goes to `RecognisedTextCache`
(`<key>.text.json` in the subtitle cache folder, one entry per stream) and
is added again when the file is opened. Only embedded image tracks are
offered (`can_recognise()`).

## Subtitle subsystem

```
sources                                model                 consumers
───────                                ─────                 ─────────
embedded: ffprobe + ffmpeg (one pass) ┐
external: .srt parser / ffmpeg        ├─► SubtitleTrack[Cue] ─► SubtitleStore ─► transcript panel
features: SubtitleStore.add_track()   ┘                          │              search, seek bar marks
                                                                 └─► cache (JSON)
```

- `Cue` (`core/subtitles/model.py`): start, end, original text, plain text
  (formatting removed by `text.plain_text`).
- `SubtitleTrack`: key (`stream:<index>`, `file:<path>`, or chosen by a
  feature), kind, language, title, codec, status (loading, ready, failed,
  image, unsupported), progress, the engine's track id, and the cues sorted
  by start. Lookups by time use binary search over the start times, so
  following the video is cheap regardless of track length. `focus_index()`
  gives the line a transcript centres on: the one shown, or between lines
  the next one.
- `SubtitleStore` (`core/subtitles/store.py`) follows the player. On
  `file_loaded` it looks up the cache, or runs `ffprobe` and one `ffmpeg`
  pass in a worker thread ([ADR 0008](decisions/0008-subtitle-text-with-ffmpeg.md)).
  Every text stream is written as SRT into its own pipe, video is not
  decoded, and nothing is written to disk. Timestamps are kept as in the
  file (`-copyts`) and shifted by `Player.start_time`. External subtitle
  files are taken from the engine's track list. Workers post results through
  a queued signal; a generation number discards results for a file that is
  no longer open, and opening another file kills the running FFmpeg.
- Features offer actions for some tracks with `add_track_action()`
  (`TrackAction`: a label, which tracks it applies to, and what it runs
  with a track's key); the transcript panel shows them as buttons under a
  track's message, as text recognition does for image tracks.
- Generated tracks (`add_track()`, the speech transcript, recognised text)
  are given to the player as SRT text with `Player.set_generated_subtitles()`,
  with their title and language, so they can be shown on the video and
  chosen in the Subtitles menu
  ([ADR 0035](decisions/0035-generated-subtitles-on-screen.md)). While a
  track has an `activity` the store sends it again every 3 s, otherwise at
  once after `track_changed()`. The engine lists it with `generated_key`
  set, which links it to the store's track; it is not listed twice. mpv
  gets it as a `memory://` subtitle file, replaced as a whole on each
  update; `MpvPlayer` makes one change at a time, waits for the track list
  to report it, and adds a shown track's new text before removing the old,
  so the selection stays. A track without cues is taken off the player; if
  it was shown and is still in the store (a recognition started again), the
  store selects it again when the player lists it with cues, unless another
  track was chosen meanwhile.
- The cache (`core/subtitles/cache.py`) keeps one JSON file per media file in
  `~/.cache/tarkka/subtitles/`, keyed by the file's size, modification time
  and a hash of its first and last megabyte, limited to 100 MB with least
  recently used entries removed first.
- Editing recognised text ([ADR 0041](decisions/0041-editing-recognised-text.md)):
  the feature that makes a track lets it be edited with
  `SubtitleTrack.allow_editing()`, giving the recognised cues and a
  callback that names the track and keeps its edits. `SubtitleStore.edit_track()`
  gives an editable track (allowed, complete) a new cue list made by
  `core/subtitles/edits.py` (`with_line_text()`, `with_spans_replaced()`
  for the search hits' spans, optionally with each hit's capitals
  (`matched_case()`), `without_lines()`; all keep the untouched
  cues as they are), records the step in an
  `EditHistory` for `undo()` and `redo()`, and reports it as any change.
  The history is cleared when another file opens and drops the steps of a
  track that is replaced or removed. The speech and text recognition
  services keep edited tracks, with their recognised cues, in the data
  folder (`edits/`, named by `content_key()`, the content fingerprint that
  bookmarks use), saved in order by an `OrderedWriter` (one worker
  thread), and open a file with an edited track before a cached one. The
  Transcript panel's `CueListModel.show_changed_cues()` updates only the
  rows whose cues changed, compared by identity, so the list keeps its
  place. Replacing and deleting the hits act on the panel's track only,
  with the hits of its last search; restoring is an edit back to the
  track's recognised cues, so Undo takes it back too.
- Search (`core/subtitles/search.py`) is a case-insensitive substring match
  over plain text, with whitespace and line breaks collapsed and case folded
  (`text.NormalisedText` maps matches back for highlighting). A query in
  double quotes (`parse_query()`) is found only as a whole word, with no
  letter or digit right before or after it; `parse_alternatives()` splits a
  query at `|` into such queries, and a line's spans from all of them are
  merged for highlighting (`merge_spans()`). `next_hit()` and
  `previous_hit()` compare jump targets (line start minus pre-roll) with the
  position, so repeated presses move on even though a jump lands early.
- Watched words (`core/subtitles/watch.py`,
  [ADR 0040](decisions/0040-watched-words-and-word-statistics.md)):
  `parse_watch_list()` reads one entry per line, each a query as above.
  `find_watched()` joins a part of a track's lines with a separator no
  entry contains, folds them at once (`FoldedLines`) and finds each entry
  with `str.find`, mapping matches back to lines by their offsets: the same
  lines as the search at a fraction of its cost, since folding line by line
  in Python is what costs. `WordWatcher` follows the store on the GUI
  thread: each ready track whose lines changed (a new list or more lines)
  is matched 2000 lines per turn of the event loop, a growing track
  (with an `activity`) at most once a second; `changed` reports new hits,
  `settled` that nothing is left to match and `SubtitleStore.loading` is
  false (the embedded tracks and subtitle files have been read).
- Word statistics (`core/subtitles/words.py`,
  [ADR 0040](decisions/0040-watched-words-and-word-statistics.md)):
  `count_words()` counts runs of letters and digits (joined by an inner
  hyphen or apostrophe, a colon ending dropped) case folded, keeping each
  word's most common spelling. `stop_words()` reads Snowball's lists from
  `resources/stopwords/` (BSD-3-Clause, with their licence) and adds
  spoken forms (`SPOKEN_WORDS`). `snowball_language()` maps a track's tag
  to Snowball's language name with `QLocale` on the GUI thread;
  `count_track()` guesses the language of an untagged track from the share
  of each list's stop words, overrides a tag that another language's stop
  words outnumber twice, and stems the forms with `snowballstemmer`
  (imported on first use, in the worker: it takes 0.1 s).
  `word_entries()` drops common and hidden words, then groups the rest by
  stem. `WordCounter` runs `count_track()` in a thread on plain strings
  and posts the `WordCount` through a queued signal with a generation
  number; a newer count cancels the older one, whose result is dropped
  (ADR 0028).

## Diagnostics

`tarkka/diagnostics.py` is set up in `app.py` right after the application
object is created. It sends Python logging (including mpv's messages), Qt's
own messages and uncaught exceptions (also from Qt slots) to the terminal and
to a rotating log file. `faulthandler` writes the stacks of all threads to a
crash file on a hard crash, and on demand with `kill -USR1 <pid>` when the
program hangs. Problems can then be investigated even after the terminal is
closed. On Windows an unhandled-exception filter writes the crash file
instead of `faulthandler`, whose handler also fires on exceptions that
libraries raise and handle themselves ([ADR 0018](decisions/0018-release-builds.md)).

mpv's built-in Lua scripts (OSC, stats, console, …) are not loaded; the
Qt interface replaces them.

Ctrl+C in the terminal closes the window cleanly (a second Ctrl+C kills the
process). The signal handler only schedules the close: Python runs signal
handlers between any two bytecodes of the main thread, for example in the
middle of painting a frame, and shutting mpv down there crashes.

## Desktop integration

`QGuiApplication.setDesktopFileName()` is not called yet. When it is set, Qt
registers the application with the desktop portal, which fails with a warning
unless a matching `tarkka.desktop` file is installed. The AppImage carries a
desktop file but does not install it; once a package installs one, the name
is set before the `QApplication` is created. The window icon is
`tarkka/resources/tarkka.svg`.

## Release builds

`packaging/build.py` builds a PyInstaller one-folder bundle for the current
platform and packages it as a Windows zip or a Linux AppImage
([ADR 0018](decisions/0018-release-builds.md)); `.github/workflows/release-builds.yml`
runs it. Bundled native files are libmpv, `ffmpeg` and `ffprobe` (with their
libraries on Linux). In a bundle:

- `tarkka.core.bundle` knows the bundle folders (the executable's folder and
  PyInstaller's `_internal`). `FfmpegTools.find()` looks there before `PATH`.
- `tarkka.backends.mpv.library` makes python-mpv load the bundled libmpv; the
  `tarkka.backends.mpv` package imports it before anything imports `mpv`.
- On Linux the launcher sets `LD_LIBRARY_PATH` to the bundle and restarts
  itself. `app.main()` restores the user's value at once (the loader has
  already read it), so programs Tarkka starts see the user's environment;
  bundled programs get the bundle's library folder explicitly
  (`bundle.program_env()`).
- `tarkka --system-info` reports versions and where libmpv, the FFmpeg
  libraries and programs and Tarkka's files are; the build runs it as a
  check.

## Settings and data locations

Locations come from `QStandardPaths`, so other platforms use their own
folders; `tarkka --system-info` lists them.

| What | Where (Linux) |
|------|---------------|
| Settings | `~/.config/tarkka/tarkka.conf` (`QSettings`) |
| Log and crash files | `~/.local/state/tarkka/tarkka.log`, `crash.log` |
| Extracted subtitles | `~/.cache/tarkka/subtitles/` (JSON, at most 100 MB) |
| Measured waveforms | `~/.cache/tarkka/loudness/` (at most 50 MB) |
| Bookmarks | `<video name>.tarkka.json` next to the video; `~/.local/share/tarkka/bookmarks/` when its folder is not writable |
| Screenshots | `~/Pictures/Tarkka/` (changeable in the Picture menu) |

## Testing

- `tests/` uses pytest and pytest-qt with the Qt `offscreen` platform, so tests
  need no visible display.
- Unit tests cover `core`. UI and feature tests use `tests/fakes.py`'s
  `FakePlayer`, which implements `Player` without libmpv. Integration tests
  (marker `integration`) drive the real mpv backend and FFmpeg against short
  clips that FFmpeg generates on the fly, including clips with embedded
  subtitle tracks and shifted timestamps; no media files are stored in the
  repository. FFmpeg cannot make bitmap subtitles from text, so
  `tests/vobsub.py` writes DVD subtitles (VobSub `.idx`/`.sub`), bars or
  text drawn with Qt, that FFmpeg then muxes into a clip as `dvd_subtitle`
  tracks or turns into `dvb_subtitle` ones
  ([ADR 0038](decisions/0038-text-recognition-of-image-subtitles.md)).
- The `offscreen` platform cannot composite a `QOpenGLWidget` into its window,
  so tests check rendering with `QOpenGLWidget.grabFramebuffer()`. Checking the
  composited window needs a real display (`QT_QPA_PLATFORM=xcb`).
- `.github/workflows/tests.yml` runs the whole suite under Xvfb (Mesa's
  llvmpipe, no GPU) and ruff on every pull request into `main` and every push
  to `main`. The release workflow tests the Windows-specific code when the
  packaging changes ([ADR 0018](decisions/0018-release-builds.md)).
- `scripts/make_sample_media.py` generates longer sample videos for manual
  testing: subtitle tracks, a dark frame for zoom and adjustments, and a 5.1
  file whose channels play at levels 6 dB apart, so the level meter shows a
  staircase in channel order, and files with image-based DVD and DVB
  subtitle tracks.
