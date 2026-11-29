# 0015. Inspection tools: controls and defaults

- Status: accepted
- Date: 2026-11-29

## Context

Phase 4 adds frame stepping (P4.1), playback speed (P4.2), an A–B loop
(P4.3), screenshots (P4.4) and bookmarks (P4.5). Key bindings, speed steps,
the time display and the split between the core player and feature modules
were open (see the open questions in the requirements). The development
machine uses a Finnish keyboard layout, where `[`, `]`, `{` and `}` need
AltGr.

## Decision

- **Core and features.** Frame stepping and speed are basic transport, like
  seeking: they are part of `Player`, the Playback menu and the control bar,
  and work without any feature. The A–B loop, screenshots and bookmarks
  keep state of their own and are built-in features using only
  `FeatureContext` (ADR 0007). The context gained what they needed:
  coloured seek bar marks with labels shown on hover, a shaded seek bar
  range, a short on-screen message (`show_message`), and panels that start
  as a tab of another (`add_panel(..., tabbed=True)`).
- **Keys.** `.` and `,` step one frame forward and back (as in mpv and
  YouTube) and pause. `C` is faster, `X` slower, `Z` or `Backspace` normal
  speed (unshifted on common layouts). `L` cycles the loop: set A, set B,
  clear (as in mpv). `Ctrl+S` saves a screenshot of the view,
  `Ctrl+Shift+S` of the whole frame. `B` bookmarks the current frame,
  `Shift+B` with a note, `PgDown`/`PgUp` go to the next or previous
  bookmark, `Ctrl+B` shows the Bookmarks panel.
- **Speed** steps through 0.1, 0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3 and 4
  times. A button on the control bar shows the speed (bold while it is not
  1×) and offers the steps. Opening another file returns to normal speed.
  mpv keeps the pitch and mutes audio below 0.25×.
- **Time with milliseconds while paused** (`01:23.040`), whole seconds while
  playing, so frame steps show in the time display. The label has a fixed
  width, and playback must run for 0.3 s before the milliseconds go, so a
  frame step does not make the time flicker.
- **Loop.** Setting the end jumps back to the start, so the loop begins at
  once, as in VLC and with mpv's own `l`. mpv loops only when playback
  reaches the end from before it, and the end is set at the current
  position, which mpv has usually just passed. A loop end before its start
  swaps the two; an end on the start's frame is refused with a message; an
  end without a start loops from the beginning. Opening a file clears the
  loop. The loop is a green band on the seek bar.
- **Screenshots** (ADR 0014) are PNG files in `~/Pictures/Tarkka`, which the
  Picture menu can change and open, named after the video and the moment,
  such as `holiday_00-12-34.567.png` (`_frame` added for the whole frame,
  `-2` and so on when the name exists).
- **Messages** on top of the video (top left) confirm speed changes, loop
  points, screenshots and bookmarks, also in fullscreen.
- **Seek bar.** The whole height of the control bar takes clicks, in
  fullscreen down to the edge of the screen. The time under the cursor is a
  label above the bar instead of a tooltip: near the bottom of the screen
  Qt moved the tooltip window over the cursor, where it swallowed the next
  click.

## Consequences

- The control bar needs about 450 pixels; a window narrower than that is not
  possible, so very small videos cannot get a 1:1 window from "Resize
  window to video when opening".
- mpv counts `frame-step` commands and plays until it has shown that many
  frames. Key repeat is usually faster than the video's frame rate, so a
  held `.` built up a backlog that kept playing for seconds after release.
  Forward steps are therefore sent one at a time: presses while a step is
  under way (until the position moves on) are dropped. A held `.` now shows
  every frame, at about half speed for 25 fps material, and stops within a
  frame of release. `Space` plays at normal speed.
- Stepping back is an exact seek from the previous keyframe and is slower
  than stepping forward on long-GOP material; a held key goes back as fast
  as decoding allows.
- The on-screen messages are one shared place, so a feature's message
  replaces the previous one.
