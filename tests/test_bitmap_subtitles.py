# SPDX-License-Identifier: GPL-3.0-or-later
"""The synthetic text subtitles of ``tests/vobsub.py``, as FFmpeg decodes them.

Text recognition of image subtitles (P5.2, ADR 0038) is tested on these
tracks, so they must decode to the pixels that were drawn, at the cue times:
as DVD subtitles, and turned into DVB subtitles the way TV recordings carry
them.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import _run_ffmpeg
from tests.vobsub import (
    BACKGROUND,
    EMPHASIS1,
    PATTERN,
    text_bitmap,
    text_position,
    text_width,
    write_vobsub,
)

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

SIZE = (720, 576)
TEXTS = ["Hello, this is the first line.", "Tämä on toinen rivi:\näiti söi öljyä – 12.45?"]
CUES = [(1.0, 2.0), (4.0, 2.0)]
SECONDS = 7

_PTS_TIME = re.compile(r"\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:(-?[\d.]+)")


def decode(path: Path, *input_options: str) -> list[tuple[float, bytes]]:
    """The first subtitle track's pictures, as FFmpeg draws them (sub2video).

    Returns (time, pixel values) for each picture, one value per pixel:
    :data:`BACKGROUND` where transparent, :data:`PATTERN` where light and
    :data:`EMPHASIS1` where dark.
    """
    result = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", "-copyts",
            *input_options, "-i", str(path),
            "-filter_complex", "[0:s:0]showinfo[v]", "-map", "[v]", "-fps_mode", "passthrough",
            "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1",
        ],
        capture_output=True,
        check=True,
    )  # fmt: skip
    times = [float(m.group(1)) for m in _PTS_TIME.finditer(result.stderr.decode(errors="replace"))]
    frame_size = SIZE[0] * SIZE[1] * 4
    assert len(result.stdout) == frame_size * len(times)
    frames = []
    for number, time in enumerate(times):
        rgba = result.stdout[number * frame_size : (number + 1) * frame_size]
        values = bytes(
            BACKGROUND if rgba[i + 3] < 128 else PATTERN if rgba[i] >= 128 else EMPHASIS1
            for i in range(0, frame_size, 4)
        )
        frames.append((time, values))
    return frames


def expected_picture(text: str, *, dvb: bool = False) -> bytes:
    """The pixel values :func:`write_vobsub` puts on the frame for ``text``.

    FFmpeg's DVD decoder crops the transparent rows around the text, and its
    DVB encoder writes ``height >> 1`` rows in each field, so ``dvb``
    pictures lose the text's last row when the text is an odd number of
    rows high.
    """
    width, height = SIZE
    picture = bytearray(bytes((BACKGROUND,)) * (width * height))
    bitmap = text_bitmap(text, text_width(SIZE))
    x, y = text_position(bitmap, SIZE)
    if dvb:
        drawn = [number for number, row in enumerate(bitmap) if any(row)]
        if (drawn[-1] - drawn[0] + 1) % 2:
            bitmap = bitmap[: drawn[-1]]
    for row_number, row in enumerate(bitmap):
        start = (y + row_number) * width + x
        picture[start : start + len(row)] = row
    return bytes(picture)


def shown_at(frames: list[tuple[float, bytes]], time: float) -> bytes:
    """The picture on screen at ``time``: the last one drawn by then."""
    shown = [values for start, values in frames if start <= time]
    return shown[-1] if shown else bytes((BACKGROUND,)) * (SIZE[0] * SIZE[1])


def check_pictures(frames: list[tuple[float, bytes]], *, dvb: bool = False) -> None:
    empty = bytes((BACKGROUND,)) * (SIZE[0] * SIZE[1])
    for (start, duration), text in zip(CUES, TEXTS, strict=True):
        assert shown_at(frames, start - 0.1) == empty
        picture = shown_at(frames, start + duration / 2)
        expected = expected_picture(text, dvb=dvb)
        wrong = sum(1 for a, b in zip(picture, expected, strict=True) if a != b)
        assert wrong == 0, f"{wrong} pixels differ for {text!r}"
        assert any(abs(time - start) < 0.002 for time, values in frames if values == expected)
        # The stop time is in units of 1024 / 90 000 s.
        assert shown_at(frames, start + duration + 0.02) == empty
    assert {PATTERN, EMPHASIS1} <= set(expected_picture(TEXTS[1]))


@pytest.fixture
def text_index(qapp, tmp_path: Path) -> Path:
    return write_vobsub(tmp_path / "text", CUES, size=SIZE, language="fi", texts=TEXTS)


def test_dvd_subtitles_show_the_text_drawn(text_index: Path) -> None:
    check_pictures(decode(text_index))


def test_dvb_subtitles_made_from_them_show_the_same_text(text_index: Path, tmp_path: Path) -> None:
    # As in TV recordings: SD subtitles over HD video, with no size the
    # demuxer reports. FFmpeg then sizes its subtitle canvas from the video
    # (FFmpeg 6.1 crashes when the pictures turn out smaller; 9.1 stretches
    # them), so the decoder's size must be given (ADR 0038).
    path = tmp_path / "dvb.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=25:duration={SECONDS}",
        "-i", str(text_index), "-map", "0:v", "-map", "1:s",
        "-c:v", "mpeg4", "-q:v", "5", "-c:s", "dvbsub", "-metadata:s:s:0", "language=fin",
        str(path),
    )  # fmt: skip
    check_pictures(decode(path, "-canvas_size", f"{SIZE[0]}x{SIZE[1]}"), dvb=True)
