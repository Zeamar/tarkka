# SPDX-License-Identifier: GPL-3.0-or-later
"""Measuring, caching and following the loudness of the audio (ADR 0029)."""

from __future__ import annotations

import dataclasses
import math
import os
from pathlib import Path

import pytest

from tarkka.core.loudness import cache as cache_format
from tarkka.core.loudness.cache import LoudnessCache
from tarkka.core.loudness.ffmpeg import (
    BATCH_BLOCKS,
    BLOCK_SAMPLES,
    _Batch,
    _Placer,
    measure,
    parse_levels,
)
from tarkka.core.loudness.levels import (
    BLOCKS_PER_SECOND,
    FLOOR_DB,
    MAX_LEVEL,
    Levels,
    block_at,
    decode_db,
    encode_db,
)
from tarkka.core.loudness.store import (
    CANNOT_MEASURE,
    EXTERNAL_TRACK,
    FFMPEG_MISSING,
    NO_AUDIO,
    LoudnessStatus,
    LoudnessStore,
)
from tarkka.core.media_info import MediaInfo
from tarkka.core.subtitles.ffmpeg import CancelToken, ExtractionError, FfmpegTools
from tests.fakes import DEFAULT_AUDIO_TRACK, FakePlayer

TIMEOUT_MS = 20000

# -- levels ------------------------------------------------------------------------


def test_levels_are_bytes_in_half_decibels() -> None:
    assert encode_db(0.0) == 200
    assert encode_db(-6.0) == 188
    assert decode_db(encode_db(-6.0)) == -6.0
    assert encode_db(-6.2) == 188  # rounded to 0.5 dB
    # Silence, no data and anything below the floor are 0.
    assert encode_db(float("-inf")) == 0
    assert encode_db(float("nan")) == 0
    assert encode_db(FLOOR_DB - 20) == 0
    # Floating-point audio can exceed full scale; the top is clipped.
    assert encode_db(30.0) == MAX_LEVEL


def test_blocks_count_from_the_start_of_the_timeline() -> None:
    assert BLOCKS_PER_SECOND == 50
    assert block_at(0.0) == 0
    assert block_at(0.019) == 0
    assert block_at(0.02) == 1
    assert block_at(-1.0) == 0


def test_levels_grow_as_blocks_arrive_and_gaps_are_silent() -> None:
    levels = Levels()
    levels.put(0, b"\x10\x20", b"\x08\x10")
    levels.put(5, b"\x30", b"\x18")
    assert len(levels) == 6
    assert levels.peak == bytearray(b"\x10\x20\x00\x00\x00\x30")
    assert levels.rms == bytearray(b"\x08\x10\x00\x00\x00\x18")
    assert levels.duration == pytest.approx(6 / BLOCKS_PER_SECOND)
    assert levels.measured_until == pytest.approx(levels.duration)
    # Blocks before the timeline's start are dropped.
    levels.put(-1, b"\x40\x41", b"\x20\x21")
    assert levels.peak[0] == 0x41
    with pytest.raises(ValueError):
        levels.put(0, b"\x01", b"")


def test_the_peak_and_rms_counts_follow_every_change() -> None:
    def counted(levels: Levels) -> list[int]:
        return [levels.peak.count(level) for level in range(MAX_LEVEL + 1)]

    def counted_rms(levels: Levels) -> list[int]:
        return [levels.rms.count(level) for level in range(MAX_LEVEL + 1)]

    levels = Levels(bytes([10, 10, 20]), bytes([5, 5, 15]))
    assert levels.peak_counts()[10] == 2 and levels.peak_counts() == counted(levels)
    assert levels.rms_counts()[5] == 2 and levels.rms_counts() == counted_rms(levels)
    levels.put(5, bytes([30, 40]), bytes([25, 35]))  # grows, with silent blocks in the gap
    assert levels.peak_counts()[0] == 2 and levels.peak_counts() == counted(levels)
    assert levels.rms_counts()[0] == 2 and levels.rms_counts() == counted_rms(levels)
    levels.put(1, bytes([40, 40]), bytes([35, 35]))  # overwrites measured blocks
    assert levels.peak_counts()[10] == 1 and levels.peak_counts()[40] == 3
    assert levels.rms_counts()[5] == 1 and levels.rms_counts()[35] == 3
    levels.put(-2, bytes([50, 50, 60]), bytes([45, 45, 55]))  # drops blocks before the start
    assert levels.peak_counts() == counted(levels)
    assert levels.rms_counts() == counted_rms(levels)
    assert sum(levels.peak_counts()) == sum(levels.rms_counts()) == len(levels)


def test_the_loudest_block_of_a_range_is_found() -> None:
    levels = Levels(bytes([10, 50, 20, 0, 0, 30]), bytes([5, 40, 10, 0, 0, 20]))
    block = 1 / BLOCKS_PER_SECOND
    assert levels.loudest(0, 3 * block) == (50, 40)
    assert levels.loudest(3 * block, 5 * block) == (0, 0)
    # A range narrower than a block still has the level of its block.
    assert levels.loudest(5.2 * block, 5.3 * block) == (30, 20)
    # Beyond the measured blocks there is nothing.
    assert levels.loudest(10 * block, 20 * block) == (0, 0)


# -- parsing FFmpeg's output ------------------------------------------------------------

ASTATS_OUTPUT = b"""\
frame:0    pts:480000000 pts_time:10000
lavfi.astats.Overall.Peak_level=-6.020600
lavfi.astats.Overall.RMS_level=-9.030900
frame:1    pts:480000960 pts_time:10000
lavfi.astats.Overall.Peak_level=-inf
lavfi.astats.Overall.RMS_level=-inf
frame:2    pts:NOPTS   pts_time:NOPTS
lavfi.astats.Overall.Peak_level=-1.0
lavfi.astats.Overall.RMS_level=-2.0
frame:3    pts:480002880 pts_time:10000.1
lavfi.astats.Overall.Peak_level=-20.5
lavfi.astats.Overall.RMS_level=-23.5
""".splitlines(keepends=True)


def test_astats_output_is_parsed_into_blocks() -> None:
    blocks = list(parse_levels(ASTATS_OUTPUT))
    # pts, not pts_time: past 10 000 s pts_time has only tenths of a second.
    assert [pts for pts, _peak, _rms in blocks] == [480000000, 480000960, 480002880]
    assert blocks[0][1:] == pytest.approx((-6.0206, -9.0309))
    assert math.isinf(blocks[1][1]) and math.isinf(blocks[1][2])
    assert blocks[2][1:] == (-20.5, -23.5)


def test_blocks_are_handed_on_in_batches_split_at_gaps() -> None:
    received: list[tuple[int, bytes, bytes]] = []
    batch = _Batch(lambda first, peak, rms: received.append((first, peak, rms)))
    for block in range(BATCH_BLOCKS + 2):
        batch.add(block, -6.0, -9.0)
    batch.add(BATCH_BLOCKS + 5, 0.0, -3.0)  # a gap in the timestamps
    batch.flush()
    assert [(first, len(peak)) for first, peak, _rms in received] == [
        (0, BATCH_BLOCKS),
        (BATCH_BLOCKS, 2),
        (BATCH_BLOCKS + 5, 1),
    ]
    assert received[-1][1:] == (bytes([200]), bytes([194]))


def _placed(start_pts: int, frames: list[int]) -> dict[int, int]:
    """Block number for each frame's peak level (the frame's index, in dB)."""
    blocks: dict[int, int] = {}

    def sink(first: int, peak: bytes, rms: bytes) -> None:
        for offset, level in enumerate(peak):
            blocks[first + offset] = level

    batch = _Batch(sink)
    placer = _Placer(start_pts, batch)
    for index, pts in enumerate(frames):
        placer.add(pts, -100.0 + 10 * (index + 1), -100.0)
    batch.flush()
    return blocks


def test_jitter_in_the_timestamps_moves_no_frame() -> None:
    # Timestamps from an Ogg Vorbis recording, at two switches to short
    # blocks: one or two frames are 488 samples (10 ms) ahead of the samples.
    for frames in ([407040, 408488, 408960, 409920], [30756480, 30757928, 30758888, 30759360]):
        blocks = _placed(0, frames)
        first = frames[0] // BLOCK_SAMPLES
        assert blocks == {first + n: encode_db(-90.0 + 10 * n) for n in range(4)}


def test_gaps_of_a_block_or_more_stay_empty() -> None:
    assert sorted(_placed(0, [0, 3 * BLOCK_SAMPLES])) == [0, 3]
    assert sorted(_placed(0, [0, 2 * BLOCK_SAMPLES + 500])) == [0, 3]
    # A shorter gap shifts the frames after it by less than a block.
    assert sorted(_placed(0, [0, BLOCK_SAMPLES + 500, 2 * BLOCK_SAMPLES + 500])) == [0, 1, 2]


def test_frames_in_one_block_are_combined() -> None:
    frames = [0, BLOCK_SAMPLES, BLOCK_SAMPLES]  # the same timestamp twice
    blocks = _placed(0, frames)
    assert sorted(blocks) == [0, 1]
    assert blocks[1] == encode_db(-70.0)  # the louder of the two


def test_blocks_count_from_the_start_time_in_samples() -> None:
    start = 10_000 * 48000
    blocks = _placed(start, [start + n * BLOCK_SAMPLES for n in range(3)])
    assert sorted(blocks) == [0, 1, 2]
    # A start a few samples off the frames' grid changes nothing.
    assert sorted(_placed(start + 7, [start + n * BLOCK_SAMPLES for n in range(3)])) == [0, 1, 2]


# -- cache ---------------------------------------------------------------------------


def test_cache_entries_round_trip(tmp_path: Path) -> None:
    cache = LoudnessCache(tmp_path)
    levels = Levels(bytes(range(200)), bytes(range(55, 255)))
    cache.save("key", 3, levels)
    loaded = cache.load("key", 3)
    assert loaded is not None and loaded.complete
    assert loaded.peak == levels.peak and loaded.rms == levels.rms
    assert cache.load("key", 4) is None
    assert cache.load("other", 3) is None


def test_damaged_or_foreign_cache_entries_are_ignored(tmp_path: Path) -> None:
    cache = LoudnessCache(tmp_path)
    cache.save("key", 1, Levels(b"\x01\x02", b"\x03\x04"))
    entry = next(tmp_path.glob("*.loudness"))
    data = entry.read_bytes()
    for damaged in (b"", data[:6], b"XXXX" + data[4:], data[:-3]):
        entry.write_bytes(damaged)
        assert cache.load("key", 1) is None
    with pytest.raises(ValueError):
        cache_format.decode(data[:-3])


def test_cache_keeps_the_most_recently_used_entries(tmp_path: Path) -> None:
    levels = Levels(bytes(5000), bytes(5000))
    size = len(cache_format.encode(levels))
    cache = LoudnessCache(tmp_path, max_bytes=2 * size)
    cache.save("a", 0, levels)
    cache.save("b", 0, levels)
    # "a" is older than "b" until it is used.
    os.utime(tmp_path / "a-0.loudness", (1000, 1000))
    os.utime(tmp_path / "b-0.loudness", (2000, 2000))
    assert cache.load("a", 0) is not None
    cache.save("c", 0, levels)
    names = sorted(path.name for path in tmp_path.glob("*.loudness"))
    assert names == ["a-0.loudness", "c-0.loudness"]


# -- measuring with FFmpeg ------------------------------------------------------------------


@pytest.fixture(scope="session")
def tools() -> FfmpegTools:
    found = FfmpegTools.find()
    if found is None:
        pytest.skip("ffmpeg/ffprobe are not installed")
    return found


def _measure(tools: FfmpegTools, path: Path, **kwargs: object) -> Levels:
    levels = Levels()
    measure(tools, path, 0, levels.put, **kwargs)  # type: ignore[arg-type]
    return levels


@pytest.mark.integration
def test_ffmpeg_measures_peak_and_rms_in_20_ms_blocks(tools: FfmpegTools, pause_clip: Path):
    levels = _measure(tools, pause_clip, start_time=10.0)
    # Three seconds from the start of the timeline, though the file's
    # timestamps start at 10 s and its rate is 44.1 kHz.
    assert len(levels) == pytest.approx(3 * BLOCKS_PER_SECOND, abs=1)
    tone = decode_db(levels.peak[25]), decode_db(levels.rms[25])
    assert tone == pytest.approx((-6.0, -9.0), abs=0.6)
    assert levels.loudest(1.05, 1.95) == (0, 0)  # the pause
    assert decode_db(levels.loudest(2.05, 2.95)[0]) == pytest.approx(-6.0, abs=0.6)


@pytest.mark.integration
def test_no_block_is_lost_after_10000_seconds(tools: FfmpegTools, late_clip: Path) -> None:
    levels = _measure(tools, late_clip, start_time=10_000.0)
    assert len(levels) == pytest.approx(2 * BLOCKS_PER_SECOND, abs=1)
    assert all(levels.peak[: 2 * BLOCKS_PER_SECOND - 1])


@pytest.mark.integration
def test_ffmpeg_failures_are_reported(tools: FfmpegTools, tmp_path: Path) -> None:
    not_media = tmp_path / "notes.mka"
    not_media.write_text("not a media file")
    with pytest.raises(ExtractionError) as failure:
        _measure(tools, not_media)
    # FFmpeg's own "[matroska @ 0x…]" is left out.
    assert str(failure.value).startswith("FFmpeg cannot read the audio (")
    assert "@ 0x" not in str(failure.value)


@pytest.mark.integration
def test_measuring_can_be_cancelled(tools: FfmpegTools, pause_clip: Path) -> None:
    from tarkka.core.subtitles.ffmpeg import Cancelled

    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        _measure(tools, pause_clip, token=token)


# -- the store -------------------------------------------------------------------------------


def _store(player: FakePlayer, tools: FfmpegTools | None, tmp_path: Path) -> LoudnessStore:
    return LoudnessStore(player, tools=tools, cache=LoudnessCache(tmp_path / "cache"))


def _audio_info(path: Path, *, stream_index: int | None = 0, **track_changes: object) -> MediaInfo:
    track = dataclasses.replace(DEFAULT_AUDIO_TRACK, stream_index=stream_index, **track_changes)
    return MediaInfo(path=path, duration=3.0, audio_tracks=(track,))


@pytest.mark.integration
def test_the_store_measures_the_played_track_once_enabled_and_caches_it(
    qtbot, tools: FfmpegTools, pause_clip: Path, tmp_path: Path
) -> None:
    player = FakePlayer()
    store = _store(player, tools, tmp_path)
    player.finish_loading(pause_clip, start_time=10.0, media_info=_audio_info(pause_clip))
    assert store.status is LoudnessStatus.MEASURING
    qtbot.wait(100)
    assert len(store.levels) == 0  # nothing is measured until someone wants it
    store.set_enabled(True)
    qtbot.waitUntil(lambda: store.status is LoudnessStatus.READY, timeout=TIMEOUT_MS)
    assert store.levels.complete
    assert len(store.levels) == pytest.approx(3 * BLOCKS_PER_SECOND, abs=1)
    assert store.levels.loudest(1.05, 1.95) == (0, 0)
    assert list((tmp_path / "cache").glob("*-0.loudness"))

    # Opening the file again reads the cache. This store's FFmpeg does not
    # exist, so measuring would fail.
    store.shutdown()
    cached = _store(player, dataclasses.replace(tools, ffmpeg="/nonexistent/ffmpeg"), tmp_path)
    cached.set_enabled(True)
    player.load(pause_clip)
    player.finish_loading(pause_clip, start_time=10.0, media_info=_audio_info(pause_clip))
    qtbot.waitUntil(lambda: cached.status is LoudnessStatus.READY, timeout=TIMEOUT_MS)
    assert cached.levels.peak == store.levels.peak
    cached.shutdown()


def test_the_store_says_why_there_is_no_waveform(qtbot, tmp_path: Path) -> None:
    player = FakePlayer()
    path = tmp_path / "film.mkv"
    store = _store(player, None, tmp_path)
    store.set_enabled(True)
    player.finish_loading(path, media_info=_audio_info(path))
    assert store.status is LoudnessStatus.UNAVAILABLE
    assert store.message == FFMPEG_MISSING

    store._tools = FfmpegTools("ffmpeg", "ffprobe")
    player.finish_loading(path, media_info=_audio_info(path, stream_index=None, external=True))
    assert (store.status, store.message) == (LoudnessStatus.UNAVAILABLE, EXTERNAL_TRACK)

    player.finish_loading(path, media_info=MediaInfo(path=path, duration=3.0))
    assert (store.status, store.message) == (LoudnessStatus.NO_AUDIO, NO_AUDIO)

    player.unload()
    assert store.status is LoudnessStatus.IDLE
    assert len(store.levels) == 0
    store.shutdown()


@pytest.mark.integration
def test_choosing_another_audio_track_measures_that_track(
    qtbot, tools: FfmpegTools, pause_clip: Path, tmp_path: Path
) -> None:
    player = FakePlayer()
    store = _store(player, tools, tmp_path)
    store.set_enabled(True)
    player.finish_loading(pause_clip, start_time=10.0, media_info=_audio_info(pause_clip))
    qtbot.waitUntil(lambda: store.status is LoudnessStatus.READY, timeout=TIMEOUT_MS)
    changes: list[None] = []
    store.changed.connect(lambda: changes.append(None))
    # Another media information report about the same track changes nothing.
    player.report_media_info(_audio_info(pause_clip, bitrate=1000))
    assert store.status is LoudnessStatus.READY and not changes
    # Stream 1 does not exist in this file: FFmpeg fails, which shows that
    # the new track was measured.
    player.report_media_info(_audio_info(pause_clip, stream_index=1, id=2))
    qtbot.waitUntil(lambda: store.status is LoudnessStatus.FAILED, timeout=TIMEOUT_MS)
    assert store.message.startswith(CANNOT_MEASURE)
    store.shutdown()
