# SPDX-License-Identifier: GPL-3.0-or-later
"""The waveform overview: the loudness of the whole file on the timeline strip (ADR 0029).

The levels come from :class:`~tarkka.core.loudness.store.LoudnessStore`,
which measures them with FFmpeg only while the lane is shown. They are drawn
in dB from the centre line outwards, the peak lighter and the RMS level
darker, so that a quiet recording's speech still stands out from its pauses.
"""

from __future__ import annotations

from PySide6.QtCore import QLineF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QApplication

from tarkka.core.loudness.levels import Levels, decode_db
from tarkka.core.loudness.store import LoudnessStatus, LoudnessStore
from tarkka.features.api import Feature, FeatureContext, TimelineLane

KEY_UNDER_VIDEO = "under_video"
#: The centre line is this many dB below full scale; quieter is not drawn.
RANGE_DB = 60.0
#: Lanes lower than this (the strip's overview) get no status text.
MIN_TEXT_HEIGHT = 30
MEASURING = "Measuring the waveform…"
#: Opacity of the peak and of the RMS level, drawn in the palette's text colour.
PEAK_ALPHA = 90
RMS_ALPHA = 210


def level_height(level: int, half_height: float) -> float:
    """How far from the centre line a level byte reaches, in pixels."""
    fraction = (decode_db(level) + RANGE_DB) / RANGE_DB
    return min(1.0, max(0.0, fraction)) * half_height


def waveform_lines(
    levels: Levels, rect: QRectF, start: float, end: float
) -> tuple[list[QLineF], list[QLineF]]:
    """One vertical line per pixel column for the peaks, and one for the RMS levels."""
    width = int(rect.width())
    peaks: list[QLineF] = []
    rms_lines: list[QLineF] = []
    if width <= 0 or end <= start or not len(levels):
        return peaks, rms_lines
    centre = rect.center().y()
    half = rect.height() / 2 - 1
    step = (end - start) / width
    for column in range(width):
        moment = start + column * step
        peak, rms = levels.loudest(moment, moment + step)
        x = rect.left() + column + 0.5
        if peak:
            reach = level_height(peak, half)
            peaks.append(QLineF(x, centre - reach, x, centre + reach))
        if rms:
            reach = level_height(rms, half)
            rms_lines.append(QLineF(x, centre - reach, x, centre + reach))
    return peaks, rms_lines


class WaveformFeature(Feature):
    """The waveform lane, and View → Waveform for showing it under videos.

    Media without a moving picture always shows it, in the picture area.
    """

    id = "waveform"
    title = "Waveform"

    def __init__(self) -> None:
        self._context: FeatureContext | None = None
        self.store: LoudnessStore | None = None
        self.lane: TimelineLane | None = None

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        player = context.player
        self.store = LoudnessStore(player)
        self.lane = context.add_timeline_lane(self.paint)
        self.action = context.add_action(
            "&Waveform", self._toggle, menu="View", shortcuts=["W"], checkable=True
        )
        self.action.setChecked(bool(context.settings.value(KEY_UNDER_VIDEO, False, bool)))
        self.store.changed.connect(self.lane.update)
        player.media_info_changed.connect(self._update_visibility)
        player.file_loaded.connect(self._update_visibility)
        player.media_closed.connect(self._update_visibility)
        self._update_visibility()

    def deactivate(self) -> None:
        if self.store is not None:
            self.store.shutdown()

    @property
    def under_video(self) -> bool:
        """Whether the waveform is shown under videos (View → Waveform)."""
        return self.action.isChecked()

    def _toggle(self) -> None:
        assert self._context is not None
        self._context.settings.set_value(KEY_UNDER_VIDEO, self.under_video)
        self._update_visibility()
        info = self._context.player.media_info
        if info is not None and not info.has_moving_picture:
            # Without a picture the waveform stays; say what changed.
            state = "on" if self.under_video else "off"
            self._context.show_message(f"Waveform under videos: {state}")

    def _update_visibility(self) -> None:
        assert self._context is not None and self.lane is not None and self.store is not None
        player = self._context.player
        info = player.media_info
        visible = (
            player.has_media
            and info is not None
            and (self.under_video or not info.has_moving_picture)
        )
        self.lane.set_visible(visible)
        self.store.set_enabled(visible)

    # -- drawing ---------------------------------------------------------------------

    def paint(self, painter: QPainter, rect: QRectF, start: float, end: float) -> None:
        """Draw the levels from ``start`` to ``end`` into ``rect`` (a :class:`LanePainter`)."""
        assert self.store is not None
        palette = QApplication.palette()
        text = palette.color(QPalette.ColorRole.Text)
        painter.fillRect(
            QRectF(rect.left(), rect.center().y(), rect.width(), 1),
            palette.color(QPalette.ColorRole.Mid),
        )
        peaks, rms_lines = waveform_lines(self.store.levels, rect, start, end)
        for lines, alpha in ((peaks, PEAK_ALPHA), (rms_lines, RMS_ALPHA)):
            if lines:
                colour = QColor(text)
                colour.setAlpha(alpha)
                painter.setPen(QPen(colour, 1))
                painter.drawLines(lines)
        status = self.status_text()
        if status and rect.height() >= MIN_TEXT_HEIGHT:
            painter.setPen(palette.color(QPalette.ColorRole.PlaceholderText))
            painter.drawText(
                rect.adjusted(8, 4, -8, -4),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                status,
            )

    def status_text(self) -> str:
        """What the lane says besides the levels: progress, or why there are none."""
        assert self.store is not None and self._context is not None
        store = self.store
        if store.status is LoudnessStatus.MEASURING:
            duration = self._context.player.duration
            if store.levels.measured_until > 0 and duration > 0:
                done = min(99, int(store.levels.measured_until / duration * 100))
                return f"{MEASURING} {done} %"
            return MEASURING
        if store.status in (
            LoudnessStatus.UNAVAILABLE,
            LoudnessStatus.FAILED,
            LoudnessStatus.NO_AUDIO,
        ):
            return store.message
        return ""
