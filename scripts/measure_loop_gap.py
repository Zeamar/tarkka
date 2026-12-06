#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure the audio dropout where mpv's A–B loop jumps from B back to A.

Plays a loop through libmpv into a temporary PipeWire null sink (nothing is
heard), records the sink with ``parec`` and reports, per loop round, the
silence and the stretch of media that was played. The clip's audio is a
"time code": a level that rises steadily with the media time, so missing or
repeated audio shows as well as silence (ADR 0026).

Needs Linux with PipeWire (``pactl`` and ``parec``, as in ``pipewire-pulse``),
FFmpeg and python-mpv. The null sink is removed again at the end.

Usage:
    python scripts/measure_loop_gap.py                      # Tarkka's setting
    python scripts/measure_loop_gap.py --pipewire-buffer native
    python scripts/measure_loop_gap.py --audio-only
"""

from __future__ import annotations

import argparse
import array
import locale
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

RATE = 48000
SINK = "tarkka-loop-gap"
#: The clip's audio level is LEVEL_BASE + LEVEL_SLOPE * seconds (full scale 1).
LEVEL_BASE = 0.1
LEVEL_SLOPE = 0.08
CLIP_SECONDS = 8
#: Below this level (full scale 1) a sample counts as silence.
SILENCE = 0.02


def make_clip(directory: Path, audio_only: bool) -> Path:
    """A 25 fps test video (or no video) with the time-code audio."""
    audio = f"aevalsrc={LEVEL_BASE}+{LEVEL_SLOPE}*t:s={RATE}:d={CLIP_SECONDS}:c=stereo"
    path = directory / ("clip.flac" if audio_only else "clip.mkv")
    video = f"testsrc2=size=320x240:rate=25:d={CLIP_SECONDS}"
    inputs = ["-f", "lavfi", "-i", audio]
    codecs = ["-c:a", "flac", "-sample_fmt", "s16"]
    if not audio_only:
        inputs = ["-f", "lavfi", "-i", video, *inputs]
        codecs = ["-c:v", "mpeg4", "-q:v", "5", *codecs]
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs, *codecs, str(path)],
        check=True,
    )
    return path


def play_loop(path: Path, args: argparse.Namespace) -> None:
    import mpv

    locale.setlocale(locale.LC_NUMERIC, "C")
    options = {"vo": "null", "ao": args.ao, "audio_device": f"{args.ao}/{SINK}"}
    if args.ao == "pipewire":
        options["pipewire_buffer"] = args.pipewire_buffer
    player = mpv.MPV(keep_open="yes", idle="yes", **options)
    restarted = threading.Event()

    def on_event(event) -> None:
        if event.event_id.value == mpv.MpvEventID.PLAYBACK_RESTART:
            restarted.set()

    player.register_event_callback(on_event)
    try:
        player.loadfile(str(path))
        if not restarted.wait(10):
            sys.exit("The clip did not start playing.")
        player.pause = True
        player.command("seek", args.a, "absolute", "exact")
        time.sleep(0.5)
        player.ab_loop_a = args.a
        player.ab_loop_b = args.b
        player.pause = False
        time.sleep((args.b - args.a + 0.05) * (args.rounds + 1))
        player.pause = True
        time.sleep(0.2)
    finally:
        player.terminate()


def media_seconds(value: float, gain: float) -> float:
    return (value / gain - LEVEL_BASE) / LEVEL_SLOPE


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--pipewire-buffer",
        default="20",
        help="mpv's pipewire-buffer (ms or 'native'); Tarkka uses 20",
    )
    parser.add_argument("--ao", choices=("pipewire", "pulse"), default="pipewire")
    parser.add_argument("--audio-only", action="store_true", help="loop a file without video")
    parser.add_argument("--a", type=float, default=2.0, help="loop start (s), on a video frame")
    parser.add_argument("--b", type=float, default=2.6, help="loop end (s), on a video frame")
    parser.add_argument("--rounds", type=int, default=8)
    args = parser.parse_args()

    module = subprocess.run(
        ["pactl", "load-module", "module-null-sink", f"sink_name={SINK}",
         f"sink_properties=device.description={SINK}"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    try:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            clip = make_clip(folder, args.audio_only)
            recording = folder / "recording.raw"
            with recording.open("wb") as output:
                recorder = subprocess.Popen(
                    ["parec", "-d", f"{SINK}.monitor", f"--rate={RATE}", "--channels=2",
                     "--format=s16le", "--raw"],
                    stdout=output,
                )  # fmt: skip
                try:
                    time.sleep(0.3)
                    play_loop(clip, args)
                    time.sleep(0.3)
                finally:
                    recorder.terminate()
                    recorder.wait()
            report(recording, args)
    finally:
        subprocess.run(["pactl", "unload-module", module], check=False)


def report(recording: Path, args: argparse.Namespace) -> None:
    samples = array.array("h")
    samples.frombytes(recording.read_bytes())
    level = [s / 32768 for s in samples[0::2]]  # left channel
    # Split into stretches of continuous media: a stretch ends at silence or
    # where the level drops (the jump back to A).
    stretches: list[list[int]] = []  # [first index, last index]
    silences: list[int] = []  # silent samples before each stretch
    silent = 0
    for index, value in enumerate(level):
        if abs(value) < SILENCE:
            silent += 1
            continue
        if silent or not stretches or value < level[stretches[-1][1]] - 0.005:
            stretches.append([index, index])
            silences.append(silent)
        else:
            stretches[-1][1] = index
        silent = 0
    # The sink's gain from the longest stretch's slope.
    first, last = max(stretches, key=lambda s: s[1] - s[0])
    gain = (level[last] - level[first]) / ((last - first) / RATE) / LEVEL_SLOPE
    setting = "audio only" if args.audio_only else f"{args.ao}"
    if args.ao == "pipewire":
        setting += f", pipewire-buffer={args.pipewire_buffer}"
    print(f"Loop {args.a:.3f}–{args.b:.3f} s ({setting})")
    # A round: from one jump back to A to the next; silences inside it add up.
    gaps: list[float] = []
    played: list[float] = []
    round_silence = 0
    round_start: float | None = None
    round_end = 0.0
    for (begin, end), silence in zip(stretches, silences, strict=True):
        begin_media = media_seconds(level[begin], gain)
        if begin_media < args.a + 0.1:  # back at A: the previous round ended
            if round_start is not None:
                gaps.append((round_silence + silence) / RATE * 1000)
                played.append(round_end - round_start)
            round_start, round_silence = begin_media, 0
        else:
            round_silence += silence
        round_end = media_seconds(level[end], gain)
    if not gaps:
        sys.exit("No complete loop rounds were recorded.")
    print("  silence per jump (ms):", " ".join(f"{g:.1f}" for g in gaps))
    print("  media played per round (ms):", " ".join(f"{p * 1000:.0f}" for p in played))


if __name__ == "__main__":
    main()
