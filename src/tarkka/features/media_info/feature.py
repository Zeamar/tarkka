# SPDX-License-Identifier: GPL-3.0-or-later
"""The media information feature: codecs, sizes and audio state of the open file."""

from __future__ import annotations

from tarkka.features.api import Feature, FeatureContext
from tarkka.features.media_info.dialog import MediaInfoDialog

KEY_GEOMETRY = "geometry"


class MediaInfoFeature(Feature):
    """A window with the open file's container, video, audio and subtitle tracks.

    ``I`` (View menu) opens and closes it. It follows the player: opening
    another file, or details that become known later (the picture format, an
    audio track that cannot be played), update it while it is open.
    """

    id = "media_info"
    title = "Media information"

    def __init__(self) -> None:
        self.dialog: MediaInfoDialog | None = None
        self._context: FeatureContext | None = None

    def activate(self, context: FeatureContext) -> None:
        self._context = context
        context.add_action("&Media information…", self.toggle, menu="View", shortcuts=["I"])
        context.player.media_info_changed.connect(self._refresh)

    def toggle(self) -> None:
        if self.dialog is not None and self.dialog.isVisible():
            self.dialog.close()
        else:
            self.show()

    def show(self) -> None:
        assert self._context is not None
        if self.dialog is None:
            self.dialog = MediaInfoDialog(self._context.parent_widget)
            geometry = self._context.settings.value(KEY_GEOMETRY)
            if geometry is not None:
                self.dialog.restoreGeometry(geometry)
            self.dialog.finished.connect(self._save_geometry)
        self.dialog.show_info(self._context.player.media_info)
        self.dialog.show()
        self.dialog.raise_()

    def _refresh(self) -> None:
        if self.dialog is not None and self.dialog.isVisible() and self._context is not None:
            self.dialog.show_info(self._context.player.media_info)

    def _save_geometry(self, *_args: object) -> None:
        if self.dialog is not None and self._context is not None:
            self._context.settings.set_value(KEY_GEOMETRY, self.dialog.saveGeometry())

    def deactivate(self) -> None:
        if self.dialog is not None and self.dialog.isVisible():
            self._save_geometry()
            self.dialog.close()
