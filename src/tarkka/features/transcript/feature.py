# SPDX-License-Identifier: GPL-3.0-or-later
"""The transcript feature: subtitle panel, search, hit navigation and seek bar marks."""

from __future__ import annotations

from tarkka.features.api import Feature, FeatureContext, PanelArea
from tarkka.features.transcript.panel import TranscriptPanel


class TranscriptFeature(Feature):
    id = "transcript"
    title = "Transcript"

    def __init__(self) -> None:
        self.panel: TranscriptPanel | None = None

    def activate(self, context: FeatureContext) -> None:
        panel = TranscriptPanel(context.player, context.subtitles, context.settings)
        self.panel = panel
        dock = context.add_panel("panel", panel, "Transcript", PanelArea.RIGHT, shortcut="T")
        panel.hits_changed.connect(lambda times: context.set_seekbar_markers(times, group="hits"))
        panel.saved.connect(lambda name: context.show_message(f"Saved {name}"))

        def find() -> None:
            dock.show()
            dock.raise_()
            panel.focus_search()

        context.add_action("&Find in subtitles…", find, menu="Subtitles", shortcuts=["Ctrl+F"])
        context.add_action("&Next hit", panel.next_hit, menu="Subtitles", shortcuts=["F3"])
        context.add_action(
            "&Previous hit", panel.previous_hit, menu="Subtitles", shortcuts=["Shift+F3"]
        )

    def deactivate(self) -> None:
        if self.panel is not None:
            self.panel.shutdown()
