# 0006. Qt's own file dialog instead of the platform one

- Status: accepted
- Date: 2026-11-28

## Context

By default `QFileDialog` uses the platform's native dialog. On Linux Mint
Cinnamon that is the GTK file chooser, run inside the Qt process by Qt's GTK
platform theme. On the first start of Tarkka, File → Open showed no dialog
and the program stopped responding: even the window's close button did
nothing. The system log showed that the GTK file chooser had started, and no
errors. The likely explanation is that the dialog opened behind other windows
(the window manager does not always give focus to a GTK window created by a
Qt application), and being modal it blocked the main window. Later starts
worked, so the problem is intermittent and hard to reproduce.

## Decision

Use Qt's own file dialog (`QFileDialog.Option.DontUseNativeDialog`). It is a
normal Qt window, transient for the main window, so the window manager keeps
it above the main window and gives it focus. Its sidebar lists the computer,
the home, Videos, Downloads and Desktop folders and the last used folder; its
size and view settings are remembered.

## Consequences

- The dialog is reliable and looks the same on every platform.
- It does not look like the desktop's own dialog and does not show GTK
  bookmarks.
- If a native dialog is wanted later, it can be offered as a setting, but the
  default stays the Qt dialog.
