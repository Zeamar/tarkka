# SPDX-License-Identifier: GPL-3.0-or-later
"""Playback backend built on libmpv."""

from tarkka.backends.mpv.library import import_mpv

# Before anything below imports python-mpv: a release build loads its own libmpv.
import_mpv()

from tarkka.backends.mpv.player import MpvPlayer  # noqa: E402

__all__ = ["MpvPlayer"]
