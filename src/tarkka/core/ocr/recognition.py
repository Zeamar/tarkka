# SPDX-License-Identifier: GPL-3.0-or-later
"""Recognising the text of an image subtitle track with FFmpeg's ``ocr`` filter (ADR 0038).

FFmpeg draws the track's pictures as video frames (sub2video), applies
their transparency over black, turns them grey and inverts them to dark
text on a light background, and the ``ocr`` filter hands each frame to
Tesseract. The ``metadata`` filter then prints each frame's time and text
to standard output::

    frame:1    pts:603400000 pts_time:603.4
    lavfi.ocr.text=Majakanvartija kirjoitti
    kaiken muistiin.

A text of several lines goes on up to the next frame's line. ``settb=AVTB``
gives the times in microseconds: ``pts_time`` has six significant digits,
too few for a recording whose timestamps start hours in.

A frame comes when a picture appears and an empty one when it goes. DVB
sends each picture twice, and FFmpeg 9.1 adds an empty frame a microsecond
before each picture, so :class:`CueBuilder` makes one subtitle of the
frames with the same text and ends it at the next frame with other text.

DVB tracks in Matroska and MPEG-TS have no size, and FFmpeg would draw them
on a canvas of the video's size; they get ``-canvas_size``, the size in the
track's display definition segment or the standard 720x576 without one
(:func:`canvas_size`).

Timestamps are the file's own (``-copyts``) and are shifted by the player's
start time by the caller, as for subtitles (ADR 0008). FFmpeg 9.1 reports
"non monotonically increasing dts" at the error level for frames that share
a time; the run succeeds, so only the exit code tells a failure.

Everything here blocks and is meant to run in a worker thread.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from tarkka.core import bundle
from tarkka.core.speech.recognition import escape_filter_value, exit_code_text, lower_priority
from tarkka.core.subtitles.ffmpeg import CancelToken, FfmpegTools
from tarkka.core.subtitles.model import Cue

log = logging.getLogger(__name__)

_PROBE_TIMEOUT_S = 30
#: How long reading the first packets of a track for its size may take.
_SIZE_TIMEOUT_S = 60
#: Packets read for the display definition segment, which comes with every
#: picture when the stream has one.
_SIZE_PACKETS = 8
DVB_CODEC = "dvb_subtitle"
#: The size of a DVB stream without a display definition segment (EN 300 743).
DVB_DEFAULT_SIZE = (720, 576)
#: How long the last subtitle is shown when no frame ends it.
LAST_CUE_S = 5.0
_TEXT_KEY = "lavfi.ocr.text="
_FRAME = re.compile(r"^frame:\s*\d+\s+pts:\s*(-?\d+)\s+pts_time:\S*\s*$")
#: Lines FFmpeg reports at the error level although nothing failed.
_HARMLESS = ("non monotonically increasing dts",)
#: The "[Parsed_ocr_3 @ 0x5a45…] " in front of FFmpeg's messages.
_LOG_CONTEXT = re.compile(r"^\[[^\]]*@\s*0x[0-9a-fA-F]+\]\s*")
#: A DVB display definition segment: sync byte, segment type, page id,
#: length (5, or 13 with a display window).
_DDS = re.compile(rb"\x0f\x14..(?:\x00\x05|\x00\x0d)", re.DOTALL)


class RecognitionError(Exception):
    """FFmpeg could not recognise the text. The message is meant for the user."""


def has_ocr(tools: FfmpegTools) -> bool:
    """Whether the FFmpeg has the ``ocr`` filter (the release packages' FFmpeg has)."""
    try:
        result = subprocess.run(
            [tools.ffmpeg, "-hide_banner", "-h", "filter=ocr"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=_PROBE_TIMEOUT_S,
            env=tools.env, creationflags=bundle.NO_WINDOW, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return False
    return b"Filter ocr" in result.stdout


def parse_display_definition(data: bytes) -> tuple[int, int] | None:
    """The display size in the first DVB display definition segment of ``data``, if any."""
    for match in _DDS.finditer(data):
        body = data[match.end() : match.end() + 5]
        if len(body) < 5:
            break
        window = bool(body[0] & 0x08)
        if window != (match.group()[-1] == 0x0D):
            continue
        width = int.from_bytes(body[1:3], "big") + 1
        height = int.from_bytes(body[3:5], "big") + 1
        if 16 <= width <= 8192 and 16 <= height <= 8192:
            return width, height
    return None


def canvas_size(
    tools: FfmpegTools, path: Path, stream_index: int, codec: str, token: CancelToken
) -> tuple[int, int] | None:
    """The canvas to draw a track's pictures on, or None for the size FFmpeg reports.

    For DVB tracks, the size in the first packets' display definition
    segment, or 720x576 without one (ADR 0038).
    """
    if codec != DVB_CODEC:
        return None
    args = [
        tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path),
        "-map", f"0:{stream_index}", "-c", "copy", "-frames:0", str(_SIZE_PACKETS),
        "-f", "data", "pipe:1",
    ]  # fmt: skip
    process = token.popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env=tools.env, creationflags=bundle.NO_WINDOW,
    )  # fmt: skip
    try:
        output, _ = process.communicate(timeout=_SIZE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        output, _ = process.communicate()
    finally:
        token.forget(process)
    token.check()
    size = parse_display_definition(output)
    log.info(
        "DVB subtitle stream %d: %s", stream_index,
        f"display {size[0]}x{size[1]}" if size else "no display definition, 720x576",
    )  # fmt: skip
    return size or DVB_DEFAULT_SIZE


def filter_graph(stream_index: int, datapath: Path, language: str) -> str:
    """The ``-filter_complex`` graph: the pictures prepared, recognised, printed.

    ``whitelist=`` is empty so that every character of the model comes
    through; the filter's default is ASCII only (ADR 0038). Paths are given
    with forward slashes, which Windows accepts too.
    """
    options = {
        "datapath": Path(os.path.abspath(datapath)).as_posix(),
        "language": language,
        "whitelist": "",
    }
    ocr = ":".join(f"{key}={escape_filter_value(value)}" for key, value in options.items())
    return (
        f"[0:{stream_index}]premultiply=inplace=1,format=gray,negate,ocr={ocr},"
        f"settb=AVTB,metadata=mode=print:key=lavfi.ocr.text:file=-[text]"
    )


def command(
    tools: FfmpegTools,
    path: Path,
    stream_index: int,
    *,
    datapath: Path,
    language: str,
    canvas: tuple[int, int] | None = None,
) -> list[str]:
    """The FFmpeg command line that recognises the text of one subtitle stream of ``path``."""
    size = ["-canvas_size", f"{canvas[0]}x{canvas[1]}"] if canvas is not None else []
    return [
        tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-copyts",
        *size, "-i", str(path),
        "-filter_complex", filter_graph(stream_index, datapath, language),
        "-map", "[text]", "-f", "null", "-",
    ]  # fmt: skip


def clean_text(text: str) -> str:
    """The recognised text without blank lines and surrounding spaces."""
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


class FrameReader:
    """Reads the ``metadata`` filter's print output line by line into (time, text) frames.

    A frame is complete when the next one begins, or at :meth:`finish`.
    Times are in seconds, in the file's timestamps.
    """

    def __init__(self) -> None:
        self._time: float | None = None
        self._lines: list[str] = []

    def feed(self, line: str) -> tuple[float, str] | None:
        """Read a line; the frame it completes, if any."""
        match = _FRAME.match(line.strip())
        if match is not None:
            done = self.finish()
            self._time = int(match.group(1)) / 1_000_000
            return done
        if self._time is not None:
            self._lines.append(line.rstrip("\r\n"))
        return None

    def finish(self) -> tuple[float, str] | None:
        """The frame being read, if any."""
        if self._time is None:
            return None
        text = "\n".join(self._lines)
        frame = (self._time, clean_text(text.removeprefix(_TEXT_KEY)))
        self._time, self._lines = None, []
        return frame


class CueBuilder:
    """Makes subtitles of recognised frames (ADR 0038, decision 3).

    Frames whose text equals the one before belong to the same subtitle,
    which ends at the next frame with other text (an empty frame is only an
    end). A subtitle is made only once it has ended.
    """

    def __init__(self) -> None:
        self._start = 0.0
        self._text = ""

    def add(self, time: float, text: str) -> Cue | None:
        """Take a frame; the subtitle it ends, if any."""
        if text == self._text:
            return None
        ended = self._cue(time)
        self._start, self._text = time, text
        return ended

    def finish(self) -> Cue | None:
        """The last subtitle, when no frame ended it."""
        ended = self._cue(self._start + LAST_CUE_S)
        self._text = ""
        return ended

    def _cue(self, end: float) -> Cue | None:
        if not self._text or end <= self._start:
            return None
        return Cue(self._start, end, self._text, self._text)


def recognise(
    tools: FfmpegTools,
    path: Path,
    stream_index: int,
    on_cue: Callable[[Cue], None],
    *,
    datapath: Path,
    language: str,
    canvas: tuple[int, int] | None = None,
    on_time: Callable[[float], None] | None = None,
    token: CancelToken | None = None,
) -> None:
    """Recognise the text of one subtitle stream, handing each subtitle to ``on_cue``.

    The subtitles' times are the file's own timestamps (``-copyts``).
    ``on_time`` gets the time of each frame as it is recognised, for
    progress. Raises :class:`RecognitionError` if FFmpeg fails, and
    :class:`~tarkka.core.subtitles.ffmpeg.Cancelled` if ``token`` is
    cancelled.
    """
    token = token or CancelToken()
    args = command(tools, path, stream_index, datapath=datapath, language=language, canvas=canvas)
    process = token.popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=tools.env,
        creationflags=bundle.NO_WINDOW | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    lower_priority(process.pid)
    errors = _ErrorOutput(process.stderr)
    reader = FrameReader()
    builder = CueBuilder()

    def take(frame: tuple[float, str] | None) -> None:
        if frame is None:
            return
        cue = builder.add(*frame)
        if cue is not None:
            on_cue(cue)
        if on_time is not None:
            on_time(frame[0])

    try:
        assert process.stdout is not None
        for raw in process.stdout:
            take(reader.feed(raw.decode("utf-8", errors="replace")))
        process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        token.forget(process)
        errors.join()
    token.check()
    take(reader.finish())
    last = builder.finish()
    if last is not None:
        on_cue(last)
    code = process.returncode
    if code != 0:
        detail = errors.first_line()
        raise RecognitionError(
            f"FFmpeg could not recognise the text ({detail})"
            if detail
            else f"FFmpeg failed with exit code {exit_code_text(code)}"
        )


class _ErrorOutput:
    """Keeps the start of FFmpeg's standard error, read in a thread."""

    _KEEP = 4096

    def __init__(self, stream: object) -> None:
        self._lines: list[str] = []
        self._kept = 0
        self._thread = threading.Thread(
            target=self._read, args=(stream,), daemon=True, name="tarkka-ocr-errors"
        )
        self._thread.start()

    def _read(self, stream: object) -> None:
        with contextlib.suppress(ValueError, OSError):  # closed when the run is killed
            for raw in iter(stream.readline, b""):  # type: ignore[attr-defined]
                line = raw.decode("utf-8", errors="replace").strip()
                if line and self._kept < self._KEEP:
                    self._lines.append(line)
                    self._kept += len(line)

    def join(self) -> None:
        self._thread.join(5)

    def first_line(self) -> str:
        """FFmpeg's or Tesseract's first error, leaving out the harmless ones."""
        for line in self._lines:
            if not any(harmless in line for harmless in _HARMLESS):
                return _LOG_CONTEXT.sub("", line)
        return ""
