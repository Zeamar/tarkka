# SPDX-License-Identifier: GPL-3.0-or-later
"""Feature modules. Built-in features use the same interface as plugins (see ``api``)."""

from __future__ import annotations

from tarkka.features.api import Feature, FeatureContext, FeatureSettings, PanelArea


def builtin_features() -> list[Feature]:
    """New instances of all built-in features, in activation order."""
    from tarkka.features.transcript import TranscriptFeature

    return [TranscriptFeature()]


__all__ = ["Feature", "FeatureContext", "FeatureSettings", "PanelArea", "builtin_features"]
