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

## Consequences

- A user who wants the frame exactly at a line can set the pre-roll to
  "Exactly at the line" or use scrub mode.
- At most 500 hits are listed (all are marked on the seek bar), which keeps
  the results list fast for very common words.
