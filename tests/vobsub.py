# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic DVD subtitles (VobSub), for tests and sample media.

FFmpeg cannot turn text into bitmap subtitles, so the subpictures are built
here: each is a solid bar, or text drawn with Qt in white with a black
outline, in the DVD subpicture format (2-bit pixels, run-length coded,
interlaced fields, display control sequences), wrapped in MPEG program stream
packets as a ``.sub`` file with its ``.idx`` index. FFmpeg reads the pair (its
``vobsub`` demuxer) and can copy the stream into Matroska as ``dvd_subtitle``,
the way DVD rips carry their subtitles, or turn it into DVB subtitles
(``-c:s dvbsub``), the way TV recordings carry them.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

#: MPEG timestamps run at 90 kHz; display control delays in units of 1024 ticks.
MPEG_CLOCK = 90_000
DELAY_UNIT = 1024
#: The DVD subtitle stream number (0x20 is the first subtitle substream).
SUBSTREAM_ID = 0x20
#: A DVD's 16-colour palette (RGB); index 1 is white, the rest grey.
PALETTE = ["000000", "ffffff", "808080", "c0c0c0"] + ["101010"] * 12

#: The pixel values of a subpicture. The colour command of
#: :func:`subpicture` shows the background transparent, the pattern white
#: (palette entry 1) and emphasis 1 black (entry 0).
BACKGROUND, PATTERN, EMPHASIS1 = 0, 1, 2

#: A subpicture's pixels: one ``bytes`` of pixel values per row.
Bitmap = list[bytes]

#: Text lines in :func:`text_bitmap`: their height in pixels, and the width of
#: the outline around the letters.
TEXT_PIXEL_SIZE = 34
OUTLINE_WIDTH = 4


def bar(width: int, height: int) -> Bitmap:
    """A solid white bar."""
    return [bytes((PATTERN,)) * width] * height


def _wrap(line: str, fits: Callable[[str], bool]) -> list[str]:
    """``line`` split at the spaces nearest its middle until each part fits."""
    if fits(line) or " " not in line:
        return [line]
    spaces = [index for index, char in enumerate(line) if char == " "]
    middle = min(spaces, key=lambda index: abs(index - len(line) / 2))
    return _wrap(line[:middle], fits) + _wrap(line[middle + 1 :], fits)


def text_bitmap(text: str, width: int) -> Bitmap:
    """``text`` centred in ``width`` pixels: white letters, black outline.

    Lines are split at ``"\n"``, and a line too wide for ``width`` near its
    middle, as subtitles are. The letters are not antialiased, since a
    subpicture has only four colours. Needs a ``QGuiApplication``.
    """
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import (
        QColor,
        QFont,
        QFontDatabase,
        QFontMetrics,
        QImage,
        QPainter,
        QPainterPath,
        QPen,
    )

    if not QFontDatabase.families():
        # Qt would draw nothing, and the pictures would be empty.
        raise RuntimeError("Qt found no fonts to draw the text with (see QT_QPA_FONTDIR)")
    font = QFont()
    font.setFamilies(["DejaVu Sans", "Arial", "Helvetica"])
    font.setPixelSize(TEXT_PIXEL_SIZE)
    font.setBold(True)
    metrics = QFontMetrics(font)
    margin = OUTLINE_WIDTH
    lines = [
        part
        for line in text.split("\n")
        for part in _wrap(line, lambda part: metrics.horizontalAdvance(part) + 2 * margin <= width)
    ]
    height = metrics.height() * len(lines) + 2 * margin
    path = QPainterPath()
    for number, line in enumerate(lines):
        x = (width - metrics.horizontalAdvance(line)) / 2
        y = margin + metrics.ascent() + number * metrics.height()
        path.addText(QPointF(x, y), font, line)
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    # The outline first, then the letters over its inner half.
    painter.setPen(QPen(QColor("black"), OUTLINE_WIDTH))
    painter.setBrush(QColor("white"))
    painter.drawPath(path)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawPath(path)
    painter.end()
    data = bytes(image.constBits())
    stride = image.bytesPerLine()
    rows = []
    for y in range(height):
        # ARGB32 is stored as B, G, R, A bytes.
        row = data[y * stride : y * stride + 4 * width]
        rows.append(
            bytes(
                BACKGROUND if row[i + 3] < 128 else PATTERN if row[i + 1] >= 128 else EMPHASIS1
                for i in range(0, 4 * width, 4)
            )
        )
    return rows


class _Nibbles:
    """Collects 4-bit values, the unit of the subpicture's run-length codes."""

    def __init__(self) -> None:
        self.values: list[int] = []

    def put(self, value: int, count: int) -> None:
        """``value`` in ``count`` nibbles, most significant first."""
        for shift in range((count - 1) * 4, -1, -4):
            self.values.append((value >> shift) & 0xF)

    def align(self) -> None:
        """Pad to a whole byte, as every line must end on one."""
        if len(self.values) % 2:
            self.values.append(0)

    def data(self) -> bytes:
        self.align()
        return bytes(
            (high << 4) | low for high, low in zip(self.values[::2], self.values[1::2], strict=True)
        )


def _encode_row(row: bytes, out: _Nibbles) -> None:
    """One line in run-length codes: a run of 1–3 pixels takes one nibble,
    4–15 two, 16–63 three and 64–255 four; the run to the end of the line is
    the four-nibble code with a length of 0."""
    x = 0
    while x < len(row):
        value, run = row[x], 1
        while x + run < len(row) and row[x + run] == value and run < 255:
            run += 1
        if x + run == len(row):
            out.put(value, 4)
        else:
            out.put((run << 2) | value, 1 if run < 4 else 2 if run < 16 else 3 if run < 64 else 4)
        x += run
    out.align()


def subpicture(x: int, y: int, bitmap: Bitmap, duration: float) -> bytes:
    """A DVD subpicture unit showing ``bitmap`` at (x, y) for ``duration`` seconds."""
    # The even rows make the top field and the odd rows the bottom field.
    top, bottom = _Nibbles(), _Nibbles()
    for number, row in enumerate(bitmap):
        _encode_row(row, top if number % 2 == 0 else bottom)
    top_data, bottom_data = top.data(), bottom.data()
    pixels = top_data + bottom_data
    pixel_offset = 4
    first_control = pixel_offset + len(pixels)
    x2, y2 = x + len(bitmap[0]) - 1, y + len(bitmap) - 1
    area = bytes(
        (
            x >> 4,
            ((x & 0x0F) << 4) | (x2 >> 8),
            x2 & 0xFF,
            y >> 4,
            ((y & 0x0F) << 4) | (y2 >> 8),
            y2 & 0xFF,
        )
    )
    start_commands = (
        # Palette entries of the four pixel values (emphasis 2, emphasis 1,
        # pattern, background): 3, 0 (black), 1 (white), 0.
        b"\x03\x30\x10"
        + b"\x04\xff\xf0"  # contrast: all opaque but the background
        + b"\x05"
        + area
        + b"\x06"
        + pixel_offset.to_bytes(2, "big")
        + (pixel_offset + len(top_data)).to_bytes(2, "big")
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


#: Room between the frame's bottom edge and a cue's text.
TEXT_BOTTOM_MARGIN = 40


def text_position(bitmap: Bitmap, size: tuple[int, int]) -> tuple[int, int]:
    """Where :func:`write_vobsub` shows a text bitmap: centred near the bottom."""
    width, height = size
    return (width - len(bitmap[0])) // 2, height - TEXT_BOTTOM_MARGIN - len(bitmap)


def text_width(size: tuple[int, int]) -> int:
    """The width :func:`write_vobsub` gives text bitmaps in a frame of ``size``."""
    return size[0] - 80


def write_vobsub(
    base: Path,
    cues: list[tuple[float, float]],
    *,
    size: tuple[int, int] = (720, 480),
    language: str = "en",
    texts: list[str] | None = None,
) -> Path:
    """Write ``base.idx`` and ``base.sub`` with a subpicture per cue (start, duration).

    Without ``texts`` each cue is a white bar; with them, each shows its text
    (:func:`text_bitmap`, which needs a ``QGuiApplication``) at
    :func:`text_position`. Returns the ``.idx`` path, which is what FFmpeg
    opens.
    """
    if texts is not None and len(texts) != len(cues):
        raise ValueError("one text per cue")
    width, height = size
    sub = bytearray()
    entries = []
    for number, (start, duration) in enumerate(cues):
        pts = round(start * MPEG_CLOCK)
        entries.append(f"timestamp: {_timestamp(start)}, filepos: {len(sub):09x}")
        if texts is None:
            spu = subpicture(width // 4, height - 80, bar(width // 2, 40), duration)
        else:
            bitmap = text_bitmap(texts[number], text_width(size))
            spu = subpicture(*text_position(bitmap, size), bitmap, duration)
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
