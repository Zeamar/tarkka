# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.12.0] - 2026-12-25

### Added

- Recognised text can be corrected: speech transcripts, their
  translations and text recognised in image subtitles. Double-click a line
  in the Transcript panel, or right-click it, to edit or delete it.
  Subtitles → Replace hits… (`Ctrl+H`) replaces what the search found,
  such as a name Whisper always mishears, keeping each hit's capitals if
  wanted, and Delete lines with hits deletes those lines. Undo (`Ctrl+Z`) and Redo take edits back and make
  them again, and the panel's options menu restores the recognised text.
  Tarkka keeps the edits for next time, and the corrected text is what is
  searched, shown on the video and saved as SRT.

### Changed

- The seek bar's handle is a red disc, like the waveform's playhead, with
  a darker red rim and an edge in the background's colour. The style's
  own handle, dark grey in a dark theme or a ring with a dot on
  Windows 11, was hard to find among many marks.
- The Transcript panel counts every hit, also several in one line: "9 hits
  in 8 lines", as the Replace hits dialog does. It counted the lines.
- Text subtitles are about a fifth larger, with a clearer outline. The
  newer mpv in the packages drew them a third smaller than older versions
  do; Tarkka now sets the style itself, so every mpv draws them alike.

## [0.11.0] - 2026-12-23

### Added

- A search can list alternatives separated by `|`: `"anna" | "antaa"`
  finds the lines with either word. A watched entry can hold them too.

### Changed

- A click on the waveform, the seek bar or another control under the
  video gives the keys back to the player after typing in the search field
  or the Words panel's filter, as a click on the video already did: `Space`
  then plays and pauses rather than typing a space.
- The current position on the waveform is a red line with an edge in the
  background's colour and a small triangle at each end, easy to find
  among hundreds of marks. It was a thin line in the theme's highlight
  colour, often blue like the bookmarks. On the seek bar the handle is now
  drawn over the marks, which hid it where they lay close together.
- A row the Words panel's filter lists for another of its group's forms
  names that form: "kel" lists "hetken (hetkellä)", where it listed
  "hetken" without showing why.

### Fixed

- A click on a group of word forms in the Words panel searches for
  exactly those forms. It searched for the beginning they share, which in
  Finnish is often a short piece such as "an" that is found inside many
  other words: 406 lines for a group of 12. **Add to watched words** adds
  a group's forms too, rather than that beginning.

## [0.10.0] - 2026-12-21

### Added

- **Watched words** (Subtitles → Watched words…): a list of words and
  phrases, such as the names of things you follow, that Tarkka looks for
  in every file it opens, in all its subtitle tracks and transcripts. Lines
  with them are marked in violet on the seek bar and in the Transcript
  panel, a row under the search field names the words found, `Ctrl+F3`
  jumps to the next one, and a message says what was found when a file
  opens. Subtitles → Mark watched words turns it off without emptying the
  list.
- A search in double quotes finds whole words only: `"art"` finds "art"
  but not "party".
- **Words panel** (View → Words panel, a tab beside the Transcript): the
  words of the transcript's track by count or alphabetically, to see what
  a film or a podcast talks about. Common words are hidden for 17
  languages, inflected forms are counted together ("tietokone",
  "tietokoneen", "tietokoneessa"), a filter narrows the list, and a click
  on a word searches for it in the Transcript panel. Right-click a word to
  hide it or to add it to the watched words.
- The zoomed waveform can follow playback: turn on **Follow playback**
  with a right-click on the waveform. The view then turns a page whenever
  playback reaches its right edge, and moves to where you seek. Moving or
  zooming it by hand pauses following, so you can look elsewhere while
  playback goes on, until the playhead is back in view, you seek or you
  start playback. Off, as by default, a zoomed waveform now stays where
  you put it; before, it moved on by itself only some of the time.

## [0.9.0] - 2026-12-18

### Added

- Speech recognition can translate the speech into English: choose
  **Text in: English (translated)** in the Recognise speech dialog. The
  translation comes as a transcript of its own, such as **Speech (Russian
  → English)**, beside the one in the spoken language, and is kept and
  saved as SRT apart from it. Thorough translates best and Balanced more
  quickly but loosely; Fast and Accurate do not translate.

### Changed

- The waveform fits its scale to the file: the background, its noise or
  pauses, lies close to the centre line and the loudest moments reach the
  edges, so speech stands out from the background, and the darker average
  level shows speech and music even under the crackle of an old film's
  soundtrack. Before, the background of a typical recording filled about
  half the height. A right-click on the waveform chooses a linear scale, as
  audio editors draw it, or the earlier fixed decibel scale instead.
- The Transcript panel lists a subtitle line once when the subtitle file
  repeats it in several back-to-back cues, as the video shows it. Search
  hits and the marks on the seek bar count it once too.

### Fixed

- Subtitles no longer grow and shrink slightly while a zoomed picture is
  dragged up or down at 2:1, 4:1 and the other exact zoom levels.

## [0.8.0] - 2026-12-17

Text recognition of image subtitles: the picture subtitles of DVDs, Blu-ray
discs and TV recordings become text that the Transcript panel lists and
searches. Scrub mode in the Transcript panel is steadier, File → Open lists
audio files, and on Windows speech recognition no longer crashes on
processors with Intel AMX.

### Added

- Text recognition (OCR) of image subtitles: the picture subtitles of DVDs,
  Blu-ray discs and TV recordings are read into text that the Transcript
  panel lists, follows and searches, and that can be shown on the video.
  Start it with Recognise text… in the Transcript panel or from the
  Subtitles menu. The language's model is downloaded on first use, or
  beforehand in Subtitles → Text recognition models…. The release packages'
  FFmpeg now includes Tesseract and is distributed under LGPL 3.0 or later.
- Transcript panel: "Save this track as SRT…" in the panel's options menu
  saves the lines of any track shown in the panel as a subtitle file.
- Help → System information has an Open log folder button, which shows the
  log files in the file manager.
- Transcript panel: "Scrub line by line" in the panel's options menu moves
  the list a whole line at a time in scrub mode, one line per wheel notch,
  so the line the video goes to is always exactly in the middle.
- When speech recognition is done, the message on the video says how long it
  took. The log records each recognition's model, the processor or card it
  ran on and its time, and now also a graphics card failure found before
  the recognition started (a missing Vulkan backend).

### Changed

- A low waveform, such as the strip under a video, is drawn in one tone. Its
  lighter peak outline was only a few pixels wide there and made the
  waveform look blurred. The outline fades in as the strip is made higher,
  and is fully shown from about 220 pixels.
- Transcript panel: between lines, the line just shown keeps a thin bar at
  its left edge, so the list still shows where the video is during a long
  stretch without subtitles.
- The Transcript panel keeps the first and last lines in the middle too,
  with empty room above the first line and below the last.

### Fixed

- When the graphics driver does not provide OpenGL, as after another
  program has crashed the graphics card, Tarkka says so and what helps,
  instead of opening a black window without menus. The user guide shows
  how to run Tarkka on Linux without the graphics card until a restart.
- Scrub mode in the Transcript panel: while scrolling, the mark flickered
  and jumped back and forth between two lines. It followed the fast seeks,
  which land at the keyframe before a line, often in the line before. The
  line in the middle of the list now stays marked, drawn in the same frame
  as the scroll, and the video moves only when that line changes.
- Scrub mode could not reach the first and last few lines of a transcript.
- Scrub mode in an audio file: the start of a line was often heard twice,
  like a stutter, and the position marker stepped back a little, since
  the exact seek when scrolling stopped went back to the start that
  playback had just left. Without a moving picture, scrubbing now goes
  exactly to the line's start at once.
- Starting speech recognition again switched the Transcript panel to the
  file's own subtitles and took the transcript off the video, so it had to
  be chosen again each time. The panel now shows the new transcript as soon
  as recognition starts, also the first time, and a transcript that was on
  the video is shown there again as its first lines come.
- Windows: speech recognition on the processor crashed every time on
  processors with Intel AMX (Xeon from Sapphire Rapids on), with "FFmpeg
  failed with exit code 3221226356". The fault was in ggml, the library
  that runs the speech models, which now frees that memory correctly.
- After a restart, the View menu showed panels that had been closed, such
  as Picture or Bookmarks, as checked, although they stayed closed. Their
  entries now match the panels from the start.
- File → Open listed only video files unless All files was chosen. It now
  starts with Media files, which lists both video and audio files, and has
  an Audio files choice too. The file types are shown by name only, without
  their extensions, so the dialog can be made much narrower.

## [0.7.0] - 2026-12-13

Speech recognition on the graphics card, many times faster than on the
processor with a dedicated card. On Windows, speech recognition now also
works when the user name has letters such as ä or ö, and its progress shows
for TV recordings too.

### Added

- Speech recognition on the graphics card: Use the graphics card in the
  Recognise speech dialog runs it through Vulkan on a card you choose,
  many times faster than on the processor with a dedicated card. It is off
  by default; if the card fails, recognition starts again on the
  processor.

### Changed

- Both packages: Qt 6.12.1 (was 6.12.0), a patch release, through
  PySide6 6.12.1.

### Fixed

- Speech recognition failed on Windows when the user name had letters such
  as ä or ö: whisper.cpp in the Windows package could not open a model from
  a folder whose path had letters outside ASCII, and the models are kept in
  the user's profile. It now opens them from any folder.
- The speech recognition progress stayed at 0 % for recordings whose
  timestamps start late, such as TV recordings, until the transcript was
  done.

## [0.6.0] - 2026-12-11

Speech recognition: a transcript for media without subtitles, made on your
own computer with OpenAI's Whisper models, which the Transcript panel
follows and searches while it grows and the video shows like subtitles.
Four models range from quick ones for clear English to a thorough one for
hard speech in other languages.

### Added

- Speech recognition for media without subtitles: Subtitles → Recognise
  speech… makes a transcript with OpenAI's Whisper models, on your own
  computer, which the Transcript panel shows, follows and searches while it
  grows, with its progress and a Stop button. The Subtitles menu shows it
  on the video, also while it grows. A finished transcript opens with the
  file next time and can be saved as SRT. Four models, from Fast to
  Thorough, are downloaded on request (148 MB to 1.08 GB) and deleted
  again in Subtitles → Speech models…; Thorough decodes with beam search
  for hard speech in languages other than English. The packages include
  whisper.cpp in their FFmpeg (P5.1, ADR 0034, ADR 0036).

## [0.5.0] - 2026-12-08

The first extensions of phase 5, for listening closely: an equalizer with
presets, clean-up filters for rumble, hum and noise, and a waveform of the
whole file. The Linux AppImage is less than half its size, and media
inside ZIP, RAR, 7z and ISO files plays again on both platforms.

### Added

- An audio equalizer with seven bands in a new Audio panel (`A`): the outer
  sliders are bass and treble, the five between them the ranges around
  250 Hz to 4 kHz, each from -12 to +12 dB, live during playback. Reset
  (also Audio → Reset equalizer) returns to the unaltered sound (P5.13,
  ADR 0025).
- Equalizer presets for listening (Clearer speech, Less boom, Less hiss)
  and clean-up filters in the Audio panel: cut low rumble, remove 50 or
  60 Hz mains hum, and reduce steady noise lightly or strongly (P5.14,
  ADR 0027).
- A waveform of the whole file's loudness. Audio files without a moving
  picture show it in place of the picture; under videos View → Waveform
  (`W`) shows it in a strip above the control bar, whose top edge can be
  dragged; in place of the picture a slider sets the waveform's height. It
  zooms with the wheel, pans by dragging, follows playback, shows the seek
  bar's marks, and a click jumps there. It is measured with FFmpeg once and
  cached (P5.12, ADR 0029).

### Changed

- The audio level meter measures after the equalizer and the clean-up
  filters, so it shows what they do.
- Closing a panel that is a tab (Bookmarks, Audio) with its key now shows
  the Transcript panel again, not whichever tab is next to it.
- FFmpeg's "h264: mmco: unref short failure", which some videos print after
  a seek, is no longer logged as an error: it is routine, and the picture is
  whole again from the next frames. It is still in the debug log.
- The Linux AppImage is less than half its size (69 MB instead of 151 MB):
  libmpv 0.42 and FFmpeg 9.1 are built from pinned sources with only what
  Tarkka uses, as for Windows, instead of Ubuntu's packages with all their
  libraries, and the bundled Python's libraries no longer carry debug
  information. Linux now has the same mpv and FFmpeg as Windows; VA-API
  finds the drivers on more distributions. Teletext subtitles and DVD and
  Blu-ray discs no longer play (ADR 0031, ADR 0032).
- Releases attach one source archive for the media libraries of both
  packages, `tarkka-<version>-media-sources.tar`, instead of a Windows one.
- Windows: GNU libiconv 1.19.1 (was 1.18), with a fix in its GB18030
  converter and support for Windows' UTF-8 setting; neither release lists
  a security fix.

### Fixed

- Media inside ZIP, RAR, 7z and ISO files plays again, also when the
  archive is named like a video. The Windows package had lost this in
  0.4.2 when its libmpv came to be built from source, and the AppImage
  would have lost it with its own build. libarchive 3.8.11 is bundled
  with liblzma and libbz2 linked in, so it never runs external programs.
  The waveform and the transcript of embedded subtitles still need the
  media file itself (ADR 0033).
- The audio dropout where the A–B loop jumps back from the end to the start
  is about a quarter as long on Linux with PipeWire (about 11 ms instead of
  43 ms). mpv always lets the audio run dry at the jump in a video file, so
  a short dropout remains (ADR 0026).
- A rare hang of the whole window: Python's garbage collector could free a
  Qt object on mpv's event thread or a worker thread, which deadlocked with
  the window. Garbage is now collected on the GUI thread only (ADR 0028).

## [0.4.3] - 2026-12-06

Two Help windows (keyboard shortcuts and system information), panels that
come to the front when their key shows them, and `Ctrl+Q` on Windows.

### Added

- Help → Keyboard shortcuts (`F1`): a window listing every shortcut,
  grouped like the menus. It is read from the menus themselves, so the
  shortcuts that features add are included and the list cannot fall out of
  date. An action with several keys shows them all, and `Esc` (leave
  fullscreen) is listed under "Other" (P1.13).
- Help → System information: the `--system-info` report (versions, where
  libmpv and FFmpeg were found, where Tarkka keeps its files) in a window
  with a Copy button, for bug reports without a terminal (P1.14). The bug
  form and the `README.txt` in the packages point to it.

### Fixed

- File → Quit had no key on Windows, although the user guide gave
  `Ctrl+Q`: it used Qt's standard Quit key, which Qt does not define on
  Windows. Quit is now `Ctrl+Q` on every platform.
- A panel shown again with its key or from the View menu opened behind the
  panel it shares a place with (Transcript and Bookmarks), so it seemed not
  to open. It now comes to the front. A panel that is open but behind the
  other tab comes to the front on the first press and hides on the next
  (P1.12).

## [0.4.2] - 2026-12-05

Windows media libraries built from source with their source attached, two
playback fixes, and a new README.

### Changed

- The README is now a short introduction for new users, with a
  screenshot. The full list of features, every shortcut and the
  troubleshooting notes are in `docs/user-guide.md`; running from source,
  the tests and releases in `docs/development.md`.
- The `README.txt` in the release packages no longer calls the build a test
  build. It links to the user guide and the issue tracker, and shows how to
  run `--system-info` on each platform; the build fills in the version in
  the AppImage's file name. The user guide explains the same.
- The Windows package bundles libmpv and FFmpeg built by the release
  workflow from pinned sources, instead of the builds published by mpv and
  gyan.dev, whose complete source cannot be identified. Each release
  attaches the sources and the build script as
  `tarkka-<version>-windows-sources.tar` (ADR 0024). The zip shrinks from
  184 MB to about 59 MB. Hardware decoding on Windows is limited to the
  copy-back modes (`--hwdec d3d11va-copy`; `auto-safe` picks it).
- Between releases the source carries the next version with `.dev0`
  (now `0.5.0.dev0`), so About, `--version` and builds made from it are not
  mistaken for the last release (ADR 0018, follow-up 2026-12-04).

### Fixed

- Clicking the seek bar no longer replays the first moment after the
  clicked point: the release of the button seeked to the clicked point a
  second time, after playback had already gone on from there. A click now
  seeks exactly at once; dragging still scrubs quickly and seeks exactly
  where the cursor rests or is released.
- Opening an audio file while a video was shown left the video's last frame
  on screen until the window was resized or moved. The picture is now black
  whenever the file has no video track.
- The third-party notices of the AppImage listed wrong Ubuntu packages:
  `libvulkan.so.1` as part of a web browser installed on the build machine
  (with that browser's copyright file), and Python's files as Ubuntu's
  Python, which is not the one bundled. A bundled file is now attributed to
  a package only if the package installed a file with the same content
  (ADR 0024).

## [0.4.1] - 2026-12-04

Fixes after 0.4.0, File → Close, and a documented bookmark file format.

### Added

- File → Close (`Ctrl+W`) closes the current file without quitting. The
  window returns to its state after start-up: the picture is black, title,
  seek bar marks and A–B loop, transcript, Bookmarks panel, media
  information, audio level meter, zoom and subtitle menus are cleared, the
  speed is normal again, and the next file plays as the first one would
  (ADR 0022).
- `scripts/make_sample_media.py` also creates `dvd-subtitles.mkv`, with
  three image-based DVD subtitle tracks. The tests use the same synthetic
  DVD subtitles.

### Changed

- Bookmark files keep fields this version of Tarkka does not know when it
  rewrites them: top-level and `video` fields as they were, a bookmark's
  fields with that bookmark (kept when its note is edited, dropped when it
  is deleted). New optional fields therefore keep format version 1, and
  older versions no longer delete them; a file with a newer version is
  still left alone. The format is documented in `docs/bookmark-format.md`
  (ADR 0023).

### Fixed

- The subtitle menus (menu bar and control bar) kept the previous file's
  tracks when a file without subtitles was opened, for example after a DVD
  rip with image-based subtitles.
- Image-based subtitle tracks (DVD, Blu-ray PGS, DVB) are now recognised in
  mpv's track list, by their codec: they are marked "[image]" in the
  subtitle menus and "image-based" in the media information. The mpv flag
  read before marks cover art, never subtitles. External image subtitle
  files (`.idx`/`.sub`, `.sup`) are listed in the transcript as image-based
  instead of failing to load as text.
- A file that cannot be played no longer leaves the previous file's
  transcript and bookmarks in the panels; mpv has ended that file too.
- Bookmarks added while a video's bookmark file was still being read were
  lost if another video was opened at once; they are now merged with the
  file and saved (also on File → Close).

## [0.4.0] - 2026-12-02

The first release, after phases 1–4.

### Added

- Release builds: a portable Windows zip and a Linux AppImage, both
  with libmpv and FFmpeg included, built by GitHub Actions. A version tag
  creates a draft release; each package lists its third-party components,
  their licences and where their source is (ADR 0018). Windows: libmpv
  0.42.0 (mpv's own build), FFmpeg 9.1 (gyan.dev essentials). Linux: mpv
  0.37 and FFmpeg 6.1 from Ubuntu 24.04; needs glibc 2.39 or newer.
- `--system-info` shows the versions, where libmpv and FFmpeg were found
  and where Tarkka keeps its log, cache and settings; it exits with status
  1 when libmpv or FFmpeg is missing.
- An application icon.
- FFmpeg is looked for next to the program before `PATH`, and its output is
  read in a way that also works on Windows, where it runs without a
  console window.
- mpv's built-in Lua scripts (on-screen controller, stats, console, …) are
  no longer loaded; Tarkka uses none of them. On Windows their LuaJIT
  errors, though handled, made the crash reporter dump all threads while
  they ran, which stalled playback and crashed the first Windows test
  build. Windows crash logs now record only real crashes (ADR 0018).
- Media information and audio diagnostics (phase 4):
  - Media information window (`I`, View menu): the file (container, size,
    duration, overall bitrate), each video track (codec, stored and display
    size, frame rate, pixel format and bit depth, colour matrix, primaries,
    transfer, range), each audio track (codec, channels, sample rate,
    language, audio output) and the subtitle tracks. "No audio track", audio
    that cannot be decoded and an audio device that could not be opened are
    marked. Copy puts the information on the clipboard as text.
  - 1:1 shows the video's resolution on screen, for example
    "1:1 · 1280 × 720", with the stored size when pixels are not square.
  - Audio level meter on the control bar, one bar per channel (RMS as a
    bright bar, the peak as a dim bar beyond it, and a mark held at the
    highest peak). It measures the file's audio before
    Tarkka's volume and mute, so a silent file can be told from a muted
    system. Without audible audio it says "no audio", "can't decode" or
    "no output", and the reason appears on the video when the file opens;
    clicking the meter reads out the levels. View → Audio level meter hides
    it.
  - Feature interface: `Player.media_info`, audio level metering, and a
    place for small widgets on the control bar.
  - `scripts/make_sample_media.py` also creates `surround.mkv`, 5.1 audio
    with each channel 6 dB quieter than the one before, for checking the
    meter's channel order. Meter bars have equal whole-pixel heights.
- Inspection tools (phase 4):
  - Frame step forward and back (`.` / `,`), which pauses. While paused the
    time shows milliseconds (`01:23.040`). Holding `.` shows one frame after
    another and stops as soon as the key is released.
  - Playback speed from 0.1× to 4× in steps: `C` faster, `X` slower, `Z` or
    `Backspace` normal. A speed button on the control bar shows the speed
    and offers the steps. Opening a file returns to normal speed.
  - A–B loop: `L` sets the start, then the end (playback jumps back to the
    start at once), then clears the loop; also in the Playback menu. The
    loop is shown on the seek bar.
  - Screenshots: `Ctrl+S` saves the view as shown (zoom, adjustments,
    subtitles), `Ctrl+Shift+S` the whole frame at full size with the
    adjustments. PNG files go to `~/Pictures/Tarkka` (changeable in the
    Picture menu), named after the video and the moment.
  - Bookmarks with notes: `B` bookmarks the current frame, `Shift+B` with a
    note, `PgDown`/`PgUp` jump between bookmarks exactly. The Bookmarks
    panel (`Ctrl+B`, a tab next to the transcript) lists them; click to
    jump, double-click to edit the note; Export writes them as text. Marks
    on the seek bar show the note on hover. Bookmarks are saved in a file
    next to the video (`video.mkv.tarkka.json`) and found again after the
    video is renamed.
  - Short messages on top of the video confirm these actions, also in
    fullscreen.
  - Feature interface: coloured and labelled seek bar marks, a shaded seek
    bar range, on-screen messages, and panels that start as a tab.
- Picture: zoom, pan and image adjustments (phase 3):
  - Mouse wheel zooms towards the cursor, dragging pans, middle-click or `0`
    fits the whole frame again; `+`/`-` zoom, `1` shows 1:1 (one video pixel
    per screen pixel, exact). Double-click still toggles fullscreen, which
    keeps the zoom.
  - Overview inset in the top right corner while zoomed: the visible part of
    the frame and the magnification; click or drag in it to move the view.
  - Scaling: Auto (smooth, sharp pixels from 3:1 on), Smooth or Sharp
    pixels, remembered between sessions.
  - Picture panel (`P`, under the transcript): zoom readout, Fit and 1:1,
    scaling, and brightness, contrast, gamma and saturation sliders with a
    value and reset each, plus Reset all; they work live during playback
    and last for the session.
  - Picture menu with all of these commands.
  - View → "Resize window to video when opening" (off by default).
  - Feature interface: `FeatureContext.video` gives features the video
    area's mouse events, overlays in its corners and its cursor.
- Subtitles as a searchable transcript (phase 2):
  - Text subtitle tracks inside the video are extracted in the background
    with FFmpeg in one pass (no video decoding, no temporary files) and
    cached in `~/.cache/tarkka/subtitles/` (100 MB, least recently used
    removed first).
  - External subtitle files (same name as the video, or dropped onto the
    window) join the same track list; legacy Windows-1252 `.srt` files are
    decoded correctly.
  - Transcript panel (right dock, `T`): follows the video with the current
    line centred, click a line to jump, scrolling by hand pauses following
    with a "Resume following" button, optional scrub mode.
  - Search (`Ctrl+F`): case-insensitive substring match ignoring formatting,
    hits listed with the surrounding lines and marked on the seek bar,
    `F3`/`Shift+F3` for next/previous hit, configurable pre-roll (default
    1.5 s), search in the panel's track or all tracks. At most 500 hits are
    listed, and a note at the end of the list says how many more there are
    (navigation and seek bar marks still cover every hit).
  - On-screen subtitle track chosen independently of the panel's track, from
    the new Subtitles menu or the subtitles button on the control bar;
    "Add subtitle file…" in the Subtitles menu.
  - Image-based subtitle tracks are listed and marked as not searchable.
- Feature module interface (`tarkka.features.api`): features add menu
  actions, dock panels and seek bar markers through a context object; the
  transcript is the first feature built on it. Panel layout is remembered and
  panels hide in fullscreen.
- Basic player (phase 1): play, pause, stop, seek bar with click-to-jump,
  scrubbing and time tooltip, volume and mute, fullscreen with auto-hiding
  controls, keyboard shortcuts.
- Open files by drag and drop, file dialog or command line. Dropped subtitle
  files are added to the current video; matching subtitle files next to the
  video are loaded automatically.
- Window geometry, volume, mute and last folder are remembered.
- libmpv backend drawing through the mpv render API into a `QOpenGLWidget`.
- Software decoding by default, `--hwdec` option for hardware decoding.
- Requirements, architecture and decision records in `docs/`.
- Tests (unit and integration, offscreen) and a sample media generator.
- Log file and crash dumps in `~/.local/state/tarkka/`; Qt messages and
  uncaught exceptions are logged too; `kill -USR1` dumps stacks of a hung
  program.
- Ctrl+C in the terminal closes the window cleanly.
- `scripts/privacy_check.py`: pre-push check for secrets and personal data in
  commits.
- A click on the video plays or pauses, as in web video players. Dragging
  still pans a zoomed picture: a press that moves further than a few pixels
  is no click. A double-click still toggles fullscreen and leaves playback
  as it was. "Play / pause with a click on the video" in the Playback menu
  turns it off; the choice is remembered.

### Fixed

- Without a GPU driver (Mesa's llvmpipe software renderer, for example in a
  virtual machine) the video and the full-frame screenshots could be black
  or striped with black lines, differently on each start. libmpv before 0.42
  leaves part of its scaler weight table uninitialised, which software
  renderers do not ignore. With a software renderer and such a libmpv,
  smooth scaling is now bilinear (ADR 0019).
- A file opened at once after start (for example from the command line)
  could be opened before the video widget was ready; a video without an
  audio track then failed with "the file contains no audio or video". The
  player now waits for the widget's video output.
- The seek bar took clicks only within the height of its handle; now the
  whole height of the control bar does, in fullscreen down to the screen
  edge.
- The time shown over the seek bar was a tooltip that, near the bottom of
  the screen, could cover the cursor and swallow the next click. It is now a
  label above the bar that never takes clicks.
- Text subtitles keep their size while the picture is zoomed in (mpv's
  default shrank them to a few pixels).
- Hardware decoding (`--hwdec`) no longer shows corrupted horizontal bands
  after seeks: when it is on, colour (chroma) is scaled bilinearly, which
  avoids a rendering fault with mpv's default scaler in Qt's OpenGL context.
  Software decoding stays the default.
- File → Open could leave the program unresponsive when the native GTK file
  dialog opened hidden behind other windows. Qt's own file dialog is used now.
- No more "Failed to register with host portal" warning at start-up.
- Calls into the player after shutdown are ignored instead of touching a
  freed mpv handle.
- No "Audio device underrun detected" warning when the window is closed
  during playback: playback is paused before mpv is shut down.
- No more misleading "OpenGL error INVALID_ENUM" messages from mpv: errors
  left in the OpenGL context by Qt are cleared before mpv renders.
- Picture adjustments and zooming no longer stall playback with libmpv 0.38
  and newer (the Windows build has 0.42): a moved slider updated the picture
  late and at a low frame rate, and adjusting or zooming could make the
  audio drop out ("Audio device underrun detected"). Since mpv 0.38 a
  renderer option change makes mpv wait for the GUI thread, which draws the
  video; Tarkka now changes these options without waiting for mpv, one at a
  time (ADR 0021).
- Zoomed views are exact at any size of the video area. When the magnified
  picture was cropped, mpv stretched it by up to a pixel over the view, so
  sharp 4:1 showed blocks three or four pixels high with grey rows in
  between, and 3:1 was uneven at every size. A cropped picture is now drawn
  into an offscreen target aligned to video pixels and copied pixel for
  pixel; text subtitles keep their size and place. With a fractional display
  scale (such as 150 %), mpv no longer leaves the last row or column of the
  video area undrawn (ADR 0020).
- On Windows the seek bar sat near the top of the control bar instead of in
  its middle, close to the video, so a click just above it could hit the
  video. The bar is taller than the slider so that it is easy to hit;
  Windows' style drew the slider at its top. It is now drawn in the middle
  with every style.
