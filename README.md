# Tarkka

A video player for close inspection. *Tarkka* is Finnish for "precise,
sharp-eyed".

Tarkka is meant as a working tool rather than for evening movie watching:

- **Find a moment by what is said.** Search the subtitles of a long video and
  jump straight to the line, with the surrounding dialogue visible.
- **See what is in the picture.** Zoom into any part of the frame and adjust
  brightness, contrast and gamma live, with the controls always visible.

> **Status:** early development. Phases 1 (basic player), 2 (subtitles as a
> searchable transcript) and 3 (zoom and image adjustments) work; inspection
> tools such as frame stepping are next. See the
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

Planned (see [docs/requirements.md](docs/requirements.md)):

- Frame stepping, speed control, A–B loop, screenshots, bookmarks
- Speech recognition for videos without subtitles, OCR for image subtitles

## Requirements

- Linux (Windows and macOS are planned)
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
| `--version` | Show the version |

### Keyboard shortcuts

| Key | Action |
|-----|--------|
| `Space` | Play / pause |
| `S` | Stop (back to start) |
| `←` / `→` | Back / forward 5 s |
| `Shift+←` / `Shift+→` | Back / forward 1 s |
| `Ctrl+←` / `Ctrl+→` | Back / forward 30 s |
| `↑` / `↓` | Volume up / down |
| `M` | Mute |
| `F`, `F11`, double-click | Fullscreen |
| `Esc` | Leave fullscreen |
| `T` | Show / hide the transcript panel |
| `Ctrl+F` | Search subtitles |
| `F3` / `Shift+F3` | Next / previous search hit |
| `+` / `-` | Zoom in / out |
| `0` | Fit the whole frame (reset zoom) |
| `1` | Actual size, 1:1 |
| `P` | Show / hide the Picture panel |
| `Ctrl+O` | Open file |
| `Ctrl+Q` | Quit |

In the search field, `Enter` (or `↓`) goes to the next hit, `Shift+Enter` (or
`↑`) to the previous one, and `Esc` clears the search and returns the keys
to the player.

Mouse on the video: the wheel zooms towards the cursor, dragging with the
left button pans while zoomed, the middle button fits the whole frame again,
and a double-click toggles fullscreen.

## Troubleshooting

- **Subtitle cache.** Text extracted from videos is kept in
  `~/.cache/tarkka/subtitles/` (at most 100 MB). It is safe to delete.
- **Log files.** Everything printed to the terminal is also written to
  `~/.local/state/tarkka/tarkka.log` (the three previous logs are kept as
  `tarkka.log.1` … `.3`). Use `--debug` for more detail.
- **Crashes.** If the program crashes, the stacks of all threads are written to
  `~/.local/state/tarkka/crash.log`.
- **Hangs.** If the program stops responding, write its stacks to `crash.log`
  without stopping it, then include that file in a bug report:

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

The privacy check scans the commits about to be pushed for secrets, e-mail
addresses, home directory paths and any personal patterns listed in an
untracked `.privacy-patterns` file (one regular expression per line).

Sample media is synthetic (FFmpeg test patterns and subtitle text written for
this project) and is not stored in the repository.

Documentation:

- [Requirements and roadmap](docs/requirements.md)
- [Architecture](docs/architecture.md)
- [Decision records](docs/decisions/)
- [Changelog](CHANGELOG.md)

## License

Tarkka is free software, licensed under the
[GNU General Public License v3.0 or later](LICENSE).
