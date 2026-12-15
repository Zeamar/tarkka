# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the start-up check that OpenGL works."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QSurfaceFormat

from tarkka.ui import opengl_check


class _Context:
    """Stands in for a QOpenGLContext whose driver fails at a chosen step."""

    def __init__(self, *, created: bool = True, current: bool = True) -> None:
        self.created, self.current, self.released = created, current, False

    def create(self) -> bool:
        return self.created

    def format(self) -> QSurfaceFormat:
        return QSurfaceFormat()

    def makeCurrent(self, _surface: object) -> bool:
        return self.current

    def doneCurrent(self) -> None:
        self.released = True


class _Surface:
    def __init__(self) -> None:
        self.destroyed = False

    def setFormat(self, _format: QSurfaceFormat) -> None:
        pass

    def create(self) -> None:
        pass

    def isValid(self) -> bool:
        return True

    def destroy(self) -> None:
        self.destroyed = True


@pytest.mark.parametrize(
    ("context", "failure"),
    [
        (_Context(), ""),
        (_Context(created=False), "the graphics driver could not create an OpenGL context"),
        (_Context(current=False), "an OpenGL context could not be made current"),
    ],
)
def test_a_driver_without_opengl_is_found(monkeypatch, context: _Context, failure: str) -> None:
    surfaces: list[_Surface] = []
    monkeypatch.setattr(opengl_check, "QOpenGLContext", lambda: context)

    def surface() -> _Surface:
        surfaces.append(_Surface())
        return surfaces[-1]

    monkeypatch.setattr(opengl_check, "QOffscreenSurface", surface)
    assert opengl_check.opengl_failure() == failure
    assert all(surface.destroyed for surface in surfaces)
    assert context.released is (failure == "")


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_the_message_says_what_to_do(qtbot, platform: str) -> None:
    box = opengl_check.failure_box(platform=platform)
    qtbot.addWidget(box)
    assert box.windowTitle() == "Tarkka cannot start" and "OpenGL" in box.text()
    advice = box.informativeText()
    assert "Restarting the computer usually helps." in advice
    # Mesa's software drawing is described for Linux only.
    assert ("without the graphics card" in advice) is (platform == "linux")


@pytest.mark.integration  # needs a working OpenGL driver, as the player's tests do
def test_opengl_works_where_the_player_is_tested(qapp) -> None:
    assert opengl_check.opengl_failure() == ""
