# SPDX-License-Identifier: GPL-3.0-or-later
"""Engine-neutral picture settings: scaling, image adjustments and screenshots."""

from __future__ import annotations

import enum


class ScalingMode(enum.Enum):
    """How the engine scales the picture."""

    #: High-quality interpolation (the engine's default upscaler).
    SMOOTH = "smooth"
    #: Nearest neighbour: every video pixel stays a sharp-edged block.
    SHARP = "sharp"


class Adjustment(enum.Enum):
    """Live image adjustments. Values run from :data:`ADJUSTMENT_MIN` to :data:`ADJUSTMENT_MAX`."""

    BRIGHTNESS = "brightness"
    CONTRAST = "contrast"
    GAMMA = "gamma"
    SATURATION = "saturation"

    @property
    def label(self) -> str:
        return self.value.capitalize()


ADJUSTMENT_MIN = -100.0
ADJUSTMENT_MAX = 100.0
#: The value of an adjustment that leaves the picture unchanged.
ADJUSTMENT_NEUTRAL = 0.0


def clamp_adjustment(value: float) -> float:
    return max(ADJUSTMENT_MIN, min(ADJUSTMENT_MAX, float(value)))


class ScreenshotKind(enum.Enum):
    """What a screenshot shows."""

    #: The video area as it is drawn: zoom, pan, scaling, adjustments and
    #: subtitles, at the area's size in output pixels.
    VIEW = "view"
    #: The whole frame at its display size (one video pixel per image
    #: pixel), with the image adjustments but without subtitles.
    FRAME = "frame"
