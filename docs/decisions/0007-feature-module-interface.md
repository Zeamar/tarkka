# 0007. Feature modules on a plugin-ready interface

- Status: accepted
- Date: 2026-11-29

## Context

Everything beyond basic playback (the transcript, search, later zoom,
adjustments, bookmarks, speech recognition) should be addable without the
main window growing into one large class. Plugins by others are a possible
later step. If built-in features used private shortcuts into the window, a
plugin interface added later would be untested and would likely miss what
real features need.

## Decision

Features subclass `tarkka.features.api.Feature` (`id`, `title`,
`activate(context)`, `deactivate()`). The only way a feature reaches the rest
of the program is the `FeatureContext` it receives:

- `player`: the engine-neutral `Player` (playback control and events)
- `subtitles`: the `SubtitleStore` with all tracks of the current media
- `settings`: persistent settings under `features/<id>/`
- `parent_widget`: parent for dialogs
- `add_action(text, callback, menu=..., shortcuts=...)`: menu entries with
  window-wide shortcuts (they work while the menu bar is hidden in fullscreen)
- `add_panel(panel_id, widget, title, area, shortcut=...)`: a dock widget,
  movable and detachable, hidden in fullscreen, its layout remembered, with a
  show/hide entry in the View menu
- `set_seekbar_markers(times, group=...)`: marks on the seek bar

The main window implements the context (`ui/feature_host.py`). The built-in
transcript feature (`features/transcript/`) uses nothing else. Built-ins are
listed in `tarkka.features.builtin_features()`. A feature that raises while
activating is logged and left out; the player keeps working.

## Consequences

- The interface is exercised by a real, non-trivial feature from the start;
  a test feature in `tests/test_features.py` shows the same use by a
  "third-party" module.
- Panels are `QDockWidget`s with stable object names
  (`panel:<feature>.<panel>`), so `QMainWindow.saveState()` remembers their
  layout across sessions.
- Features run in the GUI thread and may import Qt widgets, `core` and
  `features.api`, but not `ui` internals or `backends`.
- Loading third-party plugins (for example through Python entry points) is
  not implemented yet; when it is, it only needs to create `Feature` objects.
- The interface will grow as features need more (video overlays for zoom,
  for example). Additions should stay engine-neutral, like `Player`.
