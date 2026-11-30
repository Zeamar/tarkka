# SPDX-License-Identifier: GPL-3.0-or-later
"""The picture feature: zoom, pan, scaling and image adjustments."""

from __future__ import annotations

from PySide6.QtGui import QAction, QActionGroup

from tarkka.core.media_info import MediaInfo
from tarkka.features.api import Corner, Feature, FeatureContext, PanelArea
from tarkka.features.picture.overview import OverviewInset
from tarkka.features.picture.panel import PicturePanel
from tarkka.features.picture.zoom import ScalingChoice, ZoomController

KEY_SCALING = "scaling"

SCALING_LABELS = {
    ScalingChoice.AUTO: "&Automatic scaling",
    ScalingChoice.SMOOTH: "S&mooth scaling",
    ScalingChoice.SHARP: "S&harp pixels",
}


def actual_size_message(size: tuple[int, int] | None, info: MediaInfo | None) -> str:
    """The on-screen message for 1:1: the size shown, and the stored size if different.

    ``size`` is the player's video size (aspect ratio and rotation applied).
    """
    if size is None:
        return "1:1"
    text = f"1:1 · {size[0]} × {size[1]}"
    video = info.video if info is not None else None
    if video is None:
        return text
    details = []
    if video.stored_size is not None and video.display_size != video.stored_size:
        details.append(f"stored {video.stored_size[0]} × {video.stored_size[1]}")
    if video.rotation:
        details.append(f"rotated {video.rotation}°")
    return f"{text} ({', '.join(details)})" if details else text


class PictureFeature(Feature):
    id = "picture"
    title = "Picture"

    def __init__(self) -> None:
        self.zoom: ZoomController | None = None
        self.panel: PicturePanel | None = None
        self.overview: OverviewInset | None = None
        self.scaling_actions: dict[ScalingChoice, QAction] = {}

    def activate(self, context: FeatureContext) -> None:
        player = context.player
        zoom = ZoomController(player, context.video)
        self.zoom = zoom
        context.video.install_event_filter(zoom)

        overview = OverviewInset()
        self.overview = overview
        # Top right: text subtitles are at the bottom.
        context.video.add_overlay(overview, Corner.TOP_RIGHT)
        overview.navigate_requested.connect(zoom.center_on)

        def show_overview(*_args: object) -> None:
            geometry = zoom.geometry()
            if geometry is None:
                overview.show_state(None, (0.0, 0.0, 1.0, 1.0), 1.0, False)
                return
            view = zoom.view
            overview.show_state(
                player.video_size,
                geometry.visible_region(view),
                geometry.scale_of(view),
                geometry.is_cropped(view),
            )

        zoom.view_changed.connect(show_overview)
        # The resolution, so 1:1 doubles as a quick way to see it.
        zoom.actual_size_shown.connect(
            lambda: context.show_message(actual_size_message(player.video_size, player.media_info))
        )

        panel = PicturePanel(player, zoom, lambda choice: self._choose_scaling(context, choice))
        self.panel = panel
        context.add_panel("panel", panel, "Picture", PanelArea.RIGHT, shortcut="P")

        menu = "Picture"
        context.add_action("Zoom &in", zoom.zoom_in, menu=menu, shortcuts=["+", "="])
        context.add_action("Zoom &out", zoom.zoom_out, menu=menu, shortcuts=["-"])
        context.add_action("&Fit to window", zoom.fit, menu=menu, shortcuts=["0"])
        context.add_action("&Actual size (1:1)", zoom.actual_size, menu=menu, shortcuts=["1"])

        group = QActionGroup(context.parent_widget)
        group.setExclusive(True)
        for choice, label in SCALING_LABELS.items():
            action = context.add_action(
                label,
                lambda choice=choice: self._choose_scaling(context, choice),
                menu=menu,
                checkable=True,
            )
            action.setActionGroup(group)
            self.scaling_actions[choice] = action
        zoom.scaling_choice_changed.connect(self._check_scaling)
        context.add_action("&Reset adjustments", panel.reset_all, menu=menu)

        saved = context.settings.value(KEY_SCALING, ScalingChoice.AUTO.value, str)
        try:
            choice = ScalingChoice(saved)
        except ValueError:
            choice = ScalingChoice.AUTO
        zoom.set_scaling_choice(choice)
        self._check_scaling(choice)

    def _choose_scaling(self, context: FeatureContext, choice: ScalingChoice) -> None:
        assert self.zoom is not None
        self.zoom.set_scaling_choice(choice)
        context.settings.set_value(KEY_SCALING, choice.value)

    def _check_scaling(self, choice: ScalingChoice) -> None:
        self.scaling_actions[choice].setChecked(True)
