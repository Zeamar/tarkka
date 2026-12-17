# SPDX-License-Identifier: GPL-3.0-or-later
"""Recognising speech with FFmpeg's ``whisper`` filter (ADR 0034).

FFmpeg decodes one audio stream and the filter hands it to whisper.cpp,
with Silero voice activity detection so that audio without speech is
skipped (the bundled FFmpeg's patch). The Thorough model decodes with
beam search, another patch of the bundled FFmpeg (ADR 0036). The filter
writes each recognised line to standard output as one line of JSON as soon
as it is ready::

    {"start":2285,"end":6285,"text":"We have main engines start.","language":"en"}

with the times in milliseconds. Asked to translate, Whisper writes the
lines in English, and ``language`` is still the spoken language. The
filter does not escape the text, so a line that is not valid JSON is read
by its layout instead. Progress comes from FFmpeg's ``-progress`` report
on standard error, smoothed by :class:`ProgressEstimate`.

Timestamps are the file's own (``-copyts``) and are shifted by the player's
start time by the caller, as for subtitles (ADR 0008).

FFmpeg runs at a low priority with two logical processors left free, so
that the video keeps playing. ggml looks for its CPU backends in the
program's folder and in the current folder, so FFmpeg is started in its own
folder.

On a graphics card (ADR 0037), ggml's Vulkan backend comes from a folder
next to FFmpeg where ggml does not look by itself, named in
``GGML_BACKEND_PATH`` relative to FFmpeg's folder (an absolute path in a
folder named outside the ANSI code page would not reach ggml intact on
Windows); on the processor that variable is removed, so that no Vulkan
driver is touched. whisper.cpp falls back to the processor
without a word when it cannot use the card, so the run checks ggml's
start-up lines, and any failure on the card raises :class:`GpuFailed` for
the caller to run again on the processor. :func:`find_gpu_devices` lists
the cards from the same lines, written by an FFmpeg run without a model.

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
import time
from collections.abc import Callable, Iterable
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
#: ggml reports the backends it loads, and the Vulkan backend its devices, on
#: standard error whatever FFmpeg's log level.
_GGML_NOTICE = ("load_backend:", "ggml_vulkan:")
#: The "[Parsed_whisper_0 @ 0x5a45…] " in front of FFmpeg's messages.
_LOG_CONTEXT = re.compile(r"^\[[^\]]*@\s*0x[0-9a-fA-F]+\]\s*")
#: Language of the first lines, kept for the rest ("lock" in the filter).
DETECT = "lock"
#: The filter's queue in seconds. The bundled filter collects speech into
#: pieces of up to five sixths of it (the patch); every whisper.cpp call
#: encodes 30 s anyway.
QUEUE_S = 30
#: The longest piece of speech the filter hands to whisper.cpp at once.
PIECE_S = QUEUE_S * 5 / 6
#: The pace assumed until the first piece is recognised, in seconds of
#: audio per second: slow, so that a slow processor does not fall behind it.
_FIRST_PACE = 0.25
#: The estimate stays below this until FFmpeg reports the end.
_BEFORE_END = 0.99

#: The folder next to FFmpeg with ggml's Vulkan backend, where ggml does not
#: look for backends by itself (ADR 0037).
VULKAN_FOLDER = "ggml-vulkan"
VULKAN_LIBRARY = "ggml-vulkan.dll" if os.name == "nt" else "libggml-vulkan.so"
#: The backend as FFmpeg is told of it: relative to FFmpeg's folder, which is
#: its current folder, so that the path is plain ASCII wherever Tarkka lies.
#: Windows' LoadLibraryW looks for a relative path in the program's folder
#: first.
_VULKAN_PATH = os.path.join(VULKAN_FOLDER, VULKAN_LIBRARY)
#: How long looking for graphics cards may take before it counts as none.
_DEVICE_SEARCH_TIMEOUT_S = 15
#: ggml's line for each Vulkan device it can use:
#: ``ggml_vulkan: 0 = NVIDIA GeForce RTX 5060 Ti (NVIDIA) | uma: 0 | fp16: 1 | ...``
#: (the driver's name in brackets; ``uma: 1`` for an integrated GPU).
_DEVICE_LINE = re.compile(r"^ggml_vulkan: (\d+) = (.*) \(([^()]*)\) \| uma: (\d)\b")
_VULKAN_LOADED = "load_backend: loaded Vulkan backend"
#: whisper.cpp's error when it cannot set up the card; it then goes on with the processor.
_GPU_INIT_FAILED = re.compile(r"whisper_backend_init_gpu: failed to initialize")


class RecognitionError(Exception):
    """FFmpeg could not recognise the speech. The message is meant for the user."""


class GpuFailed(RecognitionError):
    """Recognition on the graphics card failed or did not use the card (ADR 0037).

    The caller runs it again on the processor; the message, meant for the
    user, says what went wrong.
    """


@dataclass(frozen=True)
class GpuDevice:
    """A graphics card that ggml's Vulkan backend can use (ADR 0037)."""

    #: ggml's number of the card, which whisper.cpp's ``gpu_device`` counts.
    index: int
    name: str
    #: An integrated GPU, which shares the processor's memory and may be slower than it.
    integrated: bool = False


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


def vulkan_backend(tools: FfmpegTools) -> Path | None:
    """ggml's Vulkan backend next to the FFmpeg, if it has one (the release packages' has)."""
    path = Path(tools.ffmpeg).resolve().parent / VULKAN_FOLDER / VULKAN_LIBRARY
    return path if path.is_file() else None


def parse_devices(lines: Iterable[str]) -> list[GpuDevice]:
    """The graphics cards in ggml's start-up lines, in ggml's order."""
    devices = []
    for line in lines:
        match = _DEVICE_LINE.match(line.strip())
        if match is not None:
            index, name, _driver, uma = match.groups()
            devices.append(GpuDevice(int(index), name.strip(), integrated=uma != "0"))
    return devices


def find_gpu_devices(tools: FfmpegTools) -> list[GpuDevice]:
    """The graphics cards that ggml's Vulkan backend can use, dedicated ones first.

    FFmpeg runs with the backend and without a model: ggml lists the cards
    as it loads the backend, and the filter then stops for the missing
    model. Empty without the backend, a Vulkan driver or a card; a crash
    or a hang of that run also counts as none.
    """
    if vulkan_backend(tools) is None:
        return []
    args = [
        os.path.abspath(tools.ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "anullsrc=d=0.1", "-af", "whisper", "-f", "null", "-",
    ]  # fmt: skip
    try:
        result = subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=True, timeout=_DEVICE_SEARCH_TIMEOUT_S,
            env=_environment(tools, vulkan=True), cwd=str(Path(tools.ffmpeg).resolve().parent),
            creationflags=bundle.NO_WINDOW, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Could not look for graphics cards: %s", exc)
        return []
    output = result.stderr.decode("utf-8", errors="replace").splitlines()
    devices = parse_devices(output)
    if not devices:
        notices = [line for line in output if line.startswith(_GGML_NOTICE)]
        log.info("No graphics card for speech recognition: %s", " / ".join(notices) or "-")
    return sorted(devices, key=lambda device: (device.integrated, device.index))


def _environment(tools: FfmpegTools, *, vulkan: bool) -> dict[str, str]:
    """FFmpeg's environment, which names ggml's Vulkan backend only with ``vulkan``.

    FFmpeg must run in its own folder, where the path leads from.
    """
    env = dict(tools.env if tools.env is not None else os.environ)
    env.pop("GGML_BACKEND_PATH", None)
    if vulkan:
        env["GGML_BACKEND_PATH"] = _VULKAN_PATH
    return env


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


def filter_graph(
    model: Path,
    vad_model: Path,
    language: str,
    beam_size: int = 1,
    gpu: GpuDevice | None = None,
    *,
    translate: bool = False,
) -> str:
    """The ``-af`` graph: whisper with voice activity detection, JSON to standard output.

    ``language`` is a Whisper language code, or "" to detect it from the
    first lines and keep it. A ``beam_size`` above 1 decodes with beam search
    (the bundled FFmpeg's patch). ``gpu`` is the graphics card to use, or
    None for the processor. With ``translate``, Whisper writes the lines in
    English whatever the spoken language; the model must be one that can
    translate (:attr:`~tarkka.core.speech.models.SpeechModel.translates`).
    Paths are given with forward slashes, which Windows accepts too, so only
    their colons need escaping.
    """
    options = {
        "model": Path(os.path.abspath(model)).as_posix(),
        "language": language or DETECT,
    }
    if translate:
        options["translate"] = "1"
    options |= {
        "queue": str(QUEUE_S),
        "use_gpu": "false" if gpu is None else "true",
        "vad_model": Path(os.path.abspath(vad_model)).as_posix(),
        "destination": "pipe:1",
        "format": "json",
    }
    if gpu is not None:
        options["gpu_device"] = str(gpu.index)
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
    gpu: GpuDevice | None = None,
    translate: bool = False,
) -> list[str]:
    """The FFmpeg command line that recognises the speech of one audio stream of ``path``."""
    return [
        # Paths are absolute: FFmpeg runs in its own folder.
        os.path.abspath(tools.ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats",
        "-progress", "pipe:2", "-filter_threads", str(threads),
        "-copyts", "-i", os.path.abspath(path),
        "-map", f"0:{stream_index}", "-vn", "-sn", "-dn",
        "-af", filter_graph(model, vad_model, language, beam_size, gpu, translate=translate),
        "-f", "null", "-",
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


class ProgressEstimate:
    """The fraction of the audio done, estimated from FFmpeg's progress reports.

    FFmpeg reports how much audio it has passed on about twice a second.
    That time stands still while whisper.cpp recognises a piece of speech
    (up to :data:`PIECE_S`) and then jumps past the piece, so on a short
    recording it moves in a few big steps, and the last piece is recognised
    after the last step. Between steps the estimate goes on at the pace of
    the run so far, at most one piece beyond the reported time and below
    100 % until FFmpeg reports the end. It never goes back.

    The time counts from FFmpeg's first report. Even with ``-copyts``,
    FFmpeg reports it from the first timestamp it passes on rather than in
    the file's timestamps (and in those until they pass zero, for a file
    that starts below it). Subtracting the file's start time instead kept a
    broadcast recording, whose timestamps start hours in, at 0 %.
    """

    def __init__(self, duration: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._duration = duration
        self._clock = clock
        self._started = self._moved = clock()
        self._origin: float | None = None
        self._position = 0.0
        self._pace = _FIRST_PACE
        self._fraction = 0.0

    def update(self, time_passed_on: float | None) -> float:
        """The fraction done when FFmpeg reports the time it has passed on, or None at the end."""
        if time_passed_on is None:
            self._fraction = 1.0
            return self._fraction
        if self._origin is None:
            self._origin = time_passed_on
        position = time_passed_on - self._origin
        now = self._clock()
        if position > self._position:
            self._position, self._moved = position, now
            self._pace = position / max(now - self._started, 1e-3)
        ahead = min(self._pace * (now - self._moved), PIECE_S)
        estimate = min(_BEFORE_END, (self._position + ahead) / self._duration)
        self._fraction = max(self._fraction, estimate)
        return self._fraction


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
    duration: float = 0.0,
    on_progress: Callable[[float], None] | None = None,
    threads: int | None = None,
    gpu: GpuDevice | None = None,
    translate: bool = False,
    token: CancelToken | None = None,
) -> None:
    """Recognise the speech of one audio stream, handing each line to ``on_line``.

    The lines' times are the file's own timestamps (``-copyts``).
    ``beam_size`` above 1 decodes with beam search if the FFmpeg can, and
    greedily otherwise. With ``translate``, the lines are in English.
    ``on_progress`` gets the fraction done (0 to 1) when ``duration`` is
    known. ``gpu`` is the graphics card to recognise on, or None for the
    processor. Raises :class:`RecognitionError` if FFmpeg fails,
    :class:`GpuFailed` if anything goes wrong on the card (FFmpeg is then
    stopped as soon as that shows), and
    :class:`~tarkka.core.subtitles.ffmpeg.Cancelled` if ``token`` is
    cancelled.
    """
    token = token or CancelToken()
    if gpu is not None and vulkan_backend(tools) is None:
        raise GpuFailed("this FFmpeg has no Vulkan backend")
    if beam_size > 1 and not has_beam_search(tools):
        log.warning("This FFmpeg's whisper filter has no beam search; decoding greedily")
        beam_size = 1
    args = command(
        tools, path, stream_index, model=model, vad_model=vad_model, language=language,
        threads=threads or recognition_threads(), beam_size=beam_size, gpu=gpu,
        translate=translate,
    )  # fmt: skip
    process = token.popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_environment(tools, vulkan=gpu is not None),
        cwd=str(Path(tools.ffmpeg).resolve().parent),
        creationflags=bundle.NO_WINDOW | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    lower_priority(process.pid)
    report = None
    if on_progress is not None and duration > 0:
        estimate = ProgressEstimate(duration)
        report = lambda seconds: on_progress(estimate.update(seconds))  # noqa: E731
    gpu_problems: list[str] = []

    def check_gpu(output: _ErrorOutput) -> None:
        # FFmpeg passes audio on only once the filter is set up, after
        # ggml's start-up lines: a card that is not in use shows now.
        assert gpu is not None
        problem = _gpu_problem(output, gpu)
        if problem is not None:
            gpu_problems.append(problem)
            with contextlib.suppress(OSError):
                process.kill()

    errors = _ErrorOutput(process.stderr, report, check_gpu if gpu is not None else None)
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
    code = process.returncode
    if code != 0:
        # Which of ggml's processor variants ran tells a crash on one kind of
        # processor from one in the file or the model.
        log.warning(
            "FFmpeg ended with exit code %s; ggml: %s",
            exit_code_text(code), " / ".join(errors.notices) or "-",
        )  # fmt: skip
    if gpu is not None:
        problem = gpu_problems[0] if gpu_problems else _gpu_problem(errors, gpu)
        if problem is None and code != 0:
            detail = errors.first_line()
            problem = (
                f"FFmpeg failed: {detail}"
                if detail
                else f"FFmpeg failed with exit code {exit_code_text(code)}"
            )
        if problem is not None:
            raise GpuFailed(problem)
    if code != 0:
        detail = errors.first_line()
        raise RecognitionError(
            f"FFmpeg could not recognise the speech ({detail})"
            if detail
            else f"FFmpeg failed with exit code {exit_code_text(code)}"
        )


def exit_code_text(code: int) -> str:
    """An exit code as Windows documents a crash's (``0xC0000374``), others in decimal."""
    return f"0x{code:08X}" if code >= 0x80000000 else str(code)


def _gpu_problem(output: _ErrorOutput, gpu: GpuDevice) -> str | None:
    """Why the run does not use ``gpu``, from ggml's start-up lines; None if it does.

    whisper.cpp goes on with the processor without a word when the backend
    or the card is missing, and reports only that the card failed to start.
    """
    notices = output.notices
    if not any(line.startswith(_VULKAN_LOADED) for line in notices):
        # "failed to load <path>: <reason>", "backend <path> is not supported …"
        failure = next(
            (line for line in notices if line.startswith("load_backend: ")
             and not line.startswith("load_backend: loaded ")),
            "",
        )  # fmt: skip
        detail = failure.removeprefix("load_backend: ")
        return "Vulkan could not be loaded" + (f" ({detail})" if detail else "")
    found = next((d for d in parse_devices(notices) if d.index == gpu.index), None)
    if found is None or found.name != gpu.name:
        return f"{gpu.name} was not found"
    if output.gpu_error:
        return f"{gpu.name} could not be used ({output.gpu_error})"
    return None


def lower_priority(pid: int) -> None:
    """Give FFmpeg a lower priority (POSIX; Windows gets it when the process is created).

    FFmpeg starts its threads later, and they inherit the priority.
    """
    if hasattr(os, "setpriority"):
        with contextlib.suppress(OSError):
            os.setpriority(os.PRIO_PROCESS, pid, 10)


class _ErrorOutput:
    """Reads FFmpeg's standard error in a thread: progress reports, ggml's lines, errors.

    ``progress`` gets the time FFmpeg has passed on (in the file's
    timestamps), and None when FFmpeg reports the end. ``started`` is
    called once, before the first time passed on, when FFmpeg has set up the
    filter and ggml has written its start-up lines (:attr:`notices`).
    """

    _KEEP = 4096
    _KEEP_NOTICES = 64

    def __init__(
        self,
        stream: object,
        progress: Callable[[float | None], None] | None,
        started: Callable[[_ErrorOutput], None] | None = None,
    ) -> None:
        self._progress = progress
        self._started = started
        self._errors: list[str] = []
        self._kept = 0
        #: ggml's lines: the backends it loaded or failed to load, the Vulkan devices.
        self.notices: list[str] = []
        #: whisper.cpp's error when it could not set up the graphics card.
        self.gpu_error = ""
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
                if key == "out_time_us" and _NUMBER.match(value):
                    if self._started is not None:
                        started, self._started = self._started, None
                        started(self)
                    if self._progress is not None:
                        self._progress(int(value) / 1_000_000)
                elif key == "progress" and value == "end" and self._progress is not None:
                    self._progress(None)
            elif line.startswith(_GGML_NOTICE):
                if len(self.notices) < self._KEEP_NOTICES:
                    self.notices.append(line)
            else:
                if not self.gpu_error and _GPU_INIT_FAILED.search(line):
                    self.gpu_error = _LOG_CONTEXT.sub("", line)
                if self._kept < self._KEEP:
                    self._errors.append(line)
                    self._kept += len(line)

    def join(self) -> None:
        self._thread.join(5)

    def first_line(self) -> str:
        return _LOG_CONTEXT.sub("", self._errors[0]) if self._errors else ""
