# SPDX-License-Identifier: GPL-3.0-or-later
"""The Audio panel: the equalizer's sliders (ADR 0025)."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.equalizer import (
    EQUALIZER_BANDS,
    FLAT,
    GAIN_MAX_DB,
    GAIN_MIN_DB,
    format_gain,
    is_flat,
)
from tarkka.core.player import Player

SLIDER_MIN_HEIGHT = 150
#: Tick marks every 6 dB: -12, -6, 0, +6, +12.
TICK_INTERVAL_DB = 6
PAGE_STEP_DB = 3


class AudioPanel(QWidget):
    """One vertical slider per equalizer band, its gain above it, and Reset.

    The gains apply live through the player and follow what it reports.
    """

    def __init__(self, player: Player, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._player = player
        self._sliders: list[QSlider] = []
        self._values: list[QLabel] = []

        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        widest = self.fontMetrics().horizontalAdvance("+12")
        for column, band in enumerate(EQUALIZER_BANDS):
            value = QLabel("0")
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value.setMinimumWidth(widest + 4)
            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(round(GAIN_MIN_DB), round(GAIN_MAX_DB))
            slider.setPageStep(PAGE_STEP_DB)
            slider.setTickPosition(QSlider.TickPosition.TicksBothSides)
            slider.setTickInterval(TICK_INTERVAL_DB)
            slider.setMinimumHeight(SLIDER_MIN_HEIGHT)
            # Panel controls never take keyboard focus: Space and the other
            # single-key shortcuts must keep reaching the player.
            slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            slider.setToolTip(
                f"{band.description} ({round(GAIN_MIN_DB):+d} to {round(GAIN_MAX_DB):+d} dB)"
            )
            slider.valueChanged.connect(lambda db, index=column: self._request(index, db))
            name = QLabel(band.label)
            name.setAlignment(Qt.AlignmentFlag.AlignCenter)
            name.setToolTip(band.description)
            grid.addWidget(value, 0, column, Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(slider, 1, column, Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(name, 2, column, Qt.AlignmentFlag.AlignHCenter)
            self._sliders.append(slider)
            self._values.append(value)

        self._reset = QToolButton()
        self._reset.setText("Reset")
        self._reset.setToolTip("Set every band to 0 dB")
        self._reset.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._reset.clicked.connect(lambda _checked=False: self.reset())
        unit = QLabel("dB")
        footer = QHBoxLayout()
        footer.addWidget(unit)
        footer.addStretch(1)
        footer.addWidget(self._reset)

        box = QGroupBox("Equalizer")
        box_layout = QVBoxLayout(box)
        box_layout.addLayout(grid)
        box_layout.addLayout(footer)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        # At the bottom: right above the tab bar where the panel was chosen,
        # and next to the Picture panel below it.
        layout.addStretch(1)
        layout.addWidget(box)

        self._show(player.equalizer_gains)
        player.equalizer_changed.connect(self._show)

    # -- public ------------------------------------------------------------------------

    def slider(self, index: int) -> QSlider:
        return self._sliders[index]

    def value_text(self, index: int) -> str:
        return self._values[index].text()

    @property
    def reset_button(self) -> QToolButton:
        return self._reset

    def reset(self) -> None:
        self._player.set_equalizer_gains(FLAT)

    # -- internals ---------------------------------------------------------------------

    def _request(self, index: int, db: int) -> None:
        gains = list(self._player.equalizer_gains)
        gains[index] = float(db)
        self._player.set_equalizer_gains(gains)

    def _show(self, gains: Sequence[float]) -> None:
        for slider, value, gain in zip(self._sliders, self._values, gains, strict=True):
            with QSignalBlocker(slider):
                slider.setValue(round(gain))
            value.setText(format_gain(gain))
        # An enabled Reset shows at a glance that the equalizer is in use.
        self._reset.setEnabled(not is_flat(gains))
