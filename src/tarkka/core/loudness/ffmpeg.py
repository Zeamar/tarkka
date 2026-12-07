# SPDX-License-Identifier: GPL-3.0-or-later
"""Measuring loudness with FFmpeg's ``astats`` filter (ADR 0029).

The audio stream is resampled to :data:`SAMPLE_RATE` and cut into blocks of
:data:`~tarkka.core.loudness.levels.BLOCK_SECONDS`; ``astats`` measures the
peak and RMS level of each block over all channels, and ``ametadata`` prints
them with the block's timestamp. Resampling makes every block the same
length whatever the stream's rate, which the container does not always
report correctly (HE-AAC decodes to twice its stated rate).

Timestamps are kept as they are in the file (``-copyts``) and shifted by the
player's start time, as for subtitles (ADR 0008). They are read as whole
samples (``pts`` in a time base of one sample), because ``pts_time`` is
printed with six significant digits: from 10 000 s on it only has tenths of
a second. Even so they jitter: in Ogg Vorbis, at every switch between
long and short blocks (which the encoder makes at sharp sounds), FFmpeg's
timestamps run about 10 ms ahead of the samples for a frame or two. The
frames follow each other without gaps, so each frame takes the block after
the previous one's, and its timestamp only moves it when it is a whole block
or more away from there: a real gap or overlap in the audio.

Everything here blocks and is meant to run in a worker thread.
"""

from __future__ import annotations

import re
import subprocess
import threading
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from tarkka.core.loudness.levels import BLOCKS_PER_SECOND, encode_db
from tarkka.core.subtitles.ffmpeg import CancelToken, ExtractionError, FfmpegTools

#: Every stream is resampled to this rate before measuring.
SAMPLE_RATE = 48000
#: Samples in a block, at :data:`SAMPLE_RATE`.
BLOCK_SAMPLES = SAMPLE_RATE // BLOCKS_PER_SECOND
#: Measured blocks are handed on in batches of this many (10 s of audio).
BATCH_BLOCKS = 500
_PEAK_KEY = b"lavfi.astats.Overall.Peak_level="
_RMS_KEY = b"lavfi.astats.Overall.RMS_level="
_PTS = b" pts:"
#: How much of the start of FFmpeg's error output is kept for the message.
_ERROR_HEAD = 4096
#: The "[mov,mp4,m4a @ 0x5a45…] " in front of FFmpeg's messages.
_LOG_CONTEXT = re.compile(r"^\[[^\]]*@\s*0x[0-9a-fA-F]+\]\s*")

#: Called with the first block's number and the blocks' peak and RMS bytes.
BlockSink = Callable[[int, bytes, bytes], None]


def filter_graph() -> str:
    """The ``-af`` filter graph that prints one block's levels per frame.

    Timestamps are in samples (``asettb``), so ``pts`` is exact.
    """
    return (
        f"aresample={SAMPLE_RATE},asetnsamples=n={BLOCK_SAMPLES}:p=0,"
        f"asettb=1/{SAMPLE_RATE},"
        "astats=metadata=1:reset=1:measure_perchannel=none"
        ":measure_overall=Peak_level+RMS_level,"
        "ametadata=mode=print:file=-"
    )


def command(tools: FfmpegTools, path: Path, stream_index: int) -> list[str]:
    """The FFmpeg command line that measures one audio stream of ``path``."""
    return [
        tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-copyts", "-i", str(path),
        "-map", f"0:{stream_index}", "-vn", "-sn", "-dn",
        "-af", filter_graph(), "-f", "null", "-",
    ]  # fmt: skip


def parse_levels(lines: Iterable[bytes]) -> Iterator[tuple[int, float, float]]:
    """(timestamp in samples, peak dB, RMS dB) for each frame in ``ametadata``'s output.

    A frame is reported once its RMS line has been read; frames without a
    timestamp are skipped.
    """
    pts: int | None = None
    peak: float | None = None
    for line in lines:
        if line.startswith(b"frame:"):
            pts = _pts(line)
            peak = None
        elif line.startswith(_PEAK_KEY):
            peak = _db(line[len(_PEAK_KEY) :])
        elif line.startswith(_RMS_KEY) and pts is not None and peak is not None:
            yield pts, peak, _db(line[len(_RMS_KEY) :])
            pts = peak = None


def measure(
    tools: FfmpegTools,
    path: Path,
    stream_index: int,
    on_blocks: BlockSink,
    *,
    start_time: float = 0.0,
    token: CancelToken | None = None,
) -> None:
    """Measure one audio stream, handing the blocks to ``on_blocks`` in batches.

    Block numbers count from ``start_time`` (the player's start time, in the
    file's own timestamps). Raises :class:`ExtractionError` if FFmpeg fails
    and :class:`~tarkka.core.subtitles.ffmpeg.Cancelled` if ``token`` is
    cancelled.
    """
    token = token or CancelToken()
    process = token.popen(
        command(tools, path, stream_index),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=tools.env,
    )
    errors = _ErrorHead(process.stderr)
    batch = _Batch(on_blocks)
    placer = _Placer(round(start_time * SAMPLE_RATE), batch)
    try:
        assert process.stdout is not None
        for pts, peak_db, rms_db in parse_levels(process.stdout):
            placer.add(pts, peak_db, rms_db)
        process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        token.forget(process)
        errors.join()
    token.check()
    batch.flush()
    if process.returncode != 0:
        detail = _LOG_CONTEXT.sub("", errors.first_line())
        raise ExtractionError(
            f"FFmpeg cannot read the audio ({detail})"
            if detail
            else f"FFmpeg failed with exit code {process.returncode}"
        )


class _Placer:
    """Gives each frame (one block of samples) its block number.

    A frame takes the block after the previous frame's. Its timestamp moves
    it only when it is a whole block or more from that block's start, which
    is a gap or an overlap in the audio; smaller differences are jitter in
    the timestamps. The first frame takes the block whose start is nearest.
    """

    def __init__(self, start_pts: int, batch: _Batch) -> None:
        self._start = start_pts
        self._batch = batch
        #: The block after the previous frame's; None before the first frame.
        self._next: int | None = None

    def add(self, pts: int, peak_db: float, rms_db: float) -> None:
        offset = pts - self._start
        block = self._next
        if block is None or abs(offset - block * BLOCK_SAMPLES) >= BLOCK_SAMPLES:
            block = (offset + BLOCK_SAMPLES // 2) // BLOCK_SAMPLES
        self._batch.add(block, peak_db, rms_db)
        self._next = block + 1


class _Batch:
    """Collects consecutive blocks and hands them on in batches.

    Frames that land in the block just added are combined with it (the
    louder of each level).
    """

    def __init__(self, sink: BlockSink) -> None:
        self._sink = sink
        self._first = 0
        self._peak = bytearray()
        self._rms = bytearray()
        #: The last block added, also after a flush.
        self._last: int | None = None

    def add(self, block: int, peak_db: float, rms_db: float) -> None:
        peak, rms = encode_db(peak_db), encode_db(rms_db)
        if block == self._last and self._peak:
            self._peak[-1] = max(self._peak[-1], peak)
            self._rms[-1] = max(self._rms[-1], rms)
            return
        if self._peak and block != self._first + len(self._peak):
            self.flush()  # a gap or an overlap in the timestamps
        if not self._peak:
            self._first = block
        self._peak.append(peak)
        self._rms.append(rms)
        self._last = block
        if len(self._peak) >= BATCH_BLOCKS:
            self.flush()

    def flush(self) -> None:
        if self._peak:
            self._sink(self._first, bytes(self._peak), bytes(self._rms))
            self._first += len(self._peak)
            self._peak.clear()
            self._rms.clear()


class _ErrorHead:
    """Reads FFmpeg's error output in a thread, so a long one cannot block FFmpeg.

    Only the start is kept: the first error says what went wrong.
    """

    def __init__(self, stream: object) -> None:
        self._data = b""
        self._thread = threading.Thread(
            target=self._read, args=(stream,), daemon=True, name="tarkka-loudness-errors"
        )
        self._thread.start()

    def _read(self, stream: object) -> None:
        for chunk in iter(lambda: stream.read(_ERROR_HEAD), b""):  # type: ignore[attr-defined]
            if len(self._data) < _ERROR_HEAD:
                self._data += chunk[: _ERROR_HEAD - len(self._data)]

    def join(self) -> None:
        self._thread.join(5)

    def first_line(self) -> str:
        for line in self._data.decode("utf-8", errors="replace").splitlines():
            if line.strip():
                return line.strip()
        return ""


def _pts(line: bytes) -> int | None:
    at = line.find(_PTS)
    if at < 0:
        return None
    try:
        return int(line[at + len(_PTS) :].split()[0])
    except (IndexError, ValueError):  # NOPTS
        return None


def _db(value: bytes) -> float:
    try:
        return float(value.strip())
    except ValueError:
        return float("nan")
