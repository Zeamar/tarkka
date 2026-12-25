# SPDX-License-Identifier: GPL-3.0-or-later
"""The transcript panel: a subtitle track as a list that follows the video, plus search.

Following: the line being shown (or, between lines, the next one) is kept in
the middle of the list; between lines the line before is marked, so the list
still shows where playback is. Room above the first line and below the last
lets every line reach the middle. Scrolling the list by hand pauses
following, and a "Resume following" button brings it back. Any jump made from
the panel (clicking a line, a search hit, next/previous hit) resumes
following too.

Scrub mode: scrolling the list moves the video instead. While the list is
moving, fast keyframe seeks go to the line in the middle; when scrolling has
stopped for a moment, an exact seek lands on that line's start. The line in
the middle is marked while scrolling, not the line the keyframe seek lands
in, which is usually an earlier one. Media without a moving picture (an
audio file) is cheap to seek exactly, so there each line is reached by one
exact seek and nothing follows when scrolling stops. Optionally the list
moves by whole lines, the line being scrubbed always exactly in the middle.

Search: case-insensitive substring search over the panel's track or all
tracks; a query in double quotes finds whole words. Hits are listed with the
lines around them above the transcript, and reported through
:attr:`TranscriptPanel.hits_changed` for the seek bar.

Watched words (ADR 0040), when the panel has a :class:`WordWatcher`: a row
under the search field names the entries found in the file, and clicking
one searches for it; lines of the panel's track with watched words have a
bar at the right edge; :meth:`TranscriptPanel.next_watched` and
:meth:`~TranscriptPanel.previous_watched` visit them in every track.

A track without lines to list, such as an image track, shows why, with a
button for each action that features offer for it (recognising the text of
image subtitles, ADR 0038). The options menu saves the panel's track as SRT.

Editing (ADR 0041): a track that Tarkka recognised can be corrected once
complete. A double-click on a line, or Edit line… in its right-click menu,
opens the line in a dialog; Delete line removes it. The edits go through
the :class:`SubtitleStore`, which keeps them for Undo and Redo.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QSignalBlocker,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSlider,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.player import Player
from tarkka.core.subtitles.edits import with_line_text, with_spans_replaced, without_lines
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackAction, TrackStatus
from tarkka.core.subtitles.search import (
    SearchHit,
    jump_target,
    next_hit,
    previous_hit,
    query_text,
    search,
)
from tarkka.core.subtitles.srt import format_srt
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.core.subtitles.watch import WatchEntry, WatchHit, WordWatcher
from tarkka.core.timefmt import needs_hours
from tarkka.features.api import FeatureSettings
from tarkka.features.transcript.delegates import CueDelegate, HitDelegate
from tarkka.features.transcript.editing import LineDialog, ReplaceDialog
from tarkka.features.transcript.models import CueListModel, HitListModel, MarksRole
from tarkka.features.transcript.watch import WatchRow

DEFAULT_PRE_ROLL = 1.5
PRE_ROLL_CHOICES = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0)
#: Scrub mode: how long scrolling must pause before the exact seek.
SCRUB_SETTLE_MS = 200
#: The wheel's angle delta for one notch; line-by-line scrubbing moves a line per notch.
WHEEL_NOTCH = 120
SEARCH_DELAY_MS = 150
#: At most this many hits are listed (all are marked on the seek bar).
MAX_LISTED_HITS = 500
#: After a seek from the panel, position reports older than the seek are
#: ignored until one arrives this close to the target, or the wait times out.
SEEK_ARRIVAL_TOLERANCE = 0.6
SEEK_ARRIVAL_TIMEOUT_S = 1.5
#: Hit navigation counts from the last jump target while the player catches up.
JUMP_MEMORY_S = 1.0

KEY_PRE_ROLL = "pre_roll"
KEY_SCRUB = "scrub"
KEY_SCRUB_BY_LINE = "scrub_by_line"
KEY_SEARCH_ALL = "search_all_tracks"
KEY_LANGUAGE = "panel_language"
KEY_SPLITTER = "splitter"


class SearchField(QLineEdit):
    """Search input. Enter/Down: next hit, Shift+Enter/Up: previous, Esc: clear and leave."""

    next_requested = Signal()
    previous_requested = Signal()

    _HANDLED_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Up, Qt.Key.Key_Down)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setClearButtonEnabled(True)
        self.setPlaceholderText("Search subtitles (Ctrl+F)")
        # Not reachable with Tab, so that the window starts with focus on the video.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    def event(self, event: QEvent) -> bool:
        # Claim these keys before the window's shortcuts (Esc leaves
        # fullscreen, Up/Down change the volume) get them.
        if event.type() == QEvent.Type.ShortcutOverride:
            assert isinstance(event, QKeyEvent)
            if event.key() in self._HANDLED_KEYS:
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.previous_requested.emit()
            else:
                self.next_requested.emit()
        elif key == Qt.Key.Key_Down:
            self.next_requested.emit()
        elif key == Qt.Key.Key_Up:
            self.previous_requested.emit()
        elif key == Qt.Key.Key_Escape:
            self.clear()
            self.clearFocus()
        else:
            super().keyPressEvent(event)
            return
        event.accept()


class _ListView(QListView):
    """List of variable-height, word-wrapped rows that never takes keyboard focus."""

    resized = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setUniformItemSizes(False)
        self.setWordWrap(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.resized.emit()

    def dataChanged(
        self, top_left: QModelIndex, bottom_right: QModelIndex, roles: Sequence[int] = ()
    ) -> None:
        if list(roles) == [MarksRole]:
            # Only marks changed, never a row's size. QListView would lay out
            # every row again and repaint them only after that layout, a paint
            # later than a scroll made at the same time: while scrubbing, the
            # list showed the old line marked for a frame. Repaint them now.
            QAbstractItemView.dataChanged(self, top_left, bottom_right, roles)
            return
        super().dataChanged(top_left, bottom_right, roles)


class _CueListView(_ListView):
    """The transcript list, with room above the first line and below the last.

    The current line is kept in the middle of the list, and the room lets the
    first and last lines get there too: following centres them like any other
    line, and scrub mode, which goes to the line in the middle, reaches them.
    The room belongs to the view; the model has only the lines. It is made by
    lengthening the scroll range and moving the offset at which rows are
    drawn, which painting, ``indexAt``, ``visualRect`` and ``scrollTo`` all
    read.
    """

    # Class attributes, since Qt calls the overrides below during construction.
    #: Heights of the first and last rows at the last layout (0 without rows).
    _first_height = 0
    _last_height = 0
    #: True while a layout moves the scroll bar and puts it back (see updateGeometries).
    adjusting = False
    #: A left double-click, with the row of the press that began it (see
    #: mouseDoubleClickEvent).
    line_double_clicked = Signal(int)
    #: Where the last press landed.
    _pressed: QPersistentModelIndex | None = None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._pressed = QPersistentModelIndex(self.indexAt(event.position().toPoint()))
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        # The first click jumped to its line and following centred it, which
        # mostly moves it from under the pointer: the second press lands on
        # another row. Qt takes that for a press of the other row, and its
        # release for a click, a jump there. The double-click belongs to the
        # line pressed first.
        pressed = self._pressed
        if (
            event.button() == Qt.MouseButton.LeftButton
            and pressed is not None
            and pressed.isValid()
        ):
            event.accept()
            self.line_double_clicked.emit(pressed.row())
            return
        super().mouseDoubleClickEvent(event)

    def room(self) -> tuple[int, int]:
        """Room above and below: enough to centre the first and the last line.

        Worked out from the viewport's current height, not stored: a resize
        (such as the "Resume following" button appearing) leaves the layout
        pending, and Qt may run it in the middle of a call such as
        ``indexAt``, which must see the same offset throughout.
        """
        if not self._first_height:
            return 0, 0
        height = self.viewport().height()
        return max(0, (height - self._first_height) // 2), max(0, (height - self._last_height) // 2)

    def verticalOffset(self) -> int:
        return super().verticalOffset() - self.room()[0]

    def updateGeometries(self) -> None:
        # QListView sets a scroll range without the room, which can pull the
        # value back; it is lengthened and the value put back right after.
        bar = self.verticalScrollBar()
        value = bar.value()
        model = self.model()
        rows = model.rowCount() if model is not None else 0
        # QListView also shows or hides the scroll bar by that shorter range,
        # at once, while the longer one shows it again later. With two lines
        # or more the room always makes the list scroll, so a list shorter
        # than the view lost its scroll bar and got it back on every layout;
        # each change of width laid the rows out again and resized the view,
        # which centred the line and laid them out again: the panel hung.
        policies = Qt.ScrollBarPolicy
        policy = policies.ScrollBarAlwaysOn if rows >= 2 else policies.ScrollBarAsNeeded
        if self.verticalScrollBarPolicy() != policy:
            self.setVerticalScrollBarPolicy(policy)
        adjusting, self.adjusting = self.adjusting, True  # layouts can nest
        try:
            super().updateGeometries()
            if rows == 0:
                self._first_height = self._last_height = 0
                return
            self._first_height = self.rectForIndex(model.index(0, 0)).height()
            self._last_height = self.rectForIndex(model.index(rows - 1, 0)).height()
            above, below = self.room()
            content = self.contentsSize().height()
            bar.setRange(0, max(0, above + content + below - self.viewport().height()))
            bar.setValue(value)
        finally:
            self.adjusting = adjusting


class TranscriptPanel(QWidget):
    #: Start times of all current search hits (for seek bar markers).
    hits_changed = Signal(list)
    #: The panel's track was saved; the argument is the file's name.
    saved = Signal(str)
    #: The panel shows another track (see :attr:`track`), or none.
    track_changed = Signal()

    def __init__(
        self,
        player: Player,
        store: SubtitleStore,
        settings: FeatureSettings,
        parent: QWidget | None = None,
        *,
        watcher: WordWatcher | None = None,
    ) -> None:
        super().__init__(parent)
        self._player = player
        self._store = store
        self._settings = settings
        self._watcher = watcher
        self._track_key: str | None = None
        self._user_chose_track = False
        self._media_path: object = None
        self._following = True
        self._last_focus_row: int | None = None
        self._programmatic_scroll = False
        self._user_scroll_pending = False
        self._scrub_moving = False
        #: The last scrub seek was exact, so none is needed when scrolling stops.
        self._scrub_exact = False
        #: The line scrubbing last sent the video to, until playback leaves it.
        self._scrub_row: int | None = None
        self._wheel_rest = 0
        self._arrival_target: float | None = None
        self._arrival_deadline = 0.0
        self._last_jump: tuple[float, float] | None = None  # (target, monotonic time)
        self._hits: list[SearchHit] = []
        self._current_hit: int | None = None
        #: The track last reported by track_changed.
        self._reported_track: SubtitleTrack | None = None

        self._pre_roll = float(settings.value(KEY_PRE_ROLL, DEFAULT_PRE_ROLL, float))
        self._scrub = bool(settings.value(KEY_SCRUB, False, bool))
        self._scrub_by_line = bool(settings.value(KEY_SCRUB_BY_LINE, False, bool))
        self._search_all = bool(settings.value(KEY_SEARCH_ALL, False, bool))

        self._build_ui()
        self._connect_signals()
        self._rebuild_track_choices()
        self._on_watch_changed()

    # -- public API (used by the feature) --------------------------------------

    @property
    def pre_roll(self) -> float:
        return self._pre_roll

    @property
    def following(self) -> bool:
        return self._following

    @property
    def hits(self) -> list[SearchHit]:
        return list(self._hits)

    @property
    def track(self) -> SubtitleTrack | None:
        return self._store.track(self._track_key) if self._track_key else None

    def focus_search(self) -> None:
        self._search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._search.selectAll()

    def set_query(self, text: str) -> None:
        """Set the search text and search at once (no typing delay)."""
        self._search.setText(text)
        self._run_search()

    def select_track(self, key: str) -> None:
        """Show this track in the panel, as if the user had picked it."""
        index = self._tracks_combo.findData(key)
        if index >= 0:
            self._tracks_combo.setCurrentIndex(index)
            self._on_track_picked(index)

    def set_pre_roll(self, seconds: float) -> None:
        self._pre_roll = max(0.0, float(seconds))
        self._settings.set_value(KEY_PRE_ROLL, self._pre_roll)
        for action in self._pre_roll_group.actions():
            action.setChecked(abs(float(action.data()) - self._pre_roll) < 1e-6)

    def set_scrub_mode(self, enabled: bool) -> None:
        self._scrub = bool(enabled)
        self._settings.set_value(KEY_SCRUB, self._scrub)
        with QSignalBlocker(self._scrub_action):
            self._scrub_action.setChecked(self._scrub)
        self._scrub_by_line_action.setEnabled(self._scrub)

    def set_scrub_by_line(self, enabled: bool) -> None:
        """In scrub mode, move the list by whole lines instead of smoothly."""
        self._scrub_by_line = bool(enabled)
        self._settings.set_value(KEY_SCRUB_BY_LINE, self._scrub_by_line)
        with QSignalBlocker(self._scrub_by_line_action):
            self._scrub_by_line_action.setChecked(self._scrub_by_line)

    def set_search_all_tracks(self, enabled: bool) -> None:
        self._search_all = bool(enabled)
        self._settings.set_value(KEY_SEARCH_ALL, self._search_all)
        with QSignalBlocker(self._search_all_action):
            self._search_all_action.setChecked(self._search_all)
        self._run_search()

    def resume_following(self) -> None:
        self._set_following(True)
        self._follow(self._player.position, force=True)

    def next_hit(self) -> None:
        self._navigate(forward=True)

    def previous_hit(self) -> None:
        self._navigate(forward=False)

    def save_track(self) -> None:
        """Save the lines of the panel's track as SRT, asking where."""
        track = self.track
        media = self._store.media_path
        if track is None or not _savable(track) or media is None:
            return
        language = track.language.strip()
        suffix = f".{language}.srt" if language and "/" not in language else ".srt"
        target = self.ask_save_path(media.with_name(media.stem + suffix))
        if target is None:
            return
        try:
            target.write_text(format_srt(track.cues), encoding="utf-8")
        except OSError as exc:
            message = f"Could not save {target.name}: {exc.strerror}"
            QMessageBox.warning(self, "Save as SRT", message)
            return
        self.saved.emit(target.name)

    def ask_save_path(self, suggestion: Path) -> Path | None:
        """Ask where to save the track (a method, so tests can answer it)."""
        dialog = QFileDialog(self, "Save as SRT", str(suggestion))
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter("SubRip subtitles (*.srt)")
        dialog.setDefaultSuffix("srt")
        # Qt's own dialog, as for opening files (docs/decisions/0006).
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.selectedFiles():
            return None
        return Path(dialog.selectedFiles()[0])

    def _update_save_action(self) -> None:
        track = self.track
        self._save_action.setEnabled(track is not None and _savable(track))
        self._restore_action.setEnabled(self.can_restore())

    def shutdown(self) -> None:
        self._settings.set_value(KEY_SPLITTER, self._splitter.saveState())
        for timer in (self._scrub_timer, self._search_timer):
            timer.stop()

    # -- construction ------------------------------------------------------------

    def _build_ui(self) -> None:
        self._tracks_combo = QComboBox()
        self._tracks_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._tracks_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._tracks_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._tracks_combo.setMinimumContentsLength(12)
        self._tracks_combo.setToolTip("Subtitle track shown in this panel")

        self._options_button = QToolButton()
        self._options_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._options_button.setAutoRaise(True)
        self._options_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._options_button.setToolTip("Transcript options")
        icon = QIcon.fromTheme("view-more-symbolic", QIcon.fromTheme("preferences-other"))
        if icon.isNull():
            self._options_button.setText("⋮")
        else:
            self._options_button.setIcon(icon)
        self._options_button.setMenu(self._build_options_menu())

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self._tracks_combo, 1)
        top.addWidget(self._options_button)

        self._search = SearchField()
        self._hit_label = QLabel()
        self._hit_label.setMinimumWidth(60)
        self._hit_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        search_row = QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.addWidget(self._search, 1)
        search_row.addWidget(self._hit_label)
        self._watch_row = WatchRow()

        self._hit_model = HitListModel(self)
        self._hit_view = _ListView()
        self._hit_view.setModel(self._hit_model)
        self._hit_view.setItemDelegate(HitDelegate(self._hit_view))
        self._hit_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self._cue_model = CueListModel(self)
        self._cue_view = _CueListView()
        self._cue_view.setModel(self._cue_model)
        self._cue_view.setItemDelegate(CueDelegate(self._cue_view))
        self._cue_view.viewport().installEventFilter(self)
        self._cue_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self._message = QLabel()
        self._message.setWordWrap(True)
        self._message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message.setMargin(12)
        self._message.setEnabled(False)  # greyed-out text
        # Buttons for what features offer to do with the track (TrackAction).
        self._action_buttons: list[tuple[TrackAction, QPushButton]] = []
        self._action_row = QHBoxLayout()
        self._action_row.setContentsMargins(0, 0, 0, 0)
        self._message_page = QWidget()
        message_layout = QVBoxLayout(self._message_page)
        message_layout.setContentsMargins(0, 0, 0, 0)
        message_layout.addStretch(1)
        message_layout.addWidget(self._message)
        message_layout.addLayout(self._action_row)
        message_layout.addStretch(1)
        self._pages = QStackedWidget()
        self._pages.addWidget(self._cue_view)
        self._pages.addWidget(self._message_page)

        self._resume_button = QPushButton("Resume following")
        self._resume_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._resume_button.setToolTip(
            "Scroll back to the current line and keep following the video"
        )
        self._resume_button.setVisible(False)

        # What is still adding lines to the shown track, with a Stop button.
        self._activity_label = QLabel()
        self._activity_label.setEnabled(False)  # greyed-out text
        self._stop_button = QPushButton("Stop")
        self._stop_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._activity_bar = QWidget()
        activity_layout = QHBoxLayout(self._activity_bar)
        activity_layout.setContentsMargins(0, 0, 0, 0)
        activity_layout.addWidget(self._activity_label, 1)
        activity_layout.addWidget(self._stop_button)
        self._activity_bar.setVisible(False)

        transcript = QWidget()
        transcript_layout = QVBoxLayout(transcript)
        transcript_layout.setContentsMargins(0, 0, 0, 0)
        transcript_layout.setSpacing(2)
        transcript_layout.addWidget(self._pages, 1)
        transcript_layout.addWidget(self._resume_button)
        transcript_layout.addWidget(self._activity_bar)

        self._splitter = QSplitter(Qt.Orientation.Vertical)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.addWidget(self._hit_view)
        self._splitter.addWidget(transcript)
        self._splitter.setStretchFactor(0, 2)
        self._splitter.setStretchFactor(1, 3)
        state = self._settings.value(KEY_SPLITTER)
        if state is not None:
            self._splitter.restoreState(state)
        self._hit_view.setVisible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        layout.addLayout(top)
        layout.addLayout(search_row)
        layout.addWidget(self._watch_row)
        layout.addWidget(self._splitter, 1)
        self.setMinimumWidth(220)

        self._scrub_timer = QTimer(self)
        self._scrub_timer.setSingleShot(True)
        self._scrub_timer.setInterval(SCRUB_SETTLE_MS)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)

    def _build_options_menu(self) -> QMenu:
        menu = QMenu(self)
        self._scrub_action = menu.addAction("Scrub mode: scrolling moves the video")
        self._scrub_action.setCheckable(True)
        self._scrub_action.setChecked(self._scrub)
        self._scrub_action.toggled.connect(self.set_scrub_mode)
        self._scrub_by_line_action = menu.addAction("Scrub line by line")
        self._scrub_by_line_action.setCheckable(True)
        self._scrub_by_line_action.setChecked(self._scrub_by_line)
        self._scrub_by_line_action.setEnabled(self._scrub)
        self._scrub_by_line_action.setToolTip(
            "Scrolling moves the list a whole line at a time, the line in the middle"
        )
        self._scrub_by_line_action.toggled.connect(self.set_scrub_by_line)
        self._search_all_action = menu.addAction("Search all tracks")
        self._search_all_action.setCheckable(True)
        self._search_all_action.setChecked(self._search_all)
        self._search_all_action.toggled.connect(self.set_search_all_tracks)
        pre_roll_menu = menu.addMenu("Start jumps earlier by")
        self._pre_roll_group = QActionGroup(self)
        for seconds in PRE_ROLL_CHOICES:
            label = "Exactly at the line" if seconds == 0 else f"{seconds:g} s"
            action = QAction(label, self)
            action.setCheckable(True)
            action.setData(seconds)
            action.setActionGroup(self._pre_roll_group)
            action.setChecked(abs(seconds - self._pre_roll) < 1e-6)
            action.triggered.connect(lambda _checked=False, s=seconds: self.set_pre_roll(s))
            pre_roll_menu.addAction(action)
        menu.addSeparator()
        self._save_action = menu.addAction("Save this track as SRT…")
        self._save_action.setToolTip("Save the lines of the track shown here as a SubRip file")
        self._save_action.triggered.connect(self.save_track)
        self._restore_action = menu.addAction("Restore the recognised text…")
        self._restore_action.setToolTip("Take back every edit of the track shown here")
        self._restore_action.triggered.connect(self.restore_recognised_text)
        menu.aboutToShow.connect(self._update_save_action)
        self._update_save_action()
        return menu

    def _connect_signals(self) -> None:
        self._store.tracks_changed.connect(self._rebuild_track_choices)
        self._store.track_updated.connect(self._on_track_updated)
        self._store.track_requested.connect(self._on_track_requested)
        self._player.position_changed.connect(self._on_position)
        self._player.subtitle_track_changed.connect(self._on_onscreen_track_changed)

        self._tracks_combo.activated.connect(self._on_track_picked)
        self._search.textChanged.connect(lambda _text: self._search_timer.start())
        self._search.next_requested.connect(self.next_hit)
        self._search.previous_requested.connect(self.previous_hit)
        self._search_timer.timeout.connect(self._run_search)
        self._hit_view.clicked.connect(self._on_hit_clicked)
        self._cue_view.clicked.connect(self._on_cue_clicked)
        self._cue_view.line_double_clicked.connect(self._on_line_double_clicked)
        self._cue_view.customContextMenuRequested.connect(self._show_line_menu)
        self._hit_view.customContextMenuRequested.connect(self._show_hit_menu)
        self._cue_view.resized.connect(self._on_cue_view_resized)
        scroll_bar = self._cue_view.verticalScrollBar()
        scroll_bar.actionTriggered.connect(self._on_scroll_action)
        scroll_bar.valueChanged.connect(self._on_scroll_value_changed)
        self._resume_button.clicked.connect(self.resume_following)
        self._stop_button.clicked.connect(self._stop_activity)
        self._scrub_timer.timeout.connect(self._on_scrub_settled)
        self._watch_row.entry_chosen.connect(self._on_watch_entry_chosen)
        if self._watcher is not None:
            self._watcher.changed.connect(self._on_watch_changed)

    # -- tracks --------------------------------------------------------------------

    def _rebuild_track_choices(self) -> None:
        if self._store.media_path != self._media_path:
            self._media_path = self._store.media_path
            self._user_chose_track = False
            self._track_key = None
            self._set_following(True)
        tracks = self._store.tracks
        keys = [track.key for track in tracks]
        if self._track_key not in keys:
            self._track_key = None
        if not self._user_chose_track or self._track_key is None:
            chosen = self._default_track(tracks)
            self._track_key = chosen.key if chosen is not None else None
        with QSignalBlocker(self._tracks_combo):
            self._tracks_combo.clear()
            for track in tracks:
                self._tracks_combo.addItem(_combo_text(track), track.key)
            self._tracks_combo.setCurrentIndex(
                keys.index(self._track_key) if self._track_key in keys else -1
            )
        self._tracks_combo.setEnabled(bool(tracks))
        self._show_track()
        self._run_search()

    def _default_track(self, tracks: list[SubtitleTrack]) -> SubtitleTrack | None:
        """The last language picked in the panel, the on-screen track, or the first text track."""
        text_tracks = [track for track in tracks if track.is_text]
        language = str(self._settings.value(KEY_LANGUAGE, "", str) or "")
        if language:
            for track in text_tracks:
                if track.language.casefold() == language.casefold():
                    return track
        onscreen = self._store.track_for_engine_id(self._player.subtitle_track_id)
        if onscreen is not None and onscreen.is_text:
            return onscreen
        if text_tracks:
            return text_tracks[0]
        return tracks[0] if tracks else None

    def _on_track_picked(self, index: int) -> None:
        key = self._tracks_combo.itemData(index)
        if key is None:
            return
        self._user_chose_track = True
        self._track_key = key
        track = self._store.track(key)
        if track is not None and track.language:
            self._settings.set_value(KEY_LANGUAGE, track.language)
        self._show_track()
        self._run_search()

    def _on_track_requested(self, key: str) -> None:
        """A feature asks for a track, such as a transcript it has just started.

        It is shown as if picked, so that it stays when other tracks come and
        go, but its language does not become the one preferred for other files.
        """
        index = self._tracks_combo.findData(key)
        if index < 0:
            return
        self._user_chose_track = True
        self._track_key = key
        with QSignalBlocker(self._tracks_combo):
            self._tracks_combo.setCurrentIndex(index)
        self._show_track()
        self._run_search()

    def _on_onscreen_track_changed(self, _track_id: object) -> None:
        if not self._user_chose_track:
            self._rebuild_track_choices()

    def _on_track_updated(self, key: str) -> None:
        track = self._store.track(key)
        index = self._tracks_combo.findData(key)
        if track is not None and index >= 0:
            self._tracks_combo.setItemText(index, _combo_text(track))
        if key == self._track_key:
            self._show_track()
        if track is not None and track.status is TrackStatus.READY:
            if track.activity:
                self._search_timer.start()  # lines keep coming: search once they pause
            else:
                self._run_search()

    def _show_track(self) -> None:
        """Load the panel track into the list, or show why there is nothing to list."""
        track = self.track
        if track is not self._reported_track:
            self._reported_track = track
            self.track_changed.emit()
        message = _status_message(track, self._store.problem)
        if message:
            self._message.setText(message)
            self._show_actions(track)
            self._pages.setCurrentWidget(self._message_page)
        else:
            self._pages.setCurrentWidget(self._cue_view)
        self._show_activity(track)
        self._update_save_action()
        shown = track if not message else None
        if self._cue_model.track is shown and shown is not None:
            if self._cue_model.shows_all_cues():
                return
            if self._cue_model.show_added_cues():
                self._follow(self._player.position)
                return
            # Edited (ADR 0041), or lines came out of order: the list keeps its place.
            self._cue_model.show_changed_cues()
            self._follow(self._player.position, force=True)
            return
        if self._cue_model.track is not shown:
            self._cue_model.set_track(shown)
            self._last_focus_row = None
            self._scrub_timer.stop()
            self._scrub_moving = False
            self._scrub_row = None
            self._update_hit_rows()
            self._update_watch_rows()
            self._follow(self._player.position, force=True)

    def _show_activity(self, track: SubtitleTrack | None) -> None:
        busy = track is not None and track.status is TrackStatus.READY and bool(track.activity)
        self._activity_bar.setVisible(busy)
        if busy and track is not None:
            self._activity_label.setText(_activity_text(track))
            self._stop_button.setVisible(track.stop is not None)

    def _show_actions(self, track: SubtitleTrack | None) -> None:
        """One button for each action offered for the track, under its message."""
        actions = self._store.track_actions(track) if track is not None else []
        if [action for action, _button in self._action_buttons] == actions:
            return
        for _action, button in self._action_buttons:
            self._action_row.removeWidget(button)
            button.deleteLater()
        self._action_buttons = []
        if actions:
            self._action_row.addStretch(1)
        for action in actions:
            button = QPushButton(action.label)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _checked=False, a=action: self._run_action(a))
            self._action_row.addWidget(button)
            self._action_buttons.append((action, button))
        if actions:
            self._action_row.addStretch(1)

    def _run_action(self, action: TrackAction) -> None:
        if self._track_key is not None:
            action.run(self._track_key)

    def _stop_activity(self) -> None:
        track = self.track
        if track is not None and track.stop is not None:
            track.stop()

    # -- following -----------------------------------------------------------------

    def _on_position(self, seconds: float) -> None:
        if self._arrival_target is not None:
            arrived = abs(seconds - self._arrival_target) <= SEEK_ARRIVAL_TOLERANCE
            if not arrived and time.monotonic() < self._arrival_deadline:
                return  # an older position, from before our seek
            self._arrival_target = None
        self._follow(seconds)

    def _follow(self, seconds: float, *, force: bool = False) -> None:
        track = self._cue_model.track
        if track is None or not track.cues:
            self._cue_model.set_current_row(None)
            return
        if self._scrub_moving:
            return  # the line being scrubbed stays marked; keyframe seeks land before it
        before = track.index_started_before(seconds)
        self._cue_model.set_current_row(
            track.active_index(seconds), previous=before if before >= 0 else None
        )
        row = track.focus_index(seconds)
        if row != self._scrub_row:
            self._scrub_row = None  # playback or a seek has left the scrubbed line
        if not self._following:
            return
        if row is not None and (force or row != self._last_focus_row):
            self._last_focus_row = row
            self._centre_row(row)

    def _centre_row(self, row: int) -> None:
        self._programmatic_scroll = True
        try:
            self._cue_view.scrollTo(
                self._cue_model.index(row), QAbstractItemView.ScrollHint.PositionAtCenter
            )
        finally:
            self._programmatic_scroll = False

    def _on_cue_view_resized(self) -> None:
        # Rows re-wrap when the width changes; keep the current line centred.
        if self._following and self._last_focus_row is not None:
            QTimer.singleShot(0, lambda: self._follow(self._player.position, force=True))

    def _set_following(self, following: bool) -> None:
        self._following = following
        self._resume_button.setVisible(not following)

    def _await_arrival(self, target: float) -> None:
        self._arrival_target = target
        self._arrival_deadline = time.monotonic() + SEEK_ARRIVAL_TIMEOUT_S

    # -- user scrolling and scrub mode -------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._cue_view.viewport() and event.type() == QEvent.Type.Wheel:
            if self._scrubbing_by_line():
                assert isinstance(event, QWheelEvent)
                self._scrub_wheel(event.angleDelta().y())
                return True  # the list moves by whole lines, not by the wheel's pixels
            self._mark_user_scroll()
        return super().eventFilter(watched, event)

    def _on_scroll_action(self, action: int) -> None:
        if action == QAbstractSlider.SliderAction.SliderNoAction.value:
            return
        steps = {
            QAbstractSlider.SliderAction.SliderSingleStepAdd.value: 1,
            QAbstractSlider.SliderAction.SliderSingleStepSub.value: -1,
        }
        if self._scrubbing_by_line() and action in steps:
            # The scroll bar's arrows move a whole line rather than a few pixels.
            bar = self._cue_view.verticalScrollBar()
            bar.setSliderPosition(bar.value())
            self._scrub_lines(steps[action])
            return
        self._mark_user_scroll()

    def _mark_user_scroll(self) -> None:
        """The next scroll value change comes from the user (wheel, scroll bar)."""
        self._user_scroll_pending = True
        # If the value does not change (already at the end), forget it again,
        # so that a later layout change is not mistaken for the user's scroll.
        QTimer.singleShot(0, self._forget_user_scroll)

    def _forget_user_scroll(self) -> None:
        self._user_scroll_pending = False

    def _on_scroll_value_changed(self, _value: int) -> None:
        if self._cue_view.adjusting:
            return  # a layout moving the list and putting it back
        user = self._user_scroll_pending or self._cue_view.verticalScrollBar().isSliderDown()
        self._user_scroll_pending = False
        if self._programmatic_scroll or not user or self._cue_model.rowCount() == 0:
            return
        if not self._scrub:
            self._set_following(False)
            return
        row = self._row_at_centre()
        if row is None:
            return
        if self._scrub_by_line:
            self._centre_row(row)  # the list rests on whole lines, also while dragged
        self._scrub_to(row)

    def _row_at_centre(self) -> int | None:
        rows = self._cue_model.rowCount()
        if not rows:
            return None
        self._cue_view.executeDelayedItemsLayout()  # rows where they are drawn next
        viewport = self._cue_view.viewport()
        centre = QPoint(viewport.width() // 2, viewport.height() // 2)
        index = self._cue_view.indexAt(centre)
        if index.isValid():
            return index.row()
        first = self._cue_view.visualRect(self._cue_model.index(0))
        return 0 if centre.y() < first.top() else rows - 1

    def _scrubbing_by_line(self) -> bool:
        return self._scrub and self._scrub_by_line and self._cue_model.rowCount() > 0

    def _scrub_wheel(self, delta: int) -> None:
        """Line-by-line scrubbing: a line per wheel notch, also from fine-grained wheels."""
        if (delta > 0) != (self._wheel_rest > 0):
            self._wheel_rest = 0  # the direction changed
        self._wheel_rest += delta
        notches = int(self._wheel_rest / WHEEL_NOTCH)  # rounds towards zero
        if notches:
            self._wheel_rest -= notches * WHEEL_NOTCH
            self._scrub_lines(-notches)  # turning the wheel up goes back

    def _scrub_lines(self, steps: int) -> None:
        start = self._row_at_centre()
        if start is None:
            return
        row = min(self._cue_model.rowCount() - 1, max(0, start + steps))
        self._centre_row(row)
        self._scrub_to(row)

    def _scrub_to(self, row: int) -> None:
        """Scrolling in scrub mode reached this line: go there, exactly once scrolling stops.

        The line is marked at once. A fast keyframe seek goes there while the
        list moves, and only when the line changes; the exact seek follows
        when scrolling has stopped for a moment. Without a moving picture the
        seek is exact at once, and none follows.
        """
        self._set_following(True)
        if row == self._scrub_row:
            if self._scrub_moving:
                self._scrub_timer.start()  # still on the way: wait for scrolling to stop
            return  # the video is at this line already
        self._scrub_row = row
        self._scrub_moving = True
        self._cue_model.set_current_row(row)
        start = self._cue_model.cue(row).start
        self._scrub_exact = self._scrub_seeks_exactly()
        if self._scrub_exact:
            self._await_arrival(start)
        self._player.seek(start, precise=self._scrub_exact)
        self._scrub_timer.start()

    def _scrub_seeks_exactly(self) -> bool:
        """Whether scrubbing seeks exactly at once: the media has no moving picture.

        A keyframe seek may land seconds before the line, so video needs the
        exact seek when scrolling stops. Audio alone is as quick to seek
        exactly, and a second seek there was heard: playback had gone on from
        the line's start in the meantime, and the start was played twice.
        """
        info = self._player.media_info
        return info is not None and not info.has_moving_picture

    def _on_scrub_settled(self) -> None:
        row = self._scrub_row
        if not self._scrub_moving or row is None or row >= self._cue_model.rowCount():
            self._scrub_moving = False
            return
        target = self._cue_model.cue(row).start
        self._scrub_moving = False
        self._last_focus_row = row
        if self._scrub_exact:
            return  # already there exactly; playback has gone on from the line's start
        self._await_arrival(target)
        self._player.seek(target, precise=True)

    # -- jumps -----------------------------------------------------------------------

    def _jump(self, start: float) -> None:
        """Seek to a line's start minus the pre-roll, and follow from there."""
        target = jump_target(start, self._pre_roll)
        self._last_jump = (target, time.monotonic())
        self._scrub_timer.stop()
        self._scrub_moving = False
        self._scrub_row = None
        self._set_following(True)
        self._await_arrival(target)
        self._player.seek(target, precise=True)
        self._follow(target, force=True)

    def _on_cue_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        self._search.clearFocus()  # let Space and the other shortcuts reach the player
        self._jump(self._cue_model.cue(index.row()).start)

    # -- editing (ADR 0041) ------------------------------------------------------------

    def edit_line(self, row: int) -> None:
        """Correct a line of the panel's track in a dialog; an emptied text deletes it."""
        found = self._editable_line(row)
        if found is None:
            return
        track, cue = found
        text = self.ask_line_text(cue)
        if text is None or self._editable_line(row) != (track, cue):
            return  # cancelled, or the track changed meanwhile
        index = _index_of(track.cues, cue)
        cues = with_line_text(track.cues, index, text)
        label = "Delete line" if len(cues) < len(track.cues) else "Edit line"
        self._store.edit_track(track.key, cues, label)

    def delete_line(self, row: int) -> None:
        """Delete a line of the panel's track."""
        found = self._editable_line(row)
        if found is not None:
            track, cue = found
            cues = without_lines(track.cues, [_index_of(track.cues, cue)])
            self._store.edit_track(track.key, cues, "Delete line")

    def ask_line_text(self, cue: Cue) -> str | None:
        """Ask for a line's new text; None when cancelled (a method, so tests can answer it)."""
        track = self.track
        show_hours = track is not None and bool(track.cues) and needs_hours(track.cues[-1].end)
        dialog = LineDialog(cue, show_hours=show_hours, parent=self)
        try:
            return dialog.text if dialog.exec() == QDialog.DialogCode.Accepted else None
        finally:
            dialog.deleteLater()

    def _editable_line(self, row: int) -> tuple[SubtitleTrack, Cue] | None:
        """The panel's track and the cue of a row, if the track can be edited now."""
        track = self.track
        if track is None or not track.editable or self._cue_model.track is not track:
            return None
        if not 0 <= row < self._cue_model.rowCount():
            return None
        cue = self._cue_model.cue(row)
        if _index_of(track.cues, cue) < 0:
            return None
        return track, cue

    def _on_line_double_clicked(self, row: int) -> None:
        # The first click has jumped to the line; the dialog opens once the
        # mouse events are done.
        if self._editable_line(row) is not None:
            QTimer.singleShot(0, lambda: self.edit_line(row))

    def _show_line_menu(self, pos: QPoint) -> None:
        index = self._cue_view.indexAt(pos)
        if not index.isValid() or self._editable_line(index.row()) is None:
            return
        row = index.row()
        menu = QMenu(self)
        menu.addAction("Edit line…", lambda: self.edit_line(row))
        menu.addAction("Delete line", lambda: self.delete_line(row))
        if self.can_edit_hits():
            menu.addSeparator()
            self._add_hit_actions(menu)
        menu.exec(self._cue_view.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _show_hit_menu(self, pos: QPoint) -> None:
        if not self.can_edit_hits():
            return
        menu = QMenu(self)
        self._add_hit_actions(menu)
        menu.exec(self._hit_view.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _add_hit_actions(self, menu: QMenu) -> None:
        menu.addAction("Replace hits…", self.replace_hits)
        menu.addAction("Delete lines with hits", self.delete_lines_with_hits)

    # -- editing through the search, and restoring (ADR 0041) --------------------------

    def can_edit_hits(self) -> bool:
        """Whether the panel's track can be edited now and the search has hits in it."""
        track = self.track
        return (
            track is not None
            and track.editable
            and self._cue_model.track is track
            and any(hit.track is track for hit in self._hits)
        )

    def replace_hits(self) -> None:
        """Replace the search hits in the panel's track with a text the user types."""
        found = self._editable_hits()
        if found is None:
            return
        track, hits = found
        cues = track.cues
        count = sum(len(hit.spans) for hit in hits)
        answer = self.ask_replacement(track, count, len(hits), query_text(self._search.text()))
        if answer is None or self.track is not track or track.cues is not cues:
            return  # cancelled, or the track changed meanwhile
        if not track.editable:
            return
        text, match_case = answer
        spans = {hit.cue_index: hit.spans for hit in hits}
        replaced = with_spans_replaced(cues, spans, text, match_case=match_case)
        self._store.edit_track(track.key, replaced, "Replace hits")

    def delete_lines_with_hits(self) -> None:
        """Delete the lines of the panel's track that have search hits, after a question."""
        found = self._editable_hits()
        if found is None:
            return
        track, hits = found
        cues = track.cues
        if not self.confirm_deleting_lines(track, len(hits)):
            return
        if self.track is not track or track.cues is not cues or not track.editable:
            return
        lines = without_lines(cues, [hit.cue_index for hit in hits])
        self._store.edit_track(track.key, lines, "Delete lines with hits")

    def can_restore(self) -> bool:
        """Whether the panel's track has been edited and can be edited now."""
        track = self.track
        return track is not None and track.editable and track.edited

    def restore_recognised_text(self) -> None:
        """Take back every edit of the panel's track, after a question; Undo brings them back."""
        track = self.track
        if track is None or not self.can_restore() or not self.confirm_restoring(track):
            return
        if self.track is track and track.editable:
            self._store.edit_track(track.key, track.recognised, "Restore recognised text")

    def ask_replacement(
        self, track: SubtitleTrack, hits: int, lines: int, text: str
    ) -> tuple[str, bool] | None:
        """Ask for the text that replaces the hits, and whether it matches their capitals.

        None when cancelled. A method, so tests can answer it.
        """
        dialog = ReplaceDialog(track.title or track.key, hits, lines, text, parent=self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None
            return dialog.text, dialog.match_case
        finally:
            dialog.deleteLater()

    def confirm_deleting_lines(self, track: SubtitleTrack, lines: int) -> bool:
        """Ask before deleting the lines with hits (replaceable in tests)."""
        which = "the line" if lines == 1 else f"the {lines} lines"
        answer = QMessageBox.question(
            self,
            "Delete lines with hits",
            f"Delete {which} of {track.title or track.key} that have hits?\n\n"
            "Undo (Ctrl+Z) brings them back while this file is open.",
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_restoring(self, track: SubtitleTrack) -> bool:
        """Ask before taking back every edit of a track (replaceable in tests)."""
        answer = QMessageBox.question(
            self,
            "Restore the recognised text",
            f"Take back every edit of {track.title or track.key}, also those made "
            "before, and show the text as it was recognised?\n\n"
            "Undo (Ctrl+Z) brings the edits back while this file is open.",
        )
        return answer == QMessageBox.StandardButton.Yes

    def _editable_hits(self) -> tuple[SubtitleTrack, list[SearchHit]] | None:
        """The panel's track and the search's hits in it, if it can be edited now."""
        if self._search_timer.isActive():
            self._run_search()  # the query changed and is still waiting to be searched
        if not self.can_edit_hits():
            return None
        track = self.track
        assert track is not None
        return track, [hit for hit in self._hits if hit.track is track]

    def _on_hit_clicked(self, index: QModelIndex) -> None:
        if not index.isValid() or index.row() >= self._hit_model.listed_count:
            return  # nothing, or the "more hits not listed" note
        self._search.clearFocus()
        self._go_to_hit(index.row())

    def _go_to_hit(self, row: int) -> None:
        hit = self._hits[row]
        self._current_hit = row
        self._update_hit_label()
        if row < self._hit_model.listed_count:
            self._hit_view.setCurrentIndex(self._hit_model.index(row))
            self._hit_view.scrollTo(self._hit_model.index(row))
        else:
            self._hit_view.clearSelection()  # beyond the listed hits
        track = self._cue_model.track
        if track is not None and track.cues:
            cue_row = hit.cue_index if hit.track is track else track.focus_index(hit.start)
            if cue_row is not None:
                self._cue_view.setCurrentIndex(self._cue_model.index(cue_row))
        self._jump(hit.start)

    def _navigation_reference(self) -> float:
        """The position that next and previous count from."""
        if self._last_jump is not None and time.monotonic() - self._last_jump[1] < JUMP_MEMORY_S:
            return self._last_jump[0]  # the player has not caught up with the jump yet
        return self._player.position

    def _navigate(self, *, forward: bool) -> None:
        if not self._hits:
            self.focus_search()
            return
        reference = self._navigation_reference()
        if forward:
            row = next_hit(self._hits, reference, self._pre_roll)
            if row is None:
                row = 0  # wrap around
        else:
            row = previous_hit(self._hits, reference, self._pre_roll)
            if row is None:
                row = len(self._hits) - 1
        self._go_to_hit(row)

    # -- watched words ---------------------------------------------------------------

    def next_watched(self) -> bool:
        """Go to the next line with a watched word, in any track; False when there is none."""
        return self._navigate_watched(forward=True)

    def previous_watched(self) -> bool:
        """Go to the previous line with a watched word; False when there is none."""
        return self._navigate_watched(forward=False)

    def _navigate_watched(self, *, forward: bool) -> bool:
        hits = self._watcher.hits if self._watcher is not None else []
        if not hits:
            return False
        reference = self._navigation_reference()
        if forward:
            index = next_hit(hits, reference, self._pre_roll)
            index = 0 if index is None else index  # wrap around
        else:
            index = previous_hit(hits, reference, self._pre_roll)
            index = len(hits) - 1 if index is None else index
        self._go_to_watch_hit(hits[index])
        return True

    def _go_to_watch_hit(self, hit: WatchHit) -> None:
        track = self._cue_model.track
        if track is not None and track.cues:
            cue_row = hit.cue_index if hit.track is track else track.focus_index(hit.start)
            if cue_row is not None and cue_row < self._cue_model.rowCount():
                self._cue_view.setCurrentIndex(self._cue_model.index(cue_row))
        self._jump(hit.start)

    def _on_watch_changed(self) -> None:
        self._watch_row.set_found(self._watcher.found() if self._watcher is not None else [])
        self._update_watch_rows()

    def _update_watch_rows(self) -> None:
        track = self._cue_model.track
        hits = self._watcher.hits_in(track) if self._watcher and track is not None else []
        self._cue_model.set_watch_rows({hit.cue_index: hit.label for hit in hits})

    def _on_watch_entry_chosen(self, entry: WatchEntry) -> None:
        """Search for a watched entry, in every track if it was found outside the panel's."""
        if not self._search_all and self._watcher is not None:
            track = self.track
            if any(hit.track is not track and entry in hit.entries for hit in self._watcher.hits):
                self.set_search_all_tracks(True)
        self.set_query(entry.text)

    # -- search ----------------------------------------------------------------------

    def _search_tracks(self) -> list[SubtitleTrack]:
        if self._search_all:
            return self._store.tracks
        track = self.track
        return [track] if track is not None else []

    def _run_search(self) -> None:
        self._search_timer.stop()
        query = self._search.text()
        hits = search(self._search_tracks(), query) if query.strip() else []
        self._hits = hits
        self._current_hit = None
        tracks_with_hits = {id(hit.track) for hit in hits}
        self._hit_model.set_hits(
            hits[:MAX_LISTED_HITS],
            show_track=len(tracks_with_hits) > 1,
            unlisted=len(hits) - MAX_LISTED_HITS,
        )
        self._hit_view.setVisible(bool(query.strip()))
        self._update_hit_rows()
        self._update_hit_label()
        self.hits_changed.emit([hit.start for hit in hits])

    def _update_hit_rows(self) -> None:
        track = self._cue_model.track
        rows = {hit.cue_index for hit in self._hits if hit.track is track}
        self._cue_model.set_hit_rows(rows)

    def _update_hit_label(self) -> None:
        query = self._search.text().strip()
        if not query:
            self._hit_label.setText("")
            self._hit_label.setToolTip("")
            return
        # A hit is each place the query occurs; F3 goes from line to line, so
        # the hits' lines are counted too when a line has more than one.
        lines = len(self._hits)
        counted = hits_text(sum(len(hit.spans) for hit in self._hits), lines)
        notes = []
        if lines == 0:
            searchable = [track for track in self._search_tracks() if track.searchable]
            self._hit_label.setText("No hits" if searchable else "Not searchable")
        elif self._current_hit is not None:
            self._hit_label.setText(f"{self._current_hit + 1} / {lines}")
            notes.append(f"Line {self._current_hit + 1} of the {counted}")
        else:
            self._hit_label.setText(counted)
        if lines > MAX_LISTED_HITS:
            notes.append(f"The first {MAX_LISTED_HITS} of {plural(lines, 'line')} are listed")
        self._hit_label.setToolTip("\n".join(notes))


def hits_text(hits: int, lines: int) -> str:
    """ "3 hits", or "9 hits in 8 lines" when a line has more than one hit."""
    text = plural(hits, "hit")
    return text if hits == lines else f"{text} in {plural(lines, 'line')}"


def plural(count: int, word: str) -> str:
    """ "1 hit", "2 hits"."""
    return f"{count} {word}{'s' if count != 1 else ''}"


def _index_of(cues: Sequence[Cue], cue: Cue) -> int:
    """The index of this very cue in a list, or -1."""
    return next((index for index, other in enumerate(cues) if other is cue), -1)


def _combo_text(track: SubtitleTrack) -> str:
    notes = []
    if track.kind.value == "external":
        notes.append("file")
    if track.forced:
        notes.append("forced")
    if track.status is TrackStatus.LOADING:
        if track.progress is not None:
            notes.append(f"reading… {round(track.progress * 100)} %")
        else:
            notes.append("reading…")
    elif track.status is TrackStatus.READY and track.activity:
        notes.append(_activity_text(track).lower())
    elif track.status is TrackStatus.IMAGE:
        notes.append("image, not searchable")
    elif track.status is TrackStatus.UNSUPPORTED:
        notes.append("not searchable")
    elif track.status is TrackStatus.FAILED:
        notes.append("failed")
    return f"{track.label} — {', '.join(notes)}" if notes else track.label


def _savable(track: SubtitleTrack) -> bool:
    """Whether a track has lines to save, all of them (nothing is still adding lines)."""
    return track.status is TrackStatus.READY and bool(track.cues) and not track.activity


def _status_message(track: SubtitleTrack | None, problem: str) -> str:
    """Why the panel has no lines to show, or "" when it has."""
    if track is None:
        return problem or "No subtitles.\n\nDrop a subtitle file onto the window to add one."
    if track.status is TrackStatus.LOADING:
        if track.progress is not None:
            return f"Reading subtitles… {round(track.progress * 100)} %"
        return "Reading subtitles…"
    if track.status is TrackStatus.FAILED:
        return f"The subtitles could not be read.\n\n{track.message}"
    if track.status in (TrackStatus.IMAGE, TrackStatus.UNSUPPORTED):
        return track.message
    if not track.cues:
        return _activity_text(track) if track.activity else "This track contains no text."
    return ""


def _activity_text(track: SubtitleTrack) -> str:
    """E.g. "Recognising speech… 34 %"."""
    if track.progress is None:
        return f"{track.activity}…"
    return f"{track.activity}… {round(track.progress * 100)} %"
