# SPDX-License-Identifier: GPL-3.0-or-later
"""Feature modules. Built-in features use the same interface as plugins (see ``api``)."""

from __future__ import annotations

from tarkka.features.api import (
    Corner,
    Feature,
    FeatureContext,
    FeatureSettings,
    PanelArea,
    TimelineLane,
    VideoSurface,
)


def builtin_features() -> list[Feature]:
    """New instances of all built-in features, in activation order."""
    from tarkka.features.audio import AudioFeature
    from tarkka.features.audio_meter import AudioMeterFeature
    from tarkka.features.bookmarks import BookmarksFeature
    from tarkka.features.loop import LoopFeature
    from tarkka.features.media_info import MediaInfoFeature
    from tarkka.features.ocr import TextRecognitionFeature
    from tarkka.features.picture import PictureFeature
    from tarkka.features.screenshot import ScreenshotFeature
    from tarkka.features.speech import SpeechFeature
    from tarkka.features.transcript import TranscriptFeature
    from tarkka.features.waveform import WaveformFeature

    return [
        TranscriptFeature(),
        SpeechFeature(),
        TextRecognitionFeature(),
        PictureFeature(),
        LoopFeature(),
        ScreenshotFeature(),
        BookmarksFeature(),
        MediaInfoFeature(),
        AudioMeterFeature(),
        AudioFeature(),
        WaveformFeature(),
    ]


__all__ = [
    "Corner",
    "Feature",
    "FeatureContext",
    "FeatureSettings",
    "PanelArea",
    "TimelineLane",
    "VideoSurface",
    "builtin_features",
]
