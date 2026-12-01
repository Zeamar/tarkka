# SPDX-License-Identifier: GPL-3.0-or-later
"""mpv's software renderer driven from the GUI thread, for tests without OpenGL.

It stands in for :class:`~tarkka.backends.mpv.video_widget.MpvVideoWidget`
the way that matters for timing: mpv's update callback is queued to the GUI
thread, which renders there, so the GUI thread is mpv's render thread as in
the application. It needs no GPU, so it also runs on CI machines.
"""

from __future__ import annotations

import ctypes

import mpv
from PySide6.QtCore import QObject, Qt, Signal

# Render parameters of mpv's software renderer (render.h). python-mpv 1.0.8
# does not know them, so the parameter list is built here.
_SW_SIZE = 17
_SW_FORMAT = 18
_SW_STRIDE = 19
_SW_POINTER = 20
_BYTES_PER_PIXEL = 4  # "rgb0"


class SoftwareVideoOutput(QObject):
    """Renders every frame mpv offers into a memory buffer, on the GUI thread."""

    _frame_ready = Signal()

    def __init__(self, handle: mpv.MPV, width: int = 320, height: int = 240) -> None:
        super().__init__()
        self.frames = 0
        self._context: mpv.MpvRenderContext | None = mpv.MpvRenderContext(handle, "sw")
        self._size = (ctypes.c_int * 2)(width, height)
        self._format = ctypes.c_char_p(b"rgb0")
        self._stride = ctypes.c_size_t(width * _BYTES_PER_PIXEL)
        self._buffer = ctypes.create_string_buffer(width * height * _BYTES_PER_PIXEL)
        values = [
            (_SW_SIZE, ctypes.cast(self._size, ctypes.c_void_p)),
            (_SW_FORMAT, ctypes.cast(self._format, ctypes.c_void_p)),
            (_SW_STRIDE, ctypes.cast(ctypes.pointer(self._stride), ctypes.c_void_p)),
            (_SW_POINTER, ctypes.cast(self._buffer, ctypes.c_void_p)),
        ]
        # Zero-filled, so the last entry ends the list (MPV_RENDER_PARAM_INVALID).
        self._params = (mpv.MpvRenderParam * (len(values) + 1))()
        for param, (type_id, data) in zip(self._params, values, strict=False):
            param.type_id = type_id
            param.data = data
        self._frame_ready.connect(self._render, Qt.ConnectionType.QueuedConnection)
        self._context.update_cb = self._frame_ready.emit

    def _render(self) -> None:
        if self._context is None or not self._context.update():
            return
        # The render call itself, like MpvVideoWidget.paintGL(), with mpv's
        # default timing: it waits until the frame's display time.
        mpv._mpv_render_context_render(self._context.handle, self._params)
        self.frames += 1

    def free(self) -> None:
        """Free the render context; before the mpv core is terminated."""
        if self._context is not None:
            self._context.free()
            self._context = None
