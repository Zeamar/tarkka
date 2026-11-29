# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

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

- File → Open could leave the program unresponsive when the native GTK file
  dialog opened hidden behind other windows. Qt's own file dialog is used now.
- No more "Failed to register with host portal" warning at start-up.
- Calls into the player after shutdown are ignored instead of touching a
  freed mpv handle.
- No "Audio device underrun detected" warning when the window is closed
  during playback: playback is paused before mpv is shut down.
- No more misleading "OpenGL error INVALID_ENUM" messages from mpv: errors
  left in the OpenGL context by Qt are cleared before mpv renders.
