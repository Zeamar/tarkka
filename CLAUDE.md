# CLAUDE.md

Project notes for Claude Code. General conventions (language rules etc.) are in
the user's global CLAUDE.md and are not repeated here.

## What this is

Tarkka: a video player for close inspection (subtitle search, synced
transcript, zoom, live image adjustments). Python 3.11+, PySide6, libmpv via
python-mpv. GPL-3.0-or-later.

Start with `docs/requirements.md` (phases and status) and
`docs/architecture.md` (layers and rules). Decisions live in `docs/decisions/`.

## Commands

```bash
.venv/bin/python -m pytest              # all tests, offscreen
.venv/bin/python -m pytest -m "not integration"   # without libmpv/ffmpeg
.venv/bin/ruff check src tests && .venv/bin/ruff format src tests
.venv/bin/tarkka samples/subtitled.mkv  # run (samples: scripts/make_sample_media.py)
PATH="$PWD/build/media/linux/out:$PATH" .venv/bin/tarkka  # with the built FFmpeg (speech recognition)
```

The virtualenv is managed with `uv` (`uv pip install --python .venv/bin/python -e ".[dev]"`).
CI pins ruff in `ci/requirements-lint.txt`; update the pin together with
the local ruff, since formatting changes between versions. Keep the pin out
of `.github/`: Dependabot cannot open pull requests for files there
(ADR 0030).

## Privacy (everything that goes into Git)

The repository is private now and may become public later. Write everything
as if it were public already; Git history is permanent.

- Never commit secrets: API keys, tokens, passwords, private keys, `.env`
  files.
- Never put personal data in the repository: the maintainer's name (the
  first name included), e-mail addresses, home directory paths
  (`/home/<user>/…`), host names, or personal files and media.
- Do not name or quote the maintainer in documentation, code comments,
  commit messages or the changelog. Describe the decision and its reasons
  instead ("Software decoding is the default because …", not "<name>
  prefers …"). If attribution is needed, say "the maintainer".
- Commits use the GitHub no-reply identity configured in this repository
  (`git config user.name` / `user.email`); do not change it.
- Before every push run `python3 scripts/privacy_check.py`. It is also
  installed as a `pre-push` hook (`python3 scripts/privacy_check.py
  --install-hook`). Personal patterns (name, e-mail, …) are in the untracked
  file `.privacy-patterns`; never commit it and never copy its contents into
  tracked files.

## Rules

- `core/` must not import `QtWidgets`/`QtGui`; `ui/` must not import `mpv`.
  Everything engine-specific goes through `tarkka.core.player.Player`.
- Every source file starts with `# SPDX-License-Identifier: GPL-3.0-or-later`.
- No copyrighted media in the repo; generate test media with FFmpeg. The
  only exception is the README screenshot, which may show an openly
  licensed film (Tears of Steel, CC BY 3.0) with its credit.
- The README is the front page for new users: highlights, download,
  getting started. Feature details and every shortcut go in
  `docs/user-guide.md`; source and release steps in `docs/development.md`.
- Examples in the documentation, the changelog and the UI are English
  words, so that every reader follows them. Use another language only
  where the point is that language (Finnish endings, a model's missing
  letters), and name it. Try word-list examples with the real stemmer.
  Released changelog sections stay as published.
- When a requirement is implemented, update its status in
  `docs/requirements.md` and add a line to `CHANGELOG.md` if users notice
  the change. The changelog's section becomes the release notes, so
  project upkeep that changes nothing in the program or the packages
  (workflows, notices to the maintainer) stays out. Record significant
  choices as a new ADR.

## Pitfalls

- libmpv needs `LC_NUMERIC=C`; `QApplication` resets it, so set it after
  creating the application (done in `app.py` and the test fixture).
- Free the mpv render context before `mpv.terminate()` (`MpvPlayer.shutdown()`).
- Qt's `offscreen` platform cannot composite `QOpenGLWidget` into the window.
  Tests check rendering with `grabFramebuffer()`; checking the composited
  window needs the real display (`QT_QPA_PLATFORM=xcb`).
- Hardware-decoded (NV12) frames drawn through the render API showed
  corrupted bands after seeks on the dev machine, hence software decoding by
  default (ADR 0005). Decoding is fine; mpv's default chroma scaler in Qt's
  GL 4.x context is not. `MpvPlayer` sets `cscale=bilinear` whenever hwdec
  is on; scaler settings (phase 3) must keep it (ADR 0010).
  `AA_ShareOpenGLContexts` is not the cause.
- When checking frame correctness, compare `grabFramebuffer()` with software
  decoding after several paused exact seeks in one run. The first seek after
  loading is usually clean and proves nothing.
- Do not call `setDesktopFileName()` until packaging installs `tarkka.desktop`;
  the portal registration fails with a warning otherwise.
- The native GTK file dialog could open hidden and block the app; use Qt's
  dialog (`DontUseNativeDialog`, ADR 0006).
- Never tear things down directly in a Python signal handler; schedule it with
  `QTimer.singleShot(0, ...)`.
- Qt leaves stale `GL_INVALID_ENUM` errors in the context; `MpvVideoWidget`
  clears them before every mpv call, otherwise mpv reports them as its own.
- Pause before shutting mpv down, or closing during playback logs an audio
  underrun.
- FFmpeg and mpv disagree on where a file's timeline starts. Extract
  subtitles with `-copyts` and subtract `Player.start_time` (mpv's
  `demuxer-start-time`); never rely on FFmpeg's default rebasing (ADR 0008).
  The time in FFmpeg's `-progress` reports does not follow `-copyts`: it
  counts from the first timestamp passed on, so count progress from the
  first report (ADR 0034, follow-up 2026-12-12).
- FFmpeg and file reading run only in worker threads; workers post results
  through a queued signal and never touch tracks or widgets.
- Panel widgets must not take keyboard focus (`NoFocus`; the search field is
  `ClickFocus`), or single-key shortcuts such as Space stop reaching the player.
- `QListView` answers every `dataChanged` by laying out all rows again and
  repaints them only after that layout, a paint later than a scroll made at
  the same time. Changes that keep a row's size (the transcript's marks)
  go with `MarksRole` as the only role; `_ListView` repaints those at once
  (ADR 0009).
- Features use only their `FeatureContext`; built-ins are the test of the
  plugin interface (ADR 0007).
- `tarkka.core.subtitles` does not re-export `search`; import from
  `tarkka.core.subtitles.search`, otherwise the function shadows the module.
- mpv 0.37's `screenshot*` commands fall back to the decoded image with the
  render API (no zoom, no adjustments). Screenshots are drawn by
  `MpvVideoWidget` (`grab_view`, `render_offscreen`; ADR 0014).
- mpv needs the render context when it opens video output; without one it
  logs "No render context set" and a file without audio fails to open.
  `MpvVideoWidget` creates it when first shown, and without
  `AA_ShareOpenGLContexts` (the tests do not set it) Qt recreates the
  widget's OpenGL context during the first show. `MpvPlayer.load()`
  therefore waits for `render_context_ready`; keep that when changing the
  widget or the load path.
- mpv crops a zoomed picture to whole video pixels and stretches the crop
  over the render target, so a target of the view's size gives an inexact
  scale. `backends/mpv/layout.py` mirrors mpv 0.37's layout arithmetic
  (`aspect.c`) and `MpvVideoWidget` draws cropped views into an aligned
  offscreen target (ADR 0020). Check exactness on every pixel at several
  widget sizes; one size can pass by luck. mpv sizes text subtitles by
  the video fitted into the render target, not by the target's height;
  check subtitle sizes in views both taller and wider than the video's
  shape (ADR 0020, follow-up 2026-12-17).
- The GUI thread is mpv's render thread. Never set renderer options
  (adjustments, `scale`/`dscale`/`cscale`, other GPU renderer options)
  synchronously: since mpv 0.38 the core then waits for the render thread,
  which stalls playback for 200 ms and starves the audio. Use
  `MpvPlayer._render_options` (`AsyncPropertySetter`), and make no
  synchronous call while it is busy; such work goes through `when_idle()`
  (ADR 0021). `tests/test_render_thread.py` reproduces stalls without a GPU.
- Help → Keyboard shortcuts lists the menus' actions and the window's own
  `QAction`s. A window key that is in no menu must be a `QAction` with a
  text added with `addAction()`, not a `QShortcut`, or the list misses it.
- mpv's audio filters (ADR 0025, 0027): mpv recreates every lavfi filter
  from the `af` text after each seek (an A-B loop seeks each time round)
  and for each new file, so values changed by `af-command` are lost. Keep
  the values in the text (the equalizer's gains); only the noise filter,
  which learns the noise, takes its strength by `af-command`, sent again
  after `playback-restart` and `audio-reconfig`. `af-command` needs the
  filter's name as the last argument; with the default `all`, FFmpeg
  answers for the graph's last filter and mpv reports a failure although
  the change was made. Set the chain with one `af set` (mpv 0.37
  deprecates several filters in one `af pre`); mpv recreates only the
  entries whose text changed.
- FFmpeg's biquads at low frequencies need `precision=f64`: in single
  precision a 50 Hz notch removes only about 33 dB. `afftdn` delays its
  output by 21–25 ms against the timestamps and needs a known noise floor;
  the noise reduction uses `afwtdn=adaptive=1` (ADR 0027). Leave afwtdn's
  `samples` and `levels` at their defaults: other `levels` crashed FFmpeg
  6.1 at the end of the audio.
- Do not use `QToolTip` over the control bar: near the screen's bottom edge
  it covers the cursor and swallows clicks (see `HoverTimeLabel`).
- With a software OpenGL renderer (llvmpipe, as on CI under Xvfb) and
  libmpv before 0.42, mpv's weight-table scalers (`lanczos`, `hermite`) draw
  random black lines or a black picture; `MpvPlayer` then scales bilinearly
  (ADR 0019). On the NVIDIA dev machine, llvmpipe is reached with
  `__GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1` (plus
  `__EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json`).
- At a zoom, mpv shows whole source pixels stretched over the widget, so
  "4:1" is exactly 4:1 only for some widget sizes (ADR 0019, consequences);
  pixel tests depend on the widget size.
- Python's cyclic garbage collector runs only on the GUI thread
  (`GarbageCollector`, started in `app.py` and in the tests' session
  fixture; ADR 0028). Freed by the collector on python-mpv's event thread or
  a worker, a Qt object's destructor holds a Qt signal-slot mutex while
  PySide waits for the GIL, and the GUI thread, holding the GIL, waits in
  `connect()` for a mutex of the same pool: a hang that only faulthandler or
  gdb shows. Never call `gc.enable()` or `gc.collect()` off the GUI thread,
  and never let a worker hold the last reference to a Qt object.
- Never hide the video widget or the `VideoArea` for media without a
  moving picture: mpv needs the render context to open the next file. The
  waveform covers the picture with `VideoArea.set_cover()` instead
  (ADR 0029).
- The loudness measuring resamples to 48 kHz before cutting 20 ms blocks:
  FFmpeg reports HE-AAC at half the rate it decodes to, so blocks counted
  in the reported rate would drift (ADR 0029).
- `ametadata` and `metadata` print `pts_time` with six significant digits,
  so from 10 000 s on it has only tenths of a second. Read `pts` in a known time
  base (`asettb`) instead. Even `pts` jitters by about 10 ms at Ogg Vorbis
  block switches with no audio missing, so loudness frames are placed one
  after another and only a jump of a whole block counts (ADR 0029).
- A widget hidden before it is added to a `QSplitter` leaves its handle
  hidden when shown later; call `QSplitter.refresh()` after showing or
  hiding the timeline strip.
- Both packages bundle libmpv 0.42 and FFmpeg 9.1 built by
  `packaging/build_media.py` without Lua (ADR 0024, ADR 0031); running
  from source uses the system's (0.37 and 6.1 on the dev machine). Code
  must work with both: mpv 0.42 reads an unset `cscale` as 0, not `""`,
  its default text subtitle style is a third smaller (Tarkka sets its own,
  `SUBTITLE_STYLE`; ADR 0011), and a scaler change through `_render_options` takes a few hundred ms
  instead of about 10, so tests wait for `_render_options.busy` to clear
  rather than a fixed time. Run the tests against the built libraries
  with `TARKKA_TEST_LIBMPV`, `TARKKA_TEST_FFMPEG` and `PATH`
  (docs/development.md); the built FFmpeg cannot make the test media.
- mpv tries libarchive on every file except Matroska before FFmpeg
  (ADR 0033). Without a filter's library, libarchive runs `xz`, `bzip2`
  or `gzip` from the search path (on Windows also the current folder), so
  `build_media.py` links liblzma and libbz2 into it and checks the built
  library for those commands; keep both when changing the build.
- Generated tracks (the speech transcript) reach mpv as `memory://`
  subtitles, replaced as a whole on each update (ADR 0035). Their
  `external-filename` is the whole text: never log it or treat it as a
  path. mpv itself logs that text line by line at its verbose level
  (component `memory`); `MpvPlayer._on_log` drops those lines. The
  render-thread tests need that level, so they ask mpv not to write them
  at all (`msg-level=all=v,memory=warn` with the client level
  `terminal-default`): even dropped, python-mpv's event thread handled
  each one, which slowed the timed replacements on a busy runner. mpv
  reports `track-list` before `sid`, so read `sid` from mpv when
  the selection matters right after a change, and make the next change
  only once the track list shows the last one.
- FFmpeg draws bitmap subtitles as frames (sub2video) on a canvas sized
  from the subtitle stream, or from the largest video stream when the
  stream has no size, as DVB tracks in Matroska and MPEG-TS have not. SD
  DVB subtitles over HD video then crash FFmpeg 6.1 and are stretched by
  9.1; give `-canvas_size` (720x576 without a display definition segment).
  `format=gray` ignores transparency, so apply it first
  (`premultiply=inplace=1`). FFmpeg's `ocr` filter has an ASCII-only
  default whitelist; pass `whitelist=` (ADR 0038).
- ggml's Vulkan backend lies in `ggml-vulkan/` next to FFmpeg, where ggml
  does not look; only a run on the graphics card names it in
  `GGML_BACKEND_PATH`, and every other FFmpeg run removes that variable, so
  that the processor never touches a Vulkan driver (ADR 0037). Keep that
  path relative to FFmpeg's folder (the run's current folder): on Windows
  ggml reads it in the ANSI code page and libstdc++ takes it for UTF-8, so
  an absolute path through a folder named with ä breaks. whisper.cpp
  falls back to the processor without an error when it cannot use the
  card, so Tarkka checks ggml's start-up lines (`load_backend:`,
  `ggml_vulkan: N = name (driver) | uma: …`), which ggml writes to
  standard error whatever FFmpeg's log level. The card list comes from an
  FFmpeg run without a model: the whisper filter loads the backends before
  it checks the model path. Check both against the real FFmpeg when
  updating whisper.cpp.
- Tesseract on Windows opens its models with `fopen()` in the ANSI code
  page, while FFmpeg passes `datapath` in UTF-8; a patch in
  `packaging/patches/` opens them by their UTF-8 name. Keep it when
  updating Tesseract: `tests/test_ocr_filter.py` reads the models from a
  folder named `Tärkeä` and fails without it. FFmpeg's configure does not
  ask for `--enable-version3` with Tesseract (Apache-2.0); `build_media.py`
  gives it (ADR 0038, follow-up).
- Qt's `offscreen` platform on Windows looks for fonts only in PySide6's
  `lib/fonts`, which does not exist, and draws no text;
  `tests/conftest.py` points `QT_QPA_FONTDIR` to the system's fonts, so
  drawn test subtitles use Arial there instead of DejaVu Sans.
- Logs: `~/.local/state/tarkka/tarkka.log` and `crash.log`.
