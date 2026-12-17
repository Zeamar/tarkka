# SPDX-License-Identifier: GPL-3.0-or-later
"""Whisper models: which ones Tarkka offers, downloading and deleting them (ADR 0034).

The models are not bundled. They are downloaded on request from Hugging Face
at a pinned revision, checked against the SHA-256 recorded here, and kept in
Tarkka's data folder (``~/.local/share/tarkka/models`` on Linux,
``%LOCALAPPDATA%\\tarkka\\models`` on Windows), by
:func:`tarkka.core.downloads.download_file`.

Downloading and listing block and are meant to run in a worker thread.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tarkka.core.downloads import (
    PART_SUFFIX,
    DownloadError,
    ModelFile,
    default_models_dir,
    download_file,
    is_downloaded,
    part_path,
    ssl_context,
)
from tarkka.core.subtitles.ffmpeg import CancelToken

__all__ = [
    "MODELS",
    "PART_SUFFIX",
    "VAD_MODEL",
    "DownloadError",
    "ModelFile",
    "ModelStore",
    "SpeechModel",
    "default_models_dir",
    "model_by_id",
    "ssl_context",
    "suggested_model",
]

_WHISPER = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/"
)
_VAD = (
    "https://huggingface.co/ggml-org/whisper-vad/resolve/9ffd54a1e1ee413ddf265af9913beaf518d1639b/"
)


@dataclass(frozen=True)
class SpeechModel:
    """A Whisper model as the user sees it."""

    id: str
    title: str
    description: str
    file: ModelFile
    #: Beam search width; 1 decodes greedily (the bundled FFmpeg's patch, ADR 0036).
    beam_size: int = 1
    #: Whether Tarkka offers translating the speech into English with it
    #: (ADR 0039): large-v3-turbo was not trained to translate and writes the
    #: spoken language instead, and base's translations are not worth reading.
    translates: bool = True


#: Silero voice activity detection, used with every model to skip audio
#: without speech. Downloaded with the first model and deleted with the last.
VAD_MODEL = ModelFile(
    "ggml-silero-v6.2.0.bin",
    885_098,
    "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987",
    _VAD + "ggml-silero-v6.2.0.bin",
)

MODELS: tuple[SpeechModel, ...] = (
    SpeechModel(
        "fast", "Fast",
        "Whisper base. Quick; good enough for clear English.",
        ModelFile(
            "ggml-base.bin", 147_951_465,
            "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe",
            _WHISPER + "ggml-base.bin",
        ),
        translates=False,
    ),
    SpeechModel(
        "balanced", "Balanced",
        "Whisper small. Good for English and other widely spoken languages.",
        ModelFile(
            "ggml-small-q5_1.bin", 190_085_487,
            "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
            _WHISPER + "ggml-small-q5_1.bin",
        ),
    ),
    SpeechModel(
        "accurate", "Accurate",
        "Whisper large-v3-turbo. Slower; the one to use for most languages other than English. "
        "Cannot translate.",
        ModelFile(
            "ggml-large-v3-turbo-q5_0.bin", 574_041_195,
            "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
            _WHISPER + "ggml-large-v3-turbo-q5_0.bin",
        ),
        translates=False,
    ),
    SpeechModel(
        "thorough", "Thorough",
        "Whisper large-v3 with beam search. Slowest; the most accurate for hard speech "
        "in languages other than English, and the best at translating into English.",
        ModelFile(
            "ggml-large-v3-q5_0.bin", 1_081_140_203,
            "d75795ecff3f83b5faa89d1900604ad8c780abd5739fae406de19f23ecd98ad1",
            _WHISPER + "ggml-large-v3-q5_0.bin",
        ),
        beam_size=5,
    ),
)  # fmt: skip


def model_by_id(model_id: str) -> SpeechModel | None:
    return next((model for model in MODELS if model.id == model_id), None)


def suggested_model(language: str, translate: bool = False) -> SpeechModel:
    """The model to suggest for a Whisper language code ("" when unknown).

    For a translation into English, the most accurate model that translates.
    """
    if translate:
        return model_by_id("thorough") or MODELS[-1]
    return model_by_id("balanced" if language == "en" else "accurate") or MODELS[-1]


#: Called with the bytes downloaded so far and the total of the download.
Progress = Callable[[int, int], None]


class ModelStore:
    """The models folder: what is installed, downloading and deleting."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory if directory is not None else default_models_dir()

    def path(self, file: ModelFile) -> Path:
        return self.directory / file.name

    def is_installed(self, model: SpeechModel) -> bool:
        return self._has(model.file)

    def installed(self) -> list[SpeechModel]:
        return [model for model in MODELS if self.is_installed(model)]

    @property
    def vad_path(self) -> Path | None:
        """The voice activity model, or None when it has not been downloaded."""
        return self.path(VAD_MODEL) if self._has(VAD_MODEL) else None

    def disk_usage(self) -> int:
        """Bytes taken by everything in the models folder, unfinished downloads too."""
        try:
            return sum(path.stat().st_size for path in self.directory.iterdir() if path.is_file())
        except OSError:
            return 0

    def download(
        self, model: SpeechModel, token: CancelToken, progress: Progress | None = None
    ) -> None:
        """Download a model, and the voice activity model if it is missing.

        Raises :class:`DownloadError`, or
        :class:`~tarkka.core.subtitles.ffmpeg.Cancelled` when ``token`` is
        cancelled; an unfinished file is removed either way.
        """
        files = [file for file in (model.file, VAD_MODEL) if not self._has(file)]
        total = sum(file.size for file in files)
        done = 0
        for file in files:
            offset = done
            report = (lambda n, offset=offset: progress(offset + n, total)) if progress else None
            self._download(file, token, report)
            done += file.size

    def delete(self, model: SpeechModel) -> None:
        """Delete a model; with the last one also the voice activity model and the folder."""
        try:
            self.path(model.file).unlink(missing_ok=True)
            self._part(model.file).unlink(missing_ok=True)
            if not self.installed():
                self.path(VAD_MODEL).unlink(missing_ok=True)
                self._part(VAD_MODEL).unlink(missing_ok=True)
                with contextlib.suppress(OSError):
                    self.directory.rmdir()  # only when nothing else is in it
        except OSError as exc:
            raise DownloadError(f"Could not delete {model.file.name}: {exc.strerror}") from exc

    # -- internals ---------------------------------------------------------------

    def _has(self, file: ModelFile) -> bool:
        return is_downloaded(file, self.path(file))

    def _part(self, file: ModelFile) -> Path:
        return part_path(self.path(file))

    def _download(
        self, file: ModelFile, token: CancelToken, progress: Callable[[int], None] | None
    ) -> None:
        download_file(file, self.path(file), token, progress)
