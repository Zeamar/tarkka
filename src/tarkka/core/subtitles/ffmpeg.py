# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading subtitle text with FFmpeg.

Embedded text tracks are extracted in a single pass over the file: FFmpeg is
given one output per track, each written as SRT to its own pipe. Only the
subtitle streams are decoded; video and audio packets are read past but not
decoded, so extraction is limited by disk speed. Nothing is written to disk.

Timestamps are kept as they are in the file (``-copyts``). Playback engines
start their timeline at the file's start time, and FFmpeg's own idea of that
start differs from mpv's for some files, so the caller shifts the cues by
:attr:`tarkka.core.player.Player.start_time` instead.

Everything here blocks and is meant to run in a worker thread.
"""

from __future__ import annotations

import json
import os
import re
import selectors
import shutil
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tarkka.core.subtitles.model import Cue
from tarkka.core.subtitles.srt import FALLBACK_ENCODING, detect_encoding, parse_srt

#: Subtitle codecs (FFmpeg names) that are pictures rather than text.
IMAGE_CODECS: frozenset[str] = frozenset(
    {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "dvb_teletext", "arib_caption"}
)
#: Subtitle codecs that FFmpeg can decode to text.
TEXT_CODECS: frozenset[str] = frozenset(
    {
        "subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "microdvd", "subviewer",
        "subviewer1", "jacosub", "sami", "realtext", "mpl2", "pjs", "vplayer", "stl", "eia_608",
    }
)  # fmt: skip

_SRT_END_TIME = re.compile(rb"--> (\d+):(\d\d):(\d\d)[,.](\d{3})")
_READ_CHUNK = 65536
_PROBE_TIMEOUT_S = 60
_CONVERT_TIMEOUT_S = 60


class ExtractionError(Exception):
    """FFmpeg could not read the subtitles. The message is meant for the user."""


class Cancelled(Exception):
    """The work was cancelled, for example because another file was opened."""


class CancelToken:
    """Cancels a running extraction from another thread by killing FFmpeg."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._processes: set[subprocess.Popen[bytes]] = set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            processes = list(self._processes)
        for process in processes:
            if process.poll() is None:
                process.kill()

    def check(self) -> None:
        if self._event.is_set():
            raise Cancelled

    def popen(self, args: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        """Start a process that :meth:`cancel` will kill."""
        self.check()
        process = subprocess.Popen(args, **kwargs)  # type: ignore[call-overload]
        with self._lock:
            self._processes.add(process)
        if self._event.is_set():
            process.kill()
        return process

    def forget(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            self._processes.discard(process)


@dataclass(frozen=True)
class StreamInfo:
    """A subtitle stream of a media file, as reported by ffprobe."""

    index: int
    codec: str
    language: str = ""
    title: str = ""
    default: bool = False
    forced: bool = False

    @property
    def is_image(self) -> bool:
        return self.codec in IMAGE_CODECS

    @property
    def is_text(self) -> bool:
        return self.codec in TEXT_CODECS


@dataclass(frozen=True)
class ProbeResult:
    streams: list[StreamInfo]
    #: Duration of the file in seconds, 0.0 when unknown.
    duration: float


@dataclass(frozen=True)
class FfmpegTools:
    """Locations of the ``ffmpeg`` and ``ffprobe`` programs."""

    ffmpeg: str
    ffprobe: str

    @classmethod
    def find(cls) -> FfmpegTools | None:
        """Find both programs on ``PATH``; None if either is missing."""
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if ffmpeg is None or ffprobe is None:
            return None
        return cls(ffmpeg, ffprobe)

    # -- probing ---------------------------------------------------------------

    def probe(self, path: Path, token: CancelToken | None = None) -> ProbeResult:
        """List the subtitle streams of a media file."""
        token = token or CancelToken()
        args = [
            self.ffprobe, "-v", "error", "-of", "json",
            "-show_entries",
            "format=duration:stream=index,codec_name,codec_type"
            ":stream_tags=language,title:stream_disposition=default,forced",
            str(path),
        ]  # fmt: skip
        output, errors, code = self._run(args, token, _PROBE_TIMEOUT_S)
        if code != 0:
            raise ExtractionError(_first_line(errors) or f"ffprobe failed with exit code {code}")
        try:
            data = json.loads(output or b"{}")
        except json.JSONDecodeError as exc:
            raise ExtractionError(f"Unexpected output from ffprobe: {exc}") from exc
        return parse_probe_output(data)

    # -- extraction --------------------------------------------------------------

    def extract(
        self,
        path: Path,
        streams: list[StreamInfo],
        token: CancelToken | None = None,
        *,
        duration: float = 0.0,
        progress: Callable[[float], None] | None = None,
        single_pass: bool | None = None,
    ) -> dict[int, list[Cue]]:
        """Extract the text of the given streams. Returns cues per stream index.

        ``progress`` is called now and then with a fraction from 0 to 1 when
        ``duration`` is known. ``single_pass`` defaults to True where FFmpeg
        can be handed extra pipes (POSIX); otherwise each stream is extracted
        in its own pass, which reads the file once per stream.
        """
        token = token or CancelToken()
        if not streams:
            return {}
        if single_pass is None:
            single_pass = os.name == "posix"
        if single_pass:
            raw = self._extract_single_pass(path, streams, token, duration, progress)
        else:
            raw = {}
            for number, stream in enumerate(streams):
                part = _scaled(progress, number / len(streams), 1 / len(streams))
                output = self._extract_to_stdout(path, stream, token, duration, part)
                raw[stream.index] = output
        return {
            index: parse_srt(data.decode("utf-8", errors="replace")) for index, data in raw.items()
        }

    def convert_file(self, path: Path, token: CancelToken | None = None) -> list[Cue]:
        """Read an external subtitle file of any text format FFmpeg knows."""
        token = token or CancelToken()
        args = [self.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error"]
        try:
            head = path.read_bytes()[:1_000_000]
        except OSError as exc:
            raise ExtractionError(f"Cannot read {path.name}: {exc.strerror}") from exc
        if detect_encoding(head) == FALLBACK_ENCODING:
            args += ["-sub_charenc", FALLBACK_ENCODING.upper()]
        args += ["-i", str(path), "-map", "0:s:0", "-c:s", "srt", "-f", "srt", "pipe:1"]
        output, errors, code = self._run(args, token, _CONVERT_TIMEOUT_S)
        if code != 0:
            raise ExtractionError(_first_line(errors) or f"ffmpeg failed with exit code {code}")
        return parse_srt(output.decode("utf-8", errors="replace"))

    # -- internals ---------------------------------------------------------------

    def _base_args(self, path: Path) -> list[str]:
        return [
            self.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-copyts", "-i", str(path),
        ]  # fmt: skip

    @staticmethod
    def _output_args(stream: StreamInfo, target: str) -> list[str]:
        # -flush_packets makes FFmpeg write each cue at once, which drives progress.
        return [
            "-map", f"0:{stream.index}", "-c:s", "srt", "-flush_packets", "1",
            "-f", "srt", target,
        ]  # fmt: skip

    def _extract_single_pass(
        self,
        path: Path,
        streams: list[StreamInfo],
        token: CancelToken,
        duration: float,
        progress: Callable[[float], None] | None,
    ) -> dict[int, bytes]:
        pipes = [os.pipe() for _ in streams]
        args = self._base_args(path)
        for stream, (_read_fd, write_fd) in zip(streams, pipes, strict=True):
            args += self._output_args(stream, f"pipe:{write_fd}")
        try:
            process = token.popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                pass_fds=tuple(write_fd for _read_fd, write_fd in pipes),
            )
        except BaseException:
            for read_fd, write_fd in pipes:
                os.close(read_fd)
                os.close(write_fd)
            raise
        for _read_fd, write_fd in pipes:
            os.close(write_fd)
        assert process.stderr is not None
        sources = {
            read_fd: stream.index for stream, (read_fd, _w) in zip(streams, pipes, strict=True)
        }
        buffers = self._drain(process, sources, token, duration, progress)
        return {index: bytes(buffers[fd]) for fd, index in sources.items()}

    def _extract_to_stdout(
        self,
        path: Path,
        stream: StreamInfo,
        token: CancelToken,
        duration: float,
        progress: Callable[[float], None] | None,
    ) -> bytes:
        args = self._base_args(path) + self._output_args(stream, "pipe:1")
        process = token.popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        assert process.stdout is not None
        stdout_fd = process.stdout.fileno()
        buffers = self._drain(process, {stdout_fd: stream.index}, token, duration, progress)
        return bytes(buffers[stdout_fd])

    @staticmethod
    def _drain(
        process: subprocess.Popen[bytes],
        sources: dict[int, int],
        token: CancelToken,
        duration: float,
        progress: Callable[[float], None] | None,
    ) -> dict[int, bytearray]:
        """Read all output pipes and stderr until FFmpeg exits; raise on failure.

        ``sources`` maps the read ends to stream indices. Raw pipe ends are
        closed here; the process's own stdout is closed with the process.
        """
        assert process.stderr is not None
        stderr_fd = process.stderr.fileno()
        stdout_fd = process.stdout.fileno() if process.stdout is not None else -1
        owned = {fd for fd in sources if fd != stdout_fd}
        buffers: dict[int, bytearray] = {fd: bytearray() for fd in sources}
        errors = bytearray()
        latest = 0.0
        selector = selectors.DefaultSelector()
        try:
            for fd in (*sources, stderr_fd):
                selector.register(fd, selectors.EVENT_READ)
            while selector.get_map():
                for key, _events in selector.select():
                    data = os.read(key.fd, _READ_CHUNK)
                    if not data:
                        selector.unregister(key.fd)
                        if key.fd in owned:
                            owned.discard(key.fd)
                            os.close(key.fd)
                    elif key.fd == stderr_fd:
                        errors += data
                    else:
                        buffers[key.fd] += data
                        if progress is not None and duration > 0:
                            latest = _last_cue_end(data, latest)
                            progress(min(1.0, latest / duration))
        except BaseException:
            process.kill()
            raise
        finally:
            selector.close()
            for fd in owned:
                os.close(fd)
            code = process.wait()
            token.forget(process)
            if process.stdout is not None:
                process.stdout.close()
            process.stderr.close()
        token.check()
        if code != 0:
            message = _first_line(bytes(errors)) or f"ffmpeg failed with exit code {code}"
            raise ExtractionError(message)
        return buffers

    @staticmethod
    def _run(args: list[str], token: CancelToken, timeout: float) -> tuple[bytes, bytes, int]:
        process = token.popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        try:
            output, errors = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise ExtractionError("FFmpeg did not finish in time") from None
        finally:
            token.forget(process)
        token.check()
        return output, errors, process.returncode


def parse_probe_output(data: dict) -> ProbeResult:
    """Subtitle streams and duration from ffprobe's JSON output."""
    streams: list[StreamInfo] = []
    for entry in data.get("streams", []):
        if entry.get("codec_type") != "subtitle":
            continue
        tags = {str(k).lower(): str(v) for k, v in (entry.get("tags") or {}).items()}
        disposition = entry.get("disposition") or {}
        streams.append(
            StreamInfo(
                index=int(entry["index"]),
                codec=str(entry.get("codec_name") or "unknown"),
                language=_language(tags.get("language", "")),
                title=tags.get("title", ""),
                default=bool(disposition.get("default")),
                forced=bool(disposition.get("forced")),
            )
        )
    try:
        duration = float((data.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    return ProbeResult(streams, duration)


def _language(code: str) -> str:
    # "und" (undetermined) is what muxers write when nobody set a language.
    return "" if code.lower() in ("", "und") else code


def _last_cue_end(data: bytes, previous: float) -> float:
    """The latest cue end time found in a chunk of SRT output, at least ``previous``."""
    matches = _SRT_END_TIME.findall(data)
    if not matches:
        return previous
    hours, minutes, seconds, millis = (int(part) for part in matches[-1])
    return max(previous, hours * 3600 + minutes * 60 + seconds + millis / 1000)


def _scaled(
    progress: Callable[[float], None] | None, offset: float, scale: float
) -> Callable[[float], None] | None:
    if progress is None:
        return None
    return lambda fraction: progress(offset + fraction * scale)


def _first_line(errors: bytes) -> str:
    for line in errors.decode("utf-8", errors="replace").splitlines():
        if line.strip():
            return line.strip()
    return ""
