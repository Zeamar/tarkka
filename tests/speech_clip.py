# SPDX-License-Identifier: GPL-3.0-or-later
"""The speech recognition test's clip: silence, then a synthesised English sentence.

FFmpeg makes it with libflite, which Ubuntu's FFmpeg has and the bundled
one has not. The release workflow therefore makes the clip on Linux for the
Windows job, which names it with ``TARKKA_TEST_SPEECH_CLIP``::

    python3 -m tests.speech_clip build/speech-clip/speech.mka [ffmpeg]

Only the standard library is used, so that this runs without Tarkka's
dependencies.
"""

from __future__ import annotations

import subprocess
import sys

SENTENCE = "The quick brown fox jumps over the lazy dog."
#: Seconds of silence before the sentence and after it.
SILENCE_BEFORE_S = 3
SILENCE_AFTER_S = 2


def ffmpeg_arguments(path: str) -> list[str]:
    """FFmpeg's arguments that write the clip to ``path``: FLAC, mono, 16 kHz."""
    return [
        "-f", "lavfi", "-i", f"flite=text='{SENTENCE}':voice=slt",
        "-af", f"adelay={SILENCE_BEFORE_S * 1000}:all=1,apad=pad_dur={SILENCE_AFTER_S}",
        "-c:a", "flac", path,
    ]  # fmt: skip


def main(argv: list[str]) -> None:
    if len(argv) not in (2, 3):
        sys.exit(f"usage: python3 -m tests.speech_clip OUTPUT [FFMPEG]\n{__doc__}")
    ffmpeg = argv[2] if len(argv) == 3 else "ffmpeg"
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *ffmpeg_arguments(argv[1])]
    subprocess.run(command, check=True)


if __name__ == "__main__":
    main(sys.argv)
