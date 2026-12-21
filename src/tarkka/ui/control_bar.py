# SPDX-License-Identifier: GPL-3.0-or-later
"""Transport controls: play/pause, stop, seek bar, time, speed, volume and fullscreen.

The control bar never talks to the player directly. It emits requests and is
updated through its setters, which keeps it independent of the engine.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup, QColor, QFontDatabase, QFontMetrics, QIcon
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QSlider, QStyle, QToolButton, QWidget

from tarkka.core.speed import NORMAL_SPEED, SPEED_STEPS, format_speed, is_normal_speed
from tarkka.core.timefmt import UNKNOWN_TIME, format_time, needs_hours
from tarkka.ui.seek_slider import SeekSlider

#: After playback resumes, the position keeps its milliseconds this long, so
#: a frame step (which plays for an instant) does not make the time flicker.
PLAIN_TIME_DELAY_MS = 300
#: While dragging the seek bar, seeks go to keyframes for speed; once the
#: cursor rests this long, an exact seek follows.
SCRUB_SETTLE_MS = 200


class ControlBar(QWidget):
    play_pause_clicked = Signal()
    stop_clicked = Signal()
    #: Seconds, and whether the seek must be exact (False while scrubbing).
    seek_requested = Signal(float, bool)
    volume_changed = Signal(int)
    mute_toggled = Signal(bool)
    fullscreen_clicked = Signal()
    #: A playback speed chosen from the speed menu.
    speed_requested = Signal(float)
    #: A mouse button went down on the bar or one of its controls; the window
    #: then gives the keys back to the player.
    pressed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._show_hours = False
        self._paused = True
        self._position = 0.0
        self._has_position = False
        self._precise_time = True
        self._plain_time_timer = QTimer(self)
        self._plain_time_timer.setSingleShot(True)
        self._plain_time_timer.setInterval(PLAIN_TIME_DELAY_MS)
        self._plain_time_timer.timeout.connect(lambda: self._set_precise_time(False))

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
        # The position shows milliseconds while paused; a fixed width keeps
        # the seek bar from changing size when it switches.
        self._position_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._update_position_width()

        self._seek_slider = SeekSlider()
        self._seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self._seek_slider.sliderMoved.connect(self._on_slider_moved)
        self._seek_slider.sliderReleased.connect(self._on_slider_released)
        # Where the last exact seek went while the slider is down (ms), and
        # whether the next move is the jump of the click itself.
        self._exact_target: int | None = None
        self._press_move = False
        self._scrub_settle_timer = QTimer(self)
        self._scrub_settle_timer.setSingleShot(True)
        self._scrub_settle_timer.setInterval(SCRUB_SETTLE_MS)
        self._scrub_settle_timer.timeout.connect(self._seek_exactly_to_slider)

        self._speed_button = self._tool_button(None)
        self._speed_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._speed_button.setToolTip("Playback speed (X slower, C faster, Z normal)")
        self._speed_button.setFont(time_font)
        self._speed_button.setMinimumWidth(
            QFontMetrics(time_font).horizontalAdvance(format_speed(0.25)) + 16
        )
        self._speed_menu = QMenu("Speed", self)
        self._speed_group = QActionGroup(self)
        self._speed_group.setExclusive(True)
        for step in SPEED_STEPS:
            action = self._speed_menu.addAction(format_speed(step))
            action.setCheckable(True)
            action.setData(step)
            action.setActionGroup(self._speed_group)
            action.triggered.connect(lambda _checked=False, s=step: self.speed_requested.emit(s))
        self._speed_button.setMenu(self._speed_menu)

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
        # No margin above and below: the seek bar takes clicks over the bar's
        # whole height, in fullscreen right down to the edge of the screen.
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(6)
        layout.addWidget(self._play_button)
        layout.addWidget(self._stop_button)
        layout.addWidget(self._position_label)
        layout.addWidget(self._seek_slider, 1)
        layout.addWidget(self._duration_label)
        layout.addWidget(self._speed_button)
        layout.addSpacing(8)
        layout.addWidget(self._mute_button)
        layout.addWidget(self._volume_slider)
        layout.addWidget(self._subtitles_button)
        layout.addWidget(self._fullscreen_button)
        self.installEventFilter(self)
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if widget is not None:
                widget.installEventFilter(self)

        self.set_paused(True)
        self.set_speed(NORMAL_SPEED)
        self.set_media_loaded(False)

    def add_feature_widget(self, widget: QWidget) -> None:
        """Add a feature's indicator after the volume slider (and earlier ones)."""
        widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        widget.installEventFilter(self)
        layout = self.layout()
        assert isinstance(layout, QHBoxLayout)
        layout.insertWidget(layout.indexOf(self._subtitles_button), widget)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress:
            self.pressed.emit()
        return super().eventFilter(watched, event)

    @property
    def seek_slider(self) -> SeekSlider:
        return self._seek_slider

    @property
    def speed_button(self) -> QToolButton:
        return self._speed_button

    @property
    def position_text(self) -> str:
        return self._position_label.text()

    # -- setters called by the window --------------------------------------

    def set_subtitle_menu(self, menu: QMenu) -> None:
        """Menu of the subtitles button (choosing the on-screen track)."""
        self._subtitles_button.setMenu(menu)
        self._subtitles_button.setVisible(True)

    def set_markers(
        self,
        source: str,
        times: list[float],
        colour: QColor | None = None,
        labels: list[str] | None = None,
    ) -> None:
        """Mark times on the seek bar (see :meth:`SeekSlider.set_markers`)."""
        self._seek_slider.set_markers(source, times, colour, labels)

    def set_range(
        self, source: str, start: float | None, end: float | None, colour: QColor | None = None
    ) -> None:
        """Shade a range of the seek bar (see :meth:`SeekSlider.set_range`)."""
        self._seek_slider.set_range(source, start, end, colour)

    def set_media_loaded(self, loaded: bool) -> None:
        for widget in (self._play_button, self._stop_button, self._seek_slider, self._speed_button):
            widget.setEnabled(loaded)
        if not loaded:
            self.set_duration(0.0)
            self._has_position = False
            self._position_label.setText(UNKNOWN_TIME)
            self._duration_label.setText(UNKNOWN_TIME)

    def set_duration(self, seconds: float) -> None:
        self._show_hours = needs_hours(seconds)
        self._seek_slider.set_duration(seconds)
        self._duration_label.setText(
            format_time(seconds, show_hours=self._show_hours) if seconds > 0 else UNKNOWN_TIME
        )
        self._update_position_width()
        self._show_position()

    def set_position(self, seconds: float) -> None:
        if self._seek_slider.isSliderDown():
            return
        self._seek_slider.set_position(seconds)
        self._position = seconds
        self._has_position = True
        self._show_position()

    def set_speed(self, speed: float) -> None:
        """Show the playback speed; it stands out while it is not normal."""
        self._speed_button.setText(format_speed(speed))
        font = self._speed_button.font()
        font.setBold(not is_normal_speed(speed))
        self._speed_button.setFont(font)
        for action in self._speed_group.actions():
            action.setChecked(abs(action.data() - speed) < 1e-6)

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        # Milliseconds while paused (for frame stepping), whole seconds while playing.
        if paused:
            self._plain_time_timer.stop()
            self._set_precise_time(True)
        elif self._precise_time:
            self._plain_time_timer.start()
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

    def _set_precise_time(self, precise: bool) -> None:
        self._precise_time = precise
        self._show_position()

    def _show_position(self) -> None:
        if self._has_position:
            self._position_label.setText(self._format(self._position))

    def _format(self, seconds: float) -> str:
        return format_time(seconds, show_hours=self._show_hours, milliseconds=self._precise_time)

    def _update_position_width(self) -> None:
        sample = format_time(0, show_hours=self._show_hours, milliseconds=True)
        metrics = QFontMetrics(self._position_label.font())
        self._position_label.setMinimumWidth(metrics.horizontalAdvance(sample) + 4)

    # A click seeks exactly at once, and releasing the button seeks again only
    # if the handle has moved since the last exact seek. Seeking again on every
    # release sent playback back to the clicked point after it had already
    # played on while the button was held: audio repeated its first moment.

    def _on_slider_pressed(self) -> None:
        self._exact_target = self._seek_slider.sliderPosition()  # playback is there already
        self._press_move = True

    def _on_slider_moved(self, value_ms: int) -> None:
        self._position_label.setText(self._format(value_ms / 1000))
        if self._press_move:
            self._press_move = False
            self._seek_exactly_to_slider()
        else:
            self.seek_requested.emit(value_ms / 1000, False)
            self._scrub_settle_timer.start()

    def _on_slider_released(self) -> None:
        self._seek_exactly_to_slider()
        self._exact_target = None
        self._press_move = False

    def _seek_exactly_to_slider(self) -> None:
        self._scrub_settle_timer.stop()
        # The handle's position: sliderMoved comes before value() follows it.
        value = self._seek_slider.sliderPosition()
        if value != self._exact_target:
            self._exact_target = value
            self.seek_requested.emit(value / 1000, True)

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
