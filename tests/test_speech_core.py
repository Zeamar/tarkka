# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tarkka.core.speech: models, languages and running the whisper filter (ADR 0034)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import ssl
import sys
import threading
from pathlib import Path

import pytest

from tarkka.core.speech import models, recognition
from tarkka.core.speech.languages import WHISPER_LANGUAGES, language_name, whisper_language
from tarkka.core.speech.recognition import GpuDevice, GpuFailed, Line, RecognitionError
from tarkka.core.subtitles.ffmpeg import Cancelled, CancelToken, FfmpegTools
from tests.fakes import fake_whisper_ffmpeg, runs_fake_ffmpeg
from tests.speech_clip import SILENCE_BEFORE_S
from tests.speech_clip import ffmpeg_arguments as speech_clip_arguments

# -- languages ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "code"),
    [
        ("fin", "fi"), ("fi", "fi"), ("fi-FI", "fi"), ("eng", "en"), ("ger", "de"),
        ("deu", "de"), ("fre", "fr"), ("chi", "zh"), ("nor", "no"), ("nob", "no"),
        ("nno", "nn"), ("jav", "jw"), ("tgl", "tl"), ("yue", "yue"), ("SWE", "sv"),
        ("und", ""), ("", ""), ("xyz", ""), ("zxx", ""),
    ],
)  # fmt: skip
def test_track_language_tags_map_to_whisper_codes(tag: str, code: str) -> None:
    assert whisper_language(tag) == code


def test_every_whisper_language_has_a_name() -> None:
    assert len(WHISPER_LANGUAGES) == 100  # large-v3 added Cantonese
    assert language_name("fi") == "Finnish"
    assert language_name("qq") == "qq"


# -- models ------------------------------------------------------------------------


def _file(
    tmp_path: Path, name: str, content: bytes, *, sha256: str | None = None
) -> models.ModelFile:
    source = tmp_path / "server" / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)
    digest = sha256 or hashlib.sha256(content).hexdigest()
    return models.ModelFile(name, len(content), digest, source.as_uri())


@pytest.fixture
def catalogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[models.SpeechModel, ...]:
    """Two models and a voice activity model served from local files."""
    vad = _file(tmp_path, "vad.bin", b"v" * 1000)
    small = models.SpeechModel("small", "Small", "", _file(tmp_path, "small.bin", b"s" * 300_000))
    large = models.SpeechModel("large", "Large", "", _file(tmp_path, "large.bin", b"l" * 700_000))
    monkeypatch.setattr(models, "VAD_MODEL", vad)
    monkeypatch.setattr(models, "MODELS", (small, large))
    return small, large


def test_a_download_brings_the_model_and_the_voice_model(tmp_path: Path, catalogue) -> None:
    small, large = catalogue
    store = models.ModelStore(tmp_path / "models")
    assert store.installed() == [] and store.vad_path is None
    reports: list[tuple[int, int]] = []
    store.download(small, CancelToken(), lambda done, total: reports.append((done, total)))
    assert store.installed() == [small]
    assert store.vad_path == tmp_path / "models" / "vad.bin"
    total = small.file.size + models.VAD_MODEL.size
    assert reports[-1] == (total, total)
    assert [done for done, _ in reports] == sorted(done for done, _ in reports)
    assert store.disk_usage() == total
    assert not list(store.directory.glob("*.part"))

    reports.clear()
    store.download(large, CancelToken(), lambda done, total: reports.append((done, total)))
    assert reports[-1] == (large.file.size, large.file.size)  # the voice model is there
    assert store.installed() == [small, large]


def test_a_damaged_download_is_thrown_away(tmp_path: Path, monkeypatch) -> None:
    damaged = _file(tmp_path, "m.bin", b"x" * 5000, sha256="0" * 64)
    model = models.SpeechModel("m", "M", "", damaged)
    monkeypatch.setattr(models, "VAD_MODEL", _file(tmp_path, "vad.bin", b"v"))
    monkeypatch.setattr(models, "MODELS", (model,))
    store = models.ModelStore(tmp_path / "models")
    with pytest.raises(models.DownloadError, match="damaged"):
        store.download(model, CancelToken())
    assert not (store.directory / "m.bin").exists()
    assert not list(store.directory.glob("*.part"))


def test_a_download_can_be_cancelled(tmp_path: Path, catalogue) -> None:
    _small, large = catalogue
    store = models.ModelStore(tmp_path / "models")
    token = CancelToken()

    def progress(done: int, _total: int) -> None:
        if done > 300_000:
            token.cancel()

    with pytest.raises(Cancelled):
        store.download(large, token, progress)
    assert store.installed() == []
    assert not list(store.directory.glob("*.part"))


def test_an_unreachable_server_is_reported(tmp_path: Path, monkeypatch) -> None:
    model = models.SpeechModel(
        "m", "M", "", models.ModelFile("m.bin", 10, "0" * 64, "http://127.0.0.1:9/m.bin")
    )
    monkeypatch.setattr(models, "MODELS", (model,))
    store = models.ModelStore(tmp_path / "models")
    with pytest.raises(models.DownloadError, match="Could not reach"):
        store.download(model, CancelToken())


def test_deleting_the_last_model_removes_the_voice_model_and_the_folder(
    tmp_path: Path, catalogue
) -> None:
    small, large = catalogue
    store = models.ModelStore(tmp_path / "models")
    store.download(small, CancelToken())
    store.download(large, CancelToken())
    store.delete(small)
    assert store.installed() == [large] and store.vad_path is not None
    store.delete(large)
    assert store.installed() == [] and store.vad_path is None
    assert not store.directory.exists()


def test_a_folder_with_other_files_is_kept(tmp_path: Path, catalogue) -> None:
    small, _large = catalogue
    store = models.ModelStore(tmp_path / "models")
    store.download(small, CancelToken())
    (store.directory / "notes.txt").write_text("mine")
    store.delete(small)
    assert (store.directory / "notes.txt").exists()


def test_the_suggested_model_is_accurate_except_for_english() -> None:
    assert models.suggested_model("en").id == "balanced"
    assert models.suggested_model("fi").id == "accurate"
    assert models.suggested_model("").id == "accurate"


def test_balanced_and_thorough_translate_and_thorough_is_suggested_for_it() -> None:
    # large-v3-turbo was not trained to translate: asked to, it writes the spoken
    # language. base translates, but its translations are not worth reading.
    translates = {model.id: model.translates for model in models.MODELS}
    assert translates == {"fast": False, "balanced": True, "accurate": False, "thorough": True}
    for language in ("en", "fi", ""):
        assert models.suggested_model(language, translate=True).id == "thorough"


def test_only_the_thorough_model_decodes_with_beam_search() -> None:
    beams = {model.id: model.beam_size for model in models.MODELS}
    assert beams == {"fast": 1, "balanced": 1, "accurate": 1, "thorough": 5}
    assert models.model_by_id("thorough").file.name == "ggml-large-v3-q5_0.bin"


def test_the_offered_models_are_pinned() -> None:
    for file in (models.VAD_MODEL, *(model.file for model in models.MODELS)):
        assert file.url.startswith("https://huggingface.co/")
        assert "/resolve/" in file.url and file.url.endswith("/" + file.name)
        revision = file.url.split("/resolve/")[1].split("/")[0]
        assert len(revision) == 40  # a commit, not a branch
        assert len(file.sha256) == 64 and file.size > 0


def test_the_ssl_context_checks_certificates() -> None:
    context = models.ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname


# -- recognition -------------------------------------------------------------------


def test_filter_values_are_escaped_for_both_levels() -> None:
    # The graph parser takes one level of backslashes off, the filter's options the other.
    assert recognition.escape_filter_value("C:\\Users\\a b") == r"C\\:\\\\Users\\\\a b"
    assert recognition.escape_filter_value("it's [x], y; z") == r"it\\\'s \[x\]\, y\; z"
    graph = recognition.filter_graph(Path("/m/model.bin"), Path("/m/vad.bin"), "")
    model = recognition.escape_filter_value(Path(os.path.abspath("/m/model.bin")).as_posix())
    assert graph.startswith(f"whisper=model={model}:language=lock:queue=30:use_gpu=false:")
    assert r"\\\\" not in graph  # no escaped backslashes: the paths use forward slashes
    assert graph.endswith(r":destination=pipe\\:1:format=json")
    assert ":language=fi:" in recognition.filter_graph(Path("/m"), Path("/v"), "fi")


def test_beam_search_is_asked_for_only_above_one() -> None:
    assert "beam_size" not in recognition.filter_graph(Path("/m"), Path("/v"), "fi")
    assert "beam_size" not in recognition.filter_graph(Path("/m"), Path("/v"), "fi", 1)
    graph = recognition.filter_graph(Path("/m"), Path("/v"), "fi", 5)
    assert ":beam_size=5" in graph and graph.endswith(":format=json:beam_size=5")


def test_translation_is_asked_for_only_when_wanted() -> None:
    assert "translate" not in recognition.filter_graph(Path("/m"), Path("/v"), "fi")
    graph = recognition.filter_graph(Path("/m"), Path("/v"), "fi", 5, translate=True)
    assert ":language=fi:translate=1:queue=30:" in graph
    assert graph.endswith(":format=json:beam_size=5")
    args = recognition.command(
        FfmpegTools("ffmpeg", "ffprobe"), Path("film.mkv"), 1, model=Path("/m"),
        vad_model=Path("/v"), language="", threads=2, translate=True,
    )  # fmt: skip
    assert ":language=lock:translate=1:" in args[args.index("-af") + 1]


@pytest.mark.parametrize(
    ("raw", "line"),
    [
        (b'{"start":2285,"end":6285,"text":"We have main engines start.","language":"en"}\n',
         Line(2.285, 6.285, "We have main engines start.", "en")),
        (b'{"start":1000,"end":2000,"text":"He said "hi" to C:\\x","language":"en"}',
         Line(1.0, 2.0, 'He said "hi" to C:\\x', "en")),
        (b'{"start":1000,"end":900,"text":" Kiitos. ","language":"unknown"}',
         Line(1.0, 1.0, "Kiitos.", "")),
        (b'{"start":1,"end":2,"text":"  ","language":"fi"}', None),
        (b"Some other output", None),
        (b"", None),
    ],
)  # fmt: skip
def test_lines_of_the_filter_are_read(raw: bytes, line: Line | None) -> None:
    assert recognition.parse_line(raw) == line


def test_two_processors_are_left_free(monkeypatch) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    assert recognition.recognition_threads() == 14
    monkeypatch.setattr(os, "cpu_count", lambda: 2)
    assert recognition.recognition_threads() == 1


def _recorded(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "record.json").read_text())


@runs_fake_ffmpeg
def test_recognition_hands_on_lines_and_progress(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GGML_BACKEND_PATH", "/somewhere/libggml-evil.so")
    tools = fake_whisper_ffmpeg(
        tmp_path,
        ['{"start":12000,"end":14500,"text":"Hello there.","language":"en"}', "noise",
         '{"start":15000,"end":16000,"text":"Bye.","language":"en"}'],
        stderr="load_backend: loaded CPU backend\nout_time_us=N/A\nout_time_us=0\n"
        "progress=continue\nout_time_us=10000000\nprogress=continue\nout_time_us=110000000\n"
        "progress=end\n",
    )  # fmt: skip
    assert recognition.has_whisper(tools)
    lines: list[Line] = []
    progress: list[float] = []
    media = tmp_path / "film.mkv"
    recognition.recognise(
        tools, media, 2, lines.append, model=tmp_path / "m.bin", vad_model=tmp_path / "v.bin",
        language="fi", duration=100.0, on_progress=progress.append, threads=3,
    )  # fmt: skip
    assert lines == [Line(12.0, 14.5, "Hello there.", "en"), Line(15.0, 16.0, "Bye.", "en")]
    # FFmpeg's last report is past the end, but only its end report makes it 100 %.
    assert progress == pytest.approx([0.0, 0.1, 0.99, 1.0], abs=0.001)
    record = _recorded(tmp_path)
    args = record["args"]
    assert args[args.index("-i") + 1] == str(media)
    assert args[args.index("-map") + 1] == "0:2"
    assert args[args.index("-filter_threads") + 1] == "3"
    assert "-copyts" in args and ":language=fi:" in args[args.index("-af") + 1]
    assert record["cwd"] == str(tmp_path / "bin")  # ggml looks for backends there
    assert record["ggml"] is None


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _estimate_at(
    estimate: recognition.ProgressEstimate, clock: _Clock, now: float, passed_on: float
) -> float:
    clock.now = now
    return estimate.update(passed_on)


def test_progress_moves_on_while_whisper_works_on_a_piece() -> None:
    # As FFmpeg reports it (measured): the time passed on stands still for
    # each whisper.cpp call and then jumps a whole piece.
    clock = _Clock()
    estimate = recognition.ProgressEstimate(100.0, clock=clock)
    # Before the first piece is done, a slow pace is assumed.
    assert _estimate_at(estimate, clock, 8.0, 0.0) == pytest.approx(0.02)
    # A step to 20 s after 10 s: two seconds of audio per second from then on.
    assert _estimate_at(estimate, clock, 10.0, 20.0) == pytest.approx(0.2)
    assert _estimate_at(estimate, clock, 15.0, 20.0) == pytest.approx(0.3)
    # At most one piece beyond the last step.
    assert _estimate_at(estimate, clock, 30.0, 20.0) == pytest.approx(0.45)
    # A step to less than the estimate does not take it back.
    assert _estimate_at(estimate, clock, 31.0, 40.0) == pytest.approx(0.45)
    assert _estimate_at(estimate, clock, 41.0, 40.0) == pytest.approx((40 + 40 / 31 * 10) / 100)


def test_progress_counts_from_ffmpegs_first_report() -> None:
    # As measured with FFmpeg 6.1 and 9.1 on MPEG-TS recordings: even with
    # -copyts, the time passed on counts from the first timestamp, here of
    # a recording whose timestamps start at 50 000 s ...
    clock = _Clock()
    estimate = recognition.ProgressEstimate(60.0, clock=clock)
    assert _estimate_at(estimate, clock, 0.0, 0.0) == 0.0
    assert _estimate_at(estimate, clock, 10.0, 30.0) == pytest.approx(0.5)
    # ... and for one whose timestamps start below zero (just before
    # MPEG-TS's 33-bit timestamps wrap), from zero once they pass it.
    estimate = recognition.ProgressEstimate(60.0, clock=clock)
    passed_on = [-22.3, -14.3, -6.8, 0.0, 7.8, 15.4]
    done = [_estimate_at(estimate, clock, 11.0 + i, t) for i, t in enumerate(passed_on)]
    assert done == sorted(done)
    assert done[-1] == pytest.approx((15.4 + 22.3) / 60)


def test_progress_stays_below_100_percent_until_ffmpeg_reports_the_end() -> None:
    clock = _Clock()
    estimate = recognition.ProgressEstimate(60.0, clock=clock)
    assert _estimate_at(estimate, clock, 0.0, 0.0) == 0.0
    assert _estimate_at(estimate, clock, 20.0, 50.0) == pytest.approx(50 / 60)
    assert _estimate_at(estimate, clock, 40.0, 50.0) == 0.99
    assert _estimate_at(estimate, clock, 41.0, 61.0) == 0.99
    assert estimate.update(None) == 1.0


@runs_fake_ffmpeg
def test_a_failure_reports_ffmpegs_first_error(tmp_path: Path) -> None:
    tools = fake_whisper_ffmpeg(
        tmp_path, [], code=1,
        stderr="load_backend: loaded CPU backend\n"
        "[Parsed_whisper_0 @ 0x55d1] Failed to initialize whisper context from model: m.bin\n"
        "Error opening output files\n",
    )  # fmt: skip
    with pytest.raises(RecognitionError, match=r"\(Failed to initialize whisper context"):
        recognition.recognise(
            tools, tmp_path / "a.mkv", 1, print, model=tmp_path, vad_model=tmp_path
        )


@runs_fake_ffmpeg
def test_a_crash_is_logged_with_the_processor_code_that_ran(tmp_path: Path, caplog) -> None:
    tools = fake_whisper_ffmpeg(
        tmp_path, [], code=3, stderr="load_backend: loaded CPU backend from ggml-cpu-zen4.dll\n"
    )
    with (
        caplog.at_level(logging.WARNING, logger="tarkka.core.speech.recognition"),
        pytest.raises(RecognitionError, match=r"FFmpeg failed with exit code 3$"),
    ):
        recognition.recognise(
            tools, tmp_path / "a.mkv", 1, print, model=tmp_path, vad_model=tmp_path
        )
    assert caplog.messages == [
        "FFmpeg ended with exit code 3; "
        "ggml: load_backend: loaded CPU backend from ggml-cpu-zen4.dll"
    ]


@pytest.mark.parametrize(("code", "expected"), [(1, "1"), (-11, "-11"), (3221226356, "0xC0000374")])
def test_exit_codes_of_crashes_are_shown_as_windows_documents_them(
    code: int, expected: str
) -> None:
    assert recognition.exit_code_text(code) == expected


@runs_fake_ffmpeg
def test_recognition_can_be_cancelled(tmp_path: Path) -> None:
    line = '{"start":1000,"end":2000,"text":"Word.","language":"en"}'
    tools = fake_whisper_ffmpeg(tmp_path, [line] * 100, delay=0.05)
    token = CancelToken()
    seen: list[Line] = []

    def on_line(found: Line) -> None:
        seen.append(found)
        if len(seen) == 2:
            threading.Thread(target=token.cancel).start()

    with pytest.raises(Cancelled):
        recognition.recognise(
            tools, tmp_path / "a.mkv", 1, on_line, model=tmp_path, vad_model=tmp_path, token=token
        )
    assert 2 <= len(seen) < 100


@runs_fake_ffmpeg
@pytest.mark.parametrize("beam_search", [True, False])
def test_beam_search_is_used_when_the_filter_has_it(
    tmp_path: Path, beam_search: bool, caplog
) -> None:
    line = '{"start":1000,"end":2000,"text":"Word.","language":"fi"}'
    tools = fake_whisper_ffmpeg(tmp_path, [line], beam_search=beam_search)
    assert recognition.has_beam_search(tools) is beam_search
    lines: list[Line] = []
    with caplog.at_level(logging.WARNING, logger="tarkka.core.speech.recognition"):
        recognition.recognise(
            tools, tmp_path / "a.mkv", 1, lines.append, model=tmp_path, vad_model=tmp_path,
            language="fi", beam_size=5,
        )  # fmt: skip
    assert [found.text for found in lines] == ["Word."]
    graph = (args := _recorded(tmp_path)["args"])[args.index("-af") + 1]
    assert (":beam_size=5" in graph) is beam_search
    assert ("no beam search" in caplog.text) is not beam_search


# -- graphics card (ADR 0037) ------------------------------------------------------

WORD = '{"start":1000,"end":2000,"text":"Word.","language":"en"}'
CARD = GpuDevice(0, "Fake Card")


def _runs(tmp_path: Path) -> list[dict]:
    path = tmp_path / "runs.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_ggmls_device_lines_are_read() -> None:
    # As ggml-vulkan writes them (an NVIDIA card and a Ryzen's integrated GPU)
    lines = [
        "load_backend: loaded CPU backend from /opt/tarkka/libggml-cpu-zen4.so",
        "ggml_vulkan: Found 2 Vulkan devices:",
        "ggml_vulkan: 0 = NVIDIA GeForce RTX 5060 Ti (NVIDIA) | uma: 0 | fp16: 1 | bf16: 0"
        " | warp size: 32 | shared memory: 49152 | int dot: 0 | matrix cores: KHR_coopmat",
        "ggml_vulkan: 1 = AMD Ryzen 9 7950X 16-Core Processor (RADV RAPHAEL_MENDOCINO)"
        " (radv) | uma: 1 | fp16: 1 | bf16: 0 | warp size: 32 | matrix cores: none",
        "load_backend: loaded Vulkan backend from /opt/tarkka/ggml-vulkan/libggml-vulkan.so",
    ]
    assert recognition.parse_devices(lines) == [
        GpuDevice(0, "NVIDIA GeForce RTX 5060 Ti"),
        GpuDevice(1, "AMD Ryzen 9 7950X 16-Core Processor (RADV RAPHAEL_MENDOCINO)", True),
    ]


def test_the_card_is_asked_for_in_the_filter() -> None:
    graph = recognition.filter_graph(Path("m.bin"), Path("v.bin"), "fi", gpu=GpuDevice(2, "X"))
    assert ":use_gpu=true:" in graph and graph.endswith(":gpu_device=2")
    assert ":use_gpu=false:" in recognition.filter_graph(Path("m.bin"), Path("v.bin"), "fi")
    assert "gpu_device" not in recognition.filter_graph(Path("m.bin"), Path("v.bin"), "fi")


@runs_fake_ffmpeg
def test_cards_are_found_dedicated_ones_first(tmp_path: Path) -> None:
    devices = ("0 = Built In (radv) | uma: 1 | fp16: 1", "1 = Big Card (NVIDIA) | uma: 0")
    tools = fake_whisper_ffmpeg(tmp_path, [], vulkan=True, devices=devices)
    backend = recognition.vulkan_backend(tools)
    assert backend == tmp_path / "bin" / "ggml-vulkan" / recognition.VULKAN_LIBRARY
    assert recognition.find_gpu_devices(tools) == [
        GpuDevice(1, "Big Card"), GpuDevice(0, "Built In", integrated=True)
    ]  # fmt: skip
    (run,) = _runs(tmp_path)
    assert run["ggml"] == os.path.join("ggml-vulkan", recognition.VULKAN_LIBRARY)
    assert Path(run["cwd"]) / run["ggml"] == backend
    assert run["args"][run["args"].index("-af") + 1] == "whisper"  # no model: lists and stops


@runs_fake_ffmpeg
def test_the_backend_is_named_in_ascii_wherever_tarkka_lies(tmp_path: Path) -> None:
    # On Windows, ggml reads GGML_BACKEND_PATH in the ANSI code page and then
    # takes it for UTF-8, so a folder named with "ä" must not reach it.
    folder = tmp_path / "Käyttäjä ✓"
    tools = fake_whisper_ffmpeg(folder, [WORD], vulkan=True, stderr="out_time_us=1000000\n")
    assert recognition.find_gpu_devices(tools) == [CARD]
    lines: list[Line] = []
    recognition.recognise(
        tools, tmp_path / "a.mkv", 1, lines.append, model=tmp_path, vad_model=tmp_path, gpu=CARD
    )
    assert [line.text for line in lines] == ["Word."]
    for run in _runs(folder):
        assert run["ggml"].isascii() and not os.path.isabs(run["ggml"])


@runs_fake_ffmpeg
@pytest.mark.parametrize("gpu_fails", ["", "load"])
def test_no_cards_without_the_backend_or_vulkan(tmp_path: Path, gpu_fails: str) -> None:
    tools = fake_whisper_ffmpeg(tmp_path, [], vulkan=gpu_fails == "load", gpu_fails=gpu_fails)
    assert recognition.find_gpu_devices(tools) == []
    # Without the backend, FFmpeg is not even run.
    assert len(_runs(tmp_path)) == (1 if gpu_fails else 0)


@runs_fake_ffmpeg
def test_recognition_on_the_card_names_the_backend(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GGML_BACKEND_PATH", "/somewhere/libggml-evil.so")
    tools = fake_whisper_ffmpeg(tmp_path, [WORD], vulkan=True, stderr="out_time_us=1000000\n")
    lines: list[Line] = []
    recognition.recognise(
        tools, tmp_path / "a.mkv", 1, lines.append, model=tmp_path, vad_model=tmp_path, gpu=CARD
    )
    assert [line.text for line in lines] == ["Word."]
    record = _recorded(tmp_path)
    assert Path(record["cwd"]) / record["ggml"] == recognition.vulkan_backend(tools)
    graph = record["args"][record["args"].index("-af") + 1]
    assert ":use_gpu=true:" in graph and graph.endswith(":gpu_device=0")
    # On the processor, no Vulkan driver is touched.
    recognition.recognise(tools, tmp_path / "a.mkv", 1, print, model=tmp_path, vad_model=tmp_path)
    assert _recorded(tmp_path)["ggml"] is None


@runs_fake_ffmpeg
@pytest.mark.parametrize(
    ("gpu_fails", "devices", "reason"),
    [
        ("load", (), r"^Vulkan could not be loaded \(failed to load .*no Vulkan driver\)$"),
        ("", ("0 = Other Card (fake) | uma: 0",), r"^Fake Card was not found$"),
        ("", ("1 = Fake Card (fake) | uma: 0",), r"^Fake Card was not found$"),
        ("init", None, r"^Fake Card could not be used \(whisper_backend_init_gpu: failed"),
        ("crash", None, r"^FFmpeg failed: vk::DeviceLostError$"),
    ],
)
def test_a_card_that_is_not_used_fails_the_run(
    tmp_path: Path, gpu_fails: str, devices: tuple[str, ...] | None, reason: str
) -> None:
    more = {"devices": devices} if devices is not None else {}
    tools = fake_whisper_ffmpeg(tmp_path, [WORD], vulkan=True, gpu_fails=gpu_fails, **more)
    with pytest.raises(GpuFailed, match=reason):
        recognition.recognise(
            tools, tmp_path / "a.mkv", 1, print, model=tmp_path, vad_model=tmp_path, gpu=CARD
        )


@runs_fake_ffmpeg
def test_a_card_that_whisper_cannot_use_is_given_up_at_once(tmp_path: Path) -> None:
    # whisper.cpp would go on with the processor; FFmpeg is stopped when it
    # first passes audio on, after the filter's start-up.
    tools = fake_whisper_ffmpeg(
        tmp_path, [WORD] * 100, delay=0.05, vulkan=True, gpu_fails="init",
        stderr="out_time_us=1000000\n",
    )  # fmt: skip
    seen: list[Line] = []
    with pytest.raises(GpuFailed):
        recognition.recognise(
            tools, tmp_path / "a.mkv", 1, seen.append, model=tmp_path, vad_model=tmp_path, gpu=CARD
        )
    assert len(seen) < 50


def test_without_the_backend_the_card_fails_at_once(tmp_path: Path) -> None:
    tools = FfmpegTools(str(tmp_path / "ffmpeg"), "")
    assert recognition.vulkan_backend(tools) is None
    with pytest.raises(GpuFailed, match="no Vulkan backend"):
        recognition.recognise(
            tools, tmp_path / "a.mkv", 1, print, model=tmp_path, vad_model=tmp_path, gpu=CARD
        )


def test_an_ffmpeg_without_the_filter_is_recognised(tmp_path: Path) -> None:
    script = tmp_path / "ffmpeg"
    script.write_text(f"#!{sys.executable}\nprint(\"Unknown filter 'whisper'.\")\n")
    script.chmod(0o755)
    assert not recognition.has_whisper(FfmpegTools(str(script), str(script)))
    assert not recognition.has_whisper(FfmpegTools(str(tmp_path / "missing"), ""))


# -- transcripts -------------------------------------------------------------------


def test_a_transcript_is_kept_in_the_cache(tmp_path: Path) -> None:
    from tarkka.core.speech.cache import Transcript, TranscriptCache
    from tarkka.core.subtitles.model import Cue

    cache = TranscriptCache(tmp_path)
    assert cache.load("abc") is None
    cues = [Cue(1.5, 2.0, 'Hän sanoi "moi".', 'Hän sanoi "moi".'), Cue(3.0, 4.25, "Bye.", "Bye.")]
    cache.save("abc", Transcript(2, "fi", "accurate", cues))
    assert cache.load("abc") == Transcript(2, "fi", "accurate", cues)
    (tmp_path / "abc.speech.json").write_text("{broken", encoding="utf-8")
    assert cache.load("abc") is None


def test_a_translation_is_kept_apart_from_the_transcript(tmp_path: Path) -> None:
    from tarkka.core.speech.cache import Transcript, TranscriptCache
    from tarkka.core.subtitles.model import Cue

    cache = TranscriptCache(tmp_path)
    spoken = Transcript(1, "ru", "thorough", [Cue(1.0, 2.0, "Привет.", "Привет.")])
    english = Transcript(1, "ru", "thorough", [Cue(1.0, 2.0, "Hello.", "Hello.")], True)
    cache.save("abc", spoken)
    assert cache.load("abc", translated=True) is None
    cache.save("abc", english)
    assert cache.load("abc") == spoken
    assert cache.load("abc", translated=True) == english
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "abc.speech-en.json", "abc.speech.json",
    ]  # fmt: skip

    # A transcript saved before translations were offered has no "translated".
    data = json.loads((tmp_path / "abc.speech.json").read_text(encoding="utf-8"))
    del data["translated"]
    (tmp_path / "abc.speech.json").write_text(json.dumps(data), encoding="utf-8")
    assert cache.load("abc") == spoken


def test_cues_are_written_as_srt() -> None:
    from tarkka.core.subtitles.model import Cue
    from tarkka.core.subtitles.srt import format_srt, parse_srt

    cues = [Cue(-0.2, 1.0005, "First", "First"), Cue(3661.5, 3662.25, "Two\n\nlines", "Two lines")]
    text = format_srt(cues)
    assert text == (
        "1\n00:00:00,000 --> 00:00:01,000\nFirst\n\n2\n01:01:01,500 --> 01:01:02,250\nTwo\nlines\n"
    )
    assert [cue.plain for cue in parse_srt(text)] == ["First", "Two\nlines"]


# -- the real filter ---------------------------------------------------------------

#: A Whisper model and the Silero voice model for the integration test; the
#: release workflow downloads the tiny model at the pinned revision.
WHISPER_MODEL = os.environ.get("TARKKA_TEST_WHISPER_MODEL", "")
WHISPER_VAD = os.environ.get("TARKKA_TEST_WHISPER_VAD", "")
#: A ready speech clip (:mod:`tests.speech_clip`), for an FFmpeg without libflite.
SPEECH_CLIP = os.environ.get("TARKKA_TEST_SPEECH_CLIP", "")
#: The folder the test's models are copied to. Windows keeps the models in the
#: user's profile, whose path can have letters outside ASCII; whisper.cpp built
#: with mingw-w64 opened them in the ANSI code page and failed
#: (packaging/patches/whisper-windows-utf8-model-path.patch).
NON_ASCII_FOLDER = "Tärkeä"


@pytest.fixture(scope="session")
def whisper_models(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """The Whisper model and the voice model, copied into a folder named with ä."""
    if not (WHISPER_MODEL and WHISPER_VAD):
        pytest.skip("set TARKKA_TEST_WHISPER_MODEL and TARKKA_TEST_WHISPER_VAD")
    folder = tmp_path_factory.mktemp("models") / NON_ASCII_FOLDER
    folder.mkdir()
    model, vad = (Path(shutil.copy(path, folder)) for path in (WHISPER_MODEL, WHISPER_VAD))
    return model, vad


@pytest.fixture(scope="session")
def speech_clip(request: pytest.FixtureRequest) -> Path:
    """Silence, then a synthesised English sentence (:mod:`tests.speech_clip`).

    Made with libflite, or ``TARKKA_TEST_SPEECH_CLIP`` if it is set.
    """
    from tests.conftest import _run_ffmpeg

    if SPEECH_CLIP:
        path = Path(SPEECH_CLIP)
        assert path.is_file(), f"TARKKA_TEST_SPEECH_CLIP is not a file: {path}"
        return path
    path = request.getfixturevalue("media_dir") / "speech.mka"
    try:
        _run_ffmpeg(*speech_clip_arguments(str(path)))
    except Exception:
        pytest.skip("the media FFmpeg cannot synthesise speech (no libflite)")
    return path


@pytest.mark.integration
@pytest.mark.parametrize("beam_size", [1, 5])
def test_the_real_filter_recognises_speech_where_it_starts(
    whisper_models: tuple[Path, Path], speech_clip: Path, beam_size: int
) -> None:
    """The real whisper filter, with both models in a folder whose name has ä."""
    tools = FfmpegTools.find()
    if tools is None or not recognition.has_whisper(tools):
        pytest.skip("the FFmpeg found has no whisper filter")
    if beam_size > 1 and not recognition.has_beam_search(tools):
        pytest.skip("the FFmpeg found has no beam search (Tarkka's patch)")
    model, vad = whisper_models
    lines: list[Line] = []
    recognition.recognise(
        tools, speech_clip, 0, lines.append, model=model, vad_model=vad, language="en",
        beam_size=beam_size, threads=4,
    )  # fmt: skip
    text = " ".join(line.text for line in lines).lower()
    # The tiny model in the release workflow may miss a word.
    assert sum(word in text for word in ("quick", "fox", "lazy", "dog")) >= 3
    assert lines[0].language == "en"
    # The silence before is skipped, which needs the voice model: without it
    # the first line starts at 0.
    assert SILENCE_BEFORE_S - 0.5 <= lines[0].start <= SILENCE_BEFORE_S + 0.5


@pytest.mark.integration
def test_the_real_filter_takes_the_translation_option(
    whisper_models: tuple[Path, Path], speech_clip: Path
) -> None:
    """The bundled filter takes ``translate``; English speech stays English."""
    tools = FfmpegTools.find()
    if tools is None or not recognition.has_whisper(tools):
        pytest.skip("the FFmpeg found has no whisper filter")
    model, vad = whisper_models
    lines: list[Line] = []
    recognition.recognise(
        tools, speech_clip, 0, lines.append, model=model, vad_model=vad, language="en",
        threads=4, translate=True,
    )  # fmt: skip
    text = " ".join(line.text for line in lines).lower()
    assert sum(word in text for word in ("quick", "fox", "lazy", "dog")) >= 3
    assert lines[0].language == "en"
