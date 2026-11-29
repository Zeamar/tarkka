# SPDX-License-Identifier: GPL-3.0-or-later
"""Feature modules. Built-in features use the same interface as plugins (see ``api``)."""

from __future__ import annotations

from tarkka.features.api import (
    Corner,
    Feature,
    FeatureContext,
    FeatureSettings,
    PanelArea,
    VideoSurface,
)


def builtin_features() -> list[Feature]:
    """New instances of all built-in features, in activation order."""
    from tarkka.features.picture import PictureFeature
    from tarkka.features.transcript import TranscriptFeature

    return [TranscriptFeature(), PictureFeature()]


__all__ = [
    "Corner",
    "Feature",
    "FeatureContext",
    "FeatureSettings",
    "PanelArea",
    "VideoSurface",
    "builtin_features",
]
