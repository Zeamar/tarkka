# SPDX-License-Identifier: GPL-3.0-or-later
"""The waveform overview: the loudness of the whole file on the timeline strip (ADR 0029).

The levels come from :class:`~tarkka.core.loudness.store.LoudnessStore`,
which measures them with FFmpeg only while the lane is shown. They are drawn
from the centre line outwards, the peak lighter and the RMS level darker. The
scale (:mod:`tarkka.core.loudness.scale`) is chosen with a right-click on
the waveform: by default a decibel scale from the file's own background up
to its loudest moments, so the background is nearly flat and speech stands
out. A low lane draws both in one tone: there the lighter band would be a few
pixels wide and look like a blurred edge (see :func:`tone_alphas`).
"""

from __future__ import annotations

import contextlib
from collections.abc import Sequence

from PySide6.QtCore import QLineF, QRectF, Qt
from PySide6.QtGui import QAction, QActionGroup, QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QApplication

from tarkka.core.loudness.levels import Levels
from tarkka.core.loudness.scale import Span, WaveformScale, file_span, reaches
from tarkka.core.loudness.store import LoudnessStatus, LoudnessStore
from tarkka.features.api import Feature, FeatureContext, TimelineLane

KEY_UNDER_VIDEO = "under_video"
KEY_SCALE = "scale"
#: The scales in the waveform's menu, in order.
SCALE_TEXTS = {
    WaveformScale.CONTRAST: "Automatic contrast",
    WaveformScale.LINEAR: "Linear amplitude",
    WaveformScale.DECIBELS: "Fixed decibels (-60 to 0 dB)",
}
#: Lanes lower than this (the strip's overview) get no status text.
MIN_TEXT_HEIGHT = 30
MEASURING = "Measuring the waveform…"
#: Opacity of the peak and of the RMS level, drawn in the palette's text colour.
PEAK_ALPHA = 90
RMS_ALPHA = 210
#: Lanes up to this height draw the peak in the RMS level's tone: the lighter
#: band, about 7 % of the height on each side, would be a few pixels wide.
ONE_TONE_UP_TO = 120
#: From this height the two tones are drawn in full; in between the peak's
#: tone fades from the RMS level's to its own, so it does not pop in.
TWO_TONES_FROM = 220


def tone_alphas(height: float) -> tuple[int, int]:
    """Opacity of the peak lines and of the RMS lines drawn over them, for a lane height.

    The RMS lines are drawn over the peak lines, so where they overlap the
    tone is that of both together. That tone stays the same at every
    height; only the band of the peak beyond the RMS level fades from it to
    the lighter tone.
    """
    core = 1 - (1 - PEAK_ALPHA / 255) * (1 - RMS_ALPHA / 255)
    fraction = (height - ONE_TONE_UP_TO) / (TWO_TONES_FROM - ONE_TONE_UP_TO)
    fraction = min(1.0, max(0.0, fraction))
    fraction = fraction * fraction * (3 - 2 * fraction)  # eases in and out of the fade
    peak = core + (PEAK_ALPHA / 255 - core) * fraction
    rms = 1 - (1 - core) / (1 - peak)
    return round(peak * 255), round(max(0.0, rms) * 255)


def waveform_lines(
    levels: Levels, rect: QRectF, start: float, end: float, reach: Sequence[float]
) -> tuple[list[QLineF], list[QLineF]]:
    """One vertical line per pixel column for the peaks, and one for the RMS levels.

    ``reach`` is the reach of each level byte (:func:`~tarkka.core.loudness.scale.reaches`).
    """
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
        if reach[peak]:
            pixels = reach[peak] * half
            peaks.append(QLineF(x, centre - pixels, x, centre + pixels))
        if reach[rms]:
            pixels = reach[rms] * half
            rms_lines.append(QLineF(x, centre - pixels, x, centre + pixels))
    return peaks, rms_lines


class WaveformFeature(Feature):
    """The waveform lane, and View → Waveform for showing it under videos.

    Media without a moving picture always shows it, in the picture area. A
    right-click on it chooses the scale.
    """

    id = "waveform"
    title = "Waveform"

    def __init__(self) -> None:
        self._context: FeatureContext | None = None
        self.store: LoudnessStore | None = None
        self.lane: TimelineLane | None = None
        self.scale = WaveformScale.CONTRAST
        self.scale_actions: dict[WaveformScale, QAction] = {}
        #: The reaches last worked out, for this scale and span.
        self._reach: tuple[WaveformScale, Span, list[float]] | None = None

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        player = context.player
        self.store = LoudnessStore(player)
        self.lane = context.add_timeline_lane(self.paint)
        self.action = context.add_action(
            "&Waveform", self._toggle, menu="View", shortcuts=["W"], checkable=True
        )
        self.action.setChecked(bool(context.settings.value(KEY_UNDER_VIDEO, False, bool)))
        with contextlib.suppress(ValueError):  # a scale this version does not know
            self.scale = WaveformScale(context.settings.value(KEY_SCALE, self.scale.value, str))
        group = QActionGroup(context.parent_widget)
        for scale, text in SCALE_TEXTS.items():
            action = QAction(text, group, checkable=True)
            action.setChecked(scale is self.scale)
            action.triggered.connect(lambda _checked=False, scale=scale: self.set_scale(scale))
            self.scale_actions[scale] = action
        self.lane.set_menu_actions(list(self.scale_actions.values()))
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

    def set_scale(self, scale: WaveformScale) -> None:
        """Draw the waveform on ``scale`` from now on, and remember it."""
        assert self._context is not None and self.lane is not None
        self.scale = scale
        self.scale_actions[scale].setChecked(True)
        self._context.settings.set_value(KEY_SCALE, scale.value)
        self.lane.update()

    def reach(self) -> list[float]:
        """The reach of each level byte on the chosen scale, fitted to the levels so far."""
        assert self.store is not None
        levels = self.store.levels
        span = file_span(levels.peak_counts(), levels.rms_counts())
        if self._reach is None or self._reach[:2] != (self.scale, span):
            self._reach = (self.scale, span, reaches(self.scale, span))
        return self._reach[2]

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
        peaks, rms_lines = waveform_lines(self.store.levels, rect, start, end, self.reach())
        peak_alpha, rms_alpha = tone_alphas(rect.height())
        for lines, alpha in ((peaks, peak_alpha), (rms_lines, rms_alpha)):
            if lines and alpha:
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
