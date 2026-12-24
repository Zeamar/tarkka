# SPDX-License-Identifier: GPL-3.0-or-later
"""Subtitles → Recognise text in image subtitles, and Text recognition models (ADR 0038).

The recognised text is a track of the subtitle store, one for each image
track, so the Transcript panel lists, follows and searches it like other
subtitles while it grows, and it can be shown on the video. The panel also
offers Recognise text… with an image track, through a
:class:`~tarkka.core.subtitles.model.TrackAction`.
"""

from __future__ import annotations

from typing import Literal

from PySide6.QtWidgets import QDialog, QMessageBox

from tarkka.core import bundle
from tarkka.core.ocr.cache import RecognisedTextCache
from tarkka.core.ocr.languages import LANGUAGES
from tarkka.core.ocr.manager import TextModelManager
from tarkka.core.ocr.models import TextModelStore
from tarkka.core.ocr.service import TextRecognitionService, can_recognise
from tarkka.core.subtitles.edits import default_edits_dir
from tarkka.core.subtitles.ffmpeg import FfmpegTools
from tarkka.core.subtitles.model import TrackAction
from tarkka.core.timefmt import format_elapsed
from tarkka.features.api import Feature, FeatureContext
from tarkka.features.ocr.dialogs import RecogniseTextDialog, TextModelsWindow

#: The language last chosen, offered for a track that does not say its own.
KEY_LANGUAGE = "language"
TITLE = "Text recognition"
#: How long "Text recognised in …" stays on the video.
FINISHED_MESSAGE_MS = 6000
UNAVAILABLE = (
    "Recognising the text of image subtitles needs FFmpeg with its ocr filter (FFmpeg "
    "built with Tesseract). The FFmpeg found here does not have it.\n\n"
    "Tarkka's release packages include it."
)
#: Added when running from source, where the system's FFmpeg is used.
FROM_SOURCE = (
    "Running from source, put such an FFmpeg first on PATH, for example the one "
    "packaging/build_media.py builds (see docs/development.md)."
)


class TextRecognitionFeature(Feature):
    id = "ocr"
    title = TITLE

    def __init__(
        self,
        *,
        tools: FfmpegTools | Literal["auto"] | None = "auto",
        models: TextModelStore | None = None,
        cache: RecognisedTextCache | Literal["default"] | None = "default",
        edits: RecognisedTextCache | Literal["default"] | None = "default",
    ) -> None:
        self._tools = tools
        self._models = models
        self._cache = cache
        #: Where edited tracks are kept (ADR 0041).
        self._edits = edits
        self._context: FeatureContext | None = None
        self.manager: TextModelManager | None = None
        self.service: TextRecognitionService | None = None
        self.models_window: TextModelsWindow | None = None

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        self.manager = manager = TextModelManager(self._models)
        cache = RecognisedTextCache() if self._cache == "default" else self._cache
        edits = (
            RecognisedTextCache(default_edits_dir()) if self._edits == "default" else self._edits
        )
        self.service = service = TextRecognitionService(
            context.player, context.subtitles, manager, tools=self._tools, cache=cache, edits=edits
        )
        self.recognise_action = context.add_action(
            "Recognise te&xt in image subtitles…", self.open_recognise_dialog, menu="Subtitles"
        )
        self.stop_action = context.add_action(
            "Stop recognising text", service.stop, menu="Subtitles"
        )
        context.add_action("Text recognition mo&dels…", self.open_models_window, menu="Subtitles")
        context.subtitles.add_track_action(
            TrackAction("Recognise text…", can_recognise, self.open_recognise_dialog)
        )
        service.changed.connect(self._update_actions)
        service.failed.connect(self._show_failure)
        service.finished.connect(self._on_finished)
        manager.finished.connect(self._on_download_finished)
        manager.failed.connect(self._show_failure)
        context.subtitles.tracks_changed.connect(self._update_actions)
        context.player.file_loaded.connect(self._update_actions)
        context.player.media_closed.connect(self._update_actions)
        self._update_actions()

    def deactivate(self) -> None:
        if self.service is not None:
            self.service.shutdown()
        if self.manager is not None:
            self.manager.shutdown()

    # -- commands --------------------------------------------------------------------

    def open_recognise_dialog(self, image_key: str = "") -> None:
        """Ask which track and language to recognise, then start; ``image_key`` is preselected."""
        context, service, manager = self._context, self.service, self.manager
        assert context is not None and service is not None and manager is not None
        parent = context.parent_widget
        if service.available is False:
            hint = "" if bundle.is_frozen() else "\n\n" + FROM_SOURCE
            QMessageBox.information(parent, TITLE, UNAVAILABLE + hint)
            return
        if service.running:
            QMessageBox.information(
                parent, TITLE, "Text is being recognised already; stop it first, or wait."
            )
            return
        tracks = service.image_tracks()
        if not tracks:
            QMessageBox.information(
                parent, TITLE, "This file has no image subtitles whose text could be recognised."
            )
            return
        if not image_key:
            onscreen = context.subtitles.track_for_engine_id(context.player.subtitle_track_id)
            image_key = onscreen.key if onscreen is not None else ""
        last = str(context.settings.value(KEY_LANGUAGE, "", str) or "")
        dialog = self.make_recognise_dialog(tracks, manager, image_key, last)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.language:
            return
        if service.edited(dialog.image_key) and not self.confirm_replacing_edits():
            return
        if dialog.language in LANGUAGES:
            context.settings.set_value(KEY_LANGUAGE, dialog.language)
        service.start(dialog.image_key, dialog.language)
        context.show_message("Recognising text: the lines appear in the Transcript panel")

    def confirm_replacing_edits(self) -> bool:
        """Ask before a new recognition replaces edited text (ADR 0041)."""
        assert self._context is not None
        answer = QMessageBox.question(
            self._context.parent_widget,
            TITLE,
            "The text recognised from this track has been edited. Recognising it again "
            "replaces the text, and the edits are lost.\n\nRecognise again?",
        )
        return answer == QMessageBox.StandardButton.Yes

    def make_recognise_dialog(
        self, tracks: list, manager: TextModelManager, image_key: str, last_language: str
    ) -> RecogniseTextDialog:
        """The dialog to ask with (a method, so tests can answer it)."""
        assert self._context is not None
        return RecogniseTextDialog(
            tracks, manager, selected=image_key, last_language=last_language,
            parent=self._context.parent_widget,
        )  # fmt: skip

    def open_models_window(self) -> None:
        context, manager, service = self._context, self.manager, self.service
        assert context is not None and manager is not None and service is not None
        if self.models_window is None:
            self.models_window = TextModelsWindow(
                manager, lambda: service.language, context.parent_widget
            )
        self.models_window.refresh()
        self.models_window.show()
        self.models_window.raise_()
        self.models_window.activateWindow()

    # -- state -------------------------------------------------------------------------

    def _update_actions(self, *_args: object) -> None:
        context, service = self._context, self.service
        if context is None or service is None:
            return
        self.recognise_action.setEnabled(context.player.has_media and not service.running)
        self.stop_action.setEnabled(service.running)
        if self.models_window is not None:
            self.models_window.refresh()  # the model in use cannot be deleted

    def _on_finished(self, elapsed: float, count: int) -> None:
        if self._context is None:
            return
        if count:
            message = f"Text recognised in {format_elapsed(elapsed)}"
        else:
            message = "No text found in the subtitle track"
        self._context.show_message(message, timeout_ms=FINISHED_MESSAGE_MS)

    def _on_download_finished(self, _language: str, error: str) -> None:
        if error:
            self._show_failure(error)

    def _show_failure(self, message: str) -> None:
        if self._context is not None:
            QMessageBox.warning(self._context.parent_widget, TITLE, message)
