# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tarkka.core.ocr: languages, models, reading the ocr filter's output (ADR 0038)."""

from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path

import pytest

from tarkka.core.downloads import DownloadError
from tarkka.core.ocr import models, recognition
from tarkka.core.ocr.cache import RecognisedTextCache, RecognisedTrack
from tarkka.core.ocr.languages import LANGUAGES, language_name, model_language
from tarkka.core.ocr.recognition import (
    LAST_CUE_S,
    CueBuilder,
    FrameReader,
    RecognitionError,
    parse_display_definition,
)
from tarkka.core.speech.recognition import escape_filter_value
from tarkka.core.subtitles.ffmpeg import Cancelled, CancelToken, FfmpegTools
from tarkka.core.subtitles.model import Cue
from tests.fakes import fake_ocr_ffmpeg, runs_fake_ffmpeg

# -- languages ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "code"),
    [
        ("fin", "fin"), ("fi", "fin"), ("fi-FI", "fin"), ("FIN", "fin"), ("swe", "swe"),
        ("ger", "deu"), ("deu", "deu"), ("fre", "fra"), ("dut", "nld"), ("cze", "ces"),
        ("en_US", "eng"), ("nob", "nor"), ("nn", "nor"), ("zh", "chi_sim"),
        ("zh-TW", "chi_tra"), ("zh-Hant", "chi_tra"), ("chi", "chi_sim"), ("sr", "srp"),
        ("sr-Latn", "srp_latn"), ("iw", "heb"), ("und", ""), ("", ""), ("xx", ""),
        ("lat", ""),
    ],
)  # fmt: skip
def test_track_language_tags_map_to_models(tag: str, code: str) -> None:
    assert model_language(tag) == code


def test_every_language_has_a_name_and_a_pinned_model() -> None:
    assert set(LANGUAGES) == set(models._MODELS)
    for code in LANGUAGES:
        assert language_name(code) != code
        file = models.model_file(code)
        assert file.name == f"{code}.traineddata" and file.size > 0
        assert re.fullmatch(r"[0-9a-f]{64}", file.sha256)
        assert re.search(r"/tessdata_fast/[0-9a-f]{40}/", file.url), file.url
    assert language_name("qqq") == "qqq"


# -- models ------------------------------------------------------------------------


@pytest.fixture
def served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    """Two models served from local files, with their real names."""
    contents = {"fin": b"f" * 3000, "swe": b"s" * 2000}
    server = tmp_path / "server"
    server.mkdir()
    table = {}
    for code, content in contents.items():
        (server / f"{code}.traineddata").write_bytes(content)
        table[code] = (len(content), hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(models, "_TESSDATA", server.as_uri() + "/")
    monkeypatch.setattr(models, "_MODELS", table)
    return contents


def test_a_model_is_downloaded_listed_and_deleted(tmp_path: Path, served) -> None:
    store = models.TextModelStore(tmp_path / "models" / "tessdata")
    assert store.installed() == [] and not store.is_installed("fin")
    seen: list[int] = []
    store.download("swe", CancelToken(), seen.append)
    store.download("fin", CancelToken())
    assert store.installed() == ["fin", "swe"]  # by name: Finnish, Swedish
    assert store.path("fin").read_bytes() == served["fin"]
    assert seen[-1] == 2000 and store.disk_usage() == 5000
    store.delete("fin")
    assert store.installed() == ["swe"] and store.directory.is_dir()
    store.delete("swe")
    assert not (tmp_path / "models").exists()  # both folders, once empty


def test_the_speech_models_folder_is_kept(tmp_path: Path, served) -> None:
    store = models.TextModelStore(tmp_path / "models" / "tessdata")
    store.download("fin", CancelToken())
    (tmp_path / "models" / "ggml-base.bin").write_bytes(b"w")
    store.delete("fin")
    assert not store.directory.exists() and (tmp_path / "models" / "ggml-base.bin").exists()


def test_a_damaged_model_is_thrown_away(tmp_path: Path, served, monkeypatch) -> None:
    monkeypatch.setitem(models._MODELS, "fin", (3000, "0" * 64))
    store = models.TextModelStore(tmp_path / "tessdata")
    with pytest.raises(DownloadError, match="damaged"):
        store.download("fin", CancelToken())
    assert list(store.directory.iterdir()) == []


# -- the filter's output -------------------------------------------------------------

#: As FFmpeg 9.1 prints a DVB track: an empty frame with the first picture,
#: each picture twice, an empty frame a microsecond before the next.
PRINTED = """\
frame:0    pts:603400000 pts_time:603.4
lavfi.ocr.text=
frame:1    pts:603400000 pts_time:603.4
lavfi.ocr.text=Majakanvartija kirjoitti
kaiken muistiin.

frame:2    pts:607403999 pts_time:607.403999
lavfi.ocr.text=Majakanvartija kirjoitti
kaiken muistiin.

frame:3    pts:607404000 pts_time:607.404
lavfi.ocr.text=
frame:4    pts:609399999 pts_time:609.399999
lavfi.ocr.text=
frame:5    pts:609400000 pts_time:609.4
lavfi.ocr.text=Joka ilta hän laski laivat.

frame:6    pts:613404000 pts_time:613.404
lavfi.ocr.text=
"""


def _cues(lines: list[str]) -> list[Cue]:
    reader, builder = FrameReader(), CueBuilder()
    frames = [reader.feed(line) for line in lines]
    frames.append(reader.finish())
    cues = [builder.add(*frame) for frame in frames if frame is not None]
    cues.append(builder.finish())
    return [cue for cue in cues if cue is not None]


def test_repeated_pictures_make_one_subtitle_each() -> None:
    cues = _cues(PRINTED.splitlines(keepends=True))
    assert [(cue.start, cue.end, cue.text) for cue in cues] == [
        (603.4, 607.404, "Majakanvartija kirjoitti\nkaiken muistiin."),
        (609.4, 613.404, "Joka ilta hän laski laivat."),
    ]
    assert cues[0].plain == cues[0].text


def test_times_keep_microseconds_far_into_a_recording() -> None:
    # pts_time would have only tenths of a second here (six significant digits).
    lines = [
        "frame:0 pts:36000123456 pts_time:36000.1\n", "lavfi.ocr.text=Hei\n",
        "frame:1 pts:36002654321 pts_time:36002.7\n", "lavfi.ocr.text=\n",
    ]  # fmt: skip
    assert [(cue.start, cue.end) for cue in _cues(lines)] == [(36000.123456, 36002.654321)]


def test_a_subtitle_that_nothing_ends_gets_a_few_seconds() -> None:
    lines = ["frame:0 pts:1000000 pts_time:1\n", "lavfi.ocr.text=  Viimeinen  \n", "\n"]
    assert [(c.start, c.end, c.text) for c in _cues(lines)] == [(1.0, 1 + LAST_CUE_S, "Viimeinen")]


def test_a_picture_replaced_at_once_is_dropped() -> None:
    builder = CueBuilder()
    assert builder.add(1.0, "A") is None
    assert builder.add(1.0, "B") is None  # A lasted no time at all
    assert builder.add(2.0, "") == Cue(1.0, 2.0, "B", "B")
    assert builder.finish() is None


def _dds(width: int, height: int, *, window: bool = False) -> bytes:
    body = bytes([0x08 if window else 0x00]) + (width - 1).to_bytes(2, "big")
    body += (height - 1).to_bytes(2, "big") + (bytes(8) if window else b"")
    return b"\x0f\x14\x00\x01" + len(body).to_bytes(2, "big") + body


@pytest.mark.parametrize(
    ("data", "size"),
    [
        # The start of a packet of a Finnish HD channel and of FFmpeg's encoder.
        (bytes.fromhex("0f14000100052002cf023f0f10000100"), (720, 576)),
        (b"\x0f\x10\x00\x01\x00\x02\x00\x00" + _dds(1920, 1080), (1920, 1080)),
        (_dds(1280, 720, window=True), (1280, 720)),
        (bytes.fromhex("0f10000100081e0b00ff008e01c8"), None),  # no display definition
        (b"\x0f\x14\x00\x01\x00\x05\x00\x02", None),  # cut short
        (b"", None),
    ],
)
def test_the_display_size_is_read_from_a_dvb_stream(data: bytes, size) -> None:
    assert parse_display_definition(data) == size


@runs_fake_ffmpeg
def test_dvb_tracks_get_a_canvas_and_others_none(tmp_path: Path) -> None:
    tools = fake_ocr_ffmpeg(tmp_path, display=_dds(1920, 1080))
    film = tmp_path / "film.ts"
    assert recognition.canvas_size(tools, film, 3, "dvd_subtitle", CancelToken()) is None
    assert recognition.canvas_size(tools, film, 3, "dvb_subtitle", CancelToken()) == (1920, 1080)
    plain = fake_ocr_ffmpeg(tmp_path / "plain", display=bytes.fromhex("0f10000100081e0b"))
    assert recognition.canvas_size(plain, film, 3, "dvb_subtitle", CancelToken()) == (720, 576)


def test_the_command_prepares_recognises_and_prints() -> None:
    tools = FfmpegTools("ffmpeg", "ffprobe")
    folder = Path("/data/Tärkeä: models")
    args = recognition.command(
        tools, Path("film.ts"), 3, datapath=folder, language="fin", canvas=(720, 576)
    )
    assert "-copyts" in args and args[args.index("-canvas_size") + 1] == "720x576"
    graph = args[args.index("-filter_complex") + 1]
    assert graph.startswith("[0:3]premultiply=inplace=1,format=gray,negate,ocr=")
    datapath = escape_filter_value(Path(os.path.abspath(folder)).as_posix())
    assert datapath.endswith("Tärkeä\\\\: models")  # escaped for the option and the graph
    assert f"ocr=datapath={datapath}:language=fin:whitelist=," in graph
    assert graph.endswith(",settb=AVTB,metadata=mode=print:key=lavfi.ocr.text:file=-[text]")
    assert "-canvas_size" not in recognition.command(
        tools, Path("film.mkv"), 3, datapath=folder, language="fin"
    )


@runs_fake_ffmpeg
def test_recognition_hands_on_subtitles_and_times(tmp_path: Path) -> None:
    frames = [(10.0, "Hei!"), (12.0, ""), (14.0, "Mitä?"), (15.5, "")]
    tools = fake_ocr_ffmpeg(
        tmp_path, frames,
        stderr="[null @ 0x1] Application provided invalid, non monotonically increasing dts "
        "to muxer in stream 0: 1000000 >= 1000000\n",
    )  # fmt: skip
    assert recognition.has_ocr(tools)
    cues: list[Cue] = []
    times: list[float] = []
    recognition.recognise(
        tools, tmp_path / "film.mkv", 2, cues.append, datapath=tmp_path, language="fin",
        on_time=times.append,
    )  # fmt: skip
    assert [(c.start, c.end, c.text) for c in cues] == [(10.0, 12.0, "Hei!"), (14.0, 15.5, "Mitä?")]
    assert times == [10.0, 12.0, 14.0, 15.5]


@runs_fake_ffmpeg
def test_a_failure_reports_the_first_real_error(tmp_path: Path) -> None:
    tools = fake_ocr_ffmpeg(
        tmp_path, code=1,
        stderr="[null @ 0x1] Application provided invalid, non monotonically increasing dts\n"
        "Error opening data file /m/fin.traineddata\n[Parsed_ocr_3 @ 0x2] failed to init\n",
    )  # fmt: skip
    with pytest.raises(RecognitionError, match=r"\(Error opening data file /m/fin.traineddata\)"):
        recognition.recognise(tools, tmp_path / "a.mkv", 1, print, datapath=tmp_path, language="x")


@runs_fake_ffmpeg
def test_an_ffmpeg_without_the_filter_is_recognised(tmp_path: Path) -> None:
    assert not recognition.has_ocr(fake_ocr_ffmpeg(tmp_path, has_filter=False))


@runs_fake_ffmpeg
def test_recognition_can_be_cancelled(tmp_path: Path) -> None:
    frames = [(float(n), f"Rivi {n}") for n in range(1, 50)]
    tools = fake_ocr_ffmpeg(tmp_path, frames, delay=0.1)
    token = CancelToken()
    cues: list[Cue] = []

    def on_cue(cue: Cue) -> None:
        cues.append(cue)
        threading.Thread(target=token.cancel).start()

    with pytest.raises(Cancelled):
        recognition.recognise(
            tools, tmp_path / "a.mkv", 1, on_cue, datapath=tmp_path, language="fin", token=token
        )
    assert 1 <= len(cues) < 10


# -- cache ---------------------------------------------------------------------------


def test_recognised_tracks_are_kept_per_stream(tmp_path: Path) -> None:
    cache = RecognisedTextCache(tmp_path)
    assert cache.load("key") == []
    swedish = RecognisedTrack(4, "swe", [Cue(1.0, 2.0, "Vad?", "Vad?")], tag="swe", title="")
    cache.save("key", RecognisedTrack(3, "fin", [Cue(1.0, 2.0, "Mitä?", "Mitä?")], tag="fi"))
    cache.save("key", swedish)
    finnish = RecognisedTrack(3, "fin", [Cue(5.0, 6.5, "Mitä\nnyt?", "Mitä\nnyt?")], title="Suomi")
    cache.save("key", finnish)  # replaces the first
    assert cache.load("key") == [finnish, swedish]
    assert [path.name for path in tmp_path.iterdir()] == ["key.text.json"]
    (tmp_path / "key.text.json").write_text("{", encoding="utf-8")
    assert cache.load("key") == []
