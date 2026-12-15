# SPDX-License-Identifier: GPL-3.0-or-later
"""The Recognise text dialog and the Text recognition models window (ADR 0038)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.ocr.languages import LANGUAGES, language_name, model_language
from tarkka.core.ocr.manager import TextModelManager
from tarkka.core.subtitles.model import SubtitleTrack
from tarkka.features.speech.dialogs import format_megabytes

#: Where the models come from, as the user is told.
SOURCE = "GitHub (tesseract-ocr/tessdata_fast)"
#: The note under the choices.
RECOGNITION_NOTE = (
    "The lines appear in the Transcript panel as they are recognised; a film's track "
    "takes a few seconds to a minute. A line in a hundred or fewer may have a small slip, "
    'such as "00" for "oo".'
)
#: Image subtitle formats as the user knows them.
_FORMATS = {
    "dvd_subtitle": "DVD",
    "dvb_subtitle": "DVB",
    "hdmv_pgs_subtitle": "Blu-ray",
    "xsub": "DivX",
}


def image_track_text(track: SubtitleTrack, number: int) -> str:
    """ "1: Suomi (fin), DVB", or "2: DVB" for a track without a title or language."""
    kind = _FORMATS.get(track.codec, track.codec)
    named = track.label if track.title.strip() or track.language.strip() else ""
    return f"{number}: {', '.join(part for part in (named, kind) if part)}"


def sorted_languages() -> list[str]:
    """The offered languages, by name."""
    return sorted(LANGUAGES, key=language_name)


class RecogniseTextDialog(QDialog):
    """Chooses the image track and the language for recognising text."""

    def __init__(
        self,
        tracks: list[SubtitleTrack],
        manager: TextModelManager,
        *,
        selected: str = "",
        last_language: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Recognise text")
        self._tracks = tracks
        self._manager = manager
        self._last_language = last_language

        self._track_combo = QComboBox()
        for number, track in enumerate(tracks, start=1):
            self._track_combo.addItem(image_track_text(track, number), track.key)
        self._track_combo.setCurrentIndex(max(self._track_combo.findData(selected), 0))
        self._track_combo.setEnabled(len(tracks) > 1)

        self._language_combo = QComboBox()
        self._language_combo.setMaxVisibleItems(20)
        self._hint = QLabel()
        self._hint.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Subtitle track:", self._track_combo)
        form.addRow("Language:", self._language_combo)

        note = QLabel(RECOGNITION_NOTE)
        note.setWordWrap(True)
        note.setEnabled(False)  # greyed-out text

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._hint)
        layout.addWidget(note)
        layout.addWidget(self._buttons)
        self.setMinimumWidth(460)

        self._fill_languages()
        self._track_combo.currentIndexChanged.connect(self._on_track_changed)
        self._language_combo.currentIndexChanged.connect(self._update_hint)
        manager.changed.connect(self._fill_languages)
        self._on_track_changed()

    @property
    def image_key(self) -> str:
        return str(self._track_combo.currentData() or "")

    @property
    def language(self) -> str:
        return str(self._language_combo.currentData() or "")

    @property
    def track_language(self) -> str:
        """The model for the chosen track's language tag, or "" when it has none."""
        index = self._track_combo.currentIndex()
        tag = self._tracks[index].language if 0 <= index < len(self._tracks) else ""
        return model_language(tag)

    def _on_track_changed(self) -> None:
        choice = self.track_language or self._last_language
        found = self._language_combo.findData(choice)
        if found < 0:
            found = self._language_combo.findData("eng")
        self._language_combo.setCurrentIndex(max(found, 0))
        self._update_hint()

    def _fill_languages(self) -> None:
        current = self.language
        self._language_combo.blockSignals(True)
        self._language_combo.clear()
        for code in sorted_languages():
            name = language_name(code)
            if not self._manager.is_installed(code):
                name += f" ({format_megabytes(self._manager.store.size(code))} download)"
            self._language_combo.addItem(name, code)
        if current:
            self._language_combo.setCurrentIndex(max(self._language_combo.findData(current), 0))
        self._language_combo.blockSignals(False)
        self._update_hint()

    def _update_hint(self) -> None:
        code = self.language
        start = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        notes = []
        if not self.track_language:
            notes.append("The track does not say its language: choose the language of its text.")
        if code and not self._manager.is_installed(code):
            size = format_megabytes(self._manager.store.size(code))
            notes.append(
                f"The {language_name(code)} model ({size}) is downloaded first from {SOURCE} "
                "and kept for next time."
            )
            start.setText("Download and recognise")
        else:
            start.setText("Recognise")
        self._hint.setText(" ".join(notes))
        self._hint.setVisible(bool(notes))


class TextModelsWindow(QDialog):
    """The downloaded models with Delete, and any language to download beforehand."""

    def __init__(
        self,
        manager: TextModelManager,
        in_use: Callable[[], str] = lambda: "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Text recognition models")
        self._manager = manager
        self._in_use = in_use
        intro = QLabel(
            "Recognising the text of image subtitles needs a model of their language, "
            f"downloaded once from {SOURCE}. A language can be downloaded beforehand, to "
            "have it at hand later. Nothing but the download goes over the network; the "
            "subtitles stay on this computer."
        )
        intro.setWordWrap(True)

        self._list = QListWidget()
        self._list.setMinimumHeight(120)
        self._delete_button = QPushButton("Delete")
        self._delete_button.clicked.connect(self._delete)
        list_buttons = QVBoxLayout()
        list_buttons.addWidget(self._delete_button)
        list_buttons.addStretch(1)
        list_row = QHBoxLayout()
        list_row.addWidget(self._list, 1)
        list_row.addLayout(list_buttons)

        self._language_combo = QComboBox()
        self._language_combo.setMaxVisibleItems(20)
        self._download_button = QPushButton("Download")
        self._download_button.clicked.connect(self._download)
        add_row = QHBoxLayout()
        add_row.addWidget(QLabel("Language:"))
        add_row.addWidget(self._language_combo, 1)
        add_row.addWidget(self._download_button)

        self._progress_label = QLabel()
        self._progress_bar = QProgressBar()
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setRange(0, 1000)
        self._cancel_button = QPushButton("Cancel")
        self._cancel_button.clicked.connect(self._cancel)
        self._progress_row = QWidget()
        progress_layout = QHBoxLayout(self._progress_row)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.addWidget(self._progress_label, 1)
        progress_layout.addWidget(self._progress_bar)
        progress_layout.addWidget(self._cancel_button)

        self._usage = QLabel()
        self._usage.setWordWrap(True)
        self._usage.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._open_button = QPushButton("Open folder")
        self._open_button.clicked.connect(self._open_folder)
        footer = QHBoxLayout()
        footer.addWidget(self._usage, 1)
        footer.addWidget(self._open_button)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(QLabel("Downloaded:"))
        layout.addLayout(list_row)
        layout.addLayout(add_row)
        layout.addWidget(self._progress_row)
        layout.addLayout(footer)
        layout.addWidget(buttons)
        self.setMinimumWidth(520)

        self._list.currentRowChanged.connect(self._update_buttons)
        self._language_combo.currentIndexChanged.connect(self._update_buttons)
        manager.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        manager = self._manager
        selected = self._selected()
        self._list.blockSignals(True)
        self._list.clear()
        for code in manager.installed():
            size = format_megabytes(manager.store.size(code))
            item = QListWidgetItem(f"{language_name(code)} — {size}")
            item.setData(Qt.ItemDataRole.UserRole, code)
            self._list.addItem(item)
            if code == selected:
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)

        wanted = str(self._language_combo.currentData() or "")
        self._language_combo.blockSignals(True)
        self._language_combo.clear()
        for code in sorted_languages():
            if manager.is_installed(code):
                continue
            size = format_megabytes(manager.store.size(code))
            pending = " (downloading)" if manager.is_pending(code) else ""
            self._language_combo.addItem(f"{language_name(code)} — {size}{pending}", code)
        self._language_combo.setCurrentIndex(max(self._language_combo.findData(wanted), 0))
        self._language_combo.blockSignals(False)

        downloading = manager.downloading
        self._progress_row.setVisible(bool(downloading))
        if downloading:
            done, total = manager.progress
            waiting = [language_name(code) for code in manager.queued]
            text = f"Downloading {language_name(downloading)}…"
            if waiting:
                text += f" then {', '.join(waiting)}"
            self._progress_label.setText(text)
            self._progress_bar.setValue(round(1000 * done / total) if total else 0)

        directory = manager.store.directory
        usage = manager.store.disk_usage()
        if usage:
            self._usage.setText(f"The models take {format_megabytes(usage)} in {directory}")
        else:
            self._usage.setText(f"Models are kept in {directory}")
        self._open_button.setEnabled(directory.is_dir())
        self._update_buttons()

    def _selected(self) -> str:
        item = self._list.currentItem()
        return str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else ""

    def _update_buttons(self) -> None:
        selected = self._selected()
        self._delete_button.setEnabled(bool(selected) and selected != self._in_use())
        code = str(self._language_combo.currentData() or "")
        self._download_button.setEnabled(bool(code) and not self._manager.is_pending(code))

    def _download(self) -> None:
        code = str(self._language_combo.currentData() or "")
        if code:
            self._manager.download(code)

    def _cancel(self) -> None:
        for code in [self._manager.downloading, *self._manager.queued]:
            if code:
                self._manager.cancel(code)

    def _delete(self) -> None:
        code = self._selected()
        if not code or code == self._in_use():
            return
        size = format_megabytes(self._manager.store.size(code))
        question = f"Delete the {language_name(code)} model ({size})? It can be downloaded again."
        answer = QMessageBox.question(self, "Text recognition models", question)
        if answer == QMessageBox.StandardButton.Yes:
            self._manager.delete(code)

    def _open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._manager.store.directory)))
