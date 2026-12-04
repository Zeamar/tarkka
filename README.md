# Tarkka

A video player for close inspection. *Tarkka* is Finnish for "precise,
sharp-eyed".

Tarkka is meant as a working tool rather than for evening movie watching:

- **Find a moment by what is said.** Search the subtitles of a long video and
  jump straight to the line, with the surrounding dialogue visible.
- **See what is in the picture.** Zoom into any part of the frame and adjust
  brightness, contrast and gamma live, with the controls always visible.

> **Status:** early development. Phases 1 (basic player), 2 (subtitles as a
> searchable transcript), 3 (zoom and image adjustments) and 4 (inspection
> tools: frame step, speed, A–B loop, screenshots, bookmarks, media
> information, audio level meter) work. See the
> [requirements](docs/requirements.md) for the roadmap.

## Features

Working now:

- Play, pause, stop (stop returns to the start and keeps the file loaded)
- Seek bar: click to jump, drag to scrub, hover to see the time
- Volume and mute, remembered between sessions
- Open files by drag and drop, file dialog or command line; dropping a subtitle
  file adds it to the current video
- Subtitle files next to the video with the same name are shown automatically
- Fullscreen with auto-hiding controls
- Plays practically every format, thanks to [mpv](https://mpv.io) and FFmpeg
- **Transcript panel**: the whole subtitle track as a list that follows the
  video with the current line centred; click a line to jump there. Scrolling
  by hand pauses following ("Resume following" brings it back); optional
  scrub mode moves the video while you scroll.
- **Subtitle search**: case-insensitive, matches inside words ("talo" finds
  "talossa"), hits listed with the lines around them and marked on the seek
  bar; `F3`/`Shift+F3` jump between hits, starting 1.5 s early (adjustable)
  so you hear the lead-in. Search one track or all of them.
- Separate subtitle tracks for the screen and the panel (for example Finnish
  on screen, English in the panel). Image-based tracks (PGS, VobSub) are
  shown on screen and marked as not searchable.
- Subtitles inside the video are read in the background and cached, so
  reopening a file is instant.
- **Zoom and pan**: the mouse wheel zooms towards the cursor, dragging moves
  the picture, middle-click fits the whole frame again. "1:1" shows one
  video pixel per screen pixel. An overview in the corner shows which part
  of the frame you are looking at; click it to move there. Text subtitles
  stay readable while zoomed.
- **Sharp or smooth scaling**: automatic by default (sharp pixels from 3:1
  on), or chosen by hand.
- **Picture panel**: brightness, contrast, gamma and saturation, always
  visible next to the video, working live during playback.
- Optional: resize the window to the video when opening a file (View menu).
- **Frame stepping** forward and back; while paused the time shows
  milliseconds.
- **Playback speed** from 0.1× (slow motion) to 4×, with a speed button on
  the control bar.
- **A–B loop** to watch a moment over and over, shown on the seek bar.
- **Screenshots** of the view exactly as shown (zoomed and adjusted), or of
  the whole frame at full size, as PNG files in `~/Pictures/Tarkka`.
- **Bookmarks with notes**: mark moments, jump between them, see them on the
  seek bar (hover for the note) and in the Bookmarks panel, export them as
  text. They are saved in a small file next to the video, so they travel
  with it.
- **Media information** (`I`): container, size, bitrate, codecs, the real
  resolution (stored and display size), frame rate, bit depth, colour
  properties, every audio and subtitle track. It says plainly when a file
  has no audio track or its audio cannot be decoded. 1:1 also shows the
  resolution on the video.
- **Audio level meter** on the control bar, per channel. It measures the
  file's own signal, regardless of Tarkka's volume and mute, so you can
  tell a silent file from a muted or misrouted system.

Planned (see [docs/requirements.md](docs/requirements.md)):

- Speech recognition for videos without subtitles, OCR for image subtitles

## Installation

Builds for Windows and Linux are attached to the releases of this
repository. They include everything Tarkka needs, libmpv and FFmpeg too.
Versions stay below 1.0 while the planned features are still being added.

- **Windows (64-bit):** unzip `tarkka-<version>-windows-x64.zip` anywhere
  and run `tarkka.exe` in the unzipped folder. The build is not signed, so
  Windows SmartScreen may warn before the first start ("More info" → "Run
  anyway").
- **Linux (x86-64):** make `Tarkka-<version>-x86_64.AppImage` executable
  (`chmod +x`) and run it. It needs glibc 2.39 or newer (Ubuntu 24.04,
  Linux Mint 22, Debian 13, Fedora 40 or later) and FUSE (`fusermount`,
  from the `fuse3` or `fuse` package); without FUSE, start it with
  `--appimage-extract-and-run`.

`tarkka --system-info` shows the version and where Tarkka keeps its log,
cache and settings. Each package has a `LICENSES` folder and
`THIRD-PARTY-NOTICES.txt` for the software it includes.

## Requirements (from source)

- Linux (the Windows build is a test build; macOS is planned)
- Python 3.11 or newer
- libmpv (Debian/Ubuntu/Mint: `sudo apt install libmpv2`)
- FFmpeg (`sudo apt install ffmpeg`), for reading subtitles inside videos,
  generating sample media and running the tests. Without it, videos still
  play, but only external `.srt` files appear in the transcript.

## Installation (from source)

```bash
git clone <repository-url> tarkka
cd tarkka
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Usage

```bash
.venv/bin/tarkka [video-file]
```

or `.venv/bin/python -m tarkka`. Options:

| Option | Meaning |
|--------|---------|
| `--hwdec MODE` | Hardware decoding mode for mpv, e.g. `auto-safe`. Default `no` (software decoding, most reliable frames; see [ADR 0005](docs/decisions/0005-software-decoding-by-default.md)). With hardware decoding, colour is scaled bilinearly to avoid a rendering fault ([ADR 0010](docs/decisions/0010-bilinear-chroma-with-hardware-decoding.md)). |
| `--debug` | Verbose logging |
| `--system-info` | Show versions, where libmpv and FFmpeg were found and where Tarkka keeps its files |
| `--version` | Show the version |

### Keyboard shortcuts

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
| `+` / `-` | Zoom in / out |
| `0` | Fit the whole frame (reset zoom) |
| `1` | Actual size, 1:1 (shows the resolution) |
| `P` | Show / hide the Picture panel |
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

In the search field, `Enter` (or `↓`) goes to the next hit, `Shift+Enter` (or
`↑`) to the previous one, and `Esc` clears the search and returns the keys
to the player.

Mouse on the video: a click plays or pauses (Playback menu: "Play / pause
with a click on the video" turns this off), the wheel zooms towards the
cursor, dragging with the left button pans while zoomed, the middle button
fits the whole frame again, and a double-click toggles fullscreen. Over the seek bar, the time under the
cursor is shown above it, with the note of a bookmark when the cursor is on
one.

## Troubleshooting

The paths below are for Linux; on Windows, `tarkka --system-info` shows
where the same files are.

- **Subtitle cache.** Text extracted from videos is kept in
  `~/.cache/tarkka/subtitles/` (at most 100 MB). It is safe to delete.
- **Bookmark files.** A video's bookmarks are in `<video name>.tarkka.json`
  next to the video; keep it with the video when moving or backing it up.
  If the video's folder cannot be written to, they are in
  `~/.local/share/tarkka/bookmarks/` instead (the Bookmarks panel shows
  where). The file is JSON, [documented](docs/bookmark-format.md) for use
  by other programs.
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

## Development

```bash
.venv/bin/python -m pytest          # tests (run offscreen, no window appears)
.venv/bin/ruff check src tests      # lint
.venv/bin/ruff format src tests     # format
.venv/bin/python scripts/make_sample_media.py   # sample videos into samples/
python3 scripts/privacy_check.py --install-hook  # check for secrets/personal data before each push
```

Release builds (see [ADR 0018](docs/decisions/0018-release-builds.md)) are made
by GitHub Actions on version tags and on demand. To build the package for the
current platform locally (on Linux, with `libmpv2` and `ffmpeg` installed):

```bash
uv venv --python 3.12 build/venv
uv pip install --python build/venv/bin/python --require-hashes -r packaging/requirements.txt
uv pip install --python build/venv/bin/python --no-deps .
build/venv/bin/python packaging/build.py      # → dist/Tarkka-<version>-x86_64.AppImage
```

A release: set the version in `src/tarkka/__init__.py`, date its section in
`CHANGELOG.md`, commit, and push a tag `v<version>`; the workflow then creates
a draft release with both packages. Right after the release, set the version
to the next minor version with `.dev0` (after 0.4.1: `0.5.0.dev0`) and add an
empty `[Unreleased]` section, so that the source between releases does not
claim to be the last release.

The privacy check scans the commits about to be pushed for secrets, e-mail
addresses, home directory paths and any personal patterns listed in an
untracked `.privacy-patterns` file (one regular expression per line).

Sample media is synthetic (FFmpeg test patterns and subtitle text written for
this project) and is not stored in the repository.

Documentation:

- [Requirements and roadmap](docs/requirements.md)
- [Architecture](docs/architecture.md)
- [Bookmark file format](docs/bookmark-format.md)
- [Decision records](docs/decisions/)
- [Changelog](CHANGELOG.md)

## License

Tarkka is free software, licensed under the
[GNU General Public License v3.0 or later](LICENSE).
