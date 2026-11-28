# SPDX-License-Identifier: GPL-3.0-or-later
"""Playback engine implementations of :class:`tarkka.core.player.Player`."""

from __future__ import annotations

from typing import Any

from tarkka.core.player import Player

DEFAULT_BACKEND = "mpv"


def create_player(name: str = DEFAULT_BACKEND, **options: Any) -> Player:
    """Create a player for the named backend.

    The backend module is imported lazily, so an engine library is only
    required when its backend is actually used.
    """
    if name == "mpv":
        from tarkka.backends.mpv import MpvPlayer

        return MpvPlayer(**options)
    raise ValueError(f"Unknown playback backend: {name!r}")
