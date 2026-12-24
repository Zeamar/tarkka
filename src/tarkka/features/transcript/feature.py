# SPDX-License-Identifier: GPL-3.0-or-later
"""The transcript feature: subtitle panel, search, hit navigation and seek bar marks.

It also watches for the words of the watch list in every file (ADR 0040):
violet seek bar marks, the panel's row and bars, keys to visit them, and a
message when a file's tracks have been read and something was found. The
Words panel lists the words of the Transcript panel's track; clicking one
searches for it there.

Undo and Redo take back and make again the edits of recognised tracks
(ADR 0041), and Replace hits and Delete lines with hits edit the panel's
track through the search. They are window actions, so their keys work
while the panel has no focus; in a text field Undo and Redo undo typing,
as they always do.
"""

from __future__ import annotations

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog

from tarkka.core.subtitles.search import parse_alternatives
from tarkka.core.subtitles.watch import WordWatcher, parse_watch_list
from tarkka.features.api import Feature, FeatureContext, PanelArea
from tarkka.features.transcript.delegates import WATCH_COLOUR
from tarkka.features.transcript.panel import TranscriptPanel
from tarkka.features.transcript.watch import WatchListDialog
from tarkka.features.transcript.words import WordsPanel

KEY_WATCH_LIST = "watch_list"
KEY_WATCH_ENABLED = "watch_enabled"
#: At most this many entries are named in the message when a file opens.
ANNOUNCED_ENTRIES = 5
ANNOUNCE_TIMEOUT_MS = 5000
#: The texts of Undo and Redo while there is nothing to undo or redo.
UNDO_TEXT = "&Undo edit"
REDO_TEXT = "R&edo edit"
#: Their keys: the usual ones on Linux and Windows, without the older
#: Alt+Backspace that Qt also lists.
UNDO_KEYS = ("Ctrl+Z",)
REDO_KEYS = ("Ctrl+Shift+Z", "Ctrl+Y")
REPLACE_KEYS = ("Ctrl+H",)


class TranscriptFeature(Feature):
    id = "transcript"
    title = "Transcript"

    def __init__(self) -> None:
        self.panel: TranscriptPanel | None = None
        self.words: WordsPanel | None = None
        self.watcher: WordWatcher | None = None
        self.watch_action: QAction | None = None
        self.undo_action: QAction | None = None
        self.redo_action: QAction | None = None
        self.replace_action: QAction | None = None
        self.delete_hits_action: QAction | None = None
        self._context: FeatureContext | None = None
        #: A file was opened and its watched words have not been announced yet.
        self._announce = False

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        settings = context.settings
        watcher = WordWatcher(context.subtitles, context.subtitles)
        watcher.set_entries(parse_watch_list(self.watch_list_text))
        watcher.set_enabled(bool(settings.value(KEY_WATCH_ENABLED, True, bool)))
        self.watcher = watcher

        panel = TranscriptPanel(context.player, context.subtitles, settings, watcher=watcher)
        self.panel = panel
        dock = context.add_panel("panel", panel, "Transcript", PanelArea.RIGHT, shortcut="T")
        panel.hits_changed.connect(lambda times: context.set_seekbar_markers(times, group="hits"))
        panel.saved.connect(lambda name: context.show_message(f"Saved {name}"))
        watcher.changed.connect(self._mark_watched)
        watcher.settled.connect(self._announce_found)
        context.player.file_loaded.connect(self._on_file_loaded)

        words = WordsPanel(panel, context.subtitles, settings)
        self.words = words
        # A tab beside the transcript, which its clicks bring to the front.
        words_dock = context.add_panel("words", words, "Words", PanelArea.RIGHT, tabbed=True)
        words_dock.visibilityChanged.connect(words.notice_shown)  # its tab chosen

        def search_word(text: str) -> None:
            dock.show()
            dock.raise_()
            panel.set_query(text)

        words.search_requested.connect(search_word)
        words.watch_requested.connect(self.watch_word)

        def find() -> None:
            dock.show()
            dock.raise_()
            panel.focus_search()

        context.add_action("&Find in subtitles…", find, menu="Subtitles", shortcuts=["Ctrl+F"])
        context.add_action("&Next hit", panel.next_hit, menu="Subtitles", shortcuts=["F3"])
        context.add_action(
            "&Previous hit", panel.previous_hit, menu="Subtitles", shortcuts=["Shift+F3"]
        )
        context.add_action(
            "Next &watched word",
            lambda: self._visit_watched(forward=True),
            menu="Subtitles",
            shortcuts=["Ctrl+F3"],
        )
        context.add_action(
            "Previous w&atched word",
            lambda: self._visit_watched(forward=False),
            menu="Subtitles",
            shortcuts=["Ctrl+Shift+F3"],
        )
        self.watch_action = context.add_action(
            "&Mark watched words", self._toggle_watching, menu="Subtitles", checkable=True
        )
        self.watch_action.setChecked(watcher.enabled)
        context.add_action("Watched w&ords…", self.edit_watch_list, menu="Subtitles")

        store = context.subtitles
        self.undo_action = context.add_action(
            UNDO_TEXT, store.undo, menu="Subtitles", shortcuts=UNDO_KEYS
        )
        self.redo_action = context.add_action(
            REDO_TEXT, store.redo, menu="Subtitles", shortcuts=REDO_KEYS
        )
        store.history_changed.connect(self._update_history_actions)
        self._update_history_actions()
        self.replace_action = context.add_action(
            "Rep&lace hits…", panel.replace_hits, menu="Subtitles", shortcuts=REPLACE_KEYS
        )
        self.delete_hits_action = context.add_action(
            "Delete l&ines with hits", panel.delete_lines_with_hits, menu="Subtitles"
        )
        for signal in (
            panel.hits_changed,
            panel.track_changed,
            store.tracks_changed,
            store.track_updated,
            store.history_changed,
        ):
            signal.connect(self._update_hit_actions)
        self._update_hit_actions()

    def _update_hit_actions(self) -> None:
        """Offer Replace hits and Delete lines with hits when the panel's track has hits to edit."""
        available = self.panel is not None and self.panel.can_edit_hits()
        for action in (self.replace_action, self.delete_hits_action):
            if action is not None:
                action.setEnabled(available)

    def _update_history_actions(self) -> None:
        """Name what Undo and Redo would do ("Undo edit line"), and enable them."""
        assert self._context is not None
        store = self._context.subtitles
        for action, text, label in (
            (self.undo_action, UNDO_TEXT, store.undo_label),
            (self.redo_action, REDO_TEXT, store.redo_label),
        ):
            if action is not None:
                action.setEnabled(bool(label))
                action.setText(f"{text.split()[0]} {label.lower()}" if label else text)

    def deactivate(self) -> None:
        if self.panel is not None:
            self.panel.shutdown()
        if self.words is not None:
            self.words.shutdown()

    # -- the watch list ------------------------------------------------------------

    @property
    def watch_list_text(self) -> str:
        assert self._context is not None
        return str(self._context.settings.value(KEY_WATCH_LIST, "", str) or "")

    def set_watch_list(self, text: str, enabled: bool) -> None:
        """Keep the list and whether to look for it, and look again."""
        assert self._context is not None and self.watcher is not None
        settings = self._context.settings
        settings.set_value(KEY_WATCH_LIST, text)
        settings.set_value(KEY_WATCH_ENABLED, enabled)
        self.watcher.set_entries(parse_watch_list(text))
        self.watcher.set_enabled(enabled)
        if self.watch_action is not None:
            self.watch_action.setChecked(enabled)

    def watch_word(self, text: str) -> None:
        """Add a word to the watch list, keeping whether watching is on."""
        assert self._context is not None and self.watcher is not None
        queries = frozenset(parse_alternatives(text))
        if not queries:
            return
        watched = parse_watch_list(self.watch_list_text)
        if any(frozenset(entry.queries) == queries for entry in watched):
            self._context.show_message(f"Already watched: {text}", timeout_ms=3000)
            return
        current = self.watch_list_text.rstrip()
        self.set_watch_list(f"{current}\n{text}" if current else text, self.watcher.enabled)
        message = f"Added {text} to the watched words"
        if not self.watcher.enabled:
            message += "; turn on Subtitles → Mark watched words to mark them"
        self._context.show_message(message, timeout_ms=3000)

    def edit_watch_list(self) -> None:
        assert self.watcher is not None
        answer = self.ask_watch_list(self.watch_list_text, self.watcher.enabled)
        if answer is not None:
            self.set_watch_list(*answer)

    def ask_watch_list(self, text: str, enabled: bool) -> tuple[str, bool] | None:
        """The list's dialog: the new text and switch, or None if cancelled."""
        assert self._context is not None
        dialog = WatchListDialog(text, enabled, self._context.parent_widget)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None
            return dialog.text, dialog.enabled
        finally:
            dialog.deleteLater()

    def _toggle_watching(self) -> None:
        assert self.watch_action is not None
        self.set_watch_list(self.watch_list_text, self.watch_action.isChecked())

    # -- hits --------------------------------------------------------------------

    def _mark_watched(self) -> None:
        assert self._context is not None and self.watcher is not None
        hits = self.watcher.hits
        self._context.set_seekbar_markers(
            [hit.start for hit in hits],
            group="watch",
            color=WATCH_COLOUR,
            labels=[hit.label for hit in hits],
        )

    def _visit_watched(self, *, forward: bool) -> None:
        assert self._context is not None and self.panel is not None and self.watcher is not None
        visit = self.panel.next_watched if forward else self.panel.previous_watched
        if visit():
            return
        if not self.watcher.entries:
            message = "No watched words yet: add them in Subtitles → Watched words…"
        elif not self.watcher.enabled:
            message = "Watched words are not marked: turn on Subtitles → Mark watched words"
        else:
            message = "No watched words in this file"
        self._context.show_message(message, timeout_ms=3000)

    def _on_file_loaded(self, _path: str) -> None:
        self._announce = True

    def _announce_found(self) -> None:
        """Once per file, when its tracks have been read: name the entries found."""
        if not self._announce or self._context is None or self.watcher is None:
            return
        self._announce = False
        found = self.watcher.found()
        if not found:
            return
        named = [f"{item.entry.label} ({item.lines})" for item in found[:ANNOUNCED_ENTRIES]]
        if len(found) > ANNOUNCED_ENTRIES:
            named.append(f"{len(found) - ANNOUNCED_ENTRIES} more")
        self._context.show_message(
            "Watched words: " + ", ".join(named), timeout_ms=ANNOUNCE_TIMEOUT_MS
        )
