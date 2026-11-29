# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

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

### Fixed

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
