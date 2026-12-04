# 0022. Closing the media without quitting

- Status: accepted
- Date: 2026-12-03

## Context

Tarkka is kept open for long stretches, one file after another. There was
no way back to the empty window except quitting, and features only reset
their per-file state when the next file finished loading: a file that failed
to open left the previous file's transcript and bookmarks in their panels,
although mpv had already ended that file.

The same release fixes a bug of this kind: after a file with image-based
DVD subtitles, a file without subtitles left the old tracks in the subtitle
menus. `MpvPlayer.load()` cleared its track list without reporting it, so the
new file's empty list compared equal and was not reported either.

## Decision

1. **`Player.unload()` and `Player.media_closed`.** Closing goes through the
   `Player` interface like everything else. `unload()` clears what belonged
   to the file and reports each part with its usual signal (duration 0, no
   subtitle tracks and no shown track, no video size, no A–B loop, no media
   information), then emits `media_closed`. Volume, mute, speed, image
   adjustments and audio metering stay: they are the user's settings, not
   the file's.
2. **One no-file state.** The window and every feature return to what they
   show after start-up on `media_closed`: window title, hint, disabled
   controls, empty subtitle menus, transcript, Bookmarks panel, media
   information, level meter and fitted zoom. The window also sets normal
   speed again, as it does when a file is opened. A file that fails to open
   (or fails while playing) emits `media_closed` too, before
   `error_occurred`, so the same reset applies.
3. **mpv: pause, then `stop`, when no renderer option change is under way.**
   The state is closed at once; the mpv calls go through
   `AsyncPropertySetter.when_idle()` (ADR 0021). Pausing first keeps the
   audio from running dry while mpv tears down the video output, as in
   `shutdown()`. A `load()` before the deferred stop has run cancels it.
   Reports from mpv about the file (position, duration, tracks, file-loaded,
   end-file errors) are ignored until the next `load()`, since some are
   still on their way when `unload()` returns.
4. **The next file plays, as after start-up.** `unload()` leaves mpv paused;
   the next `load()` unpauses. The video widget keeps its render context, so
   the next file opens without waiting for `render_context_ready`.
5. **The picture is black at once.** The video widget draws only when mpv
   asks for it and when its size or render target changes. mpv's last
   request can come before it lets go of the last frame, so the closed
   file's last frame stayed behind the hint, on a real display until the
   window was resized. `MpvPlayer` makes the widget blank when it forgets
   the file (on Close and when a file fails) and shows mpv's picture again
   on the next file's `file-loaded`. A blank widget still lets mpv render,
   so that mpv's video output never waits for a frame to be drawn, and
   then clears its framebuffer to black. During playback mpv leaves its own
   framebuffer bound after rendering; the widget binds its own before
   clearing.
6. **Nothing of the bookmarks is lost.** Saves already submitted run in
   order with what they were given. Bookmarks added while the video's file
   was still being read had not been saved yet; on Close (and when another
   video is opened) they are merged with the file and saved in the worker.
   An unreadable file is still never overwritten.
7. **`Ctrl+W`.** File → Close uses `Ctrl+W`, written out:
   `QKeySequence.StandardKey.Close` is `Ctrl+F4` alone on some desktops (and
   under Qt's offscreen platform). Nothing else used `Ctrl+W`.

## Consequences

- Features that keep per-file state must listen to `media_closed` as well
  as `file_loaded`; signals about cleared state are emitted only when the
  state changes, so receivers must not rely on a report at every load.
- An engine reporting a list (tracks, for example) must report it when it
  clears it, not only when the engine reports a new one.
- Closing a file in fullscreen stays in fullscreen and shows the hint.
- `test_render_thread.py` checks that closing during playback causes no
  stall and that the next file plays. The audio underrun that closing
  without pausing would cause needs a real audio device; a unit test checks
  that the pause comes first.
- Qt's offscreen platform never draws the widget on its own, so the tests
  cannot see a missing repaint. `test_closing_the_file_leaves_a_black_picture`
  draws the widget right after Close, while mpv still has the frame; it
  fails without the blank state and without binding the framebuffer.
