# SPDX-License-Identifier: GPL-3.0-or-later
"""Plain text from subtitle markup, and text normalisation for searching."""

from __future__ import annotations

import html
import re

# HTML-like tags as used in SRT and WebVTT: <i>, </font>, <font color="...">.
# Only tag-shaped text is removed, so "a < b" or "<3" survive.
_HTML_TAG = re.compile(r"</?[A-Za-z][^<>]*>")
# ASS override blocks: {\i1}, {\an8\pos(10,20)}. FFmpeg passes some through
# when it converts ASS to SRT.
_ASS_OVERRIDE = re.compile(r"\{[^{}]*\}")
# ASS line breaks (\N hard, \n soft) and the hard space \h.
_ASS_NEWLINE = re.compile(r"\\[Nn]")
_ASS_HARD_SPACE = re.compile(r"\\h")
_SPACES = re.compile(r"[ \t\u00a0]+")
# An ASS vector drawing ({\p1}m 0 0 l 100 0 ...) that lost its \p tag in the
# conversion: drawing commands and numbers only, starting with a move.
_DRAWING = re.compile(r"^\s*m\s+-?\d[\d\s.\-mnlbspc]*$")


def plain_text(markup: str) -> str:
    """Text without formatting, as it would be read on screen.

    Removes HTML-like and ASS formatting, turns ASS line breaks into newlines,
    collapses spaces and drops empty lines. A cue that contains only an ASS
    vector drawing gives an empty string.
    """
    text = _ASS_OVERRIDE.sub("", markup)
    text = _HTML_TAG.sub("", text)
    text = _ASS_NEWLINE.sub("\n", text)
    text = _ASS_HARD_SPACE.sub(" ", text)
    text = html.unescape(text)
    lines = (_SPACES.sub(" ", line).strip() for line in text.splitlines())
    result = "\n".join(line for line in lines if line)
    if _DRAWING.match(result):
        return ""
    return result


class NormalisedText:
    """Text folded for case-insensitive matching, with a map back to the original.

    Case folding can change the length of a string (``"ß"`` becomes ``"ss"``),
    and runs of whitespace, including line breaks, are collapsed into one
    space so that a phrase split over two subtitle lines still matches. The
    index map lets a match in the folded text be highlighted in the original.
    """

    __slots__ = ("_origin", "text")

    def __init__(self, original: str) -> None:
        folded: list[str] = []
        origin: list[int] = []
        previous_space = True  # drop leading whitespace
        for index, char in enumerate(original):
            if char.isspace():
                if previous_space:
                    continue
                folded.append(" ")
                origin.append(index)
                previous_space = True
                continue
            previous_space = False
            for piece in char.casefold():
                folded.append(piece)
                origin.append(index)
        while folded and folded[-1] == " ":
            folded.pop()
            origin.pop()
        self.text = "".join(folded)
        self._origin = origin

    def find_all(self, needle: str, *, whole_word: bool = False) -> list[tuple[int, int]]:
        """Spans ``(start, end)`` in the *original* text where ``needle`` occurs.

        ``needle`` must already be normalised (see :func:`normalise_query`).
        Overlapping occurrences are reported once. With ``whole_word``, only
        occurrences with no letter or digit right before or after them count.
        """
        if not needle:
            return []
        spans: list[tuple[int, int]] = []
        start = self.text.find(needle)
        while start != -1:
            end = start + len(needle)
            if whole_word and not is_whole_word(self.text, start, end):
                start = self.text.find(needle, start + 1)
                continue
            spans.append((self._origin[start], self._origin[end - 1] + 1))
            start = self.text.find(needle, end)
        return spans


def normalise_query(query: str) -> str:
    """Fold a search query the same way as :class:`NormalisedText` folds text."""
    return NormalisedText(query).text


def is_whole_word(text: str, start: int, end: int) -> bool:
    """True when ``text[start:end]`` has no letter or digit right before or after it.

    Punctuation is a boundary, so a word followed by a Finnish ending after a
    colon ("ST:llä") still counts as whole.
    """
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    return not before.isalnum() and not after.isalnum()
