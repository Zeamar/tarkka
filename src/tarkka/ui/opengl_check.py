# SPDX-License-Identifier: GPL-3.0-or-later
"""Checking at start-up that the graphics driver gives Tarkka OpenGL.

Tarkka draws the picture with OpenGL (mpv's render API in a
``QOpenGLWidget``), and Qt then draws the whole window through OpenGL too.
Without a context, as when a crashed graphics card waits for a reset, the
window would open black: no menus, no controls, only the sound. Tarkka says
what is wrong instead.
"""

from __future__ import annotations

import sys

from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
from PySide6.QtWidgets import QMessageBox, QWidget

TITLE = "Tarkka cannot start"
MESSAGE = "Tarkka cannot show video because the graphics driver does not provide OpenGL."
ADVICE = (
    "This usually means that the graphics card or its driver is in a bad state, for"
    " example after another program crashed it. Restarting the computer usually"
    " helps.{software} If it keeps happening, update the graphics driver. On a virtual"
    " machine or a remote desktop, turn on 3D acceleration."
)
#: On Linux, Mesa can draw without the card (the user guide shows how).
SOFTWARE = (
    " Until then, Tarkka can run without the graphics card, as the troubleshooting"
    " section of the user guide shows."
)


def opengl_failure() -> str:
    """What failed, or "" when an OpenGL context can be created and used."""
    context = QOpenGLContext()
    if not context.create():
        return "the graphics driver could not create an OpenGL context"
    surface = QOffscreenSurface()
    surface.setFormat(context.format())
    surface.create()
    try:
        if not surface.isValid() or not context.makeCurrent(surface):
            return "an OpenGL context could not be made current"
        context.doneCurrent()
        return ""
    finally:
        surface.destroy()


def failure_box(parent: QWidget | None = None, *, platform: str = sys.platform) -> QMessageBox:
    """The message for a start without OpenGL."""
    advice = ADVICE.format(software=SOFTWARE if platform.startswith("linux") else "")
    box = QMessageBox(QMessageBox.Icon.Critical, TITLE, MESSAGE, QMessageBox.StandardButton.Ok)
    box.setParent(parent, box.windowFlags())
    box.setInformativeText(advice)
    return box
