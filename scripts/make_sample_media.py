#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate sample videos for trying Tarkka by hand.

All material is synthetic (FFmpeg test patterns and text written for this
project), so it can be shared freely. Output goes to ``samples/`` by default,
which is ignored by Git.

Files created:

- ``subtitled.mkv``: 3 minutes, embedded English and Finnish subtitle tracks.
- ``external.mp4`` with ``external.en.srt`` and ``external.fi.srt`` next to it,
  for testing subtitle files that are picked up automatically.
- ``dark-detail.mkv``: a dark 1080p frame with a small moving detail in one
  corner, for testing zoom and brightness/gamma adjustments.
- ``surround.mkv``: 30 seconds with a 5.1 AC-3 audio track. Each channel
  plays a steady tone at its own level, 6 dB quieter than the one before
  (see ``SURROUND_CHANNELS``), so the audio level meter shows a staircase in
  channel order and the media information shows a 5.1 track.
- ``dvd-subtitles.mkv``: 3 minutes of DVD-sized video with image-based DVD
  subtitle tracks in English and Finnish, as in DVD rips: the lines of
  ``subtitled.mkv`` drawn as pictures by ``tests/vobsub.py``, since FFmpeg
  cannot turn text into bitmap subtitles.
- ``dvb-subtitles.ts``: the same Finnish pictures as DVB subtitles of SD size
  over 1280x720 video, with a timeline that starts at 10 minutes, as in TV
  recordings.

Usage: python scripts/make_sample_media.py [output-directory]
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

DURATION = 180
CUE_LENGTH = 4.0
CUE_INTERVAL = 6.0

SURROUND_DURATION = 30
#: The 5.1 channels in FFmpeg's (and the meter's) order, each with the
#: frequency (Hz) and peak level (dBFS) of its tone; the RMS is 3 dB lower.
#: The LFE channel carries only low frequencies, so its tone is 60 Hz.
SURROUND_CHANNELS: list[tuple[str, int, float]] = [
    ("front left", 440, -12.0),
    ("front right", 440, -18.0),
    ("centre", 440, -24.0),
    ("LFE", 60, -30.0),
    ("surround left", 440, -36.0),
    ("surround right", 440, -42.0),
]

LINES: list[tuple[str, str]] = [
    ("The lighthouse keeper wrote everything down.", "Majakanvartija kirjoitti kaiken muistiin."),
    ("Every evening he counted the ships.", "Joka ilta hän laski laivat."),
    ("On Tuesday the fog came in early.", "Tiistaina sumu tuli aikaisin."),
    ("Nobody saw the small boat by the rocks.", "Kukaan ei nähnyt pientä venettä kivikossa."),
    ("He heard a bell somewhere in the dark.", "Hän kuuli kellon jossain pimeässä."),
    ("The radio only gave static.", "Radiosta kuului vain kohinaa."),
    ("At midnight he climbed to the lamp room.", "Keskiyöllä hän kiipesi lamppuhuoneeseen."),
    ("The lamp was turning, as it should.", "Lamppu pyöri, kuten pitikin."),
    ("But the boat had no lights at all.", "Mutta veneessä ei ollut lainkaan valoja."),
    ("He took the binoculars from the drawer.", "Hän otti kiikarit laatikosta."),
    ("Two people were rowing towards the island.", "Kaksi ihmistä souti kohti saarta."),
    ("One of them carried a red box.", "Toinen heistä kantoi punaista laatikkoa."),
    ("They landed on the north shore.", "He rantautuivat pohjoisrannalle."),
    ("He wrote the time in the logbook: 00:40.", "Hän kirjoitti ajan lokikirjaan: 00.40."),
    ("In the morning the box was gone.", "Aamulla laatikko oli poissa."),
    ("Only footprints were left in the sand.", "Hiekkaan oli jäänyt vain jalanjälkiä."),
    ("He called the harbour master.", "Hän soitti satamakapteenille."),
    ("The harbour master laughed at the story.", "Satamakapteeni nauroi tarinalle."),
    ("A week later the box came back.", "Viikkoa myöhemmin laatikko palasi."),
    ("Inside there was a letter for the keeper.", "Sisällä oli kirje majakanvartijalle."),
    ("The letter said: thank you for the light.", "Kirjeessä luki: kiitos valosta."),
    ("He kept the letter in the logbook.", "Hän säilytti kirjettä lokikirjassa."),
    ("The fog never came that early again.", "Sumu ei enää koskaan tullut niin aikaisin."),
    ("And the bell was never heard again.", "Eikä kelloa enää koskaan kuultu."),
    ("The logbook is still in the lighthouse.", "Lokikirja on yhä majakassa."),
    ("You can read it if you ask nicely.", "Sen voi lukea, jos pyytää kauniisti."),
    ("The last page has a drawing of a boat.", "Viimeisellä sivulla on piirros veneestä."),
    ("Nobody knows who drew it.", "Kukaan ei tiedä, kuka sen piirsi."),
    ("Some say it was the keeper himself.", "Jotkut sanovat, että vartija itse."),
    ("Others say it was the person in the boat.", "Toiset sanovat, että veneessä ollut."),
]


def srt_time(seconds: float) -> str:
    millis = round(seconds * 1000)
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def write_srt(path: Path, language_index: int, offset: float = 2.0) -> None:
    blocks = []
    for number, texts in enumerate(LINES, start=1):
        start = offset + (number - 1) * CUE_INTERVAL
        end = start + CUE_LENGTH
        blocks.append(f"{number}\n{srt_time(start)} --> {srt_time(end)}\n{texts[language_index]}\n")
    path.write_text("\n".join(blocks), encoding="utf-8")


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def surround_tones() -> str:
    """An ``aevalsrc`` source with one tone per 5.1 channel (``SURROUND_CHANNELS``)."""
    tones = "|".join(
        f"{10 ** (peak / 20):.5f}*sin(2*PI*{frequency}*t)"
        for _name, frequency, peak in SURROUND_CHANNELS
    )
    return f"aevalsrc={tones}:channel_layout=5.1:sample_rate=48000:duration={SURROUND_DURATION}"


def video_codec_args() -> list[str]:
    encoders = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, check=True
    ).stdout
    if " libx264 " in encoders:
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p"]
    return ["-c:v", "mpeg4", "-q:v", "4"]


def vobsub_writer() -> Callable[..., Path]:
    """``write_vobsub`` from ``tests/vobsub.py``, which the tests use too."""
    path = Path(__file__).resolve().parent.parent / "tests" / "vobsub.py"
    spec = importlib.util.spec_from_file_location("vobsub", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.write_vobsub


def main() -> int:
    if shutil.which("ffmpeg") is None:
        print("ffmpeg is required but was not found.", file=sys.stderr)
        return 1
    root = Path(__file__).resolve().parent.parent
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "samples"
    out.mkdir(parents=True, exist_ok=True)
    codec = video_codec_args()
    beep = f"sine=frequency=660:beep_factor=4:duration={DURATION}"

    en, fi = out / "_en.srt", out / "_fi.srt"
    write_srt(en, 0)
    write_srt(fi, 1)

    print("Creating subtitled.mkv …")
    ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=25:duration={DURATION}",
        "-f", "lavfi", "-i", beep,
        "-i", str(en), "-i", str(fi),
        "-map", "0:v", "-map", "1:a", "-map", "2", "-map", "3",
        *codec, "-c:a", "aac", "-b:a", "64k", "-af", "volume=0.15", "-c:s", "srt",
        "-metadata:s:s:0", "language=eng", "-metadata:s:s:0", "title=English",
        "-metadata:s:s:1", "language=fin", "-metadata:s:s:1", "title=Suomi",
        str(out / "subtitled.mkv"),
    )  # fmt: skip

    print("Creating external.mp4 with external.en.srt and external.fi.srt …")
    ffmpeg(
        "-f", "lavfi", "-i", f"testsrc=size=960x540:rate=25:duration={DURATION}",
        "-f", "lavfi", "-i", beep,
        *codec, "-c:a", "aac", "-b:a", "64k", "-af", "volume=0.15",
        str(out / "external.mp4"),
    )  # fmt: skip
    shutil.copyfile(en, out / "external.en.srt")
    shutil.copyfile(fi, out / "external.fi.srt")

    print("Creating dark-detail.mkv …")
    ffmpeg(
        "-f", "lavfi", "-i", "color=c=0x0b0b10:size=1920x1080:rate=25:duration=60",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25:duration=60",
        "-filter_complex",
        "[1:v]eq=brightness=-0.32:contrast=0.45[small];"
        "[0:v][small]overlay=x='1500+40*sin(t)':y=860[v]",
        "-map", "[v]", *codec,
        str(out / "dark-detail.mkv"),
    )  # fmt: skip

    print("Creating surround.mkv …")
    ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=25:duration={SURROUND_DURATION}",
        "-f", "lavfi", "-i", surround_tones(),
        *codec, "-c:a", "ac3", "-b:a", "448k",
        "-metadata:s:a:0", "title=5.1 channel levels",
        str(out / "surround.mkv"),
    )  # fmt: skip

    print("Creating dvd-subtitles.mkv …")
    # The subtitle pictures are drawn with Qt.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    _app = QGuiApplication.instance() or QGuiApplication([])  # kept alive while drawing
    cues = [(2.0 + number * CUE_INTERVAL, CUE_LENGTH) for number in range(len(LINES))]
    write_vobsub = vobsub_writer()
    indexes = [
        write_vobsub(
            out / f"_dvd-{code}", cues, size=(720, 576), language=code,
            texts=[texts[number] for texts in LINES],
        )
        for number, code in enumerate(("en", "fi"))
    ]  # fmt: skip
    ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=720x576:rate=25:duration={DURATION}",
        "-f", "lavfi", "-i", beep,
        "-i", str(indexes[0]), "-i", str(indexes[1]),
        "-map", "0:v", "-map", "1:a", "-map", "2:s", "-map", "3:s",
        *codec, "-c:a", "aac", "-b:a", "64k", "-af", "volume=0.15", "-c:s", "copy",
        "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=fin",
        str(out / "dvd-subtitles.mkv"),
    )  # fmt: skip

    print("Creating dvb-subtitles.ts …")
    ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=25:duration={DURATION}",
        "-f", "lavfi", "-i", beep,
        "-i", str(indexes[1]),
        "-map", "0:v", "-map", "1:a", "-map", "2:s",
        *codec, "-c:a", "aac", "-b:a", "64k", "-af", "volume=0.15", "-c:s", "dvbsub",
        "-metadata:s:s:0", "language=fin", "-output_ts_offset", "600",
        str(out / "dvb-subtitles.ts"),
    )  # fmt: skip
    for index in indexes:
        index.unlink()
        index.with_suffix(".sub").unlink()

    en.unlink()
    fi.unlink()
    print(f"Done. Samples are in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
