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
def h264_clip(media_dir: Path) -> Path:
    """A short H.264 video, which hardware decoders can usually decode."""
    path = media_dir / "h264.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=25:duration={CLIP_SECONDS}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "50",
        str(path),
    )  # fmt: skip
    return path


ENGLISH_LINES = [
    "The lighthouse keeper wrote everything down.",
    "Every evening he counted the <i>ships</i>.",
    "Nobody saw the small boat.",
    "The radio only gave static.",
]
FINNISH_LINES = [
    "Majakanvartija kirjoitti kaiken muistiin.",
    "Joka ilta hän laski <i>laivat</i>.",
    "Kukaan ei nähnyt pientä venettä.",
    "Talossa oli vain radio.",
]
#: Cue n (from 0) runs from CUE_START + n * CUE_STEP for CUE_LENGTH seconds.
CUE_START = 0.5
CUE_STEP = 2.0
CUE_LENGTH = 1.5
SUBTITLED_SECONDS = 9


def srt_text(lines: list[str]) -> str:
    def stamp(seconds: float) -> str:
        millis = round(seconds * 1000)
        return f"00:00:{millis // 1000:02d},{millis % 1000:03d}"

    blocks = []
    for number, line in enumerate(lines):
        start = CUE_START + number * CUE_STEP
        blocks.append(f"{number + 1}\n{stamp(start)} --> {stamp(start + CUE_LENGTH)}\n{line}\n")
    return "\n".join(blocks)


def _make_subtitled(media_dir: Path, name: str, *extra: str) -> Path:
    english = media_dir / f"{name}.en.tmp.srt"
    finnish = media_dir / f"{name}.fi.tmp.srt"
    english.write_text(srt_text(ENGLISH_LINES), encoding="utf-8")
    finnish.write_text(srt_text(FINNISH_LINES), encoding="utf-8")
    path = media_dir / f"{name}.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={SUBTITLED_SECONDS}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={SUBTITLED_SECONDS}",
        "-i", str(english), "-i", str(finnish),
        "-map", "0:v", "-map", "1:a", "-map", "2", "-map", "3",
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "flac", "-c:s:0", "srt", "-c:s:1", "ass",
        "-metadata:s:s:0", "language=eng", "-metadata:s:s:0", "title=English",
        "-metadata:s:s:1", "language=fin", "-metadata:s:s:1", "title=Suomi",
        *extra,
        str(path),
    )  # fmt: skip
    english.unlink()
    finnish.unlink()
    return path


@pytest.fixture(scope="session")
def subtitled_clip(media_dir: Path) -> Path:
    """A short video with an English SRT and a Finnish ASS subtitle track."""
    return _make_subtitled(media_dir, "subtitled")


@pytest.fixture(scope="session")
def offset_clip(media_dir: Path) -> Path:
    """Like :func:`subtitled_clip`, but all timestamps in the file start at 10 s."""
    return _make_subtitled(media_dir, "offset", "-output_ts_offset", "10")


#: Size of :func:`checker_clip`.
CHECKER_SIZE = (320, 240)


@pytest.fixture(scope="session")
def checker_clip(media_dir: Path) -> Path:
    """A one-pixel black and white checkerboard, losslessly encoded (pixel-exact tests)."""
    path = media_dir / "checker.mkv"
    width, height = CHECKER_SIZE
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"color=black:size={width}x{height}:rate=25:duration=1",
        "-vf", "format=yuv420p,geq=lum='if(mod(X+Y,2),235,16)':cb=128:cr=128",
        "-c:v", "ffv1",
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
