# SPDX-License-Identifier: GPL-3.0-or-later
"""The audio feature: an equalizer whose outer bands are bass and treble (ADR 0025)."""

from __future__ import annotations

from tarkka.features.api import Feature, FeatureContext, PanelArea
from tarkka.features.audio.panel import AudioPanel


class AudioFeature(Feature):
    """The Audio panel (``A``), a tab with the Transcript and Bookmarks panels."""

    id = "audio"
    title = "Audio"

    def __init__(self) -> None:
        self.panel: AudioPanel | None = None

    def activate(self, context: FeatureContext) -> None:
        self.panel = AudioPanel(context.player)
        context.add_panel("panel", self.panel, "Audio", PanelArea.RIGHT, shortcut="A", tabbed=True)
        context.add_action("Reset &equalizer", self.panel.reset, menu="Audio")
