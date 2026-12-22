# SPDX-License-Identifier: GPL-3.0-or-later
"""The Words panel: the words of the Transcript panel's track, by count or alphabetically.

The panel follows the Transcript panel's track. Its words are counted in a
worker (:class:`~tarkka.core.subtitles.words.WordCounter`) when the panel is
on screen, not while it is closed or a tab behind another; a track that is
still growing, a transcript being recognised, is counted again once no lines
have come for :data:`GROWING_PAUSE_MS`. Common
words are hidden unless "Show common words" is on, and word forms are
grouped by their stem when "Group word forms" is on and Snowball has a
stemmer for the language. Clicking a word asks for a search in the
Transcript panel; the list keeps its order and scroll position for the way
back (ADR 0040).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QSignalBlocker,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QGuiApplication, QIcon, QKeyEvent, QPalette, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QStackedWidget,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.core.subtitles.words import (
    WordCount,
    WordCounter,
    WordEntry,
    WordForm,
    fold,
    needs_guess,
    snowball_language,
    word_entries,
)
from tarkka.features.api import FeatureSettings
from tarkka.features.transcript.panel import TranscriptPanel

KEY_GROUP = "words_group"
KEY_SHOW_COMMON = "words_show_common"
KEY_HIDDEN = "words_hidden"
KEY_SORT_COLUMN = "words_sort_column"
KEY_SORT_DESCENDING = "words_sort_descending"

#: A track that is still growing is counted again once no lines have come for this long.
GROWING_PAUSE_MS = 2000
#: At most this many forms are named in a group's tooltip.
TOOLTIP_FORMS = 15

WORD_COLUMN = 0
COUNT_COLUMN = 1
EntryRole = Qt.ItemDataRole.UserRole + 1

_Index = QModelIndex | QPersistentModelIndex


def language_name(language: str) -> str:
    """Snowball's language name for display: "finnish" → "Finnish"."""
    return language.capitalize()


class WordListModel(QAbstractTableModel):
    """The word list: entries filtered by the filter text and sorted by a column."""

    def __init__(self, parent: object = None) -> None:
        super().__init__(parent)
        self._entries: list[WordEntry] = []
        self._rows: list[WordEntry] = []
        self._hidden: frozenset[str] = frozenset()
        self._filter = ""
        self._column = COUNT_COLUMN
        self._order = Qt.SortOrder.DescendingOrder

    # -- content ---------------------------------------------------------------

    @property
    def rows(self) -> list[WordEntry]:
        """The entries listed, in their order."""
        return list(self._rows)

    @property
    def sort_column(self) -> int:
        return self._column

    @property
    def sort_order(self) -> Qt.SortOrder:
        return self._order

    def set_entries(self, entries: Sequence[WordEntry], hidden: Collection[str] = ()) -> None:
        """List these entries; ``hidden`` are the words the user hid, for tooltips."""
        self.beginResetModel()
        self._entries = list(entries)
        self._hidden = frozenset(hidden)
        self._update_rows()
        self.endResetModel()

    def set_filter(self, text: str) -> None:
        """List only the entries with a form that contains this text."""
        needle = fold(text.strip())
        if needle == self._filter:
            return
        self.beginResetModel()
        self._filter = needle
        self._update_rows()
        self.endResetModel()

    def entry(self, row: int) -> WordEntry:
        return self._rows[row]

    def matched_form(self, entry: WordEntry) -> WordForm | None:
        """The form the filter found, when it is not the word the row shows.

        The filter "kel" lists the group "hetken" for its form "hetkellä";
        the row then names that form, so that it is clear why it is listed.
        """
        needle = self._filter
        if not needle or needle in entry.key:
            return None
        return next((form for form in entry.forms if needle in form.key), None)

    def row_of(self, key: str) -> int | None:
        """The row of the entry with this form, if listed."""
        for row, entry in enumerate(self._rows):
            if key in entry.keys:
                return row
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if column not in (WORD_COLUMN, COUNT_COLUMN):
            return
        self.beginResetModel()
        self._column = column
        self._order = order
        self._update_rows()
        self.endResetModel()

    def _update_rows(self) -> None:
        needle = self._filter
        rows = [
            entry
            for entry in self._entries
            if not needle or any(needle in key for key in entry.keys)
        ]
        descending = self._order == Qt.SortOrder.DescendingOrder
        if self._column == WORD_COLUMN:
            rows.sort(key=lambda entry: entry.key, reverse=descending)
        elif descending:  # alphabetically among equal counts, whichever way
            rows.sort(key=lambda entry: (-entry.count, entry.key))
        else:
            rows.sort(key=lambda entry: (entry.count, entry.key))
        self._rows = rows

    # -- QAbstractItemModel ------------------------------------------------------

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else 2

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        entry = self._rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == COUNT_COLUMN:
                return entry.count
            form = self.matched_form(entry)
            return f"{entry.spelling} ({form.spelling})" if form else entry.spelling
        if role == Qt.ItemDataRole.TextAlignmentRole and column == COUNT_COLUMN:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            return entry_tooltip(entry, self._hidden)
        if role == Qt.ItemDataRole.ForegroundRole and entry.common:
            palette = QGuiApplication.palette()
            return palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text)
        if role == EntryRole:
            return entry
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return "Word" if section == WORD_COLUMN else "Count"
        if role == Qt.ItemDataRole.InitialSortOrderRole:
            # A first click sorts counts from the most common, words from A.
            if section == COUNT_COLUMN:
                return Qt.SortOrder.DescendingOrder.value
            return Qt.SortOrder.AscendingOrder.value
        return None


def entry_tooltip(entry: WordEntry, hidden: Collection[str] = ()) -> str:
    """A row's tooltip: a group's forms, why a word is greyed, what a click does."""
    lines: list[str] = []
    if len(entry.forms) > 1:
        lines.append(f"{len(entry.forms)} forms:")
        lines += [f"{form.spelling} ({form.count})" for form in entry.forms[:TOOLTIP_FORMS]]
        if len(entry.forms) > TOOLTIP_FORMS:
            lines.append(f"and {len(entry.forms) - TOOLTIP_FORMS} more")
        lines.append("")
    if entry.common:
        if any(key in hidden for key in entry.keys):
            lines.append("Hidden by you")
        else:
            lines.append("A common word")
    lines.append(f"Click to search for {search_subject(entry)}")
    return "\n".join(lines)


def search_subject(entry: WordEntry) -> str:
    """What a click on the row searches for, in words: the word, or a group's forms."""
    if len(entry.forms) > 1:
        return f"all {len(entry.forms)} forms"
    return entry.query


class FilterField(QLineEdit):
    """The word filter. Esc clears it and leaves; it never takes focus from Tab."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setClearButtonEnabled(True)
        self.setPlaceholderText("Filter words")
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    def event(self, event: QEvent) -> bool:
        # Claim Esc before the window's shortcut (leaving fullscreen) gets it.
        if event.type() == QEvent.Type.ShortcutOverride:
            assert isinstance(event, QKeyEvent)
            if event.key() == Qt.Key.Key_Escape:
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.clear()
            self.clearFocus()
            event.accept()
            return
        super().keyPressEvent(event)


class _Subject:
    """The track a count is of, and its lines at the time: tells when to count again."""

    __slots__ = ("cues", "length", "track")

    def __init__(self, track: SubtitleTrack) -> None:
        # The objects themselves, not their ids: a later track could reuse an id.
        self.track = track
        self.cues: list[Cue] = track.cues
        self.length = len(track.cues)

    def same(self, track: SubtitleTrack) -> bool:
        """Whether the track's lines are still those counted."""
        return track is self.track and track.cues is self.cues and len(track.cues) == self.length


class WordsPanel(QWidget):
    """The words of the Transcript panel's track (ADR 0040)."""

    #: A word was clicked. Argument: the text to search for in the Transcript panel.
    search_requested = Signal(str)
    #: "Add to watched words". Argument: the entry's text for the watch list.
    watch_requested = Signal(str)

    def __init__(
        self,
        transcript: TranscriptPanel,
        store: SubtitleStore,
        settings: FeatureSettings,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._transcript = transcript
        self._store = store
        self._settings = settings
        self._group = bool(settings.value(KEY_GROUP, True, bool))
        self._show_common = bool(settings.value(KEY_SHOW_COMMON, False, bool))
        hidden = str(settings.value(KEY_HIDDEN, "", str) or "")
        self._hidden: set[str] = {line.strip() for line in hidden.splitlines() if line.strip()}
        #: The count shown, and the track it is of.
        self._count: WordCount | None = None
        self._count_track: SubtitleTrack | None = None
        #: What was last asked to be counted (counted, or being counted).
        self._subject: _Subject | None = None
        #: The track changed while the panel was not on screen.
        self._stale = True

        self._counter = WordCounter(self)
        self._grow_timer = QTimer(self)
        self._grow_timer.setSingleShot(True)
        self._grow_timer.setInterval(GROWING_PAUSE_MS)

        self._build_ui()
        self._grow_timer.timeout.connect(self._count_again)
        self._counter.counted.connect(self._on_counted)
        transcript.track_changed.connect(self._refresh)
        store.tracks_changed.connect(self._refresh)
        store.track_updated.connect(self._on_track_updated)
        self._refresh()

    # -- public API ----------------------------------------------------------------

    @property
    def count(self) -> WordCount | None:
        """The count shown, if any."""
        return self._count

    @property
    def model(self) -> WordListModel:
        return self._model

    @property
    def busy(self) -> bool:
        """Counting, or waiting for a growing track to pause."""
        return self._counter.busy or self._grow_timer.isActive()

    @property
    def hidden_words(self) -> frozenset[str]:
        return frozenset(self._hidden)

    def set_group_forms(self, enabled: bool) -> None:
        self._group = bool(enabled)
        self._settings.set_value(KEY_GROUP, self._group)
        with QSignalBlocker(self._group_action):
            self._group_action.setChecked(self._group)
        self._show_entries()

    def set_show_common(self, enabled: bool) -> None:
        self._show_common = bool(enabled)
        self._settings.set_value(KEY_SHOW_COMMON, self._show_common)
        with QSignalBlocker(self._common_action):
            self._common_action.setChecked(self._show_common)
        self._show_entries()

    def hide_words(self, keys: Collection[str]) -> None:
        """Hide these words (form keys) from now on, as common words."""
        self._set_hidden(self._hidden | set(keys))

    def show_words(self, keys: Collection[str]) -> None:
        """List these hidden words again."""
        self._set_hidden(self._hidden - set(keys))

    def set_filter(self, text: str) -> None:
        self._filter.setText(text)

    def sort_by(self, column: int, order: Qt.SortOrder) -> None:
        self._view.sortByColumn(column, order)

    def choose(self, row: int) -> None:
        """Search for the word in this row, as a click does."""
        self.search_requested.emit(self._model.entry(row).query)

    def shutdown(self) -> None:
        self._counter.cancel()
        self._grow_timer.stop()

    def on_screen(self) -> bool:
        """Whether the panel can be seen: shown, and not a tab behind another.

        A dock behind another tab stays visible to Qt; only its visible
        region is empty.
        """
        return self.isVisible() and not self.visibleRegion().isEmpty()

    def notice_shown(self, shown: bool = True) -> None:
        """The panel's dock was shown or its tab chosen (``QDockWidget.visibilityChanged``)."""
        if shown and self._stale:
            # Once the tab switch has settled and the panel has a visible region.
            QTimer.singleShot(0, self._refresh_if_stale)

    # -- construction --------------------------------------------------------------

    def _build_ui(self) -> None:
        self._filter = FilterField()
        self._filter.textChanged.connect(self._on_filter_changed)

        self._group_action = QAction("Group word forms", self)
        self._group_action.setCheckable(True)
        self._group_action.setChecked(self._group)
        self._group_action.toggled.connect(self.set_group_forms)
        self._common_action = QAction("Show common words", self)
        self._common_action.setCheckable(True)
        self._common_action.setChecked(self._show_common)
        self._common_action.setToolTip(
            "List the language's common words and the words you hid, greyed"
        )
        self._common_action.toggled.connect(self.set_show_common)

        options = QToolButton()
        options.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        options.setAutoRaise(True)
        options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        options.setToolTip("Word list options")
        icon = QIcon.fromTheme("view-more-symbolic", QIcon.fromTheme("preferences-other"))
        if icon.isNull():
            options.setText("⋮")
        else:
            options.setIcon(icon)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction(self._group_action)
        menu.addAction(self._common_action)
        options.setMenu(menu)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self._filter, 1)
        top.addWidget(options)

        self._model = WordListModel(self)
        self._view = QTreeView()
        self._view.setModel(self._model)
        self._view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._view.setRootIsDecorated(False)
        self._view.setUniformRowHeights(True)
        self._view.setAllColumnsShowFocus(True)
        self._view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header = self._view.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(WORD_COLUMN, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COUNT_COLUMN, QHeaderView.ResizeMode.ResizeToContents)
        header.setSortIndicatorShown(True)
        self._view.setSortingEnabled(True)
        column = int(self._settings.value(KEY_SORT_COLUMN, COUNT_COLUMN, int))
        descending = bool(self._settings.value(KEY_SORT_DESCENDING, True, bool))
        if column not in (WORD_COLUMN, COUNT_COLUMN):
            column = COUNT_COLUMN
        order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
        self._view.sortByColumn(column, order)
        header.sortIndicatorChanged.connect(self._on_sorted)
        self._view.clicked.connect(self._on_clicked)
        self._view.customContextMenuRequested.connect(self._show_context_menu)

        self._message = QLabel()
        self._message.setWordWrap(True)
        self._message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message.setMargin(12)
        self._message.setEnabled(False)  # greyed-out text
        self._pages = QStackedWidget()
        self._pages.addWidget(self._view)
        self._pages.addWidget(self._message)

        self._totals = QLabel()
        self._totals.setWordWrap(True)
        self._totals.setEnabled(False)  # greyed-out text

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        layout.addLayout(top)
        layout.addWidget(self._pages, 1)
        layout.addWidget(self._totals)
        self.setMinimumWidth(180)

    # -- following the transcript's track --------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.notice_shown()

    def _refresh_if_stale(self) -> None:
        if self._stale:
            self._refresh(wait_for_pause=False)

    def _on_track_updated(self, key: str) -> None:
        track = self._transcript.track
        if track is not None and track.key == key:
            self._refresh()

    def _refresh(self, *, wait_for_pause: bool = True) -> None:
        """Count the transcript's track if its lines changed, or say why there are none.

        Only while the panel is on screen; otherwise when it is shown. A
        track that is still growing is counted again once its lines pause.
        """
        track = self._transcript.track
        message = _status_message(track, self._store.problem)
        if message or track is None:
            self._forget()
            self._show_message(message)
            return
        if self._subject is not None and self._subject.same(track):
            return  # counted, or being counted
        if not self.on_screen():
            self._stale = True
            return
        self._stale = False
        growing = self._subject is not None and self._subject.track is track and track.activity
        if growing and wait_for_pause:
            self._subject = _Subject(track)
            self._grow_timer.start()  # restarted by each addition: count once they pause
            return
        self._start_count(track)

    def _count_again(self) -> None:
        track = self._transcript.track
        if track is None or self._subject is None or track is not self._subject.track:
            self._refresh()
        elif not self.on_screen():
            self._stale = True
            self._subject = None
        else:
            self._start_count(track)

    def _start_count(self, track: SubtitleTrack) -> None:
        self._grow_timer.stop()
        self._subject = _Subject(track)
        tag = track.language
        self._counter.count(
            [cue.plain for cue in track.cues], snowball_language(tag), guess=needs_guess(tag)
        )
        if self._count_track is not track:
            self._show_message("Counting words…")

    def _forget(self) -> None:
        if self._subject is None and self._count is None:
            return
        self._counter.cancel()
        self._grow_timer.stop()
        self._subject = None
        self._count = None
        self._count_track = None
        self._model.set_entries([])
        self._update_totals()

    def _on_counted(self, count: WordCount | None) -> None:
        subject = self._subject
        if subject is None:
            return
        if count is None:
            self._count = None
            self._count_track = None
            self._model.set_entries([])
            self._update_totals()
            self._show_message("The words could not be counted; see the log file.")
            return
        same_track = self._count_track is subject.track
        self._count = count
        self._count_track = subject.track
        self._show_entries(keep_place=same_track)

    # -- the list --------------------------------------------------------------------

    def _show_entries(self, *, keep_place: bool = True) -> None:
        """List the count's words with the current switches."""
        count = self._count
        self._group_action.setEnabled(count is None or count.stemmed)
        if count is not None and not count.stemmed:
            self._group_action.setToolTip(
                "Word forms are grouped only for languages that Snowball stems"
            )
        else:
            self._group_action.setToolTip("Count the forms of a word together")
        if count is None:
            return
        entries = word_entries(
            count,
            group=self._group and count.stemmed,
            hidden=self._hidden,
            show_common=self._show_common,
        )
        top_key, current_key = self._place() if keep_place else (None, None)
        self._model.set_entries(entries, self._hidden)
        self._restore_place(top_key, current_key)
        if count.total:
            self._pages.setCurrentWidget(self._view)
        else:
            self._show_message("This track has no words to count.")
        self._update_totals()

    def _place(self) -> tuple[str | None, str | None]:
        """The words at the top of the list and selected, to find them again."""
        model = self._model
        top = self._view.indexAt(QPoint(1, 1))
        current = self._view.currentIndex()
        return (
            model.entry(top.row()).key if top.isValid() else None,
            model.entry(current.row()).key if current.isValid() else None,
        )

    def _restore_place(self, top_key: str | None, current_key: str | None) -> None:
        model = self._model
        if current_key is not None and (row := model.row_of(current_key)) is not None:
            self._view.setCurrentIndex(model.index(row, WORD_COLUMN))
        if top_key is not None and (row := model.row_of(top_key)) is not None:
            self._view.scrollTo(
                model.index(row, WORD_COLUMN), QAbstractItemView.ScrollHint.PositionAtTop
            )
        else:
            self._view.scrollToTop()

    def _update_totals(self) -> None:
        count = self._count
        if count is None or not count.total:
            self._totals.setText("")
            self._totals.setToolTip("")
            self._totals.setVisible(False)
            return
        grouped = self._group and count.stemmed
        if grouped:
            different = len({count.stems.get(form.key, form.key) for form in count.forms})
        else:
            different = len(count.forms)
        listed = self._model.rowCount()
        self._totals.setVisible(self._pages.currentWidget() is self._view)
        text = f"{count.total:,} words, {different:,} different"
        if listed != different:
            text += f", {listed:,} listed"
        tips = []
        if count.language:
            name = language_name(count.language)
            text += f" · {name}"
            if count.guessed:
                text += " (guessed)"
                tips.append(f"Language guessed from the words: {name}")
            if grouped:
                forms = len(count.forms)
                tips.append(f"{forms:,} word forms, grouped by Snowball's {name} stemmer")
        else:
            tips.append("Language unknown: no common words are hidden")
        self._totals.setText(text)
        self._totals.setToolTip("\n".join(tips))

    def _show_message(self, text: str) -> None:
        self._message.setText(text)
        self._pages.setCurrentWidget(self._message)
        self._totals.setVisible(False)

    def _set_hidden(self, hidden: set[str]) -> None:
        if hidden == self._hidden:
            return
        self._hidden = hidden
        self._settings.set_value(KEY_HIDDEN, "\n".join(sorted(hidden)))
        self._show_entries()

    def _on_filter_changed(self, text: str) -> None:
        self._model.set_filter(text)
        self._update_totals()

    def _on_sorted(self, column: int, order: Qt.SortOrder) -> None:
        self._settings.set_value(KEY_SORT_COLUMN, column)
        self._settings.set_value(KEY_SORT_DESCENDING, order == Qt.SortOrder.DescendingOrder)

    def _on_clicked(self, index: QModelIndex) -> None:
        if index.isValid():
            self._filter.clearFocus()  # let Space and the other shortcuts reach the player
            self.choose(index.row())

    def _show_context_menu(self, position: QPoint) -> None:
        menu = self.context_menu(self._view.indexAt(position))
        menu.exec(self._view.viewport().mapToGlobal(position))
        menu.deleteLater()

    def context_menu(self, index: QModelIndex) -> QMenu:
        """The list's context menu for a row (an invalid index: no row)."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        if index.isValid():
            entry = self._model.entry(index.row())
            search = menu.addAction(f"Search for {search_subject(entry)}")
            search.triggered.connect(lambda: self.search_requested.emit(entry.query))
            watch = menu.addAction("Add to watched words")
            watch.setToolTip(f"Look for {entry.watch_text} in every file")
            watch.triggered.connect(lambda: self.watch_requested.emit(entry.watch_text))
            keys = entry.keys
            if any(key in self._hidden for key in keys):
                again = menu.addAction("Show this word again")
                again.triggered.connect(lambda: self.show_words(keys))
            else:
                hide = menu.addAction("Hide this word")
                hide.setToolTip("Hide it as a common word, also in other files")
                hide.triggered.connect(lambda: self.hide_words(keys))
            menu.addSeparator()
        menu.addAction(self._group_action)
        menu.addAction(self._common_action)
        return menu


def _status_message(track: SubtitleTrack | None, problem: str) -> str:
    """Why there are no words to count, or "" when there are lines."""
    if track is None:
        return problem or "No subtitles to count words in."
    if track.status is TrackStatus.LOADING:
        return "Reading subtitles…"
    if track.status is TrackStatus.FAILED:
        return "The subtitles could not be read."
    if track.status is not TrackStatus.READY:
        return "This track has no text to count words in."
    if not track.cues:
        return f"{track.activity}…" if track.activity else "This track contains no text."
    return ""
