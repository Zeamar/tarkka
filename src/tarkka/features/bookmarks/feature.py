# SPDX-License-Identifier: GPL-3.0-or-later
"""Bookmarks: mark moments with notes, jump between them, export them as text.

Bookmarks are exact: a jump lands on the bookmarked frame, without the
transcript's pre-roll. They are stored next to the video by
:class:`~tarkka.core.bookmarks.BookmarkStore` and shown on the seek bar,
where hovering over a mark shows its note.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

from tarkka.core.bookmarks import Bookmark, BookmarkStore, export_text
from tarkka.core.player import Player
from tarkka.core.timefmt import format_time, needs_hours
from tarkka.features.api import Feature, FeatureContext, PanelArea
from tarkka.features.bookmarks.panel import BookmarksPanel

#: Bookmark marks on the seek bar; search hits are orange, the loop green.
BOOKMARK_COLOUR = QColor(70, 150, 255)
#: Shown on the seek bar for a bookmark without a note.
UNTITLED = "Bookmark"


class BookmarksFeature(Feature):
    id = "bookmarks"
    title = "Bookmarks"

    def __init__(self, data_dir: Path | None = None) -> None:
        #: Where bookmarks go when a video's folder cannot be written to (None: default).
        self._data_dir = data_dir
        self._context: FeatureContext | None = None
        self.store: BookmarkStore | None = None
        self.panel: BookmarksPanel | None = None

    @property
    def player(self) -> Player:
        assert self._context is not None
        return self._context.player

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        store = self.store = BookmarkStore(self._data_dir, parent=context.parent_widget)
        panel = self.panel = BookmarksPanel()
        # A tab next to the transcript: both are lists of moments.
        context.add_panel(
            "panel", panel, "Bookmarks", PanelArea.RIGHT, shortcut="Ctrl+B", tabbed=True
        )

        menu = "Bookmarks"
        context.add_action("&Add bookmark", self.add, menu=menu, shortcuts=["B"])
        context.add_action(
            "Add bookmark with &note…", self.add_with_note, menu=menu, shortcuts=["Shift+B"]
        )
        context.add_action("Ne&xt bookmark", self.go_next, menu=menu, shortcuts=["PgDown"])
        context.add_action("&Previous bookmark", self.go_previous, menu=menu, shortcuts=["PgUp"])
        context.add_action("&Export bookmarks…", self.export, menu=menu)

        panel.jump_requested.connect(self.jump_to)
        panel.add_requested.connect(self.add)
        panel.edit_requested.connect(self.edit_note)
        panel.delete_requested.connect(self.delete)
        panel.export_requested.connect(self.export)
        panel.set_add_enabled(False)

        store.changed.connect(self._show_bookmarks)
        store.status_changed.connect(panel.set_status)
        store.exported.connect(self._on_exported)
        context.player.file_loaded.connect(self._on_file_loaded)
        context.player.media_closed.connect(self._on_media_closed)
        context.player.duration_changed.connect(lambda _duration: self._show_bookmarks())

    def deactivate(self) -> None:
        if self.store is not None:
            self.store.shutdown()

    # -- commands ----------------------------------------------------------------

    def add(self) -> Bookmark | None:
        """Bookmark the current frame."""
        store = self._store_for_video()
        if store is None:
            return None
        time = self.player.position
        existing = store.find(time)
        if existing is not None:
            self._select(existing)
            self._say(f"Already bookmarked: {self._time(existing.time)}")
            return None
        mark = store.add(time)
        if mark is not None:
            self._select(mark)
            self._say(f"Bookmark added at {self._time(mark.time)}")
        return mark

    def add_with_note(self) -> Bookmark | None:
        """Bookmark the current frame and write a note for it."""
        store = self._store_for_video()
        if store is None:
            return None
        time = self.player.position  # the moment of the key press, not after typing
        existing = store.find(time)
        note = self.ask_note(
            "Add bookmark", f"Note for {self._time(time)}:", existing.note if existing else ""
        )
        if note is None:
            return None
        mark = store.set_note(existing, note) if existing else store.add(time, note)
        if mark is not None:
            self._select(mark)
            self._say(f"Bookmark added at {self._time(mark.time)}")
        return mark

    def edit_note(self, mark: Bookmark) -> None:
        if self.store is None:
            return
        note = self.ask_note("Edit note", f"Note for {self._time(mark.time)}:", mark.note)
        if note is not None and note != mark.note:
            self._select(self.store.set_note(mark, note))

    def delete(self, mark: Bookmark) -> None:
        if self.store is None:
            return
        if mark.note.strip() and not self.confirm(
            f"Delete the bookmark at {self._time(mark.time)} and its note?"
        ):
            return
        self.store.remove(mark)
        self._say(f"Bookmark at {self._time(mark.time)} deleted")

    def jump_to(self, time: float) -> None:
        # Exactly on the bookmarked frame: no pre-roll.
        self.player.seek(time, precise=True)

    def go_next(self) -> None:
        store = self._store_for_video()
        if store is None:
            return
        mark = store.next_after(self.player.position)
        if mark is None:
            self._say("No later bookmark")
        else:
            self._go(mark)

    def go_previous(self) -> None:
        store = self._store_for_video()
        if store is None:
            return
        mark = store.previous_before(self.player.position)
        if mark is None:
            self._say("No earlier bookmark")
        else:
            self._go(mark)

    def export(self) -> None:
        store = self.store
        if store is None or store.video is None or not store.bookmarks:
            self._say("No bookmarks to export")
            return
        path = self.ask_export_path(store.video.parent / f"{store.video.stem} bookmarks.txt")
        if path is None:
            return
        text = export_text(store.video.name, store.bookmarks, show_hours=self._show_hours())
        store.export(path, text)

    # -- dialogs (replaced in tests) ----------------------------------------------

    def ask_note(self, title: str, label: str, text: str) -> str | None:
        """Ask for a note (several lines allowed); None when cancelled."""
        assert self._context is not None
        note, accepted = QInputDialog.getMultiLineText(
            self._context.parent_widget, title, label, text
        )
        return note.strip() if accepted else None

    def confirm(self, question: str) -> bool:
        assert self._context is not None
        answer = QMessageBox.question(self._context.parent_widget, "Bookmarks", question)
        return answer == QMessageBox.StandardButton.Yes

    def ask_export_path(self, suggestion: Path) -> Path | None:
        assert self._context is not None
        dialog = QFileDialog(
            self._context.parent_widget, "Export bookmarks", str(suggestion), "Text files (*.txt)"
        )
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix("txt")
        # Qt's own dialog, as for opening files (docs/decisions/0006).
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        chosen = dialog.selectedFiles()
        dialog.deleteLater()
        return Path(chosen[0]) if accepted and chosen else None

    # -- internals ---------------------------------------------------------------

    def _store_for_video(self) -> BookmarkStore | None:
        if self.store is None or self.store.video is None or not self.player.has_media:
            self._say("Open a video first")
            return None
        return self.store

    def _on_file_loaded(self, path: str) -> None:
        assert self.store is not None and self.panel is not None
        if path:
            self.store.open(Path(path))
            self.panel.set_add_enabled(True)

    def _on_media_closed(self) -> None:
        assert self.store is not None and self.panel is not None
        self.panel.set_add_enabled(False)
        self.store.close()

    def _show_bookmarks(self) -> None:
        if self.store is None or self.panel is None or self._context is None:
            return
        marks = self.store.bookmarks
        self.panel.set_bookmarks(marks, show_hours=self._show_hours())
        self._context.set_seekbar_markers(
            [mark.time for mark in marks],
            color=BOOKMARK_COLOUR,
            labels=[mark.title or UNTITLED for mark in marks],
        )

    def _go(self, mark: Bookmark) -> None:
        self.jump_to(mark.time)
        self._select(mark)
        title = f"  {mark.title}" if mark.title else ""
        self._say(f"{self._time(mark.time)}{title}")

    def _select(self, mark: Bookmark) -> None:
        if self.panel is not None:
            self.panel.select(mark.time)

    def _on_exported(self, path: str, error: str) -> None:
        if error:
            self._say(f"Export failed: {error}")
        else:
            self._say(f"Bookmarks exported to {Path(path).name}")

    def _show_hours(self) -> bool:
        return needs_hours(self.player.duration)

    def _time(self, seconds: float) -> str:
        return format_time(seconds, show_hours=self._show_hours(), milliseconds=True)

    def _say(self, text: str) -> None:
        if self._context is not None:
            self._context.show_message(text)
