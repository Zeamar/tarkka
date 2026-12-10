# SPDX-License-Identifier: GPL-3.0-or-later
"""The Recognise speech dialog and the Speech models window."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.media_info import AudioTrackInfo
from tarkka.core.speech.languages import WHISPER_LANGUAGES, language_name, whisper_language
from tarkka.core.speech.manager import ModelManager
from tarkka.core.speech.models import MODELS, SpeechModel, model_by_id, suggested_model


def format_megabytes(size: int) -> str:
    """``"148 MB"``, ``"1.2 GB"``."""
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB"
    return f"{max(size, 0) / 1e6:.0f} MB"


def audio_track_text(track: AudioTrackInfo, number: int) -> str:
    parts = [part for part in (track.title, track.language, track.codec) if part]
    if track.channel_layout:
        parts.append(track.channel_layout)
    return f"{number}: {', '.join(parts)}" if parts else f"Track {number}"


class RecogniseDialog(QDialog):
    """Chooses the audio track, the language and the model for recognising speech."""

    def __init__(
        self,
        tracks: list[AudioTrackInfo],
        manager: ModelManager,
        open_models: Callable[[QWidget], None],
        *,
        last_model: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Recognise speech")
        self._tracks = tracks
        self._manager = manager
        self._last_model = last_model

        self._track_combo = QComboBox()
        selected = 0
        for number, track in enumerate(tracks, start=1):
            self._track_combo.addItem(audio_track_text(track, number), track.stream_index)
            if track.selected:
                selected = number - 1
        self._track_combo.setCurrentIndex(selected)
        self._track_combo.setEnabled(len(tracks) > 1)

        self._language_combo = QComboBox()
        self._language_combo.addItem("Detect from the speech", "")
        for code, name in sorted(WHISPER_LANGUAGES.items(), key=lambda item: item[1]):
            self._language_combo.addItem(name, code)

        self._model_combo = QComboBox()
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        models_button = QPushButton("Speech models…")
        models_button.clicked.connect(lambda: open_models(self))
        model_row = QHBoxLayout()
        model_row.addWidget(self._model_combo, 1)
        model_row.addWidget(models_button)

        form = QFormLayout()
        form.addRow("Audio track:", self._track_combo)
        form.addRow("Language:", self._language_combo)
        form.addRow("Model:", model_row)

        note = QLabel(
            "The lines appear in the Transcript panel as they are recognised, and the "
            "video can be watched meanwhile. Recognition runs on this computer's "
            "processor; with the Accurate model it can take about as long as the recording, "
            "with Thorough about one and a half times as long."
        )
        note.setWordWrap(True)
        note.setEnabled(False)  # greyed-out text

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Start")
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._hint)
        layout.addWidget(note)
        layout.addWidget(self._buttons)
        self.setMinimumWidth(460)

        self._track_combo.currentIndexChanged.connect(self._on_track_changed)
        self._language_combo.currentIndexChanged.connect(self._update_hint)
        self._model_combo.currentIndexChanged.connect(self._update_hint)
        manager.changed.connect(self._fill_models)
        self._on_track_changed()
        self._fill_models()

    @property
    def stream_index(self) -> int:
        return int(self._track_combo.currentData())

    @property
    def language(self) -> str:
        return str(self._language_combo.currentData() or "")

    @property
    def model(self) -> SpeechModel | None:
        model = model_by_id(str(self._model_combo.currentData() or ""))
        return model if model is not None and self._manager.is_installed(model) else None

    def _on_track_changed(self) -> None:
        index = self._track_combo.currentIndex()
        tag = self._tracks[index].language if 0 <= index < len(self._tracks) else ""
        found = self._language_combo.findData(whisper_language(tag))
        self._language_combo.setCurrentIndex(max(found, 0))

    def _fill_models(self) -> None:
        current = str(self._model_combo.currentData() or "")
        installed = {model.id for model in self._manager.installed()}
        self._model_combo.blockSignals(True)
        self._model_combo.clear()
        for model in MODELS:
            text = model.title if model.id in installed else f"{model.title} (not downloaded)"
            self._model_combo.addItem(text, model.id)
            item = self._model_combo.model().item(self._model_combo.count() - 1)  # type: ignore[attr-defined]
            item.setEnabled(model.id in installed)
        choices = [current, self._last_model, suggested_model(self.language).id, *sorted(installed)]
        chosen = next((choice for choice in choices if choice in installed), "")
        self._model_combo.setCurrentIndex(max(self._model_combo.findData(chosen), 0))
        self._model_combo.blockSignals(False)
        self._update_hint()

    def _update_hint(self) -> None:
        model = self.model
        start = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        start.setEnabled(model is not None)
        if model is None:
            self._hint.setText("Download a model first: Speech models….")
            return
        suggested = suggested_model(self.language)
        if model.id == suggested.id:
            self._hint.setText("")
        elif self.language:
            name = language_name(self.language)
            self._hint.setText(f"For {name}, the {suggested.title} model is suggested.")
        else:
            self._hint.setText(
                f"The {suggested.title} model is suggested for every language but English."
            )


class SpeechModelsWindow(QDialog):
    """Lists the models with Download, Cancel or Delete, and where they are kept."""

    def __init__(self, manager: ModelManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Speech models")
        self._manager = manager
        intro = QLabel(
            "Speech recognition needs a Whisper model, downloaded once from Hugging Face. "
            "Larger models recognise more accurately but take longer. Nothing but the "
            "download goes over the network; the audio stays on this computer."
        )
        intro.setWordWrap(True)

        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        self._rows: dict[str, tuple[QLabel, QProgressBar, QPushButton]] = {}
        for row, model in enumerate(MODELS):
            text = QLabel(
                f"<b>{model.title}</b> — {format_megabytes(model.file.size)}<br>{model.description}"
            )
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.RichText)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setMaximumWidth(120)
            button = QPushButton()
            button.clicked.connect(lambda _checked=False, m=model: self._on_button(m))
            grid.addWidget(text, row, 0)
            grid.addWidget(bar, row, 1)
            grid.addWidget(button, row, 2)
            self._rows[model.id] = (text, bar, button)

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
        layout.addLayout(grid)
        layout.addLayout(footer)
        layout.addWidget(buttons)
        self.setMinimumWidth(520)

        manager.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        downloading = self._manager.downloading
        done, total = self._manager.progress
        for model in MODELS:
            _text, bar, button = self._rows[model.id]
            if model is downloading:
                bar.setVisible(True)
                bar.setRange(0, 1000)
                bar.setValue(round(1000 * done / total) if total else 0)
                button.setText("Cancel")
                button.setEnabled(True)
            elif self._manager.is_installed(model):
                bar.setVisible(False)
                button.setText("Delete")
                button.setEnabled(True)
            else:
                bar.setVisible(False)
                button.setText("Download")
                button.setEnabled(downloading is None)
        directory = self._manager.store.directory
        usage = self._manager.store.disk_usage()
        if usage:
            self._usage.setText(f"The models take {format_megabytes(usage)} in {directory}")
        else:
            self._usage.setText(f"Models are kept in {directory}")
        self._open_button.setEnabled(directory.is_dir())

    def _on_button(self, model: SpeechModel) -> None:
        if model is self._manager.downloading:
            self._manager.cancel()
        elif self._manager.is_installed(model):
            question = (
                f"Delete the {model.title} model ({format_megabytes(model.file.size)})? "
                "It can be downloaded again."
            )
            answer = QMessageBox.question(self, "Speech models", question)
            if answer == QMessageBox.StandardButton.Yes:
                self._manager.delete(model)
        else:
            self._manager.download(model)

    def _open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._manager.store.directory)))
