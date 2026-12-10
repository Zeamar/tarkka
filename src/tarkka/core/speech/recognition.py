# SPDX-License-Identifier: GPL-3.0-or-later
"""Recognising speech with FFmpeg's ``whisper`` filter (ADR 0034).

FFmpeg decodes one audio stream and the filter hands it to whisper.cpp,
with Silero voice activity detection so that audio without speech is
skipped (the bundled FFmpeg's patch). The Thorough model decodes with
beam search, another patch of the bundled FFmpeg (ADR 0036). The filter
writes each recognised line to standard output as one line of JSON as soon
as it is ready::

    {"start":2285,"end":6285,"text":"We have main engines start.","language":"en"}

with the times in milliseconds. It does not escape the text, so a line that
is not valid JSON is read by its layout instead. Progress comes from
FFmpeg's ``-progress`` report on standard error.

Timestamps are the file's own (``-copyts``) and are shifted by the player's
start time by the caller, as for subtitles (ADR 0008).

FFmpeg runs at a low priority with two logical processors left free, so
that the video keeps playing. ggml looks for its CPU backends in the
program's folder and in the current folder, so FFmpeg is started in its own
folder, and the variable that names another backend is removed.

Everything here blocks and is meant to run in a worker thread.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tarkka.core import bundle
from tarkka.core.subtitles.ffmpeg import CancelToken, FfmpegTools

log = logging.getLogger(__name__)

_PROBE_TIMEOUT_S = 30
#: The layout of the filter's JSON lines, for text it did not escape.
_JSON_LINE = re.compile(
    r'^\{"start":(-?\d+),"end":(-?\d+),"text":"(.*)","language":"([^"]*)"\}\s*$', re.DOTALL
)
#: Lines of FFmpeg's ``-progress`` report: ``key=value``.
_PROGRESS = re.compile(r"^[a-z_0-9]+=\S*$")
_NUMBER = re.compile(r"^-?\d+$")
#: ggml reports the backend it loaded on standard error whatever FFmpeg's log level.
_GGML_NOTICE = ("load_backend:",)
#: The "[Parsed_whisper_0 @ 0x5a45…] " in front of FFmpeg's messages.
_LOG_CONTEXT = re.compile(r"^\[[^\]]*@\s*0x[0-9a-fA-F]+\]\s*")
#: Language of the first lines, kept for the rest ("lock" in the filter).
DETECT = "lock"


class RecognitionError(Exception):
    """FFmpeg could not recognise the speech. The message is meant for the user."""


@dataclass(frozen=True)
class Line:
    """A recognised line: times in the file's own timestamps (seconds), text, language."""

    start: float
    end: float
    text: str
    language: str


def _whisper_help(tools: FfmpegTools) -> bytes:
    """FFmpeg's description of the ``whisper`` filter and its options ("" if it fails)."""
    try:
        result = subprocess.run(
            [tools.ffmpeg, "-hide_banner", "-h", "filter=whisper"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=_PROBE_TIMEOUT_S,
            env=tools.env, creationflags=bundle.NO_WINDOW, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return b""
    return result.stdout


def has_whisper(tools: FfmpegTools) -> bool:
    """Whether the FFmpeg has the ``whisper`` filter (the release packages' FFmpeg has)."""
    return b"Filter whisper" in _whisper_help(tools)


def has_beam_search(tools: FfmpegTools) -> bool:
    """Whether the ``whisper`` filter has the bundled FFmpeg's ``beam_size`` option."""
    return re.search(rb"^\s*beam_size\b", _whisper_help(tools), re.MULTILINE) is not None


def recognition_threads() -> int:
    """Threads for whisper.cpp: all logical processors but two."""
    return max(1, (os.cpu_count() or 1) - 2)


def escape_filter_value(value: str) -> str:
    """Escape an option value for a filter graph given with ``-af``.

    Two levels, as FFmpeg reads them: the filter's option string (``\\``,
    ``'`` and ``:``), then the filter graph (also ``[``, ``]``, ``,`` and ``;``).
    """
    value = re.sub(r"([\\':])", r"\\\1", value)
    return re.sub(r"([\\'\[\],;])", r"\\\1", value)


def filter_graph(model: Path, vad_model: Path, language: str, beam_size: int = 1) -> str:
    """The ``-af`` graph: whisper with voice activity detection, JSON to standard output.

    ``language`` is a Whisper language code, or "" to detect it from the
    first lines and keep it. A ``beam_size`` above 1 decodes with beam search
    (the bundled FFmpeg's patch). Paths are given with forward slashes, which
    Windows accepts too, so only their colons need escaping.
    """
    options = {
        "model": Path(os.path.abspath(model)).as_posix(),
        "language": language or DETECT,
        # Speech is collected into pieces of up to five sixths of the queue
        # (the patch); every whisper.cpp call encodes 30 s anyway.
        "queue": "30",
        "use_gpu": "false",
        "vad_model": Path(os.path.abspath(vad_model)).as_posix(),
        "destination": "pipe:1",
        "format": "json",
    }
    if beam_size > 1:
        options["beam_size"] = str(beam_size)
    return "whisper=" + ":".join(f"{key}={escape_filter_value(v)}" for key, v in options.items())


def command(
    tools: FfmpegTools,
    path: Path,
    stream_index: int,
    *,
    model: Path,
    vad_model: Path,
    language: str,
    threads: int,
    beam_size: int = 1,
) -> list[str]:
    """The FFmpeg command line that recognises the speech of one audio stream of ``path``."""
    return [
        # Paths are absolute: FFmpeg runs in its own folder.
        os.path.abspath(tools.ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats",
        "-progress", "pipe:2", "-filter_threads", str(threads),
        "-copyts", "-i", os.path.abspath(path),
        "-map", f"0:{stream_index}", "-vn", "-sn", "-dn",
        "-af", filter_graph(model, vad_model, language, beam_size), "-f", "null", "-",
    ]  # fmt: skip


def parse_line(raw: bytes) -> Line | None:
    """A line of the filter's output, or None for anything else."""
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        line = Line(
            int(data["start"]) / 1000, int(data["end"]) / 1000,
            str(data["text"]), str(data.get("language", "")),
        )  # fmt: skip
    except (ValueError, KeyError, TypeError):
        match = _JSON_LINE.match(text)
        if match is None:
            return None
        start, end, words, language = match.groups()
        line = Line(int(start) / 1000, int(end) / 1000, words, language)
    words = line.text.strip()
    if not words:
        return None
    language = "" if line.language == "unknown" else line.language
    return Line(line.start, max(line.start, line.end), words, language)


def recognise(
    tools: FfmpegTools,
    path: Path,
    stream_index: int,
    on_line: Callable[[Line], None],
    *,
    model: Path,
    vad_model: Path,
    language: str = "",
    beam_size: int = 1,
    start_time: float = 0.0,
    duration: float = 0.0,
    on_progress: Callable[[float], None] | None = None,
    threads: int | None = None,
    token: CancelToken | None = None,
) -> None:
    """Recognise the speech of one audio stream, handing each line to ``on_line``.

    ``beam_size`` above 1 decodes with beam search if the FFmpeg can, and
    greedily otherwise. ``on_progress`` gets the fraction done (0 to 1) when
    ``duration`` is known; ``start_time`` is the player's start time in the
    file's own timestamps. Raises :class:`RecognitionError` if FFmpeg fails
    and :class:`~tarkka.core.subtitles.ffmpeg.Cancelled` if ``token`` is
    cancelled.
    """
    token = token or CancelToken()
    if beam_size > 1 and not has_beam_search(tools):
        log.warning("This FFmpeg's whisper filter has no beam search; decoding greedily")
        beam_size = 1
    args = command(
        tools, path, stream_index, model=model, vad_model=vad_model, language=language,
        threads=threads or recognition_threads(), beam_size=beam_size,
    )  # fmt: skip
    env = dict(tools.env if tools.env is not None else os.environ)
    env.pop("GGML_BACKEND_PATH", None)
    process = token.popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(Path(tools.ffmpeg).resolve().parent),
        creationflags=bundle.NO_WINDOW | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    _lower_priority(process.pid)
    report = None
    if on_progress is not None and duration > 0:
        report = lambda seconds: on_progress(min(1.0, max(0.0, (seconds - start_time) / duration)))  # noqa: E731
    errors = _ErrorOutput(process.stderr, report)
    try:
        assert process.stdout is not None
        for raw in process.stdout:
            line = parse_line(raw)
            if line is not None:
                on_line(line)
        process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        token.forget(process)
        errors.join()
    token.check()
    if process.returncode != 0:
        detail = errors.first_line()
        raise RecognitionError(
            f"FFmpeg could not recognise the speech ({detail})"
            if detail
            else f"FFmpeg failed with exit code {process.returncode}"
        )


def _lower_priority(pid: int) -> None:
    """Give FFmpeg a lower priority (POSIX; Windows gets it when the process is created).

    FFmpeg starts its threads later, and they inherit the priority.
    """
    if hasattr(os, "setpriority"):
        with contextlib.suppress(OSError):
            os.setpriority(os.PRIO_PROCESS, pid, 10)


class _ErrorOutput:
    """Reads FFmpeg's standard error in a thread: progress reports and the first error."""

    _KEEP = 4096

    def __init__(self, stream: object, progress: Callable[[float], None] | None) -> None:
        self._progress = progress
        self._errors: list[str] = []
        self._kept = 0
        self._thread = threading.Thread(
            target=self._read, args=(stream,), daemon=True, name="tarkka-speech-errors"
        )
        self._thread.start()

    def _read(self, stream: object) -> None:
        for raw in iter(stream.readline, b""):  # type: ignore[attr-defined]
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if _PROGRESS.match(line):
                key, _, value = line.partition("=")
                # "N/A" before the first frame
                if key == "out_time_us" and self._progress is not None and _NUMBER.match(value):
                    self._progress(int(value) / 1_000_000)
            elif not line.startswith(_GGML_NOTICE) and self._kept < self._KEEP:
                self._errors.append(line)
                self._kept += len(line)

    def join(self) -> None:
        self._thread.join(5)

    def first_line(self) -> str:
        return _LOG_CONTEXT.sub("", self._errors[0]) if self._errors else ""
