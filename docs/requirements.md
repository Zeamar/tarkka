# Requirements

This document collects what Tarkka should do and why. It is the reference for
deciding what belongs in the program and in which order it is built. Decisions
with a longer rationale are recorded in [`decisions/`](decisions/).

## Purpose

Tarkka is a video player meant as a **working tool**, not for evening movie
watching. Two situations drive the design:

1. **Finding a moment in a long video by what is said.** If you can roughly
   guess what is being talked about, a text search over the subtitles should
   take you there in seconds, and the surrounding dialogue should be visible
   so you can confirm it is the right place.
2. **Seeing what is actually in the picture.** When something important happens
   in a dark scene or is shown small, you should be able to brighten it and zoom
   into any part of the frame, while the video plays.

Ordinary player features are still needed, because the tool is used for
watching too: subtitle track selection, fullscreen, hiding panels and so on.

## Scope and principles

- **Linux first**, Windows and macOS later. No platform-specific shortcuts in
  the core.
- **Open source** (GPL-3.0-or-later, see
  [ADR 0003](decisions/0003-license-gpl-3.0-or-later.md)). Code, comments,
  documentation and UI text are in English.
- **No own codecs.** Decoding is delegated to libmpv/FFmpeg
  ([ADR 0001](decisions/0001-libmpv-as-playback-engine.md)). Supported formats
  are therefore whatever FFmpeg supports; new formats arrive by updating the
  library.
- **Modular from the start.** Features beyond basic playback are built as
  modules on the same interface that future plugins would use (see
  [architecture](architecture.md)).
- **Honest image processing.** Enhancements must not invent detail. Machine
  learning upscalers, if ever added, are optional and clearly labelled.

## Phases

Requirement IDs are stable; status is updated as work progresses.

### Phase 1 – Basic player

| ID | Requirement | Status |
|----|-------------|--------|
| P1.1 | Play, pause and stop. **Stop** pauses and returns to the start but keeps the file loaded (subtitle index, zoom and adjustments stay available). | done |
| P1.2 | Seek bar shows the position; clicking jumps directly to the clicked point (not page-wise); dragging scrubs with fast keyframe seeks and finishes with an exact seek on release. Hovering shows the time under the cursor. | done |
| P1.3 | Current time and duration are shown. Hours are shown when the video is an hour or longer. | done |
| P1.4 | Volume slider and mute. Volume and mute are remembered between sessions. | done |
| P1.5 | Open a file by dragging it onto the window, from a file dialog, or from the command line. Dropping a subtitle file adds it to the current video. | done |
| P1.6 | Fullscreen (double-click, `F`, `F11`; `Esc` leaves). In fullscreen the controls and cursor hide after a moment of inactivity and return on mouse movement. | done |
| P1.7 | Keyboard shortcuts for the basic actions (see the [user guide](user-guide.md)). | done |
| P1.8 | Window size and position are the user's: remembered between sessions and **not** changed when a video is opened. The video is scaled to fit its area, keeping the aspect ratio. | done |
| P1.9 | Subtitle files next to the video with the same base name (`video.srt`, `video.fi.srt`, …) are shown automatically. | done (mpv `sub-auto`) |
| P1.10 | A click on the video plays or pauses; it can be turned off in the Playback menu. Dragging is not a click (it pans a zoomed picture), and a double-click toggles fullscreen without changing whether the video plays. | done |
| P1.11 | **File → Close** (`Ctrl+W`) closes the current file without quitting: the window returns to its no-file state (title, seek bar marks and A–B loop, transcript, Bookmarks panel, media information, audio level meter, zoom, subtitle menus). Bookmarks already made are kept. A file that cannot be played also returns the window to this state. | done ([ADR 0022](decisions/0022-closing-the-media.md)) |
| P1.12 | Panels that share an area as tabs (Transcript and Bookmarks): showing a panel with its key or from the View menu brings it to the front, instead of opening it behind the panel that is already shown. Pressing the key of a panel that is open but behind another tab brings it to the front rather than closing it; the next press closes it. (Today the panels' toggle actions only show or hide the dock, so a reopened panel lands behind the other tab; `Ctrl+F` already brings the Transcript panel forward.) | done (the View menu actions and their keys; `Ctrl+F` already did this for the transcript) |
| P1.13 | **Help → Keyboard shortcuts**: a window listing the shortcuts, grouped like the menus. It is built from the program's own actions, so it cannot fall out of date. | done (`F1`; Esc, which only leaves fullscreen and is in no menu, is listed under "Other") |
| P1.14 | **Help → System information**: the `--system-info` report in a window with a Copy button, for bug reports without a terminal (the AppImage needs its full file name on the command line). | done |

### Phase 2 – Subtitles as a searchable transcript

| ID | Requirement | Status |
|----|-------------|--------|
| P2.1 | Text subtitle tracks embedded in the file are extracted in the background as soon as a video opens (FFmpeg, without decoding the video). The result is cached in the user cache directory, so reopening the same file is instant. No temporary files to clean up. | done ([ADR 0008](decisions/0008-subtitle-text-with-ffmpeg.md)) |
| P2.2 | External subtitle files (same base name in the same folder, or dropped onto the window) are loaded into the same model. | done |
| P2.3 | Transcript panel shows the whole subtitle track as a scrollable list. The panel follows the video and keeps the current line vertically centred. | done (the first and last lines too; between lines the line before keeps a mark) |
| P2.4 | Clicking a line seeks the video there. When the user scrolls the panel by hand, following pauses; a button resumes it. | done |
| P2.5 | Optional "scrub" mode: scrolling the panel moves the video. Uses keyframe seeks while scrolling and an exact seek once scrolling stops (~0.2 s), to avoid lag. | done (panel options menu; optionally line by line, [ADR 0009](decisions/0009-transcript-panel-defaults.md)) |
| P2.6 | Search: case-insensitive substring match by default (so "talo" also finds "talossa" – important for inflected languages such as Finnish); formatting tags are ignored. Results list shows the match with the lines before and after it. | done |
| P2.7 | Search hits are marked on the seek bar. `F3`/`Shift+F3` go to the next/previous hit. A jump lands slightly before the line starts (default 1.5 s, configurable) so the lead-in is heard. | done (pre-roll also on transcript clicks, see [ADR 0009](decisions/0009-transcript-panel-defaults.md)) |
| P2.8 | The on-screen subtitle track and the transcript panel track are selected independently (for example Finnish on screen, English in the panel). Search covers the panel track by default, optionally all tracks, with the language shown in the results. | done |
| P2.9 | Image-based subtitles (PGS, VobSub, DVB) are displayed but marked as not searchable until OCR exists (phase 5). | done |
| P2.10 | A line that a subtitle track splits into several back-to-back cues with the same text is listed, searched and marked once, as the video shows it once. | done (embedded tracks and subtitle files; generated tracks are kept as made, [ADR 0008](decisions/0008-subtitle-text-with-ffmpeg.md), follow-up 2026-12-17) |

### Phase 3 – Picture: zoom and adjustments

| ID | Requirement | Status |
|----|-------------|--------|
| P3.1 | Zoom into any point: mouse wheel zooms towards the cursor, dragging pans, double-click or a key resets. Zoom is done by mpv from the original video pixels. | done (reset with middle-click, `0` or Fit; double-click stays fullscreen, [ADR 0013](decisions/0013-picture-feature-defaults.md)) |
| P3.2 | Overview inset in a corner shows which part of the frame is visible while zoomed. | done (outline; click or drag to move the view) |
| P3.3 | Scaling algorithm switch: "sharp pixels" (nearest neighbour) and "smooth" (high-quality interpolation). Possible default: smooth at low zoom, sharp above ~3×. With hardware decoding, chroma must stay bilinear ([ADR 0010](decisions/0010-bilinear-chroma-with-hardware-decoding.md)). | done (Auto by default: sharp from 3 screen pixels per video pixel, [ADR 0011](decisions/0011-zoom-and-pan-through-the-player.md)) |
| P3.4 | Image adjustment panel that is always visible (not behind a menu): brightness, contrast, gamma, saturation. Each slider has a value and a reset; "reset all". Works live during playback. | done (Picture panel under the transcript, `P`) |
| P3.5 | Quick buttons "Fit" and "1:1" (one video pixel per screen pixel). Optional setting "resize window to video when opening", off by default. | done |

### Phase 4 – Inspection tools

| ID | Requirement | Status |
|----|-------------|--------|
| P4.1 | Frame step forward and back. | done (`.` / `,`; the time shows milliseconds while paused, [ADR 0015](decisions/0015-inspection-tool-defaults.md)) |
| P4.2 | Playback speed (slow motion and fast). | done (0.1× to 4× in steps: `X` / `C`, `Z` normal; speed button on the control bar) |
| P4.3 | A–B loop. | done (`L`: set A, set B, clear; shown on the seek bar) |
| P4.4 | Screenshot, including of the zoomed and adjusted region. | done (the view, or the whole frame at full size with adjustments; PNG in `~/Pictures/Tarkka`, [ADR 0014](decisions/0014-screenshots-through-the-render-api.md)) |
| P4.5 | Bookmarks / notes with timestamps. | done (`B`, `Shift+B`; Bookmarks panel, marks on the seek bar, stored next to the video, [ADR 0016](decisions/0016-bookmarks-next-to-the-video.md)) |
| P4.6 | Media information, comparable to other players' codec information: the file (name, container, size, duration, overall bitrate); video (codec, stored size and the display size when it differs, frame rate, pixel format and bit depth, colour matrix and primaries); each audio track (codec, channels, sample rate, language); the subtitle tracks. A file without audio says "No audio track", and an audio track that exists but cannot be decoded is pointed out. | done (window, `I`; Copy as text; [ADR 0018](decisions/0017-media-information-and-audio-meter.md)) |
| P4.7 | Pressing 1:1 (button or key) briefly shows the video's resolution on screen, for example "1:1 · 320 × 240". | done (with the stored size when pixels are not square) |
| P4.8 | Audio level meter that shows whether the file's audio carries a signal, independent of Tarkka's volume and mute, so a silent file can be told from a muted or misrouted system. | done (control bar, per channel RMS and peak; "no audio" / "can't decode" / "no output" with a message on opening; [ADR 0018](decisions/0017-media-information-and-audio-meter.md)) |

### Phase 5 – Extensions

| ID | Requirement | Status |
|----|-------------|--------|
| P5.1 | Speech recognition (Whisper) to create a searchable transcript for videos without subtitles; can also be saved as SRT and shown on the video, also while it grows. | done ([ADR 0034](decisions/0034-speech-recognition.md), [ADR 0035](decisions/0035-generated-subtitles-on-screen.md), [ADR 0036](decisions/0036-thorough-speech-model.md)) |
| P5.2 | OCR for image-based subtitle tracks so they become searchable. | done ([ADR 0038](decisions/0038-text-recognition-of-image-subtitles.md)) |
| P5.3 | Own enhancement filters as GPU shaders (levels, local contrast / CLAHE, denoise), with a split view comparing original and processed. | idea |
| P5.4 | Separate magnifier window: whole frame in the main view, a magnified detail in another. | idea |
| P5.5 | Subtitle style: size, colour, font, and optionally a solid box behind the text for a busy picture such as a TV channel's banners (mpv 0.37 `sub-back-color`, 0.42 `sub-border-style`). | idea |
| P5.6 | Fuzzy search for typos; possibly semantic search. | idea |
| P5.7 | Chapters embedded in the media file (MKV, MP4, M4B, Ogg and MP3 chapters, which mpv lists as `chapter-list`; WAV cue labels if FFmpeg reads them) shown read-only in the Bookmarks panel as a separate group, never written to the `.tarkka.json` file. Optionally "copy to my bookmarks" turns a chapter into an ordinary bookmark. | idea |
| P5.8 | Export bookmarks as chapters: an FFmpeg metadata file, Matroska chapter XML and WebVTT chapters. The first line of a note becomes the chapter title; the rest of the note is lost. Chapter times must allow for the start time of Tarkka's timeline, which is not always 0 ([bookmark format, Time](bookmark-format.md#time)). | idea |
| P5.9 | Optionally, "Save a copy with chapters": a stream copy of the video, with the bookmarks as chapters, to a new file. It never overwrites the original. | idea |
| P5.10 | Audacity label export, for audio and speech recordings. | idea |
| P5.11 | Read-only display of PotPlayer `.pbf` bookmark files next to the video. Only if users ask for it; low priority. | idea |
| P5.12 | Waveform overview for long recordings, as in an audio editor: the loudness of the whole file along the timeline, so pauses and speech stand out at a glance; clicking it seeks there. Computed once in a worker thread with FFmpeg and cached like extracted subtitles; also for the audio of videos. Drawn on a strip between the picture and the control bar (under videos when turned on with `W`; in the picture area for audio files), zoomable with the mouse wheel, with an overview of the whole file while zoomed. | done ([ADR 0029](decisions/0029-waveform-overview-on-a-timeline-strip.md); scale fitted to the file, linear or fixed dB on a right-click, follow-up 2026-12-17) |
| P5.13 | An audio equalizer with seven bands, adjusted live through mpv's audio filters; its outer bands are the bass and treble controls, so there are no separate tone controls. In an Audio panel (`A`). | done ([ADR 0025](decisions/0025-audio-equalizer.md)) |
| P5.14 | Presets for the equalizer (P5.13), for listening rather than music: clearer speech (cut below about 100 Hz, lift 2 to 4 kHz), less boom, less hiss. Clean-up filters beside them: cut low rumble (high-pass at 80 Hz), remove 50 or 60 Hz mains hum (notches at the frequency and its multiples), and noise reduction (FFmpeg's `afwtdn`, light or strong). One speech preset serves male and female voices: the intelligibility of both rests mainly on the same 2 to 4 kHz range. | done ([ADR 0027](decisions/0027-audio-clean-up-and-equalizer-presets.md)) |
| P5.15 | Noise reduction that works right after a seek and without pauses: FFmpeg's `afwtdn` (P5.14) learns the noise from pauses and starts again after every seek. Candidates: a speech model with `arnndn` (a model file to bundle, its licence to check), or a noise level the backend measures and passes to the filter. | idea |
| P5.16 | Light editing of the text Tarkka recognises (speech transcripts and their translations, P5.1 and P5.18; text recognised in image subtitles, P5.2) before it is saved as SRT: correct a line's text in the Transcript panel, as a bookmark's note is edited; replace a word or name in every line at once (a name Whisper always mishears the same way); and delete lines, one or all that match, such as sound descriptions ("[music playing]") or a line Whisper invented. Edits can be undone, and the recognised text restored. Edits are kept with the track until it is recognised again. Timing, splitting and merging lines and styles stay with subtitle editors such as Subtitle Edit or Aegisub; the file's own subtitles are not edited. | done ([ADR 0041](decisions/0041-editing-recognised-text.md)) |
| P5.17 | Speech recognition (P5.1) on a graphics card: an opt-in choice of the card in the Recognise speech dialog, with a fall back to the processor when the card fails. | done ([ADR 0037](decisions/0037-speech-recognition-on-the-graphics-card.md)) |
| P5.18 | Speech recognition (P5.1) can translate the speech into English with Whisper itself, for speech in a language the user cannot read: a choice in the Recognise speech dialog, offered with the models that can translate. The translation is a track of its own beside the transcript in the spoken language, cached and saved as SRT apart from it. Translating any text track into other languages needs another engine and is a later step. | done ([ADR 0039](decisions/0039-translating-speech-into-english.md)) |
| P5.19 | The zoomed waveform (P5.12) can follow playback, so the part being played stays on screen: a choice in the waveform's right-click menu, off by default and remembered. It never fights the user: moving or zooming the view by hand pauses following until the playhead is back in view, the user seeks or playback starts. | done (the view turns a page at the right edge; [ADR 0029](decisions/0029-waveform-overview-on-a-timeline-strip.md), follow-up "Following playback" of 2026-12-18) |
| P5.20 | Watched words: a standing list of words and phrases (for example "Commodore 64", "tietokone", "computer") that Tarkka looks for in every text track of every file it opens, embedded and external subtitles as well as speech transcripts and recognised text once they exist, so that a passing mention is found without searching each file. A phrase is found only as a whole ("Commodore 64" never as a lone "64"). Hits are marked on the seek bar and in the Transcript panel apart from search hits, listed with their counts, and visited with keys. The list is edited in a dialog and can be switched off without emptying it. Opening a file never waits for the matching, which runs a track at a time; recognition is never started for it. | done ([ADR 0040](decisions/0040-watched-words-and-word-statistics.md)) |
| P5.21 | Word statistics of a track: the words of the Transcript panel's track by count or alphabetically, to see what a film or podcast talks about. Common words ("ja", "että", "the") are hidden with a stop word list for the track's language, and inflected forms are grouped where a stemmer exists for it; clicking a word searches for it. Counted in a worker thread. | done ([ADR 0040](decisions/0040-watched-words-and-word-statistics.md)) |

### Packaging

Test builds came first, while the repository is private, so that the effect
of heavy phase 5 dependencies on package size and Windows support shows
early. Releases are numbered 0.x until 1.0, the minor version following the
phase; 0.4.0, after phases 1–4, is the first release
([ADR 0018](decisions/0018-release-builds.md)).

| ID | Requirement | Status |
|----|-------------|--------|
| PK.1 | Linux AppImage: a single file, nothing to install, libmpv and FFmpeg included. | done (needs glibc 2.39+: Ubuntu 24.04, Mint 22, Debian 13, Fedora 40 or newer; libmpv and FFmpeg built from pinned sources, ADR 0031) |
| PK.2 | Windows portable zip: unzip and run, libmpv and FFmpeg included. | done (tested on two Windows 11 machines; picture adjustments and zoom smooth since ADR 0021) |
| PK.3 | Built by GitHub Actions: version tags create a draft release, manual runs keep the files as workflow artifacts. | done |
| PK.4 | Each package carries the licence texts of its components and says where their source code is. | done |
| PK.5 | Mirror the source of bundled GPL binaries next to releases; Windows code signing; an AppImage for older distributions. | partly done (sources: [ADR 0024](decisions/0024-source-code-of-bundled-binaries.md) and [ADR 0031](decisions/0031-linux-media-libraries-from-source.md), the media libraries of both packages are built from pinned sources and each release attaches them; signing and older distributions can follow later) |
| PK.6 | macOS build (needs code signing). | idea |
| PK.7 | Newer releases of the bundled components, security fixes above all, announce themselves through GitHub notifications, also when nobody follows the news or develops the project for months. | done ([ADR 0030](decisions/0030-notice-of-upstream-updates.md); since [ADR 0031](decisions/0031-linux-media-libraries-from-source.md) this covers the AppImage's libmpv and FFmpeg too; the few Ubuntu libraries it still bundles, such as PulseAudio's client library, are not covered) |

## Open questions

- Whether the transcript panel should also show two tracks side by side
  (useful for language learning).

Settled: the subtitle cache is limited to 100 MB, least recently used entries
are removed first ([ADR 0008](decisions/0008-subtitle-text-with-ffmpeg.md)).
Zoom keys are in [ADR 0013](decisions/0013-picture-feature-defaults.md), the
keys of the inspection tools in
[ADR 0015](decisions/0015-inspection-tool-defaults.md), the media
information window and the level meter in
[ADR 0018](decisions/0017-media-information-and-audio-meter.md).
