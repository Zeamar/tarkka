# SPDX-License-Identifier: GPL-3.0-or-later
"""The Audio panel: clean-up filters and the equalizer (ADR 0025, 0027)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.audio_cleanup import (
    MAINS_FREQUENCIES,
    RUMBLE_CUTOFF_HZ,
    AudioCleanup,
    NoiseReduction,
)
from tarkka.core.equalizer import (
    EQUALIZER_BANDS,
    EQUALIZER_PRESETS,
    FLAT,
    GAIN_MAX_DB,
    GAIN_MIN_DB,
    format_gain,
    is_flat,
    matching_preset,
)
from tarkka.core.player import Player

SLIDER_MIN_HEIGHT = 150
#: Tick marks every 6 dB: -12, -6, 0, +6, +12.
TICK_INTERVAL_DB = 6
PAGE_STEP_DB = 3
#: Shown in the preset box when the gains are no preset's.
CUSTOM_PRESET = "Custom"
NOISE_REDUCTION_NAMES = {
    NoiseReduction.OFF: "Off",
    NoiseReduction.LIGHT: "Light",
    NoiseReduction.STRONG: "Strong",
}


class AudioPanel(QWidget):
    """The clean-up filters, then the equalizer: presets, one slider per band, Reset.

    Everything applies live through the player and follows what it reports.
    """

    def __init__(self, player: Player, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._player = player
        self._sliders: list[QSlider] = []
        self._values: list[QLabel] = []
        self._hum_choices: list[int | None] = [None, *MAINS_FREQUENCIES]
        self._noise_choices = list(NoiseReduction)

        cleanup_box = self._build_cleanup_box()

        self._preset = QComboBox()
        for index, preset in enumerate(EQUALIZER_PRESETS):
            self._preset.addItem(preset.name)
            self._preset.setItemData(index, preset.description, Qt.ItemDataRole.ToolTipRole)
        self._preset.setPlaceholderText(CUSTOM_PRESET)
        self._preset.setToolTip("Gains for listening. Moving a slider makes them custom.")
        self._preset.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._preset.activated.connect(self._choose_preset)
        presets = QHBoxLayout()
        presets.addWidget(QLabel("Preset:"))
        presets.addWidget(self._preset, 1)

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
        box_layout.addLayout(presets)
        box_layout.addLayout(grid)
        box_layout.addLayout(footer)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        # At the bottom: right above the tab bar where the panel was chosen,
        # and next to the Picture panel below it.
        layout.addStretch(1)
        layout.addWidget(cleanup_box)
        layout.addWidget(box)

        self._show(player.equalizer_gains)
        player.equalizer_changed.connect(self._show)
        self._show_cleanup(player.audio_cleanup)
        player.audio_cleanup_changed.connect(self._show_cleanup)

    def _build_cleanup_box(self) -> QGroupBox:
        self._rumble = QCheckBox(f"Cut below {RUMBLE_CUTOFF_HZ} Hz")
        self._rumble.setToolTip(
            "Removes low rumble such as traffic, wind and handling noise. "
            "Voices are hardly affected."
        )
        self._rumble.clicked.connect(lambda on: self._request_cleanup(rumble=on))

        self._hum = QComboBox()
        for hz in self._hum_choices:
            self._hum.addItem("Off" if hz is None else f"{hz} Hz")
        self._hum.setToolTip(
            "Removes the hum of mains electricity and its overtones. Mains "
            "electricity is 50 Hz in most of the world, 60 Hz in the Americas "
            "and parts of Asia."
        )
        self._hum.activated.connect(lambda i: self._request_cleanup(hum=self._hum_choices[i]))

        self._noise = QComboBox()
        for level in self._noise_choices:
            self._noise.addItem(NOISE_REDUCTION_NAMES[level])
        self._noise.setToolTip(
            "Reduces steady background noise such as hiss. Strong reduction can "
            "make the sound dull and quiet voices quieter."
        )
        self._noise.activated.connect(lambda i: self._request_cleanup(noise=self._noise_choices[i]))

        box = QGroupBox("Clean-up")
        form = QFormLayout(box)
        for label, control in (
            ("Rumble:", self._rumble),
            ("Mains hum:", self._hum),
            ("Noise reduction:", self._noise),
        ):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            form.addRow(label, control)
        return box

    # -- public ------------------------------------------------------------------------

    def slider(self, index: int) -> QSlider:
        return self._sliders[index]

    def value_text(self, index: int) -> str:
        return self._values[index].text()

    @property
    def reset_button(self) -> QToolButton:
        return self._reset

    @property
    def preset_box(self) -> QComboBox:
        return self._preset

    @property
    def rumble_box(self) -> QCheckBox:
        return self._rumble

    @property
    def hum_box(self) -> QComboBox:
        return self._hum

    @property
    def noise_box(self) -> QComboBox:
        return self._noise

    def reset(self) -> None:
        self._player.set_equalizer_gains(FLAT)

    # -- internals ---------------------------------------------------------------------

    def _request(self, index: int, db: int) -> None:
        gains = list(self._player.equalizer_gains)
        gains[index] = float(db)
        self._player.set_equalizer_gains(gains)

    def _choose_preset(self, index: int) -> None:
        self._player.set_equalizer_gains(EQUALIZER_PRESETS[index].gains)

    def _request_cleanup(self, **changes: object) -> None:
        self._player.set_audio_cleanup(replace(self._player.audio_cleanup, **changes))

    def _show_cleanup(self, cleanup: AudioCleanup) -> None:
        # Changed only by the user: these widgets' signals do not fire here.
        self._rumble.setChecked(cleanup.rumble)
        self._hum.setCurrentIndex(self._hum_choices.index(cleanup.hum))
        self._noise.setCurrentIndex(self._noise_choices.index(cleanup.noise))

    def _show(self, gains: Sequence[float]) -> None:
        for slider, value, gain in zip(self._sliders, self._values, gains, strict=True):
            with QSignalBlocker(slider):
                slider.setValue(round(gain))
            value.setText(format_gain(gain))
        preset = matching_preset(gains)
        self._preset.setCurrentIndex(-1 if preset is None else EQUALIZER_PRESETS.index(preset))
        # An enabled Reset shows at a glance that the equalizer is in use.
        self._reset.setEnabled(not is_flat(gains))
