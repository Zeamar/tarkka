# SPDX-License-Identifier: GPL-3.0-or-later
"""Plain text extraction, SRT parsing and encoding detection."""

from __future__ import annotations

import pytest

from tarkka.core.subtitles.srt import decode_subtitle_bytes, detect_encoding, parse_srt
from tarkka.core.subtitles.text import NormalisedText, normalise_query, plain_text


@pytest.mark.parametrize(
    ("markup", "expected"),
    [
        ("<i>Hello</i> there", "Hello there"),
        ('<font color="#ff0000">Red</font> text', "Red text"),
        ("{\\i1}Hello{\\i0}\\Nsecond line", "Hello\nsecond line"),
        ("{\\an8}Sign\\htext", "Sign text"),
        ("  spaced    out  \n\n  next  ", "spaced out\nnext"),
        ("a < b and c > d", "a < b and c > d"),
        ("I <3 you", "I <3 you"),
        ("Fish &amp; chips", "Fish & chips"),
        ("m 0 0 l 100 0 100 100 0 100", ""),
        ("", ""),
    ],
)
def test_plain_text(markup: str, expected: str) -> None:
    assert plain_text(markup) == expected


def test_normalised_text_folds_case_and_whitespace() -> None:
    text = NormalisedText("Talossa  oli\nvalo")
    assert text.text == "talossa oli valo"
    assert text.find_all(normalise_query("TALO")) == [(0, 4)]
    # A phrase split over two subtitle lines still matches, mapped back to the original.
    assert text.find_all(normalise_query("oli valo")) == [(9, 17)]


def test_normalised_text_maps_spans_through_length_changing_folds() -> None:
    text = NormalisedText("Straße und STRASSE")
    spans = text.find_all(normalise_query("strasse"))
    assert [text_slice for text_slice in ("Straße und STRASSE"[a:b] for a, b in spans)] == [
        "Straße",
        "STRASSE",
    ]


def test_empty_query_matches_nothing() -> None:
    assert NormalisedText("anything").find_all(normalise_query("   ")) == []


SRT = """1
00:00:01,000 --> 00:00:03,500
First line
second row

2
00:00:04,250 --> 00:00:05,000
<i>Second</i>

3
00:01:02.5 --> 00:01:03,75 X1:100 X2:200
Third
4
00:01:05,000 --> 00:01:06,000
42
"""


def test_parse_srt() -> None:
    cues = parse_srt(SRT)
    assert [(cue.start, cue.end) for cue in cues] == [
        (1.0, 3.5),
        (4.25, 5.0),
        (62.5, 63.75),
        (65.0, 66.0),
    ]
    assert cues[0].plain == "First line\nsecond row"
    assert cues[1].text == "<i>Second</i>"
    assert cues[1].plain == "Second"
    # The missing blank line glued the next cue number onto "Third"; it is dropped.
    assert cues[2].plain == "Third"
    # A cue whose text is a number keeps it.
    assert cues[3].plain == "42"


def test_parse_srt_with_bom_and_crlf() -> None:
    cues = parse_srt("\ufeff1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n\r\n")
    assert len(cues) == 1
    assert cues[0].plain == "Hello"


def test_parse_srt_ignores_garbage() -> None:
    assert parse_srt("not a subtitle file\nat all\n") == []


def test_detect_encoding() -> None:
    finnish = "Hän kuuli kellon jossain pimeässä."
    assert detect_encoding(finnish.encode("utf-8")) == "utf-8"
    assert detect_encoding(b"\xef\xbb\xbf" + finnish.encode("utf-8")) == "utf-8-sig"
    assert detect_encoding(finnish.encode("utf-16")) == "utf-16"
    assert detect_encoding(finnish.encode("cp1252")) == "cp1252"
    assert decode_subtitle_bytes(finnish.encode("cp1252")) == finnish
    assert decode_subtitle_bytes(finnish.encode("utf-16")) == finnish
