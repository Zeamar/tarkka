# 0029. A waveform overview on a timeline strip

- Status: accepted
- Date: 2026-12-07

## Context

P5.12 asks for a waveform overview: the loudness of the whole file along the
timeline, as in an audio editor, so that pauses and speech stand out in a
long recording and a click seeks there. It is useful for the audio of videos
as much as for audio files. Three questions had to be settled: how the
loudness is measured, where it is drawn, and whether the view is fixed to the
whole file or can be zoomed.

**Measuring.** FFmpeg's `astats` filter can report the peak and RMS level of
every block of samples (`astats=metadata=1:reset=1`, blocks cut with
`asetnsamples`, results printed with `ametadata=mode=print`). Measured on the
development machine (FFmpeg 6.1) with a 10-minute stereo AAC file at 48 kHz:

| Block                  | Time   |
|------------------------|-------:|
| decoding only          | 0.6 s  |
| 10 ms                  | 2.6 s  |
| 20 ms                  | 1.9 s  |
| 100 ms                 | 1.1 s  |

The cost is per block rather than per sample: `measure_overall` limits what
is reported, not what is computed. Reading raw samples into Python and
computing the levels there took as long (2.6 s with `math.sumprod`, which
needs Python 3.12) and gives no timestamps. Downmixing to mono first saves a
third but lets out-of-phase channels cancel.

**Placement.** The seek bar is about 30 pixels high and always shows the
whole file, so a waveform drawn into it cannot be zoomed, and the marks
already on it would cover it. A dock panel can be moved to a side, where a
timeline is too narrow. Between the picture and the control bar, a strip
has the window's full width and its time axis lines up with the seek bar's.
In an audio file the picture area is otherwise empty.

## Decision

**Measure with FFmpeg's `astats` in 20 ms blocks**, from the audio stream that
mpv plays (`ff-index` of the selected track), in a worker thread. The audio
is resampled to 48 kHz first and cut into blocks of 960 samples. The
stream's own rate cannot be trusted for the block size: FFmpeg reports
HE-AAC at half the rate it decodes to, and a block of the wrong length would
put every level at the wrong time. The peak and the RMS level are measured
over all channels together. Timestamps are kept with `-copyts` and shifted by
`Player.start_time`, as for subtitles (ADR 0008). They are read as whole
samples (`pts` after `asettb=1/48000`), not as `pts_time`, which FFmpeg
prints with six significant digits: from 10 000 s (2 h 46 min) on it has
only tenths of a second, and four blocks in five were lost. Even whole
samples jitter: in Ogg Vorbis, at each switch from long to short blocks
(which the encoder makes at sharp sounds, such as clicks), FFmpeg's
timestamps run 10 ms ahead of the samples for a frame or two, although no
audio is missing; a recording of three hours had 13 681 such places, and
placing frames by their timestamps left a block empty at some of them. The
frames follow each other, so each one takes the block after the previous
one's, and its timestamp moves it only when it is a whole block (20 ms) or
more away: a real gap in the audio, which then shows as one. The worker posts the
levels in batches as FFmpeg reports them, so the waveform fills in from the
start of the file while the rest is still being measured. 20 ms is fine
enough to see syllables when zoomed in and keeps a two-hour file at about
22 s on the development machine.

**Cache the levels** next to the subtitle cache (`tarkka/loudness` in the
user cache directory), under the same key (size, modification time and the
ends of the file) plus the stream index. Each level is one byte in 0.5 dB
steps from -100 dB, so two hours take about 700 KB before compression. The
cache keeps the most recently used 50 MB.

**Draw on a timeline strip owned by the window**, between the picture and the
control bar. The strip has what every timeline view needs: the playhead,
the seek bar's marks and ranges (bookmarks, search hits, the A–B loop),
click to seek, and zoom. Features add *lanes* to it with
`FeatureContext.add_timeline_lane()`; the waveform is a feature with one
lane. A lane only draws its content for a given time range, so another
feature can later draw, for example, subtitle lines under the waveform
without reading the waveform's data. The strip is hidden while no lane is
visible.

**Zoom like the picture** (ADR 0011, 0013): the strip starts with the whole
file; the mouse wheel zooms towards the cursor, dragging pans, a
double-click shows the whole file again. While zoomed, a thin overview lane
at the top shows the whole file with the zoomed range framed, like the
picture's overview inset (P3.2); a click in it moves the view there. During
playback a zoomed view scrolls to keep the playhead in sight. (Since the
follow-up "Following playback" of 2026-12-18, only when the user turns
that on.)

**Levels are drawn in dB**, -60 to 0 dB from the centre line outwards, the
peak lighter and the RMS level darker. On a linear scale a quiet recording
is a flat line and its pauses cannot be told from its speech. (The
follow-up of 2026-12-17 fits the scale to the file.)

**Audio files show the waveform in the picture area.** When the media has no
moving picture (no video track, or only a still image such as cover art),
the strip takes the picture area's place. Under a video, the strip is shown
when the user turns it on (View → Waveform, `W`); it is off by default,
since it takes height from the picture, and the choice is remembered.

**The user sets the heights.** Under a video the strip shares a vertical
splitter with the picture, so its top edge is dragged like the edge of a
side panel; the height is remembered. Filling the picture area, the strip
has a vertical slider at its right edge that narrows the lanes towards the
centre line (10–100 % of the height, remembered), for recordings whose
waveform is more readable when it does not reach the edges.

## Consequences

- The first time a long file is opened, its waveform takes some seconds per
  hour of audio to fill in; later openings read it from the cache at once.
- Without FFmpeg there is no waveform; the strip says so instead.
- Only audio inside the media file is measured. An external audio track
  that mpv loads from another file gets no waveform, and neither does a
  file that mpv plays from inside an archive (a ZIP file, possibly with a
  media file's name), which FFmpeg cannot open; the strip says that FFmpeg
  cannot read the audio.
- Cache entries of the first format (whose levels past 10 000 s were
  incomplete) are ignored and measured again.
- Choosing another audio track measures that track (and caches it
  separately).
- The strip mirrors the seek bar's marks, so features keep using
  `set_seekbar_markers()` and `set_seekbar_range()` and their marks appear
  in both places.

## Follow-up 2026-12-13: one tone in low lanes

The band of the peak beyond the RMS level is about 7 % of the lane's height
on each side for speech and film sound alike, measured over whole files. In
the strip under a video (96 pixels by default) it is therefore 6–7 pixels
wide and reads as a blurred, antialiased edge rather than as a level of its
own.

Lanes up to 120 pixels high now draw the peak in the tone of the RMS body,
so the whole waveform is one dark shape. From 220 pixels, where the band is
about 15 pixels wide, the two tones are drawn as before. In between, the
peak's tone fades from the body's to its own (eased at both ends), so it
does not pop in while the strip is dragged one pixel higher. The opacities
keep the body's tone the same at every height. Variants that switched
earlier (one tone up to 48 or 80 pixels) were compared on speech and film
sound at heights from 24 to 300 pixels and still showed a lighter edge,
if a faint one, in the default strip.

The overview of the whole file while zoomed (16 pixels) is always one
tone; audio files, whose waveform fills the picture area, usually show both
tones.

## Follow-up 2026-12-17: a scale fitted to the file

On the fixed scale, -60 to 0 dB, the background of a typical recording
took half the height. In a speech recording with noise at about -30 dB,
the noise was drawn at 50–57 % of the height and the speech at 70–90 %,
so the speech hardly stood out from it. An audio editor's linear
waveform draws the same noise at 3–5 %.

- **The default scale is fitted to the file ("automatic contrast").** It
  is a decibel scale from the file's background to its loudest moments.
  The background is the peak level that the quietest fifth of the sounding
  blocks stay under (lowered in the follow-up of 2026-12-18, halfway to the
  RMS levels'); the loudest moments are the level that all but a
  thousandth of them stay under, so a few clicks do not flatten the rest.
  Silent blocks (-90 dB and below: digital silence, or not measured yet)
  do not count. The scale covers at least 20 dB, so that sound without
  pauses, such as music or a film's constant ambience, is not stretched
  over the whole height. On ten recordings (speech, an audio book, a long
  recording, three films, an animation and a TV show) the background came
  out at -20 to -45 dB and matched the noise or the pauses wherever there
  were any. Being a decibel scale, it still shows the speech of a quiet
  recording, the reason the waveform was drawn in dB in the first place.
- **Linear amplitude and the fixed decibel scale stay as choices,** in a
  menu that a right-click on the waveform opens; the choice is remembered.
  The linear scale, fitted to the same loudest moments, shows loudness as
  audio editors do: a soft sound next to speech, such as a murmur of
  assent, stays small there, while the contrast scale gives it more
  height. The fixed scale is the only one that shows how loud a recording
  really is. A right-click menu adds nothing to the menu bar for a choice
  that matters only while looking at the waveform. Lanes give the strip
  their actions with `TimelineLane.set_menu_actions()`, so the waveform
  stays a feature that uses only its `FeatureContext` (ADR 0007).
- **The scale follows the measuring.** `Levels` keeps the number of blocks
  at each peak byte up to date, so each repaint reads the span from 256
  counts instead of every block. While a long file is being measured, the
  scale can shift a little as the rest of the file comes in.

## Follow-up 2026-12-18: the background between the peaks and the RMS levels

On an old film broadcast on TV, the contrast scale drew the darker RMS
band almost nowhere: not in speech, not in music. The scale was fitted to
the peaks alone, and the RMS level lies below the peak by the crest
factor, measured per 20 ms block: a median of 8–10 dB on nine recordings,
13.5 dB on the film, whose soundtrack crackles. With the background at
the peaks' quietest fifth, 90 % of the film's RMS levels stayed under the
centre line, and on five of the other nine at least half of them did.

- **The background lies halfway between the peaks' quietest fifth and the
  RMS levels' quietest fifth.** `Levels` keeps the number of blocks at
  each RMS byte as it does for the peaks, so the span is still read from
  counts. In the background the peaks now draw a low band, 10–25 % of the
  height on the ten recordings, and the RMS level stays under the line;
  the RMS level of speech and music rises above it. On the film, the RMS
  level that nine blocks in ten stay under reaches 21 % of the height
  instead of none; on the others, the RMS band of speech grows a little
  and the background stays low, so speech still stands out.
- **Two other floors were drawn and set aside.** The RMS levels' quietest
  fifth alone shows the most of the RMS band, but it raises the
  background's peaks to about 20–40 % of the height, and speech stands out less
  from a noisy background, the reason the scale is fitted to the file. A
  floor fitted to the peaks, as before, keeps the background flattest but
  hides the RMS level wherever the peaks stand far above it.
- **The linear scale is unchanged.** Its RMS band is narrow because the
  RMS amplitude is a third to a fifth of the peak's; drawing it wider
  would misstate the amplitude, the linear scale's point.

## Follow-up 2026-12-18: following playback

Watching a film with the waveform zoomed in to about half a minute
turned out to be useful: small clicks show up, often where the background
noise changes, probably edits between takes. But the view had to be moved
by hand. The zoomed view did move on when the playhead ran off its right
edge, but only if the playhead had been in view: after zooming in with
the wheel somewhere else, or after looking elsewhere, it never followed
again. A seek out of view, on the other hand, moved the view even when
the user had put it somewhere on purpose. Audio editors can fight the
user the other way round: Audacity, playing with the view pinned to the
playhead, keeps re-centring it while the user drags the waveform back and
forth.

- **Follow playback is a choice, off by default,** in the right-click
  menu below the lanes' own actions (the waveform's scales), and it is
  remembered (`timeline/follow`). It belongs to the strip, which adds it
  to the menu itself: it moves every lane, so it is not a lane's action,
  and features keep using only their `FeatureContext` (ADR 0007). Off, a
  zoomed view moves only when the user moves it, neither with playback
  nor on seeks; the overview shows where the playhead is, and a click
  there takes the view to it.
- **Following turns pages.** When playback runs off the right edge, the
  view moves on so that the playhead is a tenth of the width from the left
  edge, which keeps the end of the previous page in sight. A seek out of
  view centres the view on the new place; turning following on brings
  the playhead into view at once.
- **Moving the view by hand pauses following:** dragging it, the wheel
  and the overview. Following resumes when the playhead is in the view
  again (playback reaches the view, or the user moves the view to it),
  after a seek, or when playback starts, so looking elsewhere while
  paused and pressing play brings the view back to the playhead. The
  A–B loop's jump back to its start is playback, not a seek: it does not
  end the pause, so the user can look elsewhere while a passage loops. A
  jump of the position counts as a seek from 1 s, or from 1 s times the
  speed when playing faster, since the positions are further apart then.
- **Smooth scrolling was tried and set aside.** It held the playhead in
  the middle of the view and moved the waveform under it. Tried on a
  three-hour TV recording (25 frames a second) with a 30-second view on a
  strip 1414 pixels wide, the waveform moved 47 pixels a second, 2 pixels
  (sometimes 1) at each position mpv reports, that is 25 times a second,
  which a 60 Hz screen shows unevenly. Moving by whole pixel columns
  kept the shape steady: moved by fractions of a column, each column's
  peak would be read from a slightly different stretch of audio and the
  shape would shimmer. Drawing the lanes three views wide at a time kept
  the cost down to 0.15 ms a repaint, plus 8 ms every two views; drawing
  the view anew at each position takes 4–5 ms at 1900 pixels, a tenth of
  the GUI thread, which is also mpv's render thread (ADR 0021). Paging
  costs 0.13 ms a repaint and 2.6 ms a page. What decided it was reading:
  a still waveform shows a click as a sharp line one pixel wide, and under
  a video the only thing moving beside the picture is the thin playhead,
  while a scrolling strip moves at the edge of sight all the time and
  draws the eye from the picture. Scrolling always shows the same stretch
  ahead; after a page turn, nine tenths of the view lie ahead too.

Consequences:

- Unless Follow playback is on, a zoomed view no longer moves by itself:
  in 0.9.0 it moved on when the playhead ran off it while in view, and
  to seeks out of view.
- Nothing marks following as paused; the playhead being out of view
  shows it, in the overview too.

## Follow-up 2026-12-21: a playhead that stands out

In the 0.10.0 check on Windows, the playhead was hard to find on a long
recording with hundreds of watched-word marks. It was a 2-pixel line in
the palette's highlight colour, Windows' accent blue, among violet marks,
blue bookmarks and the near-black waveform of a light theme. On the seek
bar the handle was hidden altogether where the marks lay close together,
because they were drawn over it.

- **The playhead is red (230, 30, 40), a colour that no mark uses,**
  rather than the highlight colour. Windows lets the user choose the
  accent colour, and it can be violet, blue or green like the marks.
- **An edge of the background's colour** (the palette's `Base`), one
  pixel on each side, keeps the line apart from whatever lies under it:
  the waveform, drawn in the text colour, and marks of any colour. Over
  the plain background the edge disappears and the red line stands alone.
  The line stays 2 pixels wide, 4 with its edges; an even width is centred
  on its time within half a pixel, which no one can see.
- **A triangle at each end** (12 × 7 pixels, outlined in the
  background's colour) makes the line easy to find among many lines of
  the same width. The overview, 16 pixels high, and a main view lower
  than three triangles get the line alone.
- Red is close to the orange of search hits; the edge and the triangles
  tell them apart. Three designs were drawn from the real widget, with a
  waveform and a few hundred marks in light and dark palettes, and
  compared: the highlight colour with the edge, the same with triangles,
  and red with both. Red with both stood out best.
- **The seek bar draws its handle over the marks.** The style draws the
  groove, then Tarkka draws the marks, and then the style draws the
  handle (two `drawComplexControl` calls with one sub-control each), so
  the handle shows where playback is however many marks lie under it.

Consequences:

- The playhead's colour no longer follows the theme. A theme setting, an
  idea for later, could let the user choose it along with the marks'
  colours.

## Follow-up 2026-12-23: a red handle on the seek bar

In the 0.11.0 check, the seek bar's handle was still hard to find in a
dark theme among many watched-word marks, though it was drawn over them.
Each style draws its own handle: Windows 11 a round one with a dot of the
accent colour in its middle, which reads as a hole showing the groove
under it; Fusion, on Linux, a rounded square in the button colour, which
is dark grey in a dark theme. A desktop's accent colour can also make the
played part of the groove close to the violet of the marks (a pink one
did on the development machine), so the end of the colour no longer
shows where the handle is. On an almost empty bar both were easy to see,
and in a light theme the handle's darker outline kept it apart.

Four designs were drawn from the real slider among dense marks in a dark
and a light palette: the style's handle, a red disc, the style's handle
with a red ring, and a disc in the text colour. The maintainer chose the
red disc:

- **The handle is a disc in the playhead's red** (230, 30, 40),
  `PLAYHEAD_COLOUR`, now defined with the seek bar and used by the
  waveform. Red means the same in both places: where playback is. The red
  is as large as the style's handle, and a 2-pixel edge in the
  background's colour (`Base`), like the playhead's, keeps it apart from
  marks of any colour and from the groove.
- **A 2-pixel rim of darker red** (185, 39, 46) between the red and the
  edge gives the flat disc some depth. Rims of 1 and 2 pixels were drawn
  inside and outside the red, and one with a highlight. Inside, the rim
  took a quarter of the bright red, and in a dark theme it merged with
  the background, so the handle only looked smaller. Outside, the red
  keeps its size and the handle grows by the rim; 1 pixel could hardly
  be seen at the real size, 2 pixels could. The highlight made a glossy
  bead, out of keeping with the rest of the window. Where the bar is too
  low for the rim and the edge round a large handle, the disc is made
  smaller to fit rather than cut off.
- **The rim and the edge reach 4 pixels past the style's handle**, and a
  style puts its handle at the very end of the bar at the start and the
  end, where the disc was cut off at the side (seen on Windows 11 before
  0.12 was released). The slider is drawn and measured `HANDLE_INSET`
  pixels narrower than the bar at each end, so the groove, the marks, the
  handle and the clicks move together; a click beside the groove still
  reaches the start or the end.
- **With nothing open** (the bar disabled, no duration) the style still
  draws its own handle, greyed with the bar: there is no position to show.
- Tarkka draws the disc itself, so the style's hover and press effects on
  the handle (the Windows 11 handle grows under the cursor) are gone. The
  hover time above the bar still shows where the cursor is.
- The disc in the text colour was the quieter choice, white in a dark
  theme and black in a light one; a red that matches the playhead was
  preferred, and a user's own colour is left for the theme idea above.
