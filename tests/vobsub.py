# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic DVD subtitles (VobSub), for tests and sample media.

FFmpeg cannot turn text into bitmap subtitles, so the subpictures are built
here: each is a solid rectangle in the DVD subpicture format (2-bit pixels,
run-length coded, interlaced fields, display control sequences), wrapped in
MPEG program stream packets as a ``.sub`` file with its ``.idx`` index. FFmpeg
reads the pair (its ``vobsub`` demuxer) and can copy the stream into Matroska
as ``dvd_subtitle``, the way DVD rips carry their subtitles.
"""

from __future__ import annotations

from pathlib import Path

#: MPEG timestamps run at 90 kHz; display control delays in units of 1024 ticks.
MPEG_CLOCK = 90_000
DELAY_UNIT = 1024
#: The DVD subtitle stream number (0x20 is the first subtitle substream).
SUBSTREAM_ID = 0x20
#: A DVD's 16-colour palette (RGB); index 1 is white, the rest grey.
PALETTE = ["000000", "ffffff", "808080", "c0c0c0"] + ["101010"] * 12


def _rle_line_fill(colour: int) -> bytes:
    """One line filled with ``colour``: the 16-bit code "to the end of the line"."""
    return bytes((0x00, colour & 0x03))


def subpicture(x: int, y: int, width: int, height: int, duration: float, colour: int = 1) -> bytes:
    """A DVD subpicture unit: a solid rectangle shown for ``duration`` seconds."""
    # Both fields hold the same lines, so both point at the same pixel data.
    lines = (height + 1) // 2
    pixels = _rle_line_fill(colour) * lines
    pixel_offset = 4
    first_control = pixel_offset + len(pixels)
    x2, y2 = x + width - 1, y + height - 1
    area = bytes(
        (
            x >> 4, ((x & 0x0F) << 4) | (x2 >> 8), x2 & 0xFF,
            y >> 4, ((y & 0x0F) << 4) | (y2 >> 8), y2 & 0xFF,
        )
    )  # fmt: skip
    start_commands = (
        # Palette indices of the four pixel values (emphasis 2, emphasis 1,
        # pattern, background): the rectangle's pixels (pattern) are white.
        b"\x03\x32\x10"
        + b"\x04\xff\xf0"  # contrast: opaque pattern, transparent background
        + b"\x05"
        + area
        + b"\x06"
        + pixel_offset.to_bytes(2, "big")
        + pixel_offset.to_bytes(2, "big")
        + b"\x01"  # start display
        + b"\xff"
    )
    second_control = first_control + 4 + len(start_commands)
    stop_delay = round(duration * MPEG_CLOCK / DELAY_UNIT)
    first = (0).to_bytes(2, "big") + second_control.to_bytes(2, "big") + start_commands
    second = stop_delay.to_bytes(2, "big") + second_control.to_bytes(2, "big") + b"\x02\xff"
    body = pixels + first + second
    size = 4 + len(body)
    return size.to_bytes(2, "big") + first_control.to_bytes(2, "big") + body


def _pack_header(scr: int) -> bytes:
    """An MPEG-2 program stream pack header (14 bytes)."""
    value = (
        (0b01 << 46)
        | (((scr >> 30) & 0x7) << 43)
        | (1 << 42)
        | (((scr >> 15) & 0x7FFF) << 27)
        | (1 << 26)
        | ((scr & 0x7FFF) << 11)
        | (1 << 10)
        | 1  # SCR extension 0, marker
    )
    mux_rate = (25200 << 2) | 0b11
    return b"\x00\x00\x01\xba" + value.to_bytes(6, "big") + mux_rate.to_bytes(3, "big") + b"\xf8"


def _pts(pts: int) -> bytes:
    return bytes(
        (
            0x21 | (((pts >> 30) & 0x7) << 1),
            (pts >> 22) & 0xFF,
            (((pts >> 15) & 0x7F) << 1) | 1,
            (pts >> 7) & 0xFF,
            ((pts & 0x7F) << 1) | 1,
        )
    )


def _pes_packet(pts: int, spu: bytes) -> bytes:
    """A private stream 1 packet carrying one subpicture unit."""
    header = b"\x81\x80\x05" + _pts(pts)
    payload = header + bytes((SUBSTREAM_ID,)) + spu
    return b"\x00\x00\x01\xbd" + len(payload).to_bytes(2, "big") + payload


def _timestamp(seconds: float) -> str:
    millis = round(seconds * 1000)
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}:{millis:03d}"


def write_vobsub(
    base: Path,
    cues: list[tuple[float, float]],
    *,
    size: tuple[int, int] = (720, 480),
    language: str = "en",
) -> Path:
    """Write ``base.idx`` and ``base.sub`` with a rectangle per cue (start, duration).

    Returns the ``.idx`` path, which is what FFmpeg opens.
    """
    width, height = size
    sub = bytearray()
    entries = []
    for start, duration in cues:
        pts = round(start * MPEG_CLOCK)
        entries.append(f"timestamp: {_timestamp(start)}, filepos: {len(sub):09x}")
        spu = subpicture(width // 4, height - 80, width // 2, 40, duration)
        sub += _pack_header(pts) + _pes_packet(pts, spu)
    idx = [
        "# VobSub index file, v7 (do not modify this line!)",
        f"size: {width}x{height}",
        "org: 0, 0",
        "scale: 100%, 100%",
        "alpha: 100%",
        "smooth: OFF",
        "fadein/out: 0, 0",
        "align: OFF at LEFT TOP",
        "time offset: 0",
        "forced subs: OFF",
        f"palette: {', '.join(PALETTE)}",
        "custom colors: OFF, tridx: 0000, colors: 000000, 000000, 000000, 000000",
        "langidx: 0",
        f"id: {language}, index: 0",
        *entries,
        "",
    ]
    base.with_suffix(".sub").write_bytes(bytes(sub))
    idx_path = base.with_suffix(".idx")
    idx_path.write_text("\n".join(idx), encoding="ascii")
    return idx_path
