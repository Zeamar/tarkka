# SPDX-License-Identifier: GPL-3.0-or-later
"""Subtitle extraction with FFmpeg, and the store that drives it (with a fake player)."""

from __future__ import annotations

import dataclasses
import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from tarkka.core.player import SubtitleTrackInfo
from tarkka.core.subtitles.cache import CachedStream, SubtitleCache, cache_key
from tarkka.core.subtitles.ffmpeg import (
    Cancelled,
    CancelToken,
    ExtractionError,
    FfmpegTools,
    StreamInfo,
    parse_probe_output,
)
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import FFMPEG_MISSING, SubtitleStore
from tests.conftest import CUE_LENGTH, CUE_START, CUE_STEP, ENGLISH_LINES, FINNISH_LINES, srt_text
from tests.fakes import FakePlayer

TIMEOUT_MS = 10000


def _windows() -> bool:
    return os.name == "nt"


def test_probe_output_parsing() -> None:
    result = parse_probe_output(
        {
            "streams": [
                {"index": 0, "codec_type": "video", "codec_name": "h264"},
                {
                    "index": 2,
                    "codec_type": "subtitle",
                    "codec_name": "subrip",
                    "tags": {"LANGUAGE": "fin", "title": "Suomi"},
                    "disposition": {"default": 1, "forced": 0},
                },
                {"index": 3, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle",
                 "tags": {"language": "und"}},
                {"index": 4, "codec_type": "subtitle", "codec_name": "weird_new_codec"},
            ],
            "format": {"duration": "12.5"},
        }
    )  # fmt: skip
    assert result.duration == 12.5
    first, image, unknown = result.streams
    assert (first.index, first.language, first.title, first.default) == (2, "fin", "Suomi", True)
    assert first.is_text
    assert image.is_image and image.language == ""
    assert not unknown.is_text and not unknown.is_image


# -- with FFmpeg ----------------------------------------------------------------


@pytest.fixture(scope="session")
def tools() -> FfmpegTools:
    found = FfmpegTools.find()
    if found is None:
        pytest.skip("ffmpeg/ffprobe are not installed")
    return found


@pytest.mark.integration
@pytest.mark.parametrize("single_pass", [True, False])
@pytest.mark.parametrize("threaded_reading", [False, True], ids=["selectors", "threads"])
def test_extract_embedded_tracks(
    tools: FfmpegTools, subtitled_clip: Path, single_pass: bool, threaded_reading: bool
) -> None:
    if _windows() and (single_pass or not threaded_reading):
        pytest.skip("Windows: FFmpeg cannot be handed extra pipes, select() cannot read pipes")
    tools = dataclasses.replace(tools, threaded_reading=threaded_reading)
    probe = tools.probe(subtitled_clip)
    assert [(s.index, s.codec, s.language, s.title) for s in probe.streams] == [
        (2, "subrip", "eng", "English"),
        (3, "ass", "fin", "Suomi"),
    ]
    progress: list[float] = []
    cues = tools.extract(
        subtitled_clip,
        probe.streams,
        duration=probe.duration,
        progress=progress.append,
        single_pass=single_pass,
    )
    english, finnish = cues[2], cues[3]
    assert [cue.plain for cue in english] == [line.replace("<i>", "").replace("</i>", "")
                                              for line in ENGLISH_LINES]  # fmt: skip
    assert finnish[1].plain == "Joka ilta hän laski laivat."
    assert english[1].start == pytest.approx(CUE_START + CUE_STEP, abs=0.011)
    assert english[1].end == pytest.approx(CUE_START + CUE_STEP + CUE_LENGTH, abs=0.011)
    assert progress and 0 < progress[-1] <= 1


@pytest.mark.integration
def test_extraction_keeps_file_timestamps(tools: FfmpegTools, offset_clip: Path) -> None:
    probe = tools.probe(offset_clip)
    cues = tools.extract(offset_clip, probe.streams)
    # The file's timestamps start at 10 s; the store shifts them to the player's timeline.
    assert cues[2][0].start == pytest.approx(10 + CUE_START, abs=0.011)


@pytest.mark.integration
@pytest.mark.parametrize("threaded_reading", [False, True], ids=["selectors", "threads"])
def test_extracting_a_missing_stream_fails(
    tools: FfmpegTools, subtitled_clip: Path, threaded_reading: bool
) -> None:
    if not threaded_reading and _windows():
        pytest.skip("select() cannot read pipes on this platform")
    tools = dataclasses.replace(tools, threaded_reading=threaded_reading)
    with pytest.raises(ExtractionError):
        tools.extract(subtitled_clip, [StreamInfo(9, "subrip")])


@pytest.mark.integration
def test_cancelled_extraction(tools: FfmpegTools, subtitled_clip: Path) -> None:
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        tools.extract(subtitled_clip, tools.probe(subtitled_clip).streams, token)


@pytest.mark.integration
def test_convert_external_file_with_legacy_encoding(tools: FfmpegTools, tmp_path: Path) -> None:
    path = tmp_path / "legacy.vtt"
    path.write_bytes(
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHän kuuli kellon.\n".encode("cp1252")
    )
    cues = tools.convert_file(path)
    assert [cue.plain for cue in cues] == ["Hän kuuli kellon."]


# -- the store --------------------------------------------------------------------


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def make_store(player: FakePlayer, qapp) -> Iterator:
    stores: list[SubtitleStore] = []

    def make(**kwargs) -> SubtitleStore:
        store = SubtitleStore(player, **kwargs)
        stores.append(store)
        return store

    yield make
    for store in stores:
        store.shutdown()


def wait_ready(qtbot, store: SubtitleStore, count: int) -> None:
    def ready() -> bool:
        tracks = store.tracks
        return len(tracks) >= count and all(t.status is not TrackStatus.LOADING for t in tracks)

    qtbot.waitUntil(ready, timeout=TIMEOUT_MS)


@pytest.mark.integration
def test_store_extracts_and_caches(
    qtbot, tools, player: FakePlayer, make_store, subtitled_clip: Path, tmp_path: Path
) -> None:
    cache = SubtitleCache(tmp_path / "cache")
    store = make_store(cache=cache, tools=tools)
    engine_tracks = [
        SubtitleTrackInfo(id=1, codec="subrip", stream_index=2),
        SubtitleTrackInfo(id=2, codec="ass", stream_index=3),
    ]
    player.finish_loading(subtitled_clip, tracks=engine_tracks)
    wait_ready(qtbot, store, 2)
    english, finnish = store.tracks
    assert (english.key, english.kind, english.language) == ("stream:2", TrackKind.EMBEDDED, "eng")
    assert english.status is TrackStatus.READY
    assert [cue.plain for cue in finnish.cues][3] == FINNISH_LINES[3]
    assert (english.engine_id, finnish.engine_id) == (1, 2)
    assert store.track_for_engine_id(2) is finnish
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1

    # Opening the file again needs no FFmpeg: the cache answers.
    second = make_store(cache=cache, tools=None)
    player.load(subtitled_clip)
    player.finish_loading(subtitled_clip, tracks=engine_tracks)
    wait_ready(qtbot, second, 2)
    assert [t.status for t in second.tracks] == [TrackStatus.READY, TrackStatus.READY]
    assert second.problem == ""


@pytest.mark.integration
def test_store_shifts_cues_to_the_player_timeline(
    qtbot, tools, player: FakePlayer, make_store, offset_clip: Path
) -> None:
    store = make_store(tools=tools)
    player.finish_loading(offset_clip, start_time=10.0)
    wait_ready(qtbot, store, 2)
    assert store.tracks[0].cues[0].start == pytest.approx(CUE_START, abs=0.011)


@pytest.mark.integration
def test_store_loads_external_files(
    qtbot, tools, player: FakePlayer, make_store, video_clip: Path, tmp_path: Path
) -> None:
    store = make_store(tools=tools)
    srt = tmp_path / "clip.fi.srt"
    srt.write_bytes(srt_text(FINNISH_LINES).encode("cp1252"))
    player.finish_loading(
        video_clip,
        tracks=[SubtitleTrackInfo(id=1, language="fi", codec="subrip", external=True, path=srt)],
    )
    wait_ready(qtbot, store, 1)
    (track,) = store.tracks
    assert (track.kind, track.language, track.engine_id) == (TrackKind.EXTERNAL, "fi", 1)
    assert track.cues[0].plain == FINNISH_LINES[0]

    # A file dropped later appears as the engine reports it.
    dropped = tmp_path / "other.srt"
    dropped.write_text(srt_text(ENGLISH_LINES), encoding="utf-8")
    player.add_subtitle_file(dropped)
    wait_ready(qtbot, store, 2)
    assert store.tracks[1].path == dropped
    assert store.tracks[1].status is TrackStatus.READY


def test_store_without_ffmpeg_reports_the_problem(
    qtbot, player: FakePlayer, make_store, tmp_path: Path
) -> None:
    store = make_store(tools=None)
    media = tmp_path / "video.mkv"
    media.write_bytes(b"not really a video")
    image_file = tmp_path / "video.sup"
    image_file.write_bytes(b"")
    player.finish_loading(
        media,
        tracks=[
            SubtitleTrackInfo(
                id=1, codec="hdmv_pgs_subtitle", external=True, path=image_file, image_based=True
            )
        ],
    )
    qtbot.waitUntil(lambda: store.problem == FFMPEG_MISSING, timeout=TIMEOUT_MS)
    (track,) = store.tracks
    assert track.status is TrackStatus.IMAGE
    assert not track.searchable


def test_store_joins_repeated_cues_of_subtitle_files(
    qtbot, player: FakePlayer, make_store, tmp_path: Path
) -> None:
    """Embedded tracks (here from the cache) and subtitle files list a repeated line once."""
    media = tmp_path / "video.mkv"
    media.write_bytes(b"not really a video")
    cache = SubtitleCache(tmp_path / "cache")
    embedded = [Cue.from_markup(1, 2, "Again"), Cue.from_markup(2, 3, "Again")]
    cache.save(cache_key(media), [CachedStream(StreamInfo(2, "subrip", "fin"), embedded)])
    srt = tmp_path / "video.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nAgain\n\n"
        "2\n00:00:02,000 --> 00:00:03,500\nAgain\n\n"
        "3\n00:00:04,700 --> 00:00:05,000\nAgain\n",
        encoding="utf-8",
    )
    store = make_store(cache=cache, tools=None)
    player.finish_loading(
        media, tracks=[SubtitleTrackInfo(id=1, codec="subrip", external=True, path=srt)]
    )
    wait_ready(qtbot, store, 2)
    tracks = {track.kind: track for track in store.tracks}
    assert [(c.start, c.end) for c in tracks[TrackKind.EMBEDDED].cues] == [(1, 3)]
    assert [(c.start, c.end) for c in tracks[TrackKind.EXTERNAL].cues] == [(1, 3.5), (4.7, 5)]

    # A track a feature makes keeps its cues: a line can be said twice.
    store.add_track(SubtitleTrack(key="speech", kind=TrackKind.GENERATED))
    store.set_track_cues("speech", embedded)
    assert len(store.track("speech").cues) == 2


def test_store_drops_results_of_a_previous_file(
    qtbot, player: FakePlayer, make_store, tmp_path: Path, monkeypatch
) -> None:
    release = threading.Event()
    store = make_store(tools=None)

    def slow_job(self, generation, token, path):
        release.wait(5)
        self._post(generation, token, "problem", f"result for {path.name}")

    monkeypatch.setattr(SubtitleStore, "_embedded_job", slow_job)
    first, second = tmp_path / "first.mkv", tmp_path / "second.mkv"
    player.finish_loading(first)
    player.load(second)
    player.finish_loading(second)
    release.set()
    qtbot.waitUntil(lambda: store.problem != "", timeout=TIMEOUT_MS)
    qtbot.wait(100)
    assert store.problem == "result for second.mkv"
    assert store.media_path == second


def test_generated_tracks(qtbot, player: FakePlayer, make_store, tmp_path: Path) -> None:
    from tarkka.core.subtitles.model import Cue, SubtitleTrack

    store = make_store(tools=None)
    player.finish_loading(tmp_path / "video.mkv")
    track = SubtitleTrack(key="speech", kind=TrackKind.GENERATED, language="fin")
    with qtbot.waitSignal(store.tracks_changed):
        store.add_track(track)
    with qtbot.waitSignal(store.track_updated) as blocker:
        store.set_track_cues("speech", [Cue.from_markup(1, 2, "Hei")])
    assert blocker.args == ["speech"]
    assert track.searchable
    assert store.tracks[-1] is track
