# 0009. Transcript panel layout, jump pre-roll and search results

- Status: accepted
- Date: 2026-11-29

## Context

Phase 2 left three user-facing choices open: where the transcript panel sits
by default, whether the pre-roll before a jump applies to every jump, and
how search results relate to the transcript list.

## Decision

- **The panel docks on the right by default.** On a widescreen monitor a
  16:9 video leaves room at the side, and a tall panel shows more lines
  around the centred current line. The user can move, detach or hide it
  (`T`); the layout is remembered.
- **Every jump starts 1.5 s early by default:** search hits, `F3` /
  `Shift+F3`, and clicking a transcript line, so the lead-in is heard and
  the moment can be confirmed. The value is configurable (0 to 5 s) in the
  panel's options menu. Scrub mode is the exception: it lands exactly on the
  line's start, because there the picture at that line is what matters.
- **Search results are in the same panel, above the transcript,** in a
  splitter. They appear only while the search field has text. The
  transcript stays visible below, centres on the chosen hit and tints the
  lines that contain hits, so a hit can be seen in its wider context.

Supporting details:

- Between lines the transcript centres on the next line rather than the
  previous one. A jump with pre-roll usually lands in the gap before the
  target line, which is then already in the middle.
- "Next hit" counts from the current position using each hit's jump target,
  so pressing it repeatedly moves on even though each jump lands before its
  line. "Previous hit" first replays the hit being played, like a music
  player's previous button.
- Panel controls do not take keyboard focus except the search field, and
  clicking the video or a list takes focus away from it, so single-key
  shortcuts such as `Space` keep working.

## Follow-up 2026-12-13: scrubbing, the ends of the list, between lines

Scrub mode felt unfinished: while scrolling slowly, the mark flickered on
and off and jumped back and forth between two lines.

- **While scrubbing, the line in the middle is marked, not the line at the
  video's position.** The fast seeks go to the keyframe before the line's
  start; with a keyframe every 10 s, the sample file's lines landed 4 s
  early, inside the line before or in the gap. The mark followed those
  positions and came back to the right line with the exact seek 0.2 s
  after scrolling stopped, so slow scrolling with short pauses alternated
  between the two. A keyframe seek is now sent only when the line in the
  middle changes: scrolling a few pixels within the same line, after a
  pause, no longer sends the video back to the keyframe.
- **Room above the first line and below the last,** each half the list's
  height less half that line's height, so every line can reach the middle.
  Without it the first and last lines stayed at the edges while following,
  and scrub mode, which goes to the line in the middle, could not reach
  them at all. The view makes the room (a longer scroll range and a shifted
  drawing offset), not empty rows in the model, so clicks, search hits and
  row numbers are untouched. The room follows the list's current height,
  since Qt may lay the list out in the middle of a call such as `indexAt`,
  and the view puts the scroll value back after QListView's own layout,
  which sets a range without the room. The cost is a half-empty list at
  the start of a file.
- **Between lines, the line before keeps only the accent bar,** without
  the tinted background. A full mark would say that the line is on screen;
  no mark at all left nothing to go by in a long stretch without subtitles.
  The line centred between lines is still the next one, as above.
- **Line-by-line scrubbing is an option, off by default.** Whether a list
  that moves in whole lines feels better than smooth scrolling is a matter
  of taste and cannot be judged without trying both. With it a wheel notch
  moves exactly one line (finer wheels add up to a notch), the scroll bar's
  arrows move a line, and dragging and paging rest on whole lines. The
  video behaves the same in both modes: it goes to line starts, with one
  keyframe seek per change of line and an exact seek when scrolling stops;
  only the list moves differently.
- **A change of mark is repainted at once, without a layout.** QListView
  answers every `dataChanged` by laying out all its rows again and repaints
  them only after that layout, a paint later than a scroll made at the same
  moment. A scroll is drawn by moving the drawn picture, so for one frame
  the old line's mark moved up with the text before the new line was
  marked (visible frame by frame in a 60 fps screen recording). The model
  sends changes of mark with `MarksRole` as the only role, and the list
  then repaints those rows at once, without the layout. That also saves
  laying out every row at each change of line, about 10 ms for 2000 lines.

## Follow-up 2026-12-17: scrubbing media without a moving picture

Scrubbing an audio book while it played, the start of a line was often
heard twice, like a stutter, and the position marker stepped back a few
pixels. The keyframe seek went to the line's start and playback went on
from there; the exact seek when scrolling stopped, 0.2 s later, sent it
back to the same start. With libmpv the position stepped back 0.12–0.18 s
after every line change. A line that begins with a moment of silence hid
it, so it was heard only now and then.

- **Without a moving picture, scrubbing seeks exactly at once and nothing
  follows when scrolling stops.** An exact seek in audio decodes only a
  few frames of sound, as quick as a keyframe seek. The panel asks the
  player's media information (`has_moving_picture`), so an audio file with
  cover art counts as audio.
- **Video keeps both seeks.** A keyframe seek can land seconds before the
  line, and decoding from the keyframe to the exact frame at every change
  of line would make scrolling slow. What plays between the two seeks is
  the stretch before the line, which is heard once, not twice.

## Follow-up 2026-12-21: the player's controls take the keys too

After typing a search, a click on the waveform or the seek bar left the
keys in the search field, so `Space` typed a space instead of pausing;
only the video and the lists took the focus away (found in the 0.10.0
Windows check). The timeline strip and the control bar, with every
control in it (feature indicators included), now give the keys back to
the player when pressed, with any button. The panels' own controls (the
options button, the equalizer) leave the focus where it is: they belong
to the panel the user is working in.

## Consequences

- A user who wants the frame exactly at a line can set the pre-roll to
  "Exactly at the line" or use scrub mode.
- At most 500 hits are listed (all are marked on the seek bar), which keeps
  the results list fast for very common words.
