# SPDX-License-Identifier: GPL-3.0-or-later
"""Widget that draws mpv's video with the render API (see docs/decisions/0004)."""

from __future__ import annotations

import logging

import mpv
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QOpenGLContext
from PySide6.QtOpenGL import QOpenGLFramebufferObject
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget

log = logging.getLogger(__name__)

GL_NO_ERROR = 0
GL_RENDERER = 0x1F01
#: Upper bound for draining errors; a lost context can report errors forever.
MAX_STALE_GL_ERRORS = 16


def _get_proc_address(_ctx: object, name: bytes) -> int:
    """Resolve an OpenGL function for mpv. Called by mpv with our context current."""
    context = QOpenGLContext.currentContext()
    if context is None:
        return 0
    return int(context.getProcAddress(name))


class MpvVideoWidget(QOpenGLWidget):
    """Shows the video of one mpv instance.

    mpv calls the update callback from its own thread; the callback only emits
    :attr:`_frame_ready`, which Qt queues to the GUI thread where the actual
    OpenGL rendering happens.

    The render context exists only between :meth:`initializeGL`, which Qt
    calls when the widget is first shown, and the destruction of its OpenGL
    context; Qt may recreate that context (and call :meth:`initializeGL`
    again) while the window is being shown.
    """

    _frame_ready = Signal()
    #: The mpv render context has been created (mpv can now open video output).
    render_context_ready = Signal()

    def __init__(self, mpv_handle: mpv.MPV, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mpv = mpv_handle
        self._render_context: mpv.MpvRenderContext | None = None
        self._renderer: str | None = None
        # Keep a reference: mpv holds only a raw pointer to this callback.
        self._proc_address_fn = mpv.MpvGlGetProcAddressFn(_get_proc_address)
        self._frame_ready.connect(self.update, Qt.ConnectionType.QueuedConnection)
        self._stale_errors_reported = False
        self.setMinimumSize(160, 90)

    def initializeGL(self) -> None:
        self._discard_stale_gl_errors()
        self._renderer = self._read_renderer()
        self._render_context = mpv.MpvRenderContext(
            self._mpv,
            "opengl",
            opengl_init_params={"get_proc_address": self._proc_address_fn},
        )
        self._render_context.update_cb = self._frame_ready.emit
        context = self.context()
        if context is not None:
            context.aboutToBeDestroyed.connect(self.release_render_context)
        self.render_context_ready.emit()

    @property
    def has_render_context(self) -> bool:
        return self._render_context is not None

    @property
    def renderer(self) -> str | None:
        """The OpenGL renderer (GL_RENDERER), once the widget has been shown."""
        return self._renderer

    def _read_renderer(self) -> str | None:
        context = self.context()
        if context is None:
            return None
        try:
            renderer = context.functions().glGetString(GL_RENDERER)
        except (RuntimeError, TypeError, ValueError) as exc:
            log.debug("Could not read GL_RENDERER: %s", exc)
            return None
        return str(renderer) if renderer else None

    def paintGL(self) -> None:
        if self._render_context is None:
            return
        self._discard_stale_gl_errors()
        ratio = self.devicePixelRatioF()
        self._render_context.render(
            flip_y=True,
            opengl_fbo={
                "fbo": self.defaultFramebufferObject(),
                "w": round(self.width() * ratio),
                "h": round(self.height() * ratio),
            },
        )

    def grab_view(self) -> QImage:
        """The picture exactly as drawn in the widget, in output pixels."""
        return self.grabFramebuffer()

    def render_offscreen(self, width: int, height: int) -> QImage | None:
        """Draw the current frame into an offscreen target of this size.

        mpv lays the picture out for the target with its current settings, so
        a target of the video's own size with a fitted view gives every video
        pixel once. mpv 0.37's own screenshot commands cannot do this through
        the render API: they fall back to the decoded image, without zoom and
        image adjustments (docs/decisions/0014).
        """
        if self._render_context is None or width < 1 or height < 1:
            return None
        self.makeCurrent()
        try:
            self._discard_stale_gl_errors()
            target = QOpenGLFramebufferObject(width, height)
            if not target.isValid():
                return None
            self._render_context.render(
                flip_y=True, opengl_fbo={"fbo": target.handle(), "w": width, "h": height}
            )
            image = target.toImage()
            del target  # free it while the context is current
            return image
        finally:
            self.doneCurrent()

    def _discard_stale_gl_errors(self) -> None:
        """Clear OpenGL errors left in the context before mpv uses it.

        Qt's widget compositing leaves GL_INVALID_ENUM behind on some drivers.
        mpv checks ``glGetError()`` while rendering and would report those as
        its own errors ("after creating texture", "before loading program").
        """
        context = self.context()
        if context is None:
            return
        functions = context.functions()
        stale = 0
        while stale < MAX_STALE_GL_ERRORS and functions.glGetError() != GL_NO_ERROR:
            stale += 1
        if stale and not self._stale_errors_reported:
            self._stale_errors_reported = True
            log.debug("Discarded stale OpenGL errors left by Qt before mpv rendering")

    def release_render_context(self) -> None:
        """Free the mpv render context. Safe to call more than once."""
        if self._render_context is None:
            return
        self.makeCurrent()
        try:
            self._render_context.free()
        finally:
            self._render_context = None
            self.doneCurrent()
