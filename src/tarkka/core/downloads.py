# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloading pinned model files: Whisper's (ADR 0034) and Tesseract's (ADR 0038).

A file is downloaded from a URL that names a fixed revision, checked
against the size and SHA-256 recorded in Tarkka, and written to a ``.part``
file first, which takes the file's name only once both are right. These
downloads are Tarkka's only network access, and they happen only when the
user asks for a model.

Everything here blocks and is meant to run in a worker thread.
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


class DownloadError(Exception):
    """A model could not be downloaded or deleted. The message is meant for the user."""


#: Called with the bytes downloaded so far.
Progress = Callable[[int], None]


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


def part_path(target: Path) -> Path:
    """Where the download of ``target`` is written until it is complete."""
    return target.with_name(target.name + PART_SUFFIX)


def download_file(
    file: ModelFile, target: Path, token: CancelToken, progress: Progress | None = None
) -> None:
    """Download ``file`` to ``target``, creating its folder.

    Raises :class:`DownloadError`, or
    :class:`~tarkka.core.subtitles.ffmpeg.Cancelled` when ``token`` is
    cancelled; an unfinished file is removed either way.
    """
    token.check()
    part = part_path(target)
    digest = hashlib.sha256()
    received = 0
    request = urllib.request.Request(file.url, headers={"User-Agent": f"Tarkka/{__version__}"})
    log.info("Downloading %s", file.url)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with (
            urllib.request.urlopen(request, timeout=_TIMEOUT_S, context=ssl_context()) as response,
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
            raise DownloadError(f"{file.name} arrived damaged (its checksum is wrong). Try again.")
        os.replace(part, target)
    except urllib.error.HTTPError as exc:
        raise DownloadError(f"The server refused {file.name} ({exc.code} {exc.reason}).") from exc
    except urllib.error.URLError as exc:
        raise DownloadError(f"Could not reach the download server ({exc.reason}).") from exc
    except TimeoutError as exc:
        raise DownloadError("The download server stopped answering. Try again.") from exc
    except OSError as exc:
        raise DownloadError(f"Could not save {file.name}: {exc.strerror or exc}") from exc
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)


def is_downloaded(file: ModelFile, target: Path) -> bool:
    """Whether ``target`` is there with the file's size (checked in full when downloaded)."""
    try:
        return target.stat().st_size == file.size
    except OSError:
        return False
