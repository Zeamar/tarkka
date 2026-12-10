# SPDX-License-Identifier: GPL-3.0-or-later
"""Whisper models: which ones Tarkka offers, downloading and deleting them (ADR 0034).

The models are not bundled. They are downloaded on request from Hugging Face
at a pinned revision, checked against the SHA-256 recorded here, and kept in
Tarkka's data folder (``~/.local/share/tarkka/models`` on Linux,
``%LOCALAPPDATA%\\tarkka\\models`` on Windows). A download is written to a
``.part`` file first and takes the model's name only once its size and
checksum are right. This is the only network access in Tarkka.

Downloading and listing block and are meant to run in a worker thread.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import ssl
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from tarkka import __version__
from tarkka.core.subtitles.ffmpeg import CancelToken

log = logging.getLogger(__name__)

_WHISPER = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/"
)
_VAD = (
    "https://huggingface.co/ggml-org/whisper-vad/resolve/9ffd54a1e1ee413ddf265af9913beaf518d1639b/"
)
_CHUNK = 256 * 1024
_TIMEOUT_S = 30
PART_SUFFIX = ".part"

#: Certificate bundles of Linux distributions, for an OpenSSL bundled from
#: another distribution that looks for them elsewhere: Debian, Ubuntu, Arch
#: and Gentoo; Fedora and RHEL; openSUSE; RHEL's extracted bundle; Alpine.
_LINUX_CA_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
    "/etc/ssl/cert.pem",
)


@dataclass(frozen=True)
class ModelFile:
    """A file to download: its name in the models folder, size, checksum and URL."""

    name: str
    size: int
    sha256: str
    url: str


@dataclass(frozen=True)
class SpeechModel:
    """A Whisper model as the user sees it."""

    id: str
    title: str
    description: str
    file: ModelFile
    #: Beam search width; 1 decodes greedily (the bundled FFmpeg's patch, ADR 0036).
    beam_size: int = 1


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
        "Whisper large-v3-turbo. Slower; the one to use for most languages other than English.",
        ModelFile(
            "ggml-large-v3-turbo-q5_0.bin", 574_041_195,
            "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
            _WHISPER + "ggml-large-v3-turbo-q5_0.bin",
        ),
    ),
    SpeechModel(
        "thorough", "Thorough",
        "Whisper large-v3 with beam search. Slowest; the most accurate for hard speech "
        "in languages other than English.",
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


def suggested_model(language: str) -> SpeechModel:
    """The model to suggest for a Whisper language code ("" when unknown)."""
    return model_by_id("balanced" if language == "en" else "accurate") or MODELS[-1]


class DownloadError(Exception):
    """A model could not be downloaded or deleted. The message is meant for the user."""


def default_models_dir() -> Path:
    """``~/.local/share/tarkka/models`` on Linux, ``%LOCALAPPDATA%\\tarkka\\models`` on Windows."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return Path(base or Path.home() / ".local" / "share") / "tarkka" / "models"


def ssl_context() -> ssl.SSLContext:
    """Certificate checking with the system's certificates.

    On Linux the release package's OpenSSL comes from the build system and
    looks for certificates where that distribution keeps them, so the
    running system's bundle is loaded as well.
    """
    context = ssl.create_default_context()
    if sys.platform.startswith("linux") and not os.environ.get("SSL_CERT_FILE"):
        for path in _LINUX_CA_FILES:
            if os.path.isfile(path):
                with contextlib.suppress(ssl.SSLError, OSError):
                    context.load_verify_locations(cafile=path)
                    break
    return context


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
        try:
            return self.path(file).stat().st_size == file.size
        except OSError:
            return False

    def _part(self, file: ModelFile) -> Path:
        return self.directory / (file.name + PART_SUFFIX)

    def _download(
        self, file: ModelFile, token: CancelToken, progress: Callable[[int], None] | None
    ) -> None:
        token.check()
        part = self._part(file)
        digest = hashlib.sha256()
        received = 0
        request = urllib.request.Request(file.url, headers={"User-Agent": f"Tarkka/{__version__}"})
        log.info("Downloading %s", file.url)
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with (
                urllib.request.urlopen(
                    request, timeout=_TIMEOUT_S, context=ssl_context()
                ) as response,
                part.open("wb") as out,
            ):
                while chunk := response.read(_CHUNK):
                    token.check()
                    received += len(chunk)
                    if received > file.size:
                        raise DownloadError(f"{file.name} is larger than expected.")
                    out.write(chunk)
                    digest.update(chunk)
                    if progress is not None:
                        progress(received)
            if received != file.size or digest.hexdigest() != file.sha256:
                raise DownloadError(
                    f"{file.name} arrived damaged (its checksum is wrong). Try again."
                )
            os.replace(part, self.path(file))
        except urllib.error.HTTPError as exc:
            raise DownloadError(
                f"The server refused {file.name} ({exc.code} {exc.reason})."
            ) from exc
        except urllib.error.URLError as exc:
            raise DownloadError(f"Could not reach the download server ({exc.reason}).") from exc
        except TimeoutError as exc:
            raise DownloadError("The download server stopped answering. Try again.") from exc
        except OSError as exc:
            raise DownloadError(f"Could not save {file.name}: {exc.strerror or exc}") from exc
        finally:
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)
