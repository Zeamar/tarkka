# SPDX-License-Identifier: GPL-3.0-or-later
"""Transport controls: play/pause, stop, seek bar, time, volume and fullscreen.

The control bar never talks to the player directly. It emits requests and is
updated through its setters, which keeps it independent of the engine.
"""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QFontDatabase, QIcon
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QSlider, QStyle, QToolButton, QWidget

from tarkka.core.timefmt import UNKNOWN_TIME, format_time, needs_hours
from tarkka.ui.seek_slider import SeekSlider


class ControlBar(QWidget):
    play_pause_clicked = Signal()
    stop_clicked = Signal()
    #: Seconds, and whether the seek must be exact (False while scrubbing).
    seek_requested = Signal(float, bool)
    volume_changed = Signal(int)
    mute_toggled = Signal(bool)
    fullscreen_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._show_hours = False
        self._paused = True

        self._play_button = self._tool_button(self.play_pause_clicked.emit)
        self._stop_button = self._tool_button(self.stop_clicked.emit)
        self._stop_button.setIcon(
            self._icon("media-playback-stop", QStyle.StandardPixmap.SP_MediaStop)
        )
        self._stop_button.setToolTip("Stop (S)")

        time_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self._position_label = QLabel(UNKNOWN_TIME)
        self._duration_label = QLabel(UNKNOWN_TIME)
        for label in (self._position_label, self._duration_label):
            label.setFont(time_font)

        self._seek_slider = SeekSlider()
        self._seek_slider.sliderMoved.connect(self._on_slider_moved)
        self._seek_slider.sliderReleased.connect(self._on_slider_released)

        self._mute_button = self._tool_button(None)
        self._mute_button.setCheckable(True)
        self._mute_button.toggled.connect(self._on_mute_toggled)
        self._update_mute_icon(False)

        self._volume_slider = QSlider(Qt.Orientation.Horizontal)
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setFixedWidth(110)
        self._volume_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._volume_slider.setToolTip("Volume (Up/Down)")
        self._volume_slider.valueChanged.connect(self.volume_changed.emit)

        self._subtitles_button = self._tool_button(None)
        self._subtitles_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._subtitles_button.setToolTip("Subtitles on screen")
        icon = QIcon.fromTheme("media-view-subtitles-symbolic")
        if icon.isNull():
            self._subtitles_button.setText("CC")
        else:
            self._subtitles_button.setIcon(icon)
        self._subtitles_button.setVisible(False)

        self._fullscreen_button = self._tool_button(self.fullscreen_clicked.emit)
        self.set_fullscreen(False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(6)
        layout.addWidget(self._play_button)
        layout.addWidget(self._stop_button)
        layout.addWidget(self._position_label)
        layout.addWidget(self._seek_slider, 1)
        layout.addWidget(self._duration_label)
        layout.addSpacing(8)
        layout.addWidget(self._mute_button)
        layout.addWidget(self._volume_slider)
        layout.addWidget(self._subtitles_button)
        layout.addWidget(self._fullscreen_button)

        self.set_paused(True)
        self.set_media_loaded(False)

    @property
    def seek_slider(self) -> SeekSlider:
        return self._seek_slider

    # -- setters called by the window --------------------------------------

    def set_subtitle_menu(self, menu: QMenu) -> None:
        """Menu of the subtitles button (choosing the on-screen track)."""
        self._subtitles_button.setMenu(menu)
        self._subtitles_button.setVisible(True)

    def set_markers(self, source: str, times: list[float]) -> None:
        """Mark times on the seek bar (see :meth:`SeekSlider.set_markers`)."""
        self._seek_slider.set_markers(source, times)

    def set_media_loaded(self, loaded: bool) -> None:
        for widget in (self._play_button, self._stop_button, self._seek_slider):
            widget.setEnabled(loaded)
        if not loaded:
            self.set_duration(0.0)
            self._position_label.setText(UNKNOWN_TIME)
            self._duration_label.setText(UNKNOWN_TIME)

    def set_duration(self, seconds: float) -> None:
        self._show_hours = needs_hours(seconds)
        self._seek_slider.set_duration(seconds)
        self._duration_label.setText(
            format_time(seconds, show_hours=self._show_hours) if seconds > 0 else UNKNOWN_TIME
        )

    def set_position(self, seconds: float) -> None:
        if self._seek_slider.isSliderDown():
            return
        self._seek_slider.set_position(seconds)
        self._position_label.setText(format_time(seconds, show_hours=self._show_hours))

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        if paused:
            self._play_button.setIcon(
                self._icon("media-playback-start", QStyle.StandardPixmap.SP_MediaPlay)
            )
            self._play_button.setToolTip("Play (Space)")
        else:
            self._play_button.setIcon(
                self._icon("media-playback-pause", QStyle.StandardPixmap.SP_MediaPause)
            )
            self._play_button.setToolTip("Pause (Space)")

    def set_volume(self, percent: float) -> None:
        with QSignalBlocker(self._volume_slider):
            self._volume_slider.setValue(round(percent))

    def set_muted(self, muted: bool) -> None:
        with QSignalBlocker(self._mute_button):
            self._mute_button.setChecked(muted)
        self._update_mute_icon(muted)

    def set_fullscreen(self, fullscreen: bool) -> None:
        if fullscreen:
            icon = self._icon("view-restore", QStyle.StandardPixmap.SP_TitleBarNormalButton)
            tip = "Leave fullscreen (Esc)"
        else:
            icon = self._icon("view-fullscreen", QStyle.StandardPixmap.SP_TitleBarMaxButton)
            tip = "Fullscreen (F)"
        self._fullscreen_button.setIcon(icon)
        self._fullscreen_button.setToolTip(tip)

    # -- internals ---------------------------------------------------------

    def _on_slider_moved(self, value_ms: int) -> None:
        seconds = value_ms / 1000
        self._position_label.setText(format_time(seconds, show_hours=self._show_hours))
        self.seek_requested.emit(seconds, False)

    def _on_slider_released(self) -> None:
        self.seek_requested.emit(self._seek_slider.value() / 1000, True)

    def _on_mute_toggled(self, muted: bool) -> None:
        self._update_mute_icon(muted)
        self.mute_toggled.emit(muted)

    def _update_mute_icon(self, muted: bool) -> None:
        if muted:
            icon = self._icon("audio-volume-muted", QStyle.StandardPixmap.SP_MediaVolumeMuted)
            tip = "Unmute (M)"
        else:
            icon = self._icon("audio-volume-high", QStyle.StandardPixmap.SP_MediaVolume)
            tip = "Mute (M)"
        self._mute_button.setIcon(icon)
        self._mute_button.setToolTip(tip)

    def _tool_button(self, slot: object) -> QToolButton:
        button = QToolButton()
        button.setAutoRaise(True)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if slot is not None:
            button.clicked.connect(slot)
        return button

    def _icon(self, theme_name: str, fallback: QStyle.StandardPixmap) -> QIcon:
        return QIcon.fromTheme(theme_name, self.style().standardIcon(fallback))
