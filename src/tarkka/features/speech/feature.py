# SPDX-License-Identifier: GPL-3.0-or-later
"""Subtitles → Recognise speech, Speech models and Save transcript as SRT (ADR 0034).

The transcript is a track of the subtitle store, so the Transcript panel
lists, follows and searches it like subtitles while it grows. A translation
into English is a track of its own beside it (ADR 0039). Recognition
runs on the processor, or on a graphics card when the user ticks it; the
choice is remembered and turned off again when the card fails (ADR 0037).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QWidget

from tarkka.core import bundle
from tarkka.core.speech.cache import TranscriptCache
from tarkka.core.speech.manager import ModelManager
from tarkka.core.speech.models import ModelStore
from tarkka.core.speech.service import SpeechService
from tarkka.core.subtitles.edits import default_edits_dir
from tarkka.core.subtitles.ffmpeg import FfmpegTools
from tarkka.core.subtitles.model import SubtitleTrack
from tarkka.core.subtitles.srt import format_srt
from tarkka.core.timefmt import format_elapsed
from tarkka.features.api import Feature, FeatureContext
from tarkka.features.speech.dialogs import RecogniseDialog, SpeechModelsWindow

KEY_MODEL = "model"
#: Whether to recognise on the graphics card, and which card (its name).
KEY_GPU = "use_gpu"
KEY_GPU_DEVICE = "gpu_device"
TITLE = "Speech recognition"
#: How long "Speech recognised in …" stays on the video: long enough to note the time.
FINISHED_MESSAGE_MS = 6000
UNAVAILABLE = (
    "Speech recognition needs FFmpeg with its whisper filter (FFmpeg 8 or newer, built "
    "with whisper.cpp). The FFmpeg found here does not have it.\n\n"
    "Tarkka's release packages include it."
)
#: Added when running from source, where the system's FFmpeg is used.
FROM_SOURCE = (
    "Running from source, put such an FFmpeg first on PATH, for example the one "
    "packaging/build_media.py builds (see docs/development.md)."
)


class SpeechFeature(Feature):
    id = "speech"
    title = TITLE

    def __init__(
        self,
        *,
        tools: FfmpegTools | Literal["auto"] | None = "auto",
        models: ModelStore | None = None,
        cache: TranscriptCache | Literal["default"] | None = "default",
        edits: TranscriptCache | Literal["default"] | None = "default",
    ) -> None:
        self._tools = tools
        self._models = models
        self._cache = cache
        #: Where edited transcripts are kept (ADR 0041).
        self._edits = edits
        self._context: FeatureContext | None = None
        self.manager: ModelManager | None = None
        self.service: SpeechService | None = None
        self.models_window: SpeechModelsWindow | None = None

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        self.manager = manager = ModelManager(self._models)
        cache = TranscriptCache() if self._cache == "default" else self._cache
        edits = TranscriptCache(default_edits_dir()) if self._edits == "default" else self._edits
        self.service = service = SpeechService(
            context.player, context.subtitles, tools=self._tools, models=manager.store,
            cache=cache, edits=edits,
        )  # fmt: skip
        self.recognise_action = context.add_action(
            "&Recognise speech…", self.open_recognise_dialog, menu="Subtitles"
        )
        self.stop_action = context.add_action(
            "S&top recognising speech", service.stop, menu="Subtitles"
        )
        context.add_action("Speech &models…", self.open_models_window, menu="Subtitles")
        self.save_action = context.add_action(
            "Save &transcript as SRT…", self.save_transcript, menu="Subtitles"
        )
        service.changed.connect(self._update_actions)
        service.failed.connect(self._show_failure)
        service.finished.connect(self._show_finished)
        service.fell_back.connect(
            lambda _reason: context.show_message(
                "The graphics card failed: recognising speech on the processor instead"
            )
        )
        service.gpu_failed.connect(self._on_gpu_failed)
        manager.failed.connect(self._show_failure)
        context.subtitles.tracks_changed.connect(self._update_actions)
        context.subtitles.track_updated.connect(self._update_actions)
        context.player.file_loaded.connect(self._update_actions)
        context.player.media_closed.connect(self._update_actions)
        self._update_actions()

    def deactivate(self) -> None:
        if self.service is not None:
            self.service.shutdown()
        if self.manager is not None:
            self.manager.shutdown()

    # -- commands --------------------------------------------------------------------

    def open_recognise_dialog(self) -> None:
        context, service, manager = self._context, self.service, self.manager
        assert context is not None and service is not None and manager is not None
        if service.available is False:
            hint = "" if bundle.is_frozen() else "\n\n" + FROM_SOURCE
            QMessageBox.information(context.parent_widget, TITLE, UNAVAILABLE + hint)
            return
        info = context.player.media_info
        tracks = [t for t in (info.audio_tracks if info else ()) if t.stream_index is not None]
        if not tracks:
            QMessageBox.information(
                context.parent_widget, TITLE, "This file has no audio track to recognise."
            )
            return
        dialog = RecogniseDialog(
            tracks, manager, self.open_models_window,
            last_model=str(context.settings.value(KEY_MODEL, "", str) or ""),
            gpu=service.gpu,
            use_gpu=bool(context.settings.value(KEY_GPU, False, bool)),
            gpu_name=str(context.settings.value(KEY_GPU_DEVICE, "", str) or ""),
            parent=context.parent_widget,
        )  # fmt: skip
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.model is None:
            return
        if service.edited(dialog.translate) and not self.confirm_replacing_edits(dialog.translate):
            return
        context.settings.set_value(KEY_MODEL, dialog.model.id)
        gpu = dialog.gpu_device
        if service.gpu.supported:
            context.settings.set_value(KEY_GPU, gpu is not None)
        if gpu is not None:
            context.settings.set_value(KEY_GPU_DEVICE, gpu.name)
        service.start(
            dialog.stream_index, dialog.language, dialog.model, gpu, translate=dialog.translate
        )
        what = "Translating speech into English" if dialog.translate else "Recognising speech"
        where = f" on {gpu.name}" if gpu is not None else ""
        context.show_message(f"{what}{where}: the lines appear in the Transcript panel")

    def confirm_replacing_edits(self, translated: bool) -> bool:
        """Ask before a new recognition replaces an edited transcript (ADR 0041)."""
        assert self._context is not None
        what = "translation" if translated else "transcript"
        answer = QMessageBox.question(
            self._context.parent_widget,
            TITLE,
            f"The {what} of this file has been edited. Recognising the speech again "
            f"replaces it, and the edits are lost.\n\nRecognise again?",
        )
        return answer == QMessageBox.StandardButton.Yes

    def open_models_window(self, over: QWidget | None = None) -> None:
        """Show the Speech models window; over a modal dialog, as a modal window on top of it.

        A window that is not modal cannot be used while a modal dialog is open.
        """
        context, manager = self._context, self.manager
        assert context is not None and manager is not None
        if over is not None:
            if self.models_window is not None:
                self.models_window.hide()  # blocked by the dialog anyway
            window = SpeechModelsWindow(manager, over)
            window.exec()
            window.deleteLater()
            return
        if self.models_window is None:
            self.models_window = SpeechModelsWindow(manager, context.parent_widget)
        self.models_window.refresh()
        self.models_window.show()
        self.models_window.raise_()
        self.models_window.activateWindow()

    def save_transcript(self) -> None:
        """Save the transcript as SRT; asks which one when there is a translation too."""
        context, service = self._context, self.service
        assert context is not None and service is not None
        tracks = _savable(service)
        media = context.subtitles.media_path
        if not tracks or media is None:
            return
        track = tracks[0] if len(tracks) == 1 else self.ask_which_transcript(tracks)
        if track is None:
            return
        # A translation by default as film.en.srt, beside a transcript as film.srt.
        suffix = f".{track.language}.srt" if track.language else ".srt"
        target = self.ask_save_path(media.with_name(media.stem + suffix))
        if target is None:
            return
        try:
            target.write_text(format_srt(track.cues), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(
                context.parent_widget, TITLE, f"Could not save {target.name}: {exc.strerror}"
            )
            return
        context.show_message(f"Saved {target.name}")

    def ask_which_transcript(self, tracks: list[SubtitleTrack]) -> SubtitleTrack | None:
        """Ask which transcript to save (a method, so tests can answer it)."""
        assert self._context is not None
        box = QMessageBox(self._context.parent_widget)
        box.setWindowTitle("Save transcript")
        box.setText("Which transcript do you want to save?")
        buttons = {
            box.addButton(track.title, QMessageBox.ButtonRole.AcceptRole): track
            for track in tracks
        }  # fmt: skip
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return buttons.get(box.clickedButton())  # type: ignore[call-overload]

    def ask_save_path(self, suggestion: Path) -> Path | None:
        """Ask where to save the transcript (a method, so tests can answer it)."""
        assert self._context is not None
        dialog = QFileDialog(self._context.parent_widget, "Save transcript", str(suggestion))
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter("SubRip subtitles (*.srt)")
        dialog.setDefaultSuffix("srt")
        # Qt's own dialog, as for opening files (docs/decisions/0006).
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.selectedFiles():
            return None
        return Path(dialog.selectedFiles()[0])

    # -- state -------------------------------------------------------------------------

    def _update_actions(self, *_args: object) -> None:
        context, service = self._context, self.service
        if context is None or service is None:
            return
        has_media = context.player.has_media
        self.recognise_action.setEnabled(has_media and not service.running)
        self.stop_action.setEnabled(service.running)
        self.save_action.setEnabled(bool(_savable(service)))

    def _show_finished(self, elapsed: float) -> None:
        if self._context is None or self.service is None:
            return
        done = "translated into English" if self.service.translating else "recognised"
        self._context.show_message(
            f"Speech {done} in {format_elapsed(elapsed)}", timeout_ms=FINISHED_MESSAGE_MS
        )

    def _on_gpu_failed(self, reason: str) -> None:
        """The card failed where the processor did not: stop using it until chosen again."""
        if self._context is None:
            return
        self._context.settings.set_value(KEY_GPU, False)
        self._show_failure(
            f"Speech recognition on the graphics card failed: {reason}.\n\n"
            "The speech was recognised on the processor instead, and the graphics card "
            "will not be used until you choose it again in the Recognise speech dialog."
        )

    def _show_failure(self, message: str) -> None:
        if self._context is not None:
            QMessageBox.warning(self._context.parent_widget, TITLE, message)


def _savable(service: SpeechService) -> list[SubtitleTrack]:
    """The finished transcript and translation of the media, those with lines."""
    return [track for track in service.tracks() if track.cues and not track.activity]
