# SPDX-License-Identifier: GPL-3.0-or-later
"""Painting of transcript lines and search hits."""

from __future__ import annotations

import html

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, QSize, Qt
from PySide6.QtGui import (
    QAbstractTextDocumentLayout,
    QColor,
    QFontDatabase,
    QFontMetrics,
    QPainter,
    QPalette,
    QTextDocument,
)
from PySide6.QtWidgets import QAbstractItemView, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from tarkka.core.subtitles.search import SearchHit
from tarkka.features.transcript.models import CueListModel, HitRole, TimeTextRole

PADDING = 4
TIME_GAP = 8
ACCENT_WIDTH = 3
#: Search matches, also the seek bar marker colour; readable on light and dark themes.
MATCH_COLOUR = QColor(255, 160, 0)
#: Watched words (ADR 0040): the bar at a line's right edge and the seek bar marks.
WATCH_COLOUR = QColor(170, 90, 230)

_Index = QModelIndex | QPersistentModelIndex


def _blend(base: QColor, tint: QColor, amount: float) -> QColor:
    return QColor(
        round(base.red() + (tint.red() - base.red()) * amount),
        round(base.green() + (tint.green() - base.green()) * amount),
        round(base.blue() + (tint.blue() - base.blue()) * amount),
    )


class CueDelegate(QStyledItemDelegate):
    """A transcript line: start time in a fixed column, then the wrapped text.

    The playing line has an accent bar and a tinted background; between lines
    the line before keeps only the accent bar, so the list still shows where
    playback is. Lines with search hits are tinted in the match colour, and
    lines with watched words have a bar in the watch colour at the right
    edge; the clicked line uses the normal selection colours.
    """

    def __init__(self, view: QAbstractItemView) -> None:
        super().__init__(view)
        self._view = view
        self._time_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)

    def _time_width(self) -> int:
        return QFontMetrics(self._time_font).horizontalAdvance("0:00:00") + TIME_GAP

    def _text_rect(self, rect: QRect) -> QRect:
        left = rect.left() + PADDING + ACCENT_WIDTH + self._time_width()
        return QRect(
            left, rect.top() + PADDING, rect.right() - PADDING - left, rect.height() - 2 * PADDING
        )

    def sizeHint(self, option: QStyleOptionViewItem, index: _Index) -> QSize:
        width = self._view.viewport().width()
        text_width = max(40, width - 2 * PADDING - ACCENT_WIDTH - self._time_width())
        metrics = QFontMetrics(option.font)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        bounds = metrics.boundingRect(
            QRect(0, 0, text_width, 100_000), Qt.TextFlag.TextWordWrap, text
        )
        height = max(bounds.height(), QFontMetrics(self._time_font).height())
        return QSize(width, height + 2 * PADDING)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        model = index.model()
        row = index.row()
        palette = option.palette
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        current = isinstance(model, CueListModel) and model.current_row == row
        previous = isinstance(model, CueListModel) and model.previous_row == row
        hit = isinstance(model, CueListModel) and model.is_hit_row(row)
        watched = isinstance(model, CueListModel) and bool(model.watch_label(row))

        painter.save()
        rect = option.rect
        base = palette.color(QPalette.ColorRole.Base)
        accent = palette.color(QPalette.ColorRole.Highlight)
        if selected:
            painter.fillRect(rect, accent)
        elif current:
            painter.fillRect(rect, _blend(base, accent, 0.22))
        elif hit:
            painter.fillRect(rect, _blend(base, MATCH_COLOUR, 0.18))
        if current or previous:
            accent_colour = (
                palette.color(QPalette.ColorRole.HighlightedText) if selected else accent
            )
            painter.fillRect(
                QRect(rect.left(), rect.top(), ACCENT_WIDTH, rect.height()), accent_colour
            )
        if watched:
            painter.fillRect(
                QRect(rect.right() + 1 - ACCENT_WIDTH, rect.top(), ACCENT_WIDTH, rect.height()),
                WATCH_COLOUR,
            )

        text_role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        text_colour = palette.color(text_role)
        time_colour = QColor(text_colour)
        if not selected:
            time_colour.setAlpha(150)

        time_rect = QRect(
            rect.left() + PADDING + ACCENT_WIDTH,
            rect.top() + PADDING,
            self._time_width(),
            rect.height() - 2 * PADDING,
        )
        painter.setFont(self._time_font)
        painter.setPen(time_colour)
        painter.drawText(
            time_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            str(index.data(TimeTextRole) or ""),
        )  # fmt: skip
        painter.setFont(option.font)
        painter.setPen(text_colour)
        painter.drawText(
            self._text_rect(rect), Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop,
            str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
        )  # fmt: skip
        painter.restore()


def hit_html(
    hit: SearchHit, *, time_text: str, show_track: bool, dim: QColor, match: QColor
) -> str:
    """Rich text of a search hit: a header, the line before, the hit, the line after."""
    before, after = hit.context()
    dim_style = f"color: {dim.name()};"

    def lines(text: str) -> str:
        return "<br>".join(html.escape(line) for line in text.splitlines())

    header = html.escape(time_text)
    if show_track:
        header += " · " + html.escape(hit.track.label)
    parts = [f'<div style="{dim_style} font-size: small;">{header}</div>']
    parts += [f'<div style="{dim_style}">{lines(cue.plain)}</div>' for cue in before]
    text = hit.cue.plain
    marked: list[str] = []
    position = 0
    for start, end in hit.spans:
        marked.append(html.escape(text[position:start]))
        marked.append(
            f'<span style="background-color: {match.name()}; color: #000000;">'
            f"{html.escape(text[start:end])}</span>"
        )
        position = end
    marked.append(html.escape(text[position:]))
    parts.append("<div>" + "".join(marked).replace("\n", "<br>") + "</div>")
    parts += [f'<div style="{dim_style}">{lines(cue.plain)}</div>' for cue in after]
    return "".join(parts)


class HitDelegate(QStyledItemDelegate):
    """A search hit with the surrounding lines, the match highlighted."""

    def __init__(self, view: QAbstractItemView) -> None:
        super().__init__(view)
        self._view = view

    def _document(
        self, option: QStyleOptionViewItem, index: _Index, *, selected: bool = False
    ) -> QTextDocument:
        hit: SearchHit = index.data(HitRole)
        model = index.model()
        show_track = bool(getattr(model, "show_track", False))
        palette = option.palette
        # Context lines are a blend of the text and background colours, so
        # they stay readable on the selection colour too.
        if selected:
            text, background = QPalette.ColorRole.HighlightedText, QPalette.ColorRole.Highlight
            amount = 0.25
        else:
            text, background = QPalette.ColorRole.Text, QPalette.ColorRole.Base
            amount = 0.4
        dim = _blend(palette.color(text), palette.color(background), amount)
        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setDefaultFont(option.font)
        document.setHtml(
            hit_html(
                hit,
                time_text=str(index.data(TimeTextRole) or ""),
                show_track=show_track,
                dim=dim,
                match=MATCH_COLOUR,
            )
        )
        document.setTextWidth(max(40, self._view.viewport().width() - 2 * PADDING))
        return document

    def _note_rect(self, option: QStyleOptionViewItem, text: str) -> QRect:
        """Bounds of the wrapped "not listed" note, at the origin."""
        width = max(40, self._view.viewport().width() - 2 * PADDING)
        return QFontMetrics(option.font).boundingRect(
            QRect(0, 0, width, 100_000), Qt.TextFlag.TextWordWrap, text
        )

    def sizeHint(self, option: QStyleOptionViewItem, index: _Index) -> QSize:
        width = self._view.viewport().width()
        if index.data(HitRole) is None:  # the "not listed" note
            text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
            return QSize(width, self._note_rect(option, text).height() + 4 * PADDING)
        document = self._document(option, index)
        return QSize(width, round(document.size().height()) + 2 * PADDING)

    def _paint_note(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        palette = option.palette
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        painter.save()
        font = option.font
        font.setItalic(True)
        painter.setFont(font)
        # The note row is not selectable, so Qt hands over the disabled colours;
        # use the normal ones so it reads like the context lines.
        active = QPalette.ColorGroup.Active
        painter.setPen(
            _blend(
                palette.color(active, QPalette.ColorRole.Text),
                palette.color(active, QPalette.ColorRole.Base),
                0.4,
            )
        )
        rect = option.rect.adjusted(PADDING, 2 * PADDING, -PADDING, -2 * PADDING)
        painter.drawText(rect, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop, text)
        painter.restore()

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        if index.data(HitRole) is None:
            self._paint_note(painter, option, index)
            return
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        if selected:
            painter.fillRect(option.rect, option.palette.color(QPalette.ColorRole.Highlight))
        # Separator line between hits.
        line = QColor(option.palette.color(QPalette.ColorRole.Text))
        line.setAlpha(40)
        painter.fillRect(
            QRect(option.rect.left(), option.rect.bottom(), option.rect.width(), 1), line
        )
        document = self._document(option, index, selected=selected)
        painter.translate(option.rect.left() + PADDING, option.rect.top() + PADDING)
        context = QAbstractTextDocumentLayout.PaintContext()
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        context.palette.setColor(QPalette.ColorRole.Text, option.palette.color(role))
        document.documentLayout().draw(painter, context)
        painter.restore()
