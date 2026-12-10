# 0035. Generated subtitles on screen as mpv memory subtitles

- Status: accepted
- Date: 2026-12-10

## Context

A recognised transcript (ADR 0034) was only listed in the Transcript
panel. Users also want to see it on the video, chosen in the Subtitles menu
like any other track, while recognition runs: without waiting for it to
finish, saving it as SRT and opening that file again.

The transcript lives in the `SubtitleStore` as a generated track, on
Tarkka's timeline (the file's timestamps minus `Player.start_time`,
ADR 0008). The Subtitles menu lists the engine's tracks, and mpv draws
subtitles with its own styling, so a track mpv knows is shown and chosen
like the others.

Ways considered:

1. **A temporary SRT file**, added with `sub-add` and reloaded with
   `sub-reload` as it grows. It writes to disk, needs cleaning up after a
   crash, and the store would take the file for a subtitle file of the
   media.
2. **Drawing the lines in Tarkka** (an overlay widget or mpv's
   `osd-overlay`). The lines would not follow mpv's subtitle settings and
   position, would need their own menu entry, and duplicate what mpv does.
3. **mpv's `memory://` protocol**: `sub-add memory://<SRT text>` adds a
   subtitle file whose content is the rest of the address. mpv 0.37 and
   0.42 both accept it; it is listed in `track-list` as an external
   `subrip` track whose `external-filename` is the whole address.

## Decision

Generated tracks go to mpv as `memory://` subtitles (option 3).

- `Player.set_generated_subtitles(key, title, srt)` adds or replaces a
  track Tarkka made, and `remove_generated_subtitles(key)` removes it.
  `SubtitleTrackInfo.generated_key` marks such tracks; their `path` is
  `None`. The tracks go with the media.
- `SubtitleStore` gives the player every generated track that has cues, as
  SRT on its own timeline, which is mpv's 0-based timeline: correct also
  for files whose timestamps do not start at zero. While the track has an
  activity (recognition runs) it sends it every 3 s, otherwise at once.
  The engine track is linked to the store's by `generated_key`, so the
  Transcript panel does not list it twice and follows it when it is shown.
- A memory subtitle cannot grow, so `MpvPlayer` replaces it as a whole. A
  shown track gets its new text first (`sub-add … select`) and loses the
  old one after, so the screen and the panel never see a moment without
  subtitles; a track that is not shown is added with `auto`, which lists it
  without showing it. mpv reports `track-list` before `sid`, so whether
  the track is shown is read from mpv, not from the last reported `sid`.
  One change is made at a time: the next waits until `track-list` shows
  the new track and the old one gone, since mpv may give the new track the
  old one's id. The address is never logged whole.
- The Subtitles menu updates its actions in place instead of rebuilding
  them, so an open menu does not flicker at each replacement.

## Consequences

- The transcript can be shown on the video from the first lines on, and
  it keeps the selection as it grows.
- Each replacement makes mpv parse the whole text: for two hours of lines
  (2 400 lines, 226 kB) `sub-add` takes 6–16 ms on the GUI thread, every
  3 s while recognition runs. It does not make mpv wait for the render
  thread (ADR 0021); `tests/test_render_thread.py` replaces a shown track
  of that length during playback without a stall.
- The track's id changes with each replacement; anything that keeps an
  engine track id across updates must follow `subtitle_tracks_changed`.
- Other generated tracks a future feature adds (translations, edited
  transcripts, P5.16) appear on screen the same way without more code.
