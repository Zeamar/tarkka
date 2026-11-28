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
```

The virtualenv is managed with `uv` (`uv pip install --python .venv/bin/python -e ".[dev]"`).

## Rules

- `core/` must not import `QtWidgets`/`QtGui`; `ui/` must not import `mpv`.
  Everything engine-specific goes through `tarkka.core.player.Player`.
- Every source file starts with `# SPDX-License-Identifier: GPL-3.0-or-later`.
- No copyrighted media in the repo; generate test media with FFmpeg.
- When a requirement is implemented, update its status in
  `docs/requirements.md` and add a line to `CHANGELOG.md`. Record significant
  choices as a new ADR.

## Pitfalls

- libmpv needs `LC_NUMERIC=C`; `QApplication` resets it, so set it after
  creating the application (done in `app.py` and the test fixture).
- Free the mpv render context before `mpv.terminate()` (`MpvPlayer.shutdown()`).
- Qt's `offscreen` platform cannot composite `QOpenGLWidget` into the window.
  Tests check rendering with `grabFramebuffer()`; checking the composited
  window needs the real display (`QT_QPA_PLATFORM=xcb`).
- NVDEC hardware decoding showed corrupted frames after seeks on the dev
  machine, hence software decoding by default (ADR 0005).
- Do not call `setDesktopFileName()` until packaging installs `tarkka.desktop`;
  the portal registration fails with a warning otherwise.
- The native GTK file dialog could open hidden and block the app; use Qt's
  dialog (`DontUseNativeDialog`, ADR 0006).
- Never tear things down directly in a Python signal handler; schedule it with
  `QTimer.singleShot(0, ...)`.
- Logs: `~/.local/state/tarkka/tarkka.log` and `crash.log`.
