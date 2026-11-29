# SPDX-License-Identifier: GPL-3.0-or-later
"""The Picture panel: zoom buttons, scaling choice and image adjustment sliders."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tarkka.core.picture import (
    ADJUSTMENT_MAX,
    ADJUSTMENT_MIN,
    ADJUSTMENT_NEUTRAL,
    Adjustment,
)
from tarkka.core.player import Player
from tarkka.features.picture.overview import format_scale
from tarkka.features.picture.zoom import ScalingChoice, ZoomController

SCALING_BUTTONS = (
    (ScalingChoice.AUTO, "Auto", "Smooth scaling, sharp pixels from 3:1 on"),
    (ScalingChoice.SMOOTH, "Smooth", "High-quality interpolation at every zoom"),
    (ScalingChoice.SHARP, "Sharp", "Nearest neighbour: every video pixel a sharp block"),
)
SLIDER_PAGE_STEP = 10


def format_adjustment(value: float) -> str:
    rounded = round(value)
    return f"{rounded:+d}" if rounded else "0"


def _button(text: str, tooltip: str, slot: Callable[[], object] | None = None) -> QToolButton:
    button = QToolButton()
    button.setText(text)
    button.setToolTip(tooltip)
    # Panel controls never take keyboard focus: Space and the other
    # single-key shortcuts must keep reaching the player.
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if slot is not None:
        button.clicked.connect(lambda _checked=False: slot())
    return button


class AdjustmentRow:
    """Label, slider, value and reset button of one adjustment."""

    def __init__(self, kind: Adjustment, on_change: Callable[[Adjustment, float], None]) -> None:
        self.kind = kind
        self.label = QLabel(kind.label)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(round(ADJUSTMENT_MIN), round(ADJUSTMENT_MAX))
        self.slider.setPageStep(SLIDER_PAGE_STEP)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setToolTip(f"{kind.label} ({round(ADJUSTMENT_MIN)} to {round(ADJUSTMENT_MAX)})")
        self.value = QLabel("0")
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value.setMinimumWidth(self.value.fontMetrics().horizontalAdvance("+100") + 4)
        self.reset = _button("↺", f"Reset {kind.label.lower()}")
        self.reset.clicked.connect(lambda _checked=False: on_change(kind, ADJUSTMENT_NEUTRAL))
        self.slider.valueChanged.connect(lambda value: on_change(kind, float(value)))
        self.show_value(ADJUSTMENT_NEUTRAL)

    def show_value(self, value: float) -> None:
        with QSignalBlocker(self.slider):
            self.slider.setValue(round(value))
        self.value.setText(format_adjustment(value))
        # An enabled reset button shows at a glance which adjustments are in use.
        self.reset.setEnabled(round(value) != ADJUSTMENT_NEUTRAL)


class PicturePanel(QWidget):
    """Zoom readout and buttons, scaling choice, and the image adjustments.

    The adjustments apply live through the player. Values the player reports
    back are shown, except stale ones that arrive while a newer value the
    panel asked for is still on its way (they would make a dragged slider
    jump back).
    """

    def __init__(
        self,
        player: Player,
        zoom: ZoomController,
        choose_scaling: Callable[[ScalingChoice], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._player = player
        self._zoom = zoom
        self._pending: dict[Adjustment, float] = {}

        # -- view ------------------------------------------------------------------
        self._zoom_label = QLabel()
        self._fit_button = _button("Fit", "Fit the whole frame into the window (0)", zoom.fit)
        self._actual_button = _button(
            "1:1", "One video pixel per screen pixel (1)", zoom.actual_size
        )
        self._scaling_group = QButtonGroup(self)
        self._scaling_group.setExclusive(True)
        self._scaling_buttons: dict[ScalingChoice, QToolButton] = {}
        scaling_row = QHBoxLayout()
        scaling_row.setSpacing(2)
        scaling_row.addWidget(QLabel("Scaling"))
        scaling_row.addStretch(1)
        for choice, text, tooltip in SCALING_BUTTONS:
            button = _button(text, tooltip, lambda choice=choice: choose_scaling(choice))
            button.setCheckable(True)
            self._scaling_group.addButton(button)
            self._scaling_buttons[choice] = button
            scaling_row.addWidget(button)

        zoom_row = QHBoxLayout()
        zoom_row.addWidget(QLabel("Zoom"))
        zoom_row.addWidget(self._zoom_label, 1)
        zoom_row.addWidget(self._fit_button)
        zoom_row.addWidget(self._actual_button)
        view_box = QGroupBox("View")
        view_layout = QVBoxLayout(view_box)
        view_layout.addLayout(zoom_row)
        view_layout.addLayout(scaling_row)

        # -- adjustments -------------------------------------------------------------
        self._rows = {kind: AdjustmentRow(kind, self._request) for kind in Adjustment}
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        for row_index, row in enumerate(self._rows.values()):
            grid.addWidget(row.label, row_index, 0)
            grid.addWidget(row.slider, row_index, 1)
            grid.addWidget(row.value, row_index, 2)
            grid.addWidget(row.reset, row_index, 3)
        self._reset_all = _button("Reset all", "Reset all image adjustments", self.reset_all)
        reset_row = QHBoxLayout()
        reset_row.addStretch(1)
        reset_row.addWidget(self._reset_all)
        adjust_box = QGroupBox("Adjustments")
        adjust_layout = QVBoxLayout(adjust_box)
        adjust_layout.addLayout(grid)
        adjust_layout.addLayout(reset_row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(view_box)
        layout.addWidget(adjust_box)
        # Take only the height the controls need; the transcript gets the rest.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

        for kind in Adjustment:
            self._rows[kind].show_value(player.adjustment(kind))
        self._update_reset_all()
        player.adjustment_changed.connect(self._on_adjustment_changed)
        zoom.view_changed.connect(self.update_zoom)
        zoom.scaling_choice_changed.connect(self._show_scaling_choice)
        self._show_scaling_choice(zoom.scaling_choice)
        self.update_zoom()

    # -- public ------------------------------------------------------------------------

    def row(self, kind: Adjustment) -> AdjustmentRow:
        return self._rows[kind]

    @property
    def zoom_text(self) -> str:
        return self._zoom_label.text()

    def scaling_button(self, choice: ScalingChoice) -> QToolButton:
        return self._scaling_buttons[choice]

    def reset_all(self) -> None:
        for kind in Adjustment:
            self._request(kind, ADJUSTMENT_NEUTRAL)

    def update_zoom(self, *_args: object) -> None:
        scale = self._zoom.scale()
        has_video = scale is not None
        for button in (self._fit_button, self._actual_button):
            button.setEnabled(has_video)
        if scale is None:
            self._zoom_label.setText("No video")
        elif self._zoom.view.fits:
            self._zoom_label.setText(f"Fit ({format_scale(scale)})")
        else:
            self._zoom_label.setText(format_scale(scale))

    # -- internals ---------------------------------------------------------------------

    def _request(self, kind: Adjustment, value: float) -> None:
        self._rows[kind].show_value(value)
        self._update_reset_all()
        if value != self._player.adjustment(kind):
            self._pending[kind] = value
        self._player.set_adjustment(kind, value)

    def _on_adjustment_changed(self, kind: Adjustment, value: float) -> None:
        pending = self._pending.get(kind)
        if pending is not None:
            if value != pending:
                return  # stale: an older value than the one just asked for
            del self._pending[kind]
        self._rows[kind].show_value(value)
        self._update_reset_all()

    def _update_reset_all(self) -> None:
        self._reset_all.setEnabled(any(row.reset.isEnabled() for row in self._rows.values()))

    def _show_scaling_choice(self, choice: ScalingChoice) -> None:
        self._scaling_buttons[choice].setChecked(True)
