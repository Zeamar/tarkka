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

from tarkka.backends.mpv.layout import RenderTarget

log = logging.getLogger(__name__)

GL_NO_ERROR = 0
GL_COLOR_BUFFER_BIT = 0x4000
GL_NEAREST = 0x2600
GL_SCISSOR_TEST = 0x0C11
GL_FRAMEBUFFER = 0x8D40
GL_READ_FRAMEBUFFER = 0x8CA8
GL_DRAW_FRAMEBUFFER = 0x8CA9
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

    A zoomed picture that is cropped is drawn into an offscreen render target
    aligned to whole video pixels and copied into the widget pixel for pixel
    (:meth:`set_render_target`, docs/decisions/0020).

    The widget is drawn only when mpv asks for it and when its size or render
    target changes. After a file has been closed it shows black
    (:meth:`set_blank`): mpv's last request can come before it lets go of the
    last frame, which would otherwise stay until the next resize.
    """

    _frame_ready = Signal()
    #: The mpv render context has been created (mpv can now open video output).
    render_context_ready = Signal()
    #: The widget is about to be drawn at a new :meth:`output_size`.
    output_size_changed = Signal()

    def __init__(self, mpv_handle: mpv.MPV, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mpv = mpv_handle
        self._render_context: mpv.MpvRenderContext | None = None
        self._renderer: str | None = None
        # Keep a reference: mpv holds only a raw pointer to this callback.
        self._proc_address_fn = mpv.MpvGlGetProcAddressFn(_get_proc_address)
        self._frame_ready.connect(self.update, Qt.ConnectionType.QueuedConnection)
        self._stale_errors_reported = False
        self._target: RenderTarget | None = None
        self._target_buffer: QOpenGLFramebufferObject | None = None
        self._drawn_size: tuple[int, int] | None = None
        self._blank = False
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

    def output_size(self) -> tuple[int, int]:
        """The widget's size in output (physical) pixels: the size of its framebuffer."""
        # As QOpenGLWidget sizes its framebuffer (qRound; Python's round()
        # rounds halves to even, one pixel short at 643 * 1.5).
        size = self.size() * self.devicePixelRatioF()
        return size.width(), size.height()

    def set_render_target(self, target: RenderTarget | None) -> None:
        """Where mpv draws, relative to the widget; ``None``: into the widget itself."""
        if target != self._target:
            self._target = target
            self.update()

    @property
    def blank(self) -> bool:
        """Whether black is shown instead of mpv's picture."""
        return self._blank

    def set_blank(self, blank: bool) -> None:
        """Show black instead of mpv's picture (``True`` while no file is loaded)."""
        if blank != self._blank:
            self._blank = blank
            self.update()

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
        size = self.output_size()
        if size != self._drawn_size:
            self._drawn_size = size
            # The player lays the view out again for the new size, which may
            # change the render target.
            self.output_size_changed.emit()
        width, height = size
        target = self._target
        buffer = self._target_framebuffer(target) if target is not None else None
        if target is None or buffer is None:
            self._render_context.render(
                flip_y=True,
                opengl_fbo={"fbo": self.defaultFramebufferObject(), "w": width, "h": height},
            )
        else:
            self._draw_cropped(target, buffer)
        if self._blank:
            # mpv still renders, so that its video output never waits for a
            # frame to be drawn; the picture is then painted over.
            functions = self.context().extraFunctions()
            functions.glBindFramebuffer(GL_FRAMEBUFFER, self.defaultFramebufferObject())
            functions.glDisable(GL_SCISSOR_TEST)
            functions.glClearColor(0.0, 0.0, 0.0, 1.0)
            functions.glClear(GL_COLOR_BUFFER_BIT)

    def _draw_cropped(self, target: RenderTarget, buffer: QOpenGLFramebufferObject) -> None:
        """Render into the aligned offscreen target and copy the widget's part of it."""
        assert self._render_context is not None
        width, height = self.output_size()
        self._render_context.render(
            flip_y=True,
            opengl_fbo={"fbo": buffer.handle(), "w": target.width, "h": target.height},
        )
        # Copy the part the widget covers, pixel for pixel. OpenGL counts rows
        # from the bottom: the widget's bottom row is target row
        # (target.height + target.y - height).
        functions = self.context().extraFunctions()
        functions.glBindFramebuffer(GL_READ_FRAMEBUFFER, buffer.handle())
        functions.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, self.defaultFramebufferObject())
        functions.glDisable(GL_SCISSOR_TEST)
        x0, y0 = -target.x, target.height + target.y - height
        functions.glBlitFramebuffer(
            x0, y0, x0 + width, y0 + height, 0, 0, width, height, GL_COLOR_BUFFER_BIT, GL_NEAREST
        )
        functions.glBindFramebuffer(GL_FRAMEBUFFER, self.defaultFramebufferObject())

    def _target_framebuffer(self, target: RenderTarget) -> QOpenGLFramebufferObject | None:
        """An offscreen buffer of the target's size (kept while the size stays)."""
        buffer = self._target_buffer
        if buffer is not None and buffer.size().toTuple() == (target.width, target.height):
            return buffer
        self._target_buffer = None
        del buffer  # free the old one while the context is current
        buffer = QOpenGLFramebufferObject(target.width, target.height)
        if not buffer.isValid():
            log.warning("Could not create a %dx%d render target", target.width, target.height)
            return None
        self._target_buffer = buffer
        return buffer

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
        """Free the mpv render context and the render target. Safe to call more than once."""
        if self._render_context is None:
            return
        self.makeCurrent()
        try:
            self._render_context.free()
        finally:
            self._render_context = None
            self._target_buffer = None  # freed while the context is current
            self._drawn_size = None
            self.doneCurrent()
