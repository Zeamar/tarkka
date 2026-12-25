# Tarkka

**A video player for close inspection.** Search the subtitles, read along
in a transcript, zoom into the picture and step frame by frame. For Linux
and Windows. *Tarkka* is Finnish for "precise, sharp-eyed".

![Tarkka showing a frame of a 4K film at 100%, one screen pixel for each
video pixel, with brightness and contrast raised and the sound's waveform
under the picture. The subtitles are searched for "memory": the hits are
highlighted in the Transcript panel and marked on the seek bar and the
waveform.](docs/images/tarkka.png)

<sub>Frame from *Tears of Steel* (CC) Blender Foundation |
[mango.blender.org](https://mango.blender.org), licensed under
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/); zoomed and adjusted
in Tarkka.</sub>

Tarkka is a tool for looking closely at video and audio rather than for
lean-back viewing. Use it to find the moment a line is spoken, check a
detail in the picture (a wristwatch in a period film), study a scene, learn
a language from films and series, or work through a long lecture or
interview. The tools sit next to the video instead of in menus and work on
every file; hide the panels you do not need.

## Highlights

- **Search what is said.** The subtitles become a transcript beside the
  video that follows playback; click a line to jump there. Search for any
  word: hits are listed with the lines around them and marked on the seek
  bar. Tarkka uses the subtitles inside the video or next to it; it does
  not search for or download subtitles.
- **A transcript from the speech** for media without subtitles, made on
  your own computer with OpenAI's Whisper models, readable and searchable
  while it grows, and savable as SRT. Speech in other languages can be
  translated into English. On a graphics card it is many times faster. The
  models are downloaded only if you want them.
- **Text from image subtitles.** The picture subtitles of DVDs, Blu-ray
  discs and TV recordings are read into text (OCR), so they too can be
  listed, searched and saved. Recognised text, from the speech or the
  pictures, can be corrected: a line at a time, or a name misheard every
  time in one go.
- **Words to follow.** Watched words, such as the names you follow, are
  looked for in every file you open and marked on the seek bar. The Words
  panel counts the words of a film or a podcast, to show what it talks
  about.
- **Zoom into the picture** at any time with the mouse wheel, down to
  single pixels, with an overview of where you are in the frame.
  Brightness, contrast, gamma and saturation adjust live.
- **Bookmarks with notes.** `B` marks the current frame, `PgUp` and `PgDn`
  jump between marks, and the marks show on the seek bar. They are saved
  next to the file in an [open format](docs/bookmark-format.md).
- **Precise navigation:** frame stepping, times to the millisecond, speeds
  from 0.1× to 4×, and an A–B loop.
- **Hear speech better:** an equalizer with presets for listening, and
  filters against low rumble, mains hum and steady noise.
- **See the whole recording's loudness:** a zoomable waveform shows where
  people speak and where it is quiet; click to jump there. Audio files show
  it in place of the picture, videos under it with `W`.
- **Screenshots of what you see,** zoomed and adjusted, or of the whole
  frame at full size.
- **Know the file:** media information (codecs, the real resolution, frame
  rate, colour properties, every track) and an audio level meter that tells
  a silent file from a muted system.

Audio files work the same way, and practically every format plays, thanks
to [mpv](https://mpv.io) and FFmpeg.

## Download

The [latest release](https://github.com/Zeamar/tarkka/releases/latest) has
packages for Windows and Linux. They include everything Tarkka needs beyond
the operating system itself, libmpv and FFmpeg too; nothing has to be
installed.

- **Windows (64-bit):** unzip `tarkka-<version>-windows-x64.zip` anywhere
  and run `tarkka.exe` in the unzipped folder. The build is not signed, so
  Windows SmartScreen may warn before the first start ("More info" → "Run
  anyway").
- **Linux (x86-64):** make `Tarkka-<version>-x86_64.AppImage` executable
  (`chmod +x`) and run it. It runs on glibc 2.39 or newer (Ubuntu 24.04,
  Linux Mint 22, Debian 13, Fedora 40 or later). It mounts itself with
  FUSE (`fusermount`, from the `fuse3` or `fuse` package), which most
  desktop systems have; without FUSE, start it with
  `--appimage-extract-and-run`.

The release's other files are not needed to run Tarkka: the
`media-sources` archive is the source code of the libraries built into
the packages, published as their licences require, and `SHA256SUMS.txt`
lists the checksums.

## Getting started

Open a video by dropping it on the window, with `Ctrl+O`, or from the
command line (`tarkka video.mkv`). Subtitle files with the same name next
to the video are loaded automatically.

| Key | Action |
|-----|--------|
| `Space` | Play / pause |
| `←` / `→` | Back / forward 5 s |
| `,` / `.` | Previous / next frame |
| `Ctrl+F`, then `F3` / `Shift+F3` | Search the subtitles, next / previous hit |
| Mouse wheel, `+` / `-` | Zoom in / out; `0` fits the whole frame |
| `B` / `Shift+B` | Bookmark the current frame / with a note |
| `L` | A–B loop: set start, set end, clear |
| `Ctrl+S` | Screenshot of the view |

The [user guide](docs/user-guide.md) has every feature and shortcut, the
mouse controls, and where Tarkka keeps its files.

## Status

Version 0.12: usable, with the features of phases 1–4 of the
[roadmap](docs/requirements.md) and the main ones of phase 5 (the
equalizer, the clean-up filters, the waveform, speech recognition and text
recognition of image subtitles). Version 1.0 follows once the program has
proved stable in use. Changes are listed in the
[changelog](CHANGELOG.md).

## Feedback

Tarkka is a spare-time project with one maintainer. Bug reports and ideas
are welcome as [issues](https://github.com/Zeamar/tarkka/issues), with the
forms or in your own words; for a bug, the report in Help → System
information helps a lot (the bug form explains how to get it). Replies can
take a while, and not every idea will be built: Tarkka stays a tool for
close inspection.

Pull requests are welcome too. Every change is reviewed carefully before it
is merged, so for anything bigger than a small fix, please open an issue
first to agree on the approach. [docs/development.md](docs/development.md)
explains how to run Tarkka from source and its tests.

## Building from source

Tarkka is written in Python with PySide6 and libmpv. Running it from source,
the tests and the release builds are described in
[docs/development.md](docs/development.md).

## License

Tarkka is free software, licensed under the
[GNU General Public License v3.0 or later](LICENSE). The release packages
include other free software (Python, Qt, mpv, FFmpeg and more); each package
lists them in `THIRD-PARTY-NOTICES.txt` and has their licence texts in its
`LICENSES` folder.
