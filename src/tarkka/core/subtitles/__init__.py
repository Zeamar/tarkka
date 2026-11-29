# SPDX-License-Identifier: GPL-3.0-or-later
"""Subtitle text: model, sources (FFmpeg, files), cache, store and search.

The search functions live in :mod:`tarkka.core.subtitles.search`; they are
not re-exported here, so that the name ``search`` keeps meaning that module.
"""

from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.search import SearchHit
from tarkka.core.subtitles.store import SubtitleStore

__all__ = [
    "Cue",
    "SearchHit",
    "SubtitleStore",
    "SubtitleTrack",
    "TrackKind",
    "TrackStatus",
]
