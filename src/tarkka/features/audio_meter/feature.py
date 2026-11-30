# SPDX-License-Identifier: GPL-3.0-or-later
"""The audio level meter: does the file's audio carry a signal?

The levels are measured from the decoded audio, before Tarkka's volume and
mute, so the meter tells a silent file from a muted or misrouted system
(docs/decisions/0017).
"""

from __future__ import annotations

from tarkka.core.media_info import AudioStatus, MediaInfo, audio_problem
from tarkka.features.api import Feature, FeatureContext
from tarkka.features.audio_meter.ballistics import FLOOR_DB
from tarkka.features.audio_meter.meter import LevelMeter

KEY_VISIBLE = "visible"
#: How long the message about missing or undecodable audio stays when a file opens.
PROBLEM_MESSAGE_MS = 4000

#: What the meter shows instead of bars, by audio status.
STATUS_TEXT = {
    AudioStatus.NO_TRACK: "no audio",
    AudioStatus.CANNOT_DECODE: "can't decode",
    AudioStatus.NO_OUTPUT: "no output",
}


def channel_names(count: int) -> list[str]:
    if count == 1:
        return ["Mono"]
    if count == 2:
        return ["L", "R"]
    return [str(number) for number in range(1, count + 1)]


def format_level(level_db: float) -> str:
    if level_db <= FLOOR_DB:
        return "silent"
    return f"{round(level_db)} dB"


class AudioMeterFeature(Feature):
    """A level meter on the control bar, and a message when a file has no audible audio.

    The meter has one bar per channel: RMS as a bright bar, the peak as a dim
    bar beyond it, and a mark held at the highest peak.
    Instead of bars it says "no audio", "can't decode" or "no output"; the
    full reason appears on the video when the file opens and when the meter
    is clicked. View → Audio level meter hides it (and stops measuring).
    """

    id = "audio_meter"
    title = "Audio level meter"

    def __init__(self) -> None:
        self.meter: LevelMeter | None = None
        self._context: FeatureContext | None = None
        #: The problem already announced for the current file.
        self._announced = ""

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        player = context.player
        meter = LevelMeter()
        self.meter = meter
        context.add_control_bar_widget(meter)
        meter.clicked.connect(self.explain)

        visible = bool(context.settings.value(KEY_VISIBLE, True, bool))
        self.action = context.add_action(
            "Audio &level meter", self._toggle_visible, menu="View", checkable=True
        )
        self.action.setChecked(visible)
        self._apply_visible(visible)

        player.audio_levels_changed.connect(meter.show_levels)
        player.media_info_changed.connect(self._on_media_info_changed)
        self._on_media_info_changed()

    def deactivate(self) -> None:
        if self._context is not None:
            self._context.player.set_audio_metering(False)

    # -- visibility ----------------------------------------------------------------

    def _toggle_visible(self) -> None:
        assert self._context is not None
        visible = self.action.isChecked()
        self._context.settings.set_value(KEY_VISIBLE, visible)
        self._apply_visible(visible)

    def _apply_visible(self, visible: bool) -> None:
        assert self._context is not None and self.meter is not None
        self.meter.setVisible(visible)
        self._context.player.set_audio_metering(visible)
        if not visible:
            self.meter.clear()

    # -- state ---------------------------------------------------------------------

    def _on_media_info_changed(self) -> None:
        assert self._context is not None and self.meter is not None
        info = self._context.player.media_info
        if info is None:
            # Nothing loaded, or the next file is opening.
            self._announced = ""
            self.meter.set_status("")
            self.meter.clear()
            return
        self.meter.set_status(STATUS_TEXT.get(info.audio_status, ""))
        problem = audio_problem(info)
        if problem and problem != self._announced:
            self._announced = problem
            self._context.show_message(problem, timeout_ms=PROBLEM_MESSAGE_MS)

    def explain(self) -> None:
        """Say on the video what the meter shows, in words."""
        assert self._context is not None and self.meter is not None
        player = self._context.player
        info: MediaInfo | None = player.media_info
        if info is None:
            return
        problem = audio_problem(info)
        if problem:
            self._context.show_message(problem, timeout_ms=PROBLEM_MESSAGE_MS)
            return
        channels = self.meter.channels
        if not channels or all(c.rms_db <= FLOOR_DB for c in channels):
            text = "Audio level: silent" if not player.paused else "Audio level: paused"
        else:
            names = channel_names(len(channels))
            levels = " · ".join(
                f"{name} {format_level(c.rms_db)}" for name, c in zip(names, channels, strict=True)
            )
            text = f"Audio level (RMS): {levels}"
        if player.muted:
            text += " – Tarkka is muted"
        elif player.volume <= 0:
            text += " – Tarkka's volume is 0"
        self._context.show_message(text, timeout_ms=PROBLEM_MESSAGE_MS)
