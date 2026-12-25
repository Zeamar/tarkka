# Tarkka user guide

Everything Tarkka does, every keyboard shortcut, and where it keeps its
files. The [README](../README.md) has the short introduction and the
download instructions.

## Opening files

- Drop a file on the window, use File → Open (`Ctrl+O`), or give it on the
  command line: `tarkka video.mkv`.
- Subtitle files next to the video with the same name are shown
  automatically. Dropping a subtitle file on the window adds it to the
  current video.
- Practically every video and audio format plays, thanks to
  [mpv](https://mpv.io) and FFmpeg.
- Media inside a ZIP, RAR (also split into parts), 7z or ISO file plays
  without extracting it, also when the archive is named like a video.
  Encrypted archives do not open. The transcript of embedded subtitles
  and the waveform need the media file itself: extract it from the
  archive to get them.
- File → Close (`Ctrl+W`) closes the file and keeps the window open.

## Playback

- Play, pause and stop. Stop returns to the start and keeps the file loaded.
- Seek bar: click to jump, drag to scrub, hover to see the time.
- Volume and mute, remembered between sessions.
- Fullscreen with auto-hiding controls.
- Optional: resize the window to the video when opening a file (View menu).

## Subtitles and the transcript

- **Transcript panel**: the whole subtitle track as a list that follows the
  video with the current line centred, the first and last lines too; click a
  line to jump there. Between lines, the line just shown keeps a thin bar at
  its left edge, so a long stretch without subtitles does not lose your
  place. Scrolling by hand pauses following ("Resume following" brings it
  back). A line that a subtitle file splits into several cues with the same
  text, one after another, is listed once, as it is shown on the video.
- **Scrub mode** (the panel's options menu): scrolling moves the video to
  the line in the middle of the list instead, showing the picture at its
  start once you stop. With **Scrub line by line** the list moves a whole
  line at a time, one line per wheel notch, and the line in the middle is
  always the one the video goes to.
- **Subtitle search**: case-insensitive, matches inside words ("light" finds
  "daylight"). The lines with hits are listed with the lines around them and
  marked on the seek bar, and the count beside the field says how many hits
  there are, and in how many lines when a line has more than one ("9 hits in
  8 lines"). `F3`/`Shift+F3` jump from line to line, starting 1.5 s early
  (adjustable) so you hear the lead-in. Search one track or all of them.
  Put a word in double quotes to find it only as a whole word: `"art"`
  finds "art" and "art's" but not "party". Separate alternatives with `|`:
  `"colour" | "color"` finds the lines with either spelling.
- **Watched words** (Subtitles → Watched words…): a list of words and
  phrases, one per line, that Tarkka looks for in every file you open, in
  all its text tracks, also in speech transcripts and recognised text once
  you have made them. A passing mention of a subject you follow is then
  found without searching each file:
  - Words are found as the search finds them, also inside longer words
    ("computer" finds "microcomputer"); quotes ask for whole words, and
    alternatives joined with `|` make one entry. A phrase is found only as
    a whole: "Commodore 64" never matches a lone "64".
  - Lines with watched words are marked in violet on the seek bar (hover a
    mark to see which word) and with a violet bar at the right edge of the
    transcript line.
  - A row under the search field names the words found in the file, most
    lines first; words that do not fit are behind **+N more**. Click a word
    to search for it (in all tracks, if it was found outside the panel's).
  - `Ctrl+F3`/`Ctrl+Shift+F3` jump to the next or previous line with any
    watched word, in any track.
  - When a file's subtitles have been read and something was found, a
    message on the video names the words, once per file.
  - **Subtitles → Mark watched words** turns watching off and on; the list
    is kept. Watching never starts speech or text recognition by itself.
- **Words panel** (View → Words panel, a tab beside the Transcript): the
  words of the Transcript panel's track with their counts, to see what a
  film or a podcast talks about. It follows the Transcript panel's track,
  also a transcript while it is being recognised.
  - Click a word to search for it in the Transcript panel, which comes to
    the front; the Words tab keeps its place for the way back. The word is
    searched in quotes, as a whole word, and a group's forms (below) as
    alternatives, so the search finds the words counted.
  - Sort by count or alphabetically by clicking the column headers, and
    narrow the list with the filter field. The filter looks in every form
    of a group; a group listed for a form other than the one it shows names
    that form after it: "ing" lists "work (working)". The line at the
    bottom gives the number of words, of different words, of those listed,
    and the language.
  - Common words ("the", "and", and spoken forms such as "yeah" and
    "gonna") are hidden for the 17 languages that have a list (Snowball's
    stop words). The language comes from the track's language tag; a track
    without one, or with a tag its words clearly do not match, takes the
    language of its words ("English (guessed)"). Right-click a word and
    choose **Hide this word** to hide it too, in every file; **Show common
    words** (the options menu or the right-click menu) lists everything,
    hidden words greyed, and **Show this word again** brings one back.
  - **Group word forms** (on by default) counts the inflected forms of a
    word together, for the 35 languages Snowball stems: "work", "works",
    "worked" and "working" are one row, with its forms in the tooltip, and
    a click searches for exactly those forms
    (`"work" | "works" | "worked" | "working"`). The forms are joined by
    rules for word endings, not by a dictionary, so now and then two words
    share a row ("experience" and "experiment") and forms whose stem
    changes ("mouse", "mice") stay apart.
  - **Add to watched words** (right-click) adds the word, or a group's
    forms joined with `|`, to the watched words, without quotes so that
    longer forms are found too in other files. A form that contains
    another is left out: "work" also finds "working".
  - Words are runs of letters and digits, joined by a hyphen or an
    apostrophe ("VIC-20", "don't"); an ending after a colon, which Finnish
    adds to abbreviations and numbers, counts with its word ("C64:llä" as
    "C64"), and one-letter words are left out. The words
    are counted only while the panel is on screen, not while it is a tab
    behind another.
- Separate subtitle tracks for the screen and the panel (for example Finnish
  on screen, English in the panel). Image-based tracks (DVD, Blu-ray PGS,
  DVB) are shown on screen; their text can be recognised to make them
  searchable ([below](#text-in-image-subtitles)).
- **Save this track as SRT…** (the panel's options menu) writes the lines of
  the track shown in the panel as a subtitle file, by default next to the
  video with the video's name and the track's language (`film.fin.srt`).
- Subtitles inside the video are read in the background and cached, so
  reopening a file is instant.
- Tarkka uses the subtitles that are inside the video or next to it. It does
  not search for or download subtitles. For media without subtitles it can
  make a transcript from the speech (below).

## Speech recognition

Subtitles → Recognise speech… turns the speech of a video or a recording
into a transcript, which the Transcript panel lists, follows and searches
like subtitles. It runs on your own computer with OpenAI's Whisper models
(through whisper.cpp in FFmpeg); the audio is not sent anywhere.

- **Models.** Subtitles → Speech models… downloads a model once from
  Hugging Face; these and the text recognition models (below) are the only
  things Tarkka ever downloads. Fast (148 MB) is
  quick and good enough for clear English, Balanced (190 MB) is good for
  English, and Accurate (574 MB) is the one to use for most other
  languages, Finnish among them. Thorough (1.08 GB) is slower still but
  makes fewer errors in hard speech, such as casual talk, mumbling or
  people talking over each other, in languages other than English. The
  same window deletes a model and shows how much space they take; with
  the last model gone, the folder goes too.
- **Starting.** Choose the audio track, the language (taken from the
  track's language tag when it has one; otherwise detected from the first
  speech) and the model, and press Start. The transcript appears in the
  Transcript panel as **Speech (language)** and grows while the video plays;
  the panel switches to it and shows the progress and a Stop button (also
  Subtitles → Stop recognising speech). Stopping keeps the lines found so
  far. When the transcript is done, a message on the video says how long it
  took; the log file has the time too, with the model and the processor or
  card it ran on. Recognising the same file again replaces its transcript.
- **Translation into English.** For speech in a language you cannot read,
  choose **Text in: English (translated)**: Whisper writes the lines in
  English instead, and the transcript is called **Speech (Russian →
  English)**, for example. It is a transcript of its own, beside the one in
  the spoken language, so you can have both, search either and show either
  on the video; recognising again replaces only the one of the same kind.
  Thorough translates best and is chosen for you. Balanced is several times
  quicker but translates loosely, with misheard names and now and then a
  detail that was never said. Accurate cannot translate (it writes the
  spoken language instead), and Fast's translations are not worth reading,
  so neither is offered for it. Whisper translates only into English. The
  translation is for following what is said, not an exact translation.
- **On the video.** The transcript is also a subtitle track: choose
  **Speech (language)** in the Subtitles menu (or the control bar's
  subtitles button) to show it on the video. While recognition runs, it
  takes in the new lines every few seconds. If it was on the video when you
  start recognising again, the new transcript is shown there as its first
  lines come.
- **Speed.** By default, recognition uses the processor, leaving two of
  its threads free. With the Accurate model it takes roughly as long as
  the recording on a typical laptop, and a fraction of that on a fast
  desktop processor; Thorough takes one and a half to two times as long as
  Accurate, and the Fast and Balanced models are several times quicker.
- **Graphics card.** In the release packages, **Use the graphics card** in
  the Recognise speech dialog runs recognition on a graphics card through
  Vulkan, and the list next to it chooses the card. A dedicated card is
  many times faster than the processor: on a current mid-range card, an
  hour of recording takes about a minute and a half with Accurate. An
  integrated graphics chip, listed as such, is usually slower than the
  processor. The first run after installing Tarkka or updating the
  graphics driver takes a few seconds longer while the driver prepares the
  card's programs. The card computes with less precision, so a few words
  can come out differently than on the processor, but not worse on the
  whole. The choice is remembered; the cards are looked for only once it
  is made, so with the box off no graphics driver is used for recognition.
  If the card fails, recognition starts again on the processor, says why,
  and leaves the box off until you tick it again.
- **Saving.** A finished transcript is kept with the subtitle cache, so the
  file opens with it next time. Subtitles → Save transcript as SRT… writes
  it as a subtitle file, by default next to the video with the video's
  name, where players (Tarkka too) find it. When there is a translation
  too, it asks which to save, and suggests the video's name with `.en.srt`
  for the translation.
- **Accuracy.** Whisper recognises clear speech well, but it mishears some
  words and names, especially in slang or overlapping speech, and now and
  then writes a line that nobody said (a "Thank you." on music, a sentence
  twice). Use the transcript to find and follow speech, not as an exact
  record, or correct it ([below](#correcting-recognised-text)).
- Running from source, recognition needs an FFmpeg built with whisper.cpp
  (FFmpeg 8 or newer with `--enable-whisper`); the release packages have
  one. Media inside archives (ZIP, RAR, 7z, ISO) cannot be recognised.

## Text in image subtitles

DVDs, Blu-ray discs and TV broadcasts carry subtitles as pictures, which
cannot be listed or searched as they are. Tarkka can recognise their text
(OCR) on your own computer with Tesseract (through FFmpeg), and the text
then works like any subtitle track: the Transcript panel lists, follows and
searches it, and it can be shown on the video.

- **Starting.** With an image track in the Transcript panel, press
  **Recognise text…** under its message, or choose Subtitles → Recognise
  text in image subtitles…. Choose the track and its language (taken from
  the track's language tag; a track without one gets the language you chose
  last) and press Recognise. The text appears in the panel as **Recognised
  text** (with the track's title and language; the Subtitles menu names it
  the same way) and grows as it is read; a film's track takes from a few
  seconds to a minute. The panel shows the progress and a Stop button (also
  Subtitles → Stop recognising text), and stopping keeps the lines found so
  far. A track in which no text is found is not kept (some tracks on DVDs
  have no subtitles at all); a message on the video says so.
- **Models.** Each language needs its model, 0.4 to 10 MB (Finnish 7.9 MB,
  Swedish and English 4 MB), downloaded once from GitHub
  (tesseract-ocr/tessdata_fast). If the model is missing, the dialog says
  so and its button reads **Download and recognise**; the panel shows the
  download first. Subtitles → Text recognition models… lists the models on
  your computer with Delete, and downloads any of about a hundred languages
  beforehand, to have it at hand later.
- **Accuracy.** Clear subtitles are read nearly without errors; in the
  tests, fewer than one line in a hundred had a slip, such as "00" for the
  colloquial Finnish "oo", a small letter for a capital, or "|" for a
  dash. Some characters are missing from some models (the Finnish one has
  no "å" and no en dash, so a dialogue dash comes out as a hyphen).
- **Saving.** The text is kept with the subtitle cache, so the file opens
  with it next time. Save it as a subtitle file with **Save this track as
  SRT…** in the Transcript panel's options menu.
- Only tracks inside the video can be recognised, not separate image
  subtitle files (`.sub`/`.idx`, `.sup`). Subtitles burned into the picture
  are not recognised. Running from source, recognition needs an FFmpeg
  built with Tesseract (`--enable-libtesseract`); the release packages
  have one.

## Correcting recognised text

The text Tarkka recognises can be corrected in the Transcript panel: speech
transcripts, their translations and text recognised in image subtitles,
each on its own. The file's own subtitles cannot be edited; use a subtitle
editor such as Subtitle Edit or Aegisub for those, and for timing.

- **A line.** Double-click a line, or right-click it and choose **Edit
  line…**, to correct its text; `Ctrl+Enter` or OK keeps it. The first
  click still jumps to the line. Emptying the text deletes the line, as
  **Delete line** in the right-click menu does.
- **Replacing.** Search for what to correct, then choose Subtitles →
  **Replace hits…** (`Ctrl+H`, also in the right-click menu of a line or
  of the hit list). It says how many hits in how many lines it replaces,
  and puts the text you type in place of each hit: searching for
  `"Sean"` and replacing with "Shaun" corrects every whole word "Sean"
  and leaves "Seanna" alone. With **Match each hit's capitals**, on
  whenever the dialog opens, a hit that starts with a capital gets one
  and a hit in capitals gets the text in capitals: "shaun" replaces
  "Sean" at the start of a sentence with "Shaun" and "SEAN" with
  "SHAUN", and a name typed with its capital is used as typed. Turn it
  off to change the capitals themselves, such as "Internet" to
  "internet". A line left empty is deleted.
- **Deleting lines.** **Delete lines with hits** deletes every line with
  a hit, for example sound descriptions found with `[`, after asking: a
  short search word easily finds more than meant. Replacing and deleting
  act on the track shown in the panel only, also when **Search all
  tracks** is on.
- **Undo.** Subtitles → Undo (`Ctrl+Z`) takes back the last edit, and Redo
  (`Ctrl+Shift+Z` or `Ctrl+Y`) makes it again; the menu says what they
  would do, such as "Undo delete line". A replacement or a deletion of
  many lines is one step. They work until another file is opened. In the
  search field the keys undo typing instead.
- **Restore the recognised text**, in the panel's options menu, takes
  back every edit of the track shown, also those made before, after
  asking. Undo brings the edits back while the file is open.
- An edited track says so in its name, "Speech (English, edited)", and its
  corrected text is what is searched, marked, counted in the Words panel,
  shown on the video and saved as SRT.
- A track can be edited once its recognition has finished or been stopped.
  Recognising it again replaces it: Tarkka asks first, since the edits
  are lost.
- Edits are kept in `~/.local/share/tarkka/edits/`
  (`%LOCALAPPDATA%\tarkka\edits` on Windows), not in the cache, and the
  file opens with them next time, also after it has been copied or
  moved. Editing the file itself (for example writing new tags into it)
  loses them, as it loses the cached text; save the corrected track as
  SRT to keep it with the video.

## Zoom and picture

- **Zoom and pan**: the mouse wheel zooms towards the cursor, dragging moves
  the picture, middle-click fits the whole frame again. "1:1" shows one
  video pixel per screen pixel, and the resolution briefly on the video. An
  overview in the corner shows which part of the frame you are looking at;
  click it to move there. Text subtitles stay readable while zoomed.
- **Sharp or smooth scaling**: automatic by default (sharp pixels from 3:1
  on), or chosen by hand.
- **Picture panel**: brightness, contrast, gamma and saturation, always
  visible next to the video, working live during playback.

## Inspection tools

- **Frame stepping** forward and back; while paused the time shows
  milliseconds.
- **Playback speed** from 0.1× (slow motion) to 4×, with a speed button on
  the control bar.
- **A–B loop** to watch a moment over and over, shown on the seek bar.
- **Screenshots** of the view exactly as shown (zoomed and adjusted), or of
  the whole frame at full size, as PNG files.
- **Bookmarks with notes**: mark moments, jump between them, see them on the
  seek bar (hover for the note) and in the Bookmarks panel, export them as
  text. They are saved in a small file next to the video, so they travel
  with it.
- **Media information** (`I`): container, size, bitrate, codecs, the real
  resolution (stored and display size), frame rate, bit depth, colour
  properties, every audio and subtitle track. It says plainly when a file
  has no audio track or its audio cannot be decoded.
- **Waveform** of the whole file's loudness, to find speech, pauses and
  loud moments at a glance (see below).
- **Audio level meter** on the control bar, per channel. It measures the
  file's own signal, regardless of Tarkka's volume and mute, so you can
  tell a silent file from a muted or misrouted system. With the equalizer
  or the clean-up filters in use, it shows the level after them.

## Waveform

The waveform shows how loud the sound is over the whole file: where people
speak, where it is quiet, where something loud happens. An audio file
without a moving picture (only sound, perhaps with cover art) shows it in
place of the picture. Under a video it is off at first; View → Waveform
(`W`) shows it in a strip between the picture and the control bar, and
Tarkka remembers the choice. Drag the strip's top edge to make it higher or
lower, as with the side panels. In fullscreen the strip hides with the
control bar. In place of the picture, the slider at the right edge makes
the waveform lower, towards the centre line, if it reads better that way.
Both heights are remembered.

It is drawn from the centre line outwards. The lighter outline is the peak
level and the darker body the average (RMS) level. By default the scale
fits the file (automatic contrast): the background, its noise or pauses,
lies close to the centre line and the loudest moments reach the edges, so
speech stands out even in a noisy or quiet recording, and the darker body
shows speech and music even under the crackle of an old film. A
right-click on the
waveform offers two other scales: linear amplitude, as audio editors draw
it, where quiet sounds stay small; and fixed decibels, from -60 dB at the
centre to full scale at the edges, which shows how loud the recording
really is. Tarkka remembers the choice. A low waveform, such as the strip under a
video, is drawn in one tone, since there the outline would be only a few
pixels wide; it fades in as you make the strip higher. Bookmarks, search
hits, watched words and the A–B loop are marked on it as on the seek bar.
The red line with a small triangle at each end is the current position;
its light edge (dark in a dark theme) keeps it apart from the marks. The
seek bar's handle is red too.

On the waveform, a click jumps to that moment, the wheel zooms in and out
around the cursor, and dragging moves a zoomed view; a double-click shows
the whole file again. While zoomed, a thin overview of the whole file
appears at the top with a frame around the part shown; a click there moves
the view. A zoomed view stays where you put it, unless you turn on
**Follow playback** with a right-click on the waveform: then it turns a
page whenever playback reaches its right edge, and moves to where you
seek. Moving or zooming the view by hand pauses following, so you can look
elsewhere while playback goes on; it follows again once the playhead is
back in view, after a seek, or when you start playback. Tarkka remembers
the choice.

The waveform is measured with FFmpeg when a file is first shown with it,
which takes a few seconds for an hour of sound; it fills in from the start
while the rest is measured. The result is kept in Tarkka's cache, so the
next time it is there at once. Another audio track is measured on its own.
Audio from a separate file (an external audio track) is not measured, and
neither is media inside an archive (a ZIP file, perhaps named like a
video): it plays, but FFmpeg cannot read it. Extract the media file from
the archive to get its waveform.

## Audio

The **Audio panel** (`A`) makes speech and other sounds easier to hear.
Its **clean-up** filters remove what is in the way, and its **equalizer**
balances what is left.

Clean-up, each on its own:

- **Rumble: Cut below 80 Hz** removes low rumble such as traffic, wind and
  handling noise. Voices are hardly affected; the lowest notes of music
  are.
- **Mains hum: 50 Hz / 60 Hz** removes the hum of mains electricity and its
  overtones (up to four times the frequency). Mains electricity is 50 Hz in
  most of the world and 60 Hz in the Americas and parts of Asia; if one
  does not help, try the other.
- **Noise reduction: Light / Strong** lowers steady background noise such
  as hiss, by about 6 or 15 dB. It finds the noise by itself. Where a voice
  is quieter than the noise, it cannot tell them apart and lowers both, and
  strong reduction can make the sound dull, so start with Light. It learns
  the noise from pauses, so after a jump, or each time an A–B loop starts
  over, the noise can be heard until the next pause.

The equalizer has seven bands. The outer sliders are the bass
(below about 100 Hz) and treble (above about 8 kHz) controls; the five
between them raise or lower the ranges around 250 Hz, 500 Hz, 1 kHz,
2 kHz and 4 kHz. Each goes from -12 to +12 dB and works live during
playback. Reset, or Audio → Reset equalizer, sets every band back to 0, and
with the clean-up filters off the sound is then exactly as in the file.

**Presets** set all bands at once: *Clearer speech* (less bass, more
2–4 kHz, where the consonants are), *Less boom* (the booming low range of
small rooms and close microphones), *Less hiss* (softer high frequencies)
and *Flat*. Moving a slider afterwards shows the preset as *Custom*.
Presets never change the clean-up filters.

The panel starts as a tab beside Transcript and Bookmarks; `A` brings it to
the front, and pressing it again closes it and shows the transcript. The
equalizer and the clean-up filters stay as set when another file is opened,
but start flat and off each time Tarkka starts.

Some tips for speech: start with *Clearer speech*; turn on the rumble
filter for outdoor and handheld recordings, and the hum filter when a steady
low tone runs under everything. Raising a band makes loud passages louder
too; if they start to distort, turn the volume down.

## Keyboard shortcuts

Help → Keyboard shortcuts (`F1`) shows the shortcuts in a window, grouped
like the menus and written the way your platform writes keys. It is read
from the menus of the program you are running, so it always matches it. It
opens without taking the keyboard from the player, so you can try a key
while the list is open.

| Key | Action |
|-----|--------|
| `Space` | Play / pause |
| `S` | Stop (back to start) |
| `←` / `→` | Back / forward 5 s |
| `Shift+←` / `Shift+→` | Back / forward 1 s |
| `Ctrl+←` / `Ctrl+→` | Back / forward 30 s |
| `,` / `.` | Previous / next frame (pauses) |
| `X` / `C` | Slower / faster |
| `Z`, `Backspace` | Normal speed |
| `L` | A–B loop: set start, set end, clear |
| `↑` / `↓` | Volume up / down |
| `M` | Mute |
| `F`, `F11`, double-click | Fullscreen |
| `Esc` | Leave fullscreen |
| `T` | Show / hide the transcript panel |
| `Ctrl+F` | Search subtitles |
| `F3` / `Shift+F3` | Next / previous search hit |
| `Ctrl+F3` / `Ctrl+Shift+F3` | Next / previous watched word |
| `Ctrl+Z` / `Ctrl+Shift+Z`, `Ctrl+Y` | Undo / redo an edit of recognised text |
| `Ctrl+H` | Replace the search hits in the panel's recognised track |
| `+` / `-` | Zoom in / out |
| `0` | Fit the whole frame (reset zoom) |
| `1` | Actual size, 1:1 (shows the resolution) |
| `P` | Show / hide the Picture panel |
| `A` | Show / hide the Audio panel (clean-up, equalizer) |
| `W` | Show / hide the waveform under videos |
| `Ctrl+S` | Screenshot of the view (as shown) |
| `Ctrl+Shift+S` | Screenshot of the whole frame (full size) |
| `B` | Bookmark the current frame |
| `Shift+B` | Bookmark with a note |
| `PgDn` / `PgUp` | Next / previous bookmark |
| `Ctrl+B` | Show / hide the Bookmarks panel |
| `I` | Media information (open / close) |
| `Ctrl+O` | Open file |
| `Ctrl+W` | Close the file (the window stays open) |
| `Ctrl+Q` | Quit |
| `F1` | Keyboard shortcuts (this list, in a window) |

The panel keys (`T`, `P`, `Ctrl+B`, `A`, and the View menu) show a panel in front
of the other panels that share its place as tabs. A panel that is open but
behind another tab comes to the front first; the next press hides it.

In the search field, `Enter` (or `↓`) goes to the next hit, `Shift+Enter` (or
`↑`) to the previous one, and `Esc` clears the search and returns the keys
to the player. `Esc` also clears the Words panel's filter. A click on the
video, a transcript line, the waveform or the controls under the video also
returns the keys, keeping the search.

Mouse on the video: a click plays or pauses (Playback menu: "Play / pause
with a click on the video" turns this off), the wheel zooms towards the
cursor, dragging with the left button pans while zoomed, the middle button
fits the whole frame again, and a double-click toggles fullscreen. Over the
seek bar, the time under the cursor is shown above it, with the note of a
bookmark when the cursor is on one. On the waveform, a click jumps, the wheel
zooms, dragging pans while zoomed, a double-click shows the whole file and a
right-click chooses the scale and turns Follow playback on or off.

## Command-line options

```bash
tarkka [options] [file]
```

`tarkka` stands for the program. From a terminal opened in its folder, that
is `tarkka.exe` on Windows (`.\tarkka.exe` in PowerShell) and
`./Tarkka-<version>-x86_64.AppImage` on Linux; run from source, it is
`.venv/bin/tarkka`.

| Option | Meaning |
|--------|---------|
| `--hwdec MODE` | Hardware decoding mode for mpv, e.g. `auto-safe`. Default `no` (software decoding, most reliable frames; see [ADR 0005](decisions/0005-software-decoding-by-default.md)). With hardware decoding, colour is scaled bilinearly to avoid a rendering fault ([ADR 0010](decisions/0010-bilinear-chroma-with-hardware-decoding.md)). The Windows package's libmpv is built without mpv's Direct3D support ([ADR 0024](decisions/0024-source-code-of-bundled-binaries.md)), so there only the copy-back modes work (`d3d11va-copy`, `dxva2-copy`; `auto-safe` picks one). |
| `--debug` | Verbose logging |
| `--system-info` | Show versions, where libmpv and FFmpeg were found and where Tarkka keeps its files (also in Help → System information) |
| `--version` | Show the version |

## Files and troubleshooting

The paths below are for Linux; on Windows, Help → System information shows
where the same files are (as does `--system-info`, see
[Command-line options](#command-line-options)). For a bug report, its Copy
button puts the whole report on the clipboard, and Open log folder shows the
log files.

- **Subtitle cache.** Text extracted from videos, finished speech
  transcripts and text recognised from image subtitles are kept in
  `~/.cache/tarkka/subtitles/` (at most 100 MB). It is safe to delete.
- **Edited text.** Corrections to recognised text are kept in
  `~/.local/share/tarkka/edits/`, in files named by the media file's
  content. Deleting them drops the corrections.
- **Speech models** are in `~/.local/share/tarkka/models/`
  (`%LOCALAPPDATA%\tarkka\models` on Windows), and **text recognition
  models** in its `tessdata` folder. Subtitles → Speech models… and Text
  recognition models… delete them; deleting the folders by hand is fine
  too.
- **Bookmark files.** A video's bookmarks are in `<video name>.tarkka.json`
  next to the video; keep it with the video when moving or backing it up.
  If the video's folder cannot be written to, they are in
  `~/.local/share/tarkka/bookmarks/` instead (the Bookmarks panel shows
  where). The file is JSON, [documented](bookmark-format.md) for use by
  other programs.
- **Screenshots** are saved in `~/Pictures/Tarkka/` unless another folder is
  chosen in the Picture menu.
- **Log files.** Everything printed to the terminal is also written to
  `~/.local/state/tarkka/tarkka.log` (the three previous logs are kept as
  `tarkka.log.1` … `.3`). Use `--debug` for more detail.
- **Crashes.** If the program crashes, the stacks of all threads are written to
  `~/.local/state/tarkka/crash.log`.
- **Hangs** (Linux). If the program stops responding, write its stacks to
  `crash.log` without stopping it, then include that file in a bug report:

  ```bash
  pkill -USR1 -f tarkka
  ```

- **Quitting from the terminal.** Ctrl+C closes the window cleanly and saves
  settings; pressing Ctrl+C a second time quits immediately.
- **"Tarkka cannot start" (OpenGL).** Tarkka draws the picture with OpenGL
  from the graphics driver. If the driver does not provide it, which
  usually happens after another program has crashed the graphics card,
  Tarkka says so instead of opening a black window. Restarting the
  computer usually helps. Until then, on Linux, Tarkka can draw with the
  processor instead of the graphics card (slower, but enough for most
  videos); start it from a terminal like this, with the AppImage's path in
  place of `tarkka` if you use the AppImage:

  ```bash
  __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json tarkka
  ```
