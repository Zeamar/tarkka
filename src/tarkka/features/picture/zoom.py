# SPDX-License-Identifier: GPL-3.0-or-later
"""Zoom and pan of the picture: mouse and keyboard input, view state, automatic scaling."""

from __future__ import annotations

import enum
from dataclasses import replace

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent

from tarkka.core.picture import ScalingMode
from tarkka.core.player import Player
from tarkka.core.view import FIT, VideoView, ViewGeometry, zoom_steps
from tarkka.features.api import VideoSurface

#: Angle delta of one mouse wheel notch (Qt reports eighths of a degree).
WHEEL_NOTCH = 120
#: In automatic scaling, sharp pixels from this many screen pixels per video pixel on.
AUTO_SHARP_SCALE = 3.0


class ScalingChoice(enum.Enum):
    """The user's choice of scaling algorithm."""

    AUTO = "auto"
    SMOOTH = "smooth"
    SHARP = "sharp"


class ZoomController(QObject):
    """Keeps the zoom and pan of the picture and applies them to the player.

    Installed as an event filter on the video surface: the mouse wheel zooms
    towards the cursor, dragging with the left button pans, and the middle
    button returns to the fitted view. Double-clicks are left alone (they
    toggle fullscreen).

    The view is kept valid with :class:`~tarkka.core.view.ViewGeometry`. When
    the video area is resized, the same part of the frame stays visible (the
    zoom is relative to the fitted size), except at 1:1, which stays 1:1.
    Opening or closing a file returns to the fitted view.
    """

    #: The view was applied (also after a resize, when the visible part of
    #: the frame may change although the view does not). Argument: :class:`VideoView`.
    view_changed = Signal(object)
    #: The scaling choice changed. Argument: :class:`ScalingChoice`.
    scaling_choice_changed = Signal(object)
    #: The picture was set to 1:1 on request (not when 1:1 is kept on resize).
    actual_size_shown = Signal()

    def __init__(self, player: Player, surface: VideoSurface, parent: QObject | None = None):
        super().__init__(parent)
        self._player = player
        self._surface = surface
        self._view = FIT
        self._actual_size = False  # 1:1 chosen explicitly: kept on resize
        self._fit_scale = 1.0  # fit scale when the view was last applied
        self._drag_from: QPointF | None = None
        self._scaling_choice = ScalingChoice.AUTO
        self._applied_mode: ScalingMode | None = None
        player.file_loaded.connect(self._on_new_video)
        player.media_closed.connect(self._on_new_video)
        player.video_size_changed.connect(self._on_new_video)

    # -- state ---------------------------------------------------------------------

    @property
    def view(self) -> VideoView:
        return self._view

    @property
    def scaling_choice(self) -> ScalingChoice:
        return self._scaling_choice

    def geometry(self) -> ViewGeometry | None:
        """Zoom arithmetic for the current video and video area, or None without video."""
        size = self._player.video_size
        if size is None:
            return None
        ratio = self._surface.device_pixel_ratio()
        area = self._surface.size()
        geometry = ViewGeometry(size[0], size[1], area.width() * ratio, area.height() * ratio)
        return geometry if geometry.valid else None

    def scale(self) -> float | None:
        """Screen pixels per video pixel as currently shown, or None without video."""
        geometry = self.geometry()
        return geometry.scale_of(self._view) if geometry is not None else None

    # -- commands ------------------------------------------------------------------

    def zoom_in(self) -> None:
        self.zoom_by(1.0)

    def zoom_out(self) -> None:
        self.zoom_by(-1.0)

    def zoom_by(self, steps: float, position: QPointF | None = None) -> None:
        """Zoom by wheel steps (negative zooms out) towards ``position`` (logical pixels)."""
        geometry = self.geometry()
        if geometry is None:
            return
        anchor = self._output_point(position) if position is not None else None
        self._actual_size = False
        self._set_view(geometry.zoom(self._view, zoom_steps(steps), anchor), geometry)

    def fit(self) -> None:
        self._actual_size = False
        self._set_view(FIT, self.geometry())

    def actual_size(self) -> None:
        """One video pixel per screen pixel, around the current centre."""
        geometry = self.geometry()
        if geometry is None:
            return
        self._actual_size = True
        self._set_view(geometry.with_scale(self._view, 1.0), geometry)
        self.actual_size_shown.emit()

    def pan_by(self, dx: float, dy: float) -> None:
        """Move the picture by (dx, dy) logical pixels."""
        geometry = self.geometry()
        if geometry is None:
            return
        ratio = self._surface.device_pixel_ratio()
        self._set_view(geometry.pan(self._view, dx * ratio, dy * ratio), geometry)

    def center_on(self, frame_x: float, frame_y: float) -> None:
        """Show this frame point (fractions of the frame) at the centre."""
        geometry = self.geometry()
        if geometry is None:
            return
        self._set_view(geometry.centered_on(self._view, frame_x, frame_y), geometry)

    def set_scaling_choice(self, choice: ScalingChoice) -> None:
        if choice is not self._scaling_choice:
            self._scaling_choice = choice
            self.scaling_choice_changed.emit(choice)
        self._apply_scaling_mode(self.geometry())

    # -- applying --------------------------------------------------------------------

    def _set_view(self, view: VideoView, geometry: ViewGeometry | None) -> None:
        if geometry is None:
            view = FIT
        else:
            self._fit_scale = geometry.fit_scale
        changed = view != self._view
        self._view = view
        if changed or view != self._player.video_view:
            self._player.set_video_view(view)
        self._apply_scaling_mode(geometry)
        self._update_cursor(geometry)
        self.view_changed.emit(view)

    def _apply_scaling_mode(self, geometry: ViewGeometry | None) -> None:
        if self._scaling_choice is ScalingChoice.SHARP:
            mode = ScalingMode.SHARP
        elif self._scaling_choice is ScalingChoice.SMOOTH:
            mode = ScalingMode.SMOOTH
        else:
            scale = geometry.scale_of(self._view) if geometry is not None else 1.0
            sharp = scale >= AUTO_SHARP_SCALE * (1 - 1e-9)
            mode = ScalingMode.SHARP if sharp else ScalingMode.SMOOTH
        if mode is not self._applied_mode:
            self._applied_mode = mode
            self._player.set_scaling_mode(mode)

    def _update_cursor(self, geometry: ViewGeometry | None) -> None:
        if self._drag_from is not None:
            self._surface.set_cursor(Qt.CursorShape.ClosedHandCursor)
        elif geometry is not None and geometry.is_cropped(self._view):
            self._surface.set_cursor(Qt.CursorShape.OpenHandCursor)
        else:
            self._surface.set_cursor(None)

    def _on_new_video(self, *_args: object) -> None:
        self._drag_from = None
        self.fit()

    def _on_resize(self) -> None:
        geometry = self.geometry()
        if geometry is None:
            self._set_view(FIT, None)
            return
        view = self._view
        if view.scale is not None and not self._actual_size and self._fit_scale > 0:
            # Keep the same part of the frame visible: scale with the fitted size.
            view = replace(view, scale=view.scale * geometry.fit_scale / self._fit_scale)
        self._set_view(geometry.clamp(view), geometry)

    def _output_point(self, position: QPointF) -> tuple[float, float]:
        ratio = self._surface.device_pixel_ratio()
        return position.x() * ratio, position.y() * ratio

    # -- mouse -------------------------------------------------------------------------

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        if kind == QEvent.Type.Wheel:
            assert isinstance(event, QWheelEvent)
            return self._on_wheel(event)
        if kind == QEvent.Type.MouseButtonPress:
            assert isinstance(event, QMouseEvent)
            return self._on_press(event)
        if kind == QEvent.Type.MouseMove and self._drag_from is not None:
            assert isinstance(event, QMouseEvent)
            position = event.position()
            delta = position - self._drag_from
            self._drag_from = position
            self.pan_by(delta.x(), delta.y())
        elif kind == QEvent.Type.MouseButtonRelease and self._drag_from is not None:
            assert isinstance(event, QMouseEvent)
            if event.button() == Qt.MouseButton.LeftButton:
                self._drag_from = None
                self._update_cursor(self.geometry())
        elif kind == QEvent.Type.Resize:
            self._on_resize()
        return False

    def _on_wheel(self, event: QWheelEvent) -> bool:
        if self.geometry() is None:
            return False
        steps = event.angleDelta().y() / WHEEL_NOTCH
        if steps:
            self.zoom_by(steps, event.position())
        return True

    def _on_press(self, event: QMouseEvent) -> bool:
        geometry = self.geometry()
        if geometry is None:
            return False
        if event.button() == Qt.MouseButton.MiddleButton:
            self.fit()
            return True
        if event.button() == Qt.MouseButton.LeftButton and geometry.is_cropped(self._view):
            self._drag_from = event.position()
            self._update_cursor(geometry)
        # Not consumed: a click still gives the video keyboard focus.
        return False
