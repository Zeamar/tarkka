# 0021. Renderer options are changed without waiting for mpv

- Status: accepted
- Date: 2026-12-01

## Context

Video is drawn with mpv's render API into a `QOpenGLWidget`
([ADR 0004](0004-mpv-render-api.md)), so the GUI thread is also mpv's
render thread. mpv's `render.h` says the render thread must never wait for
a libmpv call that is not marked "safe to be called from mpv render API
threads" (the synchronous `mpv_set_property()`, `mpv_get_property()` and
`mpv_command()` are not). If it does, deadlocks follow that mpv breaks with
timeouts: playback degrades and mpv logs, at its verbose level,
"mpv_render_context_render() not being called or stuck".

`MpvPlayer` made all its calls synchronously from the GUI thread. With
libmpv 0.37 (the development machine and the Linux AppImage) that was
harmless for the image adjustments and the scaler: mpv's video output picked
up those options by itself.

The Windows test build bundles libmpv 0.42. There, moving an adjustment
slider during playback updated the picture late and at a low frame rate, and
adjusting or zooming made the audio drop out now and then, with only "Audio
device underrun detected" in the log. The cause is in mpv 0.38, commit
531868fe0 ("player: ensure runtime updates of certain rendering options"):
it gave the equalizer options (`brightness`, `contrast`, `gamma`,
`saturation`, `hue`, …) and all options of the GPU renderer (`scale`,
`dscale`, `cscale`, …) the flag `UPDATE_VIDEO`. When such an option changes,
mpv's core calls the video output synchronously (`VOCTRL_UPDATE_RENDER_OPTS`)
and waits for the video output thread. During playback that thread is
usually inside a frame: it has handed the frame to the render thread, waits
for its display time, and then waits until the render thread has rendered it
(up to 200 ms). The render thread, waiting in `mpv_set_property()` for the
core, closes the circle; after 200 ms mpv gives up waiting. Meanwhile the
core's playback loop, which keeps the audio output's buffer filled, stands
still. Every slider step could cost up to 200 ms, also while paused (the
change triggers a redraw). The zoom's Auto scaling changes `scale` when the
scale crosses 3 ([ADR 0011](0011-zoom-and-pan-through-the-player.md)),
which explains the dropouts while zooming.

The Windows audio output is not the cause. mpv keeps at least
`audio-buffer` (0.2 s) queued for every audio output, WASAPI and PipeWire
alike; a stall of 200 ms empties it on any of them.

The stall can be reproduced without a GPU by driving mpv's software
renderer from the GUI thread (`tests/software_render.py`). On libmpv 0.37 a
synchronous read of `focused`, which also makes the core ask the video output
thread, stalls exactly like this, and a synchronous `brightness` change does
not; from 0.38 on the change stalls too (`tests/test_render_thread.py`, run
with libmpv 0.42 in the Windows build job).

## Decision

1. **Renderer options are set asynchronously.** Image adjustments and
   `scale` go through `AsyncPropertySetter`
   (`backends/mpv/async_setter.py`), which sends mpv's `set` command with
   python-mpv's `command_async()` (`mpv_command_node_async()`; the same
   as `mpv_set_property_async()`, which python-mpv does not offer). Both
   are safe on the render thread. The GUI thread returns at once and renders
   the frame that is waiting, the video output thread finishes it, and the
   core finishes the change: the core waits at most about one frame.
2. **One change at a time; the latest value wins.** Each change still costs
   the core up to a frame. A dragged slider produces values faster than
   that, and changes queued together would stall the core for one frame
   each, back to back ("Reset all" sends four). The setter sends the next
   change only when mpv has answered the previous one, and a newer value
   replaces a waiting value of the same property. Between changes the core
   gets its turn and refills the audio buffer.
3. **No synchronous call while a change is under way.** The core may be
   waiting for the next frame then, and a synchronous call from the GUI
   thread would close the circle again. Work that needs synchronous calls
   waits until mpv has answered and runs before the next change is sent:
   - zoom and pan, which stay synchronous so that no frame is drawn with
     only some of their four options set (only the latest view waits);
   - screenshots, which are then drawn with the adjustments and view set
     before them;
   - the level meter's readings ([ADR 0017](0017-media-information-and-audio-meter.md));
     during a long slider drag the meter is read once per answered change;
   - reading the media information and `video-out-params`.

   Other calls (seeking, pausing, volume, …) stay synchronous. They do not
   make the core wait for the video output, and they meet a change under
   way only by a coincidence within one frame; that costs at most one
   200 ms stall, as before.
4. **`audio-buffer` stays at mpv's default.** The buffer is not the cause;
   a larger one would only hide stalls and delay the level meter.
5. **The same on every libmpv version.** With 0.37 the changes are as quick
   as before, and one code path is tested everywhere.

## Consequences

- `set_adjustment()` and `set_scaling_mode()` return before mpv has applied
  the value; applied values are still reported with `adjustment_changed`,
  and values replaced before they were sent are never reported. The
  `Player` interface documents this; tests wait for the value.
- At the Auto threshold a frame may show the new zoom with the previous
  scaler.
- New renderer options set at runtime (for example a deband or shader
  switch) must go through `AsyncPropertySetter`, and new synchronous calls
  on busy paths must wait with `when_idle()`. The bilinear scalers for
  software OpenGL ([ADR 0019](0019-bilinear-scaling-with-software-opengl.md))
  are set synchronously: that happens when the render context first
  appears, before a file is opened, so no video output is active yet.
- The GUI thread still makes synchronous calls elsewhere. Following
  `render.h` fully would need every call to be asynchronous, or rendering on
  a thread of its own (`QOpenGLWidget` renders in the GUI thread). If stalls
  show up again, mpv's verbose message above points to them.
- `MpvVideoWidget` still renders with mpv's own timing
  (`block_for_target_time`): `render()` waits for the frame's display
  time, up to `video-timing-offset` (50 ms), on the GUI thread. That is
  unchanged and the same on every version; it is the next thing to look at
  if sliders still feel slow.

## Verification

Checked by hand with the Windows zip built from this change, on a Windows 11
machine with a slower CPU and integrated graphics: the picture follows the
adjustment sliders smoothly during playback, and the audio no longer drops
out while adjusting or zooming. The render thread tests pass with the
bundled libmpv 0.42 in the Windows build job.
