# SPDX-License-Identifier: GPL-3.0-or-later
"""FFmpeg's ``ocr`` filter on the synthetic image subtitles (P5.2, ADR 0038).

The release packages' FFmpeg has Tesseract built in. These tests run the
filter chain of ADR 0038 on the text subtitles of ``tests/vobsub.py``, as
DVD subtitles and as DVB subtitles over HD video, and expect every
character back. They need an FFmpeg with the filter and Tesseract's
models: ``TARKKA_TEST_TESSDATA`` names a folder with ``fin.traineddata``
and ``eng.traineddata`` from tessdata_fast (the release workflow downloads
them at a pinned commit; Ubuntu's ``tesseract-ocr-fin`` and
``tesseract-ocr-eng`` packages install the same files in
``/usr/share/tesseract-ocr/5/tessdata``).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tarkka.core.ocr import recognition as ocr
from tarkka.core.speech.recognition import escape_filter_value
from tarkka.core.subtitles.ffmpeg import CancelToken, FfmpegTools
from tarkka.core.subtitles.model import Cue
from tests.conftest import _run_ffmpeg
from tests.test_bitmap_subtitles import CUES, SECONDS, SIZE, TEXTS
from tests.vobsub import write_vobsub

pytestmark = pytest.mark.integration

#: A folder with the tessdata_fast models the tests use.
TESSDATA = os.environ.get("TARKKA_TEST_TESSDATA", "")
LANGUAGES = ("fin", "eng")
#: The folder the models are copied to. Windows keeps the models in the
#: user's profile, whose path can have letters outside ASCII, and FFmpeg
#: hands the path to Tesseract in UTF-8.
NON_ASCII_FOLDER = "Tärkeä"

#: The readings of each text the tests accept. Neither model has the en
#: dash among its characters (fin's beyond ASCII are £ « » Ä Ö ä ö — ” €),
#: and which dash comes out instead depends on the font the subtitles are
#: drawn with: a hyphen with DejaVu Sans (Linux), an em dash with Arial
#: (Windows).
READ = [{text.replace("–", dash) for dash in "-—"} for text in TEXTS]

_FRAME = re.compile(r"^frame:\s*\d+\s+pts:\s*\S+\s+pts_time:(\S+)$")
_TEXT_KEY = "lavfi.ocr.text="


@pytest.fixture(scope="module")
def tools() -> FfmpegTools:
    """The FFmpeg Tarkka would use, if it has the ``ocr`` filter."""
    found = FfmpegTools.find()
    if found is None:
        pytest.skip("no FFmpeg found")
    result = subprocess.run(
        [found.ffmpeg, "-hide_banner", "-h", "filter=ocr"],
        capture_output=True, env=found.env, check=False,
    )  # fmt: skip
    if b"Filter ocr" not in result.stdout:
        pytest.skip("the FFmpeg found has no ocr filter")
    return found


@pytest.fixture(scope="module")
def tessdata(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The models, copied into a folder named with ä."""
    if not TESSDATA:
        pytest.skip("set TARKKA_TEST_TESSDATA to a folder with fin and eng.traineddata")
    folder = tmp_path_factory.mktemp("tessdata") / NON_ASCII_FOLDER
    folder.mkdir()
    for language in LANGUAGES:
        shutil.copy(Path(TESSDATA) / f"{language}.traineddata", folder)
    return folder


@pytest.fixture(scope="module")
def dvd_track(qapp, tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("ocr")
    return write_vobsub(folder / "text", CUES, size=SIZE, language="fi", texts=TEXTS)


@pytest.fixture(scope="module")
def dvb_track(dvd_track: Path) -> Path:
    """The same pictures as DVB subtitles over HD video, with no size (ADR 0038)."""
    path = dvd_track.with_name("dvb.mkv")
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=25:duration={SECONDS}",
        "-i", str(dvd_track), "-map", "0:v", "-map", "1:s",
        "-c:v", "mpeg4", "-q:v", "5", "-c:s", "dvbsub", "-metadata:s:s:0", "language=fin",
        str(path),
    )  # fmt: skip
    return path


def recognise(
    tools: FfmpegTools,
    path: Path,
    tessdata: Path,
    language: str,
    *input_options: str,
    whitelist: str | None = "",
) -> list[tuple[float, str]]:
    """The text of each picture of the first subtitle track, with its time.

    The filter chain of ADR 0038: the subtitle's transparency applied over
    black, grey, inverted, then recognised. ``whitelist=""`` lets every
    character of the model through; None keeps the filter's ASCII default.
    """
    options = {"datapath": tessdata.as_posix(), "language": language}
    if whitelist is not None:
        options["whitelist"] = whitelist
    ocr = ":".join(f"{key}={escape_filter_value(value)}" for key, value in options.items())
    graph = (
        f"[0:s:0]premultiply=inplace=1,format=gray,negate,ocr={ocr},"
        f"metadata=mode=print:key=lavfi.ocr.text:file=-[v]"
    )
    result = subprocess.run(
        [tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-copyts",
         *input_options, "-i", str(path), "-filter_complex", graph, "-map", "[v]",
         "-f", "null", "-"],
        capture_output=True, env=tools.env, check=False,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    return parse_print(result.stdout.decode("utf-8"))


def parse_print(output: str) -> list[tuple[float, str]]:
    """The (time, text) of each frame in the ``metadata`` filter's print output.

    A text of several lines goes on over several lines of the output, up to
    the next frame's line.
    """
    frames: list[tuple[float, list[str]]] = []
    for line in output.splitlines():
        match = _FRAME.match(line)
        if match is not None:
            frames.append((float(match.group(1)), []))
        elif frames:
            frames[-1][1].append(line)
    texts = []
    for time, lines in frames:
        assert lines and lines[0].startswith(_TEXT_KEY), lines
        texts.append((time, "\n".join(lines).removeprefix(_TEXT_KEY).strip()))
    return texts


def shown_at(frames: list[tuple[float, str]], time: float) -> str:
    """The text on screen at ``time``: that of the last picture by then."""
    shown = [text for start, text in frames if start <= time]
    return shown[-1] if shown else ""


def check_texts(frames: list[tuple[float, str]], readings: list[set[str] | None]) -> None:
    """Each cue's text read exactly from its start to its end; None skips a cue."""
    for (start, duration), accepted in zip(CUES, readings, strict=True):
        if accepted is None:
            continue
        assert shown_at(frames, start - 0.1) == ""
        assert shown_at(frames, start + duration / 2) in accepted
        assert any(abs(time - start) < 0.002 for time, read in frames if read in accepted)
        assert shown_at(frames, start + duration + 0.02) == ""


def test_dvd_subtitles_are_read_exactly(tools: FfmpegTools, tessdata: Path, dvd_track: Path):
    check_texts(recognise(tools, dvd_track, tessdata, "fin"), READ)


def test_dvb_subtitles_are_read_exactly(tools: FfmpegTools, tessdata: Path, dvb_track: Path):
    # Without the canvas size, FFmpeg 9.1 stretches the SD pictures over the
    # HD video's size (ADR 0038).
    frames = recognise(tools, dvb_track, tessdata, "fin", "-canvas_size", "720x576")
    check_texts(frames, READ)


def test_the_english_model_reads_the_english_line(
    tools: FfmpegTools, tessdata: Path, dvd_track: Path
) -> None:
    check_texts(recognise(tools, dvd_track, tessdata, "eng"), [READ[0], None])


def test_the_filters_default_whitelist_would_lose_letters(
    tools: FfmpegTools, tessdata: Path, dvd_track: Path
) -> None:
    # The default is ASCII letters, digits and punctuation (ADR 0038).
    frames = recognise(tools, dvd_track, tessdata, "fin", whitelist=None)
    check_texts(frames, [READ[0], None])
    second = shown_at(frames, CUES[1][0] + CUES[1][1] / 2)
    assert second
    assert not set("äö") & set(second)


@pytest.mark.parametrize("kind", ["dvd", "dvb"])
def test_tarkkas_recognition_makes_one_subtitle_of_each_picture(
    tools: FfmpegTools, tessdata: Path, dvd_track: Path, dvb_track: Path, kind: str
) -> None:
    """The program's own run (ADR 0038): the size of DVB tracks, one cue per picture."""
    path, codec = (dvd_track, "dvd_subtitle") if kind == "dvd" else (dvb_track, "dvb_subtitle")
    stream = 0 if kind == "dvd" else 1
    canvas = ocr.canvas_size(tools, path, stream, codec, CancelToken())
    assert canvas == (None if kind == "dvd" else (720, 576))
    cues: list[Cue] = []
    ocr.recognise(
        tools, path, stream, cues.append, datapath=tessdata, language="fin", canvas=canvas
    )
    for cue, (start, duration), accepted in zip(cues, CUES, READ, strict=True):
        assert cue.text in accepted
        assert abs(cue.start - start) < 0.002 and abs(cue.end - (start + duration)) < 0.02
