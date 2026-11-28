# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared test fixtures.

Tests run on Qt's ``offscreen`` platform, so no window appears on screen.
Media clips are generated with FFmpeg on the fly; none are stored in the repo.
"""

from __future__ import annotations

import locale
import os
import shutil
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

CLIP_SECONDS = 3


def _run_ffmpeg(*args: str) -> None:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        check=True,
    )


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def video_clip(media_dir: Path) -> Path:
    """A short colourful test video with audio."""
    path = media_dir / "clip.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={CLIP_SECONDS}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={CLIP_SECONDS}",
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "flac",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def not_media_file(media_dir: Path) -> Path:
    """A file that no engine can play."""
    path = media_dir / "notes.mkv"
    path.write_text("This is not a video.\n" * 50, encoding="utf-8")
    return path


@pytest.fixture
def c_numeric_locale(qapp):
    """libmpv needs LC_NUMERIC=C, which QApplication resets from the environment."""
    locale.setlocale(locale.LC_NUMERIC, "C")
    return qapp
