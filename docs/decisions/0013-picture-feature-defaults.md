# 0013. Picture feature: controls and defaults

- Status: accepted
- Date: 2026-11-29

## Context

Phase 3 left user-facing choices open: double-click was already fullscreen
(P1.6) while P3.1 suggested it for resetting the zoom; where the
adjustments live; what the overview shows; whether adjustments are kept;
and the default scaling.

## Decision

- **Double-click stays fullscreen.** The zoom is reset with the middle
  button, `0` or the Fit button. Entering or leaving fullscreen keeps the
  zoom: the same part of the frame stays visible, larger or smaller.
- **Mouse and keys.** The wheel zooms towards the cursor, four notches
  doubling the size (touchpads zoom smoothly); the left button drags the
  picture while part of it is hidden (open/closed hand cursor). `+`/`=`
  and `-` zoom around the centre, `1` is 1:1, `P` shows or hides the
  Picture panel. The Picture menu repeats all commands.
- **Automatic scaling by default:** sharp pixels from 3 screen pixels per
  video pixel on, smooth below. The threshold is the real magnification,
  not the zoom relative to the fitted size (a 4K video fitted into a small
  window is below 1:1). Auto, Smooth and Sharp are offered; the choice is
  remembered.
- **Zoom per file.** Opening a file returns to the fitted view; Stop keeps
  the zoom (P1.1). When the window is resized the visible part of the frame
  stays the same, except that 1:1 stays 1:1.
- **One Picture panel, docked on the right under the transcript**: zoom
  readout ("Fit (79%)" or "250%", where 100% is 1:1), Fit and 1:1, the
  scaling choice, and brightness, contrast, gamma and saturation (−100 to
  100) with a value, a reset button each and Reset all. A reset button is
  enabled only while its value is not 0, so changed adjustments stand out.
  Panel controls take no keyboard focus. Like every panel it hides in
  fullscreen; `P` brings it back.
- **Adjustments last for the session.** They stay when another file is
  opened and are not saved between sessions.
- **The overview is an outline:** the frame's shape, the visible part and
  the magnification, in the top right corner (text subtitles are at the
  bottom), shown only while part of the frame is hidden. Clicking or
  dragging in it moves the view. It costs nothing and is always in step
  with the picture.
- **"Resize window to video when opening"** (View menu) is off by default,
  so P1.8 holds. When on, a newly opened video gets a window in which it
  shows at 1:1, limited to the screen.

## Consequences

- A thumbnail of the frame in the overview can be tried later. mpv's
  screenshots convert a frame in software on its core thread, so refreshing
  one during playback must be measured first, perhaps as an option
  ("outline" / "thumbnail").
- Without a mouse middle button the zoom is reset with `0`, the Fit button
  or the Picture menu.
