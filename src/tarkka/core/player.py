# SPDX-License-Identifier: GPL-3.0-or-later
"""The playback engine interface that the UI talks to.

Backends (see ``tarkka.backends``) subclass :class:`Player`. The UI only uses
the methods and signals defined here, so a different engine can be plugged in
without touching UI code.

Contract for backends: signals are always emitted in the thread the player
object lives in (the GUI thread). A backend whose engine reports from other
threads must hand the events over to that thread first, so that receivers,
including plain Python callables, never run on an engine thread.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget


class Player(QObject):
    """Abstract playback engine."""

    #: Playback position in seconds.
    position_changed = Signal(float)
    #: Media duration in seconds (0.0 when unknown).
    duration_changed = Signal(float)
    #: True when paused.
    paused_changed = Signal(bool)
    #: Volume in percent (0 to 100).
    volume_changed = Signal(float)
    #: True when muted.
    muted_changed = Signal(bool)
    #: A file finished loading and is ready to play. Argument: file path.
    file_loaded = Signal(str)
    #: Playback reached the end of the file. The last frame stays visible.
    end_reached = Signal()
    #: Something went wrong. Argument: human-readable message.
    error_occurred = Signal(str)

    # -- media -----------------------------------------------------------

    def load(self, path: Path) -> None:
        """Open a media file and start playing it."""
        raise NotImplementedError

    def add_subtitle_file(self, path: Path) -> None:
        """Add an external subtitle file to the current media and show it."""
        raise NotImplementedError

    @property
    def has_media(self) -> bool:
        """True when a file is loaded."""
        raise NotImplementedError

    @property
    def duration(self) -> float:
        """Duration in seconds, 0.0 when unknown."""
        raise NotImplementedError

    @property
    def position(self) -> float:
        """Current position in seconds."""
        raise NotImplementedError

    # -- transport -------------------------------------------------------

    def play(self) -> None:
        """Start or resume playback. At the end of the file, restart from the beginning."""
        raise NotImplementedError

    def pause(self) -> None:
        raise NotImplementedError

    def toggle_pause(self) -> None:
        if self.paused:
            self.play()
        else:
            self.pause()

    def stop(self) -> None:
        """Pause and return to the start. The file stays loaded."""
        raise NotImplementedError

    @property
    def paused(self) -> bool:
        raise NotImplementedError

    def seek(self, seconds: float, *, precise: bool = True) -> None:
        """Seek to an absolute position.

        With ``precise=False`` the engine may jump to the nearest keyframe,
        which is much faster; use it while the user is scrubbing.
        """
        raise NotImplementedError

    def seek_relative(self, seconds: float) -> None:
        """Seek forwards (positive) or backwards (negative) precisely."""
        raise NotImplementedError

    # -- audio -----------------------------------------------------------

    @property
    def volume(self) -> float:
        raise NotImplementedError

    def set_volume(self, percent: float) -> None:
        raise NotImplementedError

    @property
    def muted(self) -> bool:
        raise NotImplementedError

    def set_muted(self, muted: bool) -> None:
        raise NotImplementedError

    # -- lifecycle -------------------------------------------------------

    def create_video_widget(self, parent: QWidget | None = None) -> QWidget:
        """Create the widget that shows this player's video. Call once."""
        raise NotImplementedError

    def shutdown(self) -> None:
        """Release all engine resources. The player is unusable afterwards."""
        raise NotImplementedError
