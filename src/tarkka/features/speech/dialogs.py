# SPDX-License-Identifier: GPL-3.0-or-later
"""The Recognise speech dialog and the Speech models window."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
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
from tarkka.core.speech.recognition import GpuDevice
from tarkka.core.speech.service import GpuDevices

#: The note under the choices.
RECOGNITION_NOTE = (
    "The lines appear in the Transcript panel as they are recognised, and the video can "
    "be watched meanwhile. On the processor, the Accurate model can take about as long as "
    "the recording, and Thorough about one and a half times as long."
)
#: Added when the graphics card can be used (ADR 0037).
GPU_NOTE = (
    " A dedicated graphics card is many times faster; its first run after installing "
    "Tarkka or updating the driver takes a few seconds longer."
)


def gpu_device_text(device: GpuDevice) -> str:
    """How a graphics card is listed: integrated ones with a warning."""
    if device.integrated:
        return f"{device.name} (integrated, can be slower than the processor)"
    return device.name


def format_megabytes(size: int) -> str:
    """``"0.4 MB"``, ``"7.9 MB"``, ``"148 MB"``, ``"1.2 GB"``.

    Below 10 MB with a decimal, and never "0" for a file with something in
    it: the text recognition models are from 0.4 MB up.
    """
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB"
    megabytes = max(size, 0) / 1e6
    if round(megabytes, 1) < 10:
        return f"{max(megabytes, 0.1) if size > 0 else 0:.1f} MB"
    return f"{megabytes:.0f} MB"


def audio_track_text(track: AudioTrackInfo, number: int) -> str:
    parts = [part for part in (track.title, track.language, track.codec) if part]
    if track.channel_layout:
        parts.append(track.channel_layout)
    return f"{number}: {', '.join(parts)}" if parts else f"Track {number}"


def translating_titles() -> str:
    """The models offered for translating, for a sentence: "Balanced or Thorough"."""
    titles = [model.title for model in MODELS if model.translates]
    return ", ".join(titles[:-1]) + " or " + titles[-1] if len(titles) > 1 else "".join(titles)


class RecogniseDialog(QDialog):
    """Chooses the audio track, the language, a translation and the model for recognising speech.

    Translating into English (ADR 0039) needs a model that can translate;
    the others are listed but cannot be chosen while it is asked for.
    """

    def __init__(
        self,
        tracks: list[AudioTrackInfo],
        manager: ModelManager,
        open_models: Callable[[QWidget], None],
        *,
        last_model: str = "",
        gpu: GpuDevices | None = None,
        use_gpu: bool = False,
        gpu_name: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Recognise speech")
        self._tracks = tracks
        self._manager = manager
        self._last_model = last_model
        self._gpu = gpu if gpu is not None and gpu.supported else None
        self._gpu_name = gpu_name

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

        self._text_combo = QComboBox()
        self._text_combo.addItem("The spoken language", False)
        self._text_combo.addItem("English (translated)", True)

        self._model_combo = QComboBox()
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        models_button = QPushButton("Speech models…")
        models_button.clicked.connect(lambda: open_models(self))
        model_row = QHBoxLayout()
        model_row.addWidget(self._model_combo, 1)
        model_row.addWidget(models_button)

        # The graphics card (ADR 0037): off by default, cards looked for only
        # once it is chosen.
        self._gpu_box = QCheckBox("Use the graphics card:")
        self._gpu_box.setChecked(use_gpu and self._gpu is not None)
        self._gpu_combo = QComboBox()
        self._gpu_hint = QLabel()
        self._gpu_hint.setWordWrap(True)
        gpu_row = QWidget()
        gpu_layout = QHBoxLayout(gpu_row)
        gpu_layout.setContentsMargins(0, 0, 0, 0)
        gpu_layout.addWidget(self._gpu_box)
        gpu_layout.addWidget(self._gpu_combo, 1)

        form = QFormLayout()
        form.addRow("Audio track:", self._track_combo)
        form.addRow("Language:", self._language_combo)
        form.addRow("Text in:", self._text_combo)
        form.addRow("Model:", model_row)
        form.addRow("", gpu_row)
        form.addRow("", self._gpu_hint)
        form.setRowVisible(gpu_row, self._gpu is not None)
        form.setRowVisible(self._gpu_hint, False)  # until no card is found
        self._form = form

        note = QLabel(RECOGNITION_NOTE + (GPU_NOTE if self._gpu is not None else ""))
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
        self._language_combo.currentIndexChanged.connect(self._on_language_changed)
        self._text_combo.currentIndexChanged.connect(self._fill_models)
        self._model_combo.currentIndexChanged.connect(self._update_hint)
        manager.changed.connect(self._fill_models)
        self._gpu_box.toggled.connect(self._on_gpu_toggled)
        self._gpu_combo.currentIndexChanged.connect(self._on_gpu_chosen)
        if self._gpu is not None:
            self._gpu.found.connect(self._fill_gpus)
        self._on_track_changed()
        self._fill_models()
        self._on_gpu_toggled(self._gpu_box.isChecked())

    @property
    def stream_index(self) -> int:
        return int(self._track_combo.currentData())

    @property
    def language(self) -> str:
        return str(self._language_combo.currentData() or "")

    @property
    def translate(self) -> bool:
        """Whether the speech is to be translated into English."""
        return bool(self._text_combo.currentData()) and self._text_combo.isEnabled()

    @property
    def model(self) -> SpeechModel | None:
        model = model_by_id(str(self._model_combo.currentData() or ""))
        if model is None or not self._manager.is_installed(model):
            return None
        return model if model.translates or not self.translate else None

    @property
    def use_gpu(self) -> bool:
        """Whether Use the graphics card is ticked."""
        return self._gpu_box.isChecked()

    @property
    def gpu_device(self) -> GpuDevice | None:
        """The graphics card to recognise on, or None for the processor."""
        if self._gpu is None or not self.use_gpu or not self._gpu.devices:
            return None
        index = self._gpu_combo.currentIndex()
        return self._gpu.devices[index] if 0 <= index < len(self._gpu.devices) else None

    def _on_gpu_toggled(self, checked: bool) -> None:
        if checked and self._gpu is not None:
            self._gpu.find()
        self._fill_gpus()

    def _on_gpu_chosen(self) -> None:
        device = self.gpu_device
        if device is not None:
            self._gpu_name = device.name

    def _fill_gpus(self) -> None:
        gpu = self._gpu
        if gpu is None:
            return
        self._gpu_combo.blockSignals(True)
        self._gpu_combo.clear()
        devices = gpu.devices
        if devices is None:
            self._gpu_combo.addItem("Looking for graphics cards…" if gpu.searching else "")
        elif not devices:
            self._gpu_combo.addItem("No graphics card found")
            if self._gpu_box.isChecked():
                self._gpu_hint.setText("No graphics card that Vulkan can use was found.")
                self._form.setRowVisible(self._gpu_hint, True)
                self._gpu_box.blockSignals(True)
                self._gpu_box.setChecked(False)
                self._gpu_box.blockSignals(False)
        else:
            for device in devices:
                self._gpu_combo.addItem(gpu_device_text(device))
            names = [device.name for device in devices]
            wanted = self._gpu_name
            self._gpu_combo.setCurrentIndex(names.index(wanted) if wanted in names else 0)
        self._gpu_combo.blockSignals(False)
        self._gpu_combo.setEnabled(self._gpu_box.isChecked() and bool(devices))
        self._gpu_box.setEnabled(devices is None or bool(devices))
        self._update_hint()

    def _on_track_changed(self) -> None:
        index = self._track_combo.currentIndex()
        tag = self._tracks[index].language if 0 <= index < len(self._tracks) else ""
        found = self._language_combo.findData(whisper_language(tag))
        self._language_combo.setCurrentIndex(max(found, 0))
        self._on_language_changed()

    def _on_language_changed(self) -> None:
        # English speech needs no translation into English.
        english = self.language == "en"
        if english != (not self._text_combo.isEnabled()):
            self._text_combo.setEnabled(not english)
            self._fill_models()
        else:
            self._update_hint()

    def _fill_models(self) -> None:
        current = str(self._model_combo.currentData() or "")
        installed = {model.id for model in self._manager.installed()}
        translate = self.translate
        usable = {
            model.id for model in MODELS
            if model.id in installed and (model.translates or not translate)
        }  # fmt: skip
        self._model_combo.blockSignals(True)
        self._model_combo.clear()
        for model in MODELS:
            if model.id not in installed:
                text = f"{model.title} (not downloaded)"
            elif model.id not in usable:
                text = f"{model.title} (does not translate)"
            else:
                text = model.title
            self._model_combo.addItem(text, model.id)
            item = self._model_combo.model().item(self._model_combo.count() - 1)  # type: ignore[attr-defined]
            item.setEnabled(model.id in usable)
        suggested = suggested_model(self.language, translate).id
        choices = [current, self._last_model, suggested, *sorted(usable)]
        chosen = next((choice for choice in choices if choice in usable), "")
        self._model_combo.setCurrentIndex(max(self._model_combo.findData(chosen), 0))
        self._model_combo.blockSignals(False)
        self._update_hint()

    def _update_hint(self) -> None:
        model = self.model
        start = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        waiting = self.use_gpu and self._gpu is not None and self._gpu.devices is None
        start.setEnabled(model is not None and not waiting)
        if model is None:
            if self.translate and self._manager.installed():
                self._hint.setText(
                    f"Translating needs the {translating_titles()} model: "
                    "download one in Speech models…."
                )
            else:
                self._hint.setText("Download a model first: Speech models….")
            return
        suggested = suggested_model(self.language, self.translate)
        if model.id == suggested.id:
            self._hint.setText("")
        elif self.translate:
            self._hint.setText(
                f"For translating, the {suggested.title} model is suggested: "
                f"{model.title} translates loosely."
            )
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
