# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared test fixtures.

Tests run on Qt's ``offscreen`` platform, so no window appears on screen.
Media clips are generated with FFmpeg on the fly; none are stored in the repo.

The tests can also run against another libmpv and FFmpeg than the system's,
such as the ones built for the release packages (ADR 0031):
``TARKKA_TEST_LIBMPV`` names the libmpv file to load, and Tarkka takes the
FFmpeg programs from ``PATH`` as usual. Those builds have no H.264 encoder,
so the test media is made by ``TARKKA_TEST_FFMPEG`` (default: ``ffmpeg``
from ``PATH``), which needs libx264.
"""

from __future__ import annotations

import ctypes.util
import importlib
import locale
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# On Windows the offscreen platform looks for fonts only in Qt's own folder,
# which PySide6 does not ship, and draws no text without them: give it the
# system's. The subtitles the tests draw need text.
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ["WINDIR"], "Fonts"))

CLIP_SECONDS = 3

#: The FFmpeg program that makes the test media.
MEDIA_FFMPEG = os.environ.get("TARKKA_TEST_FFMPEG", "ffmpeg")


def _import_mpv_from(library: str) -> None:
    """Import python-mpv with the given libmpv; Tarkka then uses that module."""
    original = ctypes.util.find_library
    ctypes.util.find_library = lambda name: library if "mpv" in name else original(name)
    try:
        importlib.import_module("mpv")
    finally:
        ctypes.util.find_library = original


if os.environ.get("TARKKA_TEST_LIBMPV"):
    _import_mpv_from(os.environ["TARKKA_TEST_LIBMPV"])


def _run_ffmpeg(*args: str) -> None:
    subprocess.run(
        [MEDIA_FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args],
        check=True,
    )


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if shutil.which(MEDIA_FFMPEG) is None:
        pytest.skip("ffmpeg is not installed")
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def video_clip(media_dir: Path) -> Path:
    """A short colourful test video with audio."""
    path = media_dir / "clip.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={CLIP_SECONDS}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={CLIP_SECONDS}",
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "flac",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def h264_clip(media_dir: Path) -> Path:
    """A short H.264 video, which hardware decoders can usually decode."""
    path = media_dir / "h264.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=25:duration={CLIP_SECONDS}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "50",
        str(path),
    )  # fmt: skip
    return path


ENGLISH_LINES = [
    "The lighthouse keeper wrote everything down.",
    "Every evening he counted the <i>ships</i>.",
    "Nobody saw the small boat.",
    "The radio only gave static.",
]
FINNISH_LINES = [
    "Majakanvartija kirjoitti kaiken muistiin.",
    "Joka ilta hän laski <i>laivat</i>.",
    "Kukaan ei nähnyt pientä venettä.",
    "Talossa oli vain radio.",
]
#: Cue n (from 0) runs from CUE_START + n * CUE_STEP for CUE_LENGTH seconds.
CUE_START = 0.5
CUE_STEP = 2.0
CUE_LENGTH = 1.5
SUBTITLED_SECONDS = 9


def srt_text(lines: list[str]) -> str:
    def stamp(seconds: float) -> str:
        millis = round(seconds * 1000)
        return f"00:00:{millis // 1000:02d},{millis % 1000:03d}"

    blocks = []
    for number, line in enumerate(lines):
        start = CUE_START + number * CUE_STEP
        blocks.append(f"{number + 1}\n{stamp(start)} --> {stamp(start + CUE_LENGTH)}\n{line}\n")
    return "\n".join(blocks)


def _make_subtitled(media_dir: Path, name: str, *extra: str) -> Path:
    english = media_dir / f"{name}.en.tmp.srt"
    finnish = media_dir / f"{name}.fi.tmp.srt"
    english.write_text(srt_text(ENGLISH_LINES), encoding="utf-8")
    finnish.write_text(srt_text(FINNISH_LINES), encoding="utf-8")
    path = media_dir / f"{name}.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={SUBTITLED_SECONDS}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={SUBTITLED_SECONDS}",
        "-i", str(english), "-i", str(finnish),
        "-map", "0:v", "-map", "1:a", "-map", "2", "-map", "3",
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "flac", "-c:s:0", "srt", "-c:s:1", "ass",
        "-metadata:s:s:0", "language=eng", "-metadata:s:s:0", "title=English",
        "-metadata:s:s:1", "language=fin", "-metadata:s:s:1", "title=Suomi",
        *extra,
        str(path),
    )  # fmt: skip
    english.unlink()
    finnish.unlink()
    return path


@pytest.fixture(scope="session")
def subtitled_clip(media_dir: Path) -> Path:
    """A short video with an English SRT and a Finnish ASS subtitle track."""
    return _make_subtitled(media_dir, "subtitled")


@pytest.fixture(scope="session")
def offset_clip(media_dir: Path) -> Path:
    """Like :func:`subtitled_clip`, but all timestamps in the file start at 10 s."""
    return _make_subtitled(media_dir, "offset", "-output_ts_offset", "10")


#: Languages of the subtitle tracks in :func:`image_subtitled_clip`, in order.
IMAGE_SUBTITLE_LANGUAGES = ("dan", "dut", "eng")


@pytest.fixture(scope="session")
def image_subtitled_clip(media_dir: Path) -> Path:
    """DVD-sized video with three image-based DVD subtitle tracks (``dvd_subtitle``).

    The subtitles are white bars shown with the cues of :func:`subtitled_clip`,
    built by :mod:`tests.vobsub`; the tracks are Danish, Dutch and English.
    """
    from tests.vobsub import write_vobsub

    cues = [(CUE_START + n * CUE_STEP, CUE_LENGTH) for n in range(len(ENGLISH_LINES))]
    index = write_vobsub(media_dir / "image-subtitles", cues, size=(720, 480))
    path = media_dir / "image-subtitled.mkv"
    tracks: list[str] = []
    for number, language in enumerate(IMAGE_SUBTITLE_LANGUAGES):
        tracks += ["-map", f"{number + 2}:s", f"-metadata:s:s:{number}", f"language={language}"]
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=720x480:rate=25:duration={SUBTITLED_SECONDS}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={SUBTITLED_SECONDS}",
        *(["-i", str(index)] * len(IMAGE_SUBTITLE_LANGUAGES)),
        "-map", "0:v", "-map", "1:a", *tracks,
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "flac", "-c:s", "copy",
        str(path),
    )  # fmt: skip
    return path


#: Size of :func:`checker_clip`.
CHECKER_SIZE = (320, 240)


@pytest.fixture(scope="session")
def checker_clip(media_dir: Path) -> Path:
    """A one-pixel black and white checkerboard, losslessly encoded (pixel-exact tests)."""
    path = media_dir / "checker.mkv"
    width, height = CHECKER_SIZE
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"color=black:size={width}x{height}:rate=25:duration=1",
        "-vf", "format=yuv420p,geq=lum='if(mod(X+Y,2),235,16)':cb=128:cr=128",
        "-c:v", "ffv1",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def no_audio_clip(media_dir: Path) -> Path:
    """An H.264 MP4 video without an audio track."""
    path = media_dir / "no-audio.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={CLIP_SECONDS}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def undecodable_audio_clip(video_clip: Path, media_dir: Path) -> Path:
    """Like :func:`video_clip`, but the audio track's codec is unknown to every decoder.

    The Matroska codec id ``A_FLAC`` is replaced by a made-up id of the same
    length, so the file stays valid and only the audio cannot be decoded.
    """
    data = video_clip.read_bytes()
    assert data.count(b"A_FLAC") == 1
    path = media_dir / "undecodable-audio.mkv"
    path.write_bytes(data.replace(b"A_FLAC", b"A_QQQQ"))
    return path


#: Stored and display size of :func:`anamorphic_clip` (pixel aspect ratio 16:15).
ANAMORPHIC_SIZE = (720, 576)
ANAMORPHIC_DISPLAY_SIZE = (768, 576)


@pytest.fixture(scope="session")
def anamorphic_clip(media_dir: Path) -> Path:
    """10-bit H.264 with non-square pixels in MP4, and stereo AAC audio."""
    path = media_dir / "anamorphic.mp4"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=720x576:rate=25:duration={CLIP_SECONDS}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={CLIP_SECONDS}",
        "-vf", "setsar=16/15", "-c:v", "libx264", "-pix_fmt", "yuv420p10le",
        "-c:a", "aac", "-ac", "2",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def left_tone_clip(media_dir: Path) -> Path:
    """Stereo audio: a sine at half of full scale on the left, silence on the right.

    Peak -6 dBFS and RMS -9 dBFS on the left channel.
    """
    path = media_dir / "left-tone.mkv"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={CLIP_SECONDS}",
        "-f", "lavfi", "-i",
        f"aevalsrc='0.5*sin(2*PI*440*t)|0':s=48000:d={CLIP_SECONDS}",
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "flac",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def audio_only_clip(media_dir: Path) -> Path:
    """A tone without any video track."""
    path = media_dir / "tone.mka"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={CLIP_SECONDS}",
        "-c:a", "flac",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def pause_clip(media_dir: Path) -> Path:
    """Three seconds of 44.1 kHz mono audio whose timestamps start at 10 s.

    A 1 kHz sine with a peak of -6 dBFS (RMS -9 dBFS), one second of
    silence from 1 s to 2 s, then the sine again (ADR 0029).
    """
    path = media_dir / "pause.mka"
    _run_ffmpeg(
        "-f", "lavfi",
        "-i", "aevalsrc='if(between(t,1,2),0,0.5*sin(2*PI*1000*t))':s=44100:d=3",
        "-c:a", "flac", "-output_ts_offset", "10",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def late_clip(media_dir: Path) -> Path:
    """Two seconds of a 1 kHz sine at 44.1 kHz whose timestamps start at 10 000 s.

    From 10 000 s on, FFmpeg prints ``pts_time`` in tenths of a second only
    (ADR 0029).
    """
    path = media_dir / "late.mka"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "aevalsrc='0.5*sin(2*PI*1000*t)':s=44100:d=2",
        "-c:a", "flac", "-output_ts_offset", "10000",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def kilohertz_tone_clip(media_dir: Path) -> Path:
    """Ten seconds of a 1 kHz sine at -20 dBFS, stereo 16-bit audio without video.

    1 kHz is the centre of one equalizer band (ADR 0025).
    """
    path = media_dir / "tone-1k.flac"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "aevalsrc='0.1*sin(2*PI*1000*t)|0.1*sin(2*PI*1000*t)':s=48000:d=10",
        "-c:a", "flac", "-sample_fmt", "s16",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def hum_clip(media_dir: Path) -> Path:
    """Ten seconds of a 50 Hz hum and a 1 kHz sine, each at -20 dBFS, stereo 16-bit audio.

    For the clean-up filters (ADR 0027): the hum filter and the rumble
    filter remove the 50 Hz tone and leave the 1 kHz one.
    """
    path = media_dir / "hum-50.flac"
    tones = "0.1*sin(2*PI*50*t)+0.1*sin(2*PI*1000*t)"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"aevalsrc='{tones}|{tones}':s=48000:d=10",
        "-c:a", "flac", "-sample_fmt", "s16",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def noise_clip(media_dir: Path) -> Path:
    """Ten seconds of white noise at -40 dBFS RMS, stereo 16-bit audio (ADR 0027)."""
    path = media_dir / "noise.flac"
    noise = "anoisesrc=c=white:a=0.0245:r=48000:d=10:s=1,aformat=channel_layouts=stereo"
    _run_ffmpeg(
        "-f", "lavfi", "-i", noise,
        "-c:a", "flac", "-sample_fmt", "s16",
        str(path),
    )  # fmt: skip
    return path


#: Peak levels (dBFS) of the 5.1 channels in ``surround_clip``, in channel order.
SURROUND_PEAKS = (-12.0, -18.0, -24.0, -30.0, -36.0, -42.0)


@pytest.fixture(scope="session")
def surround_clip(media_dir: Path) -> Path:
    """5.1 AC-3 audio, a steady tone per channel at ``SURROUND_PEAKS`` (RMS 3 dB lower).

    The LFE tone (fourth channel) is 60 Hz, the others 440 Hz.
    """
    path = media_dir / "surround.mkv"
    tones = "|".join(
        f"{10 ** (peak / 20):.5f}*sin(2*PI*{60 if index == 3 else 440}*t)"
        for index, peak in enumerate(SURROUND_PEAKS)
    )
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={CLIP_SECONDS}",
        "-f", "lavfi", "-i",
        f"aevalsrc={tones}:channel_layout=5.1:sample_rate=48000:duration={CLIP_SECONDS}",
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "ac3", "-b:a", "448k",
        str(path),
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def not_media_file(media_dir: Path) -> Path:
    """A file that no engine can play."""
    path = media_dir / "notes.mkv"
    path.write_text("This is not a video.\n" * 50, encoding="utf-8")
    return path


@pytest.fixture
def c_numeric_locale(qapp):
    """libmpv needs LC_NUMERIC=C, which QApplication resets from the environment."""
    locale.setlocale(locale.LC_NUMERIC, "C")
    return qapp


@pytest.fixture(scope="session", autouse=True)
def garbage_collected_on_the_gui_thread(qapp):
    """As in the application, cyclic garbage is collected on the GUI thread only.

    Otherwise the collector can free a Qt object on python-mpv's event thread,
    which deadlocks with the GUI thread (ADR 0028).
    """
    from tarkka.garbage_collector import GarbageCollector

    # QApplication has reset LC_NUMERIC; tests that use libmpv set it again
    # with c_numeric_locale, the rest must not depend on when qapp was made.
    locale.setlocale(locale.LC_NUMERIC, "C")
    collector = GarbageCollector(qapp)
    collector.start()
    yield
    collector.stop()
