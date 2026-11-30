# SPDX-License-Identifier: GPL-3.0-or-later
"""Loading libmpv through python-mpv, preferring a release build's own copy.

python-mpv looks for libmpv with :func:`ctypes.util.find_library` when it is
imported. From source that finds the system's libmpv. A frozen release build
bundles libmpv (ADR 0017), but ``find_library`` would not find it there: on
Linux it relies on ``ldconfig`` or a compiler, on Windows on ``PATH``, and
either could pick up another copy first. While python-mpv is imported,
``find_library`` therefore answers with the bundled file.
"""

from __future__ import annotations

import ctypes.util
import importlib
import sys
from pathlib import Path
from types import ModuleType

from tarkka.core import bundle

#: File names of libmpv in a release build: Windows, then Linux.
BUNDLED_NAMES = ("libmpv-2.dll", "libmpv.so.2", "libmpv.so.1")


def import_mpv() -> ModuleType:
    """Import python-mpv, with the bundled libmpv when there is one."""
    if "mpv" in sys.modules:
        return sys.modules["mpv"]
    library = bundle.find_bundled(*BUNDLED_NAMES)
    if library is None:
        return importlib.import_module("mpv")
    original = ctypes.util.find_library

    def find_library(name: str) -> str | None:
        return str(library) if "mpv" in name else original(name)

    ctypes.util.find_library = find_library
    try:
        return importlib.import_module("mpv")
    finally:
        ctypes.util.find_library = original


def loaded_library(module: ModuleType) -> Path | None:
    """The libmpv file python-mpv has loaded, if it reports one."""
    name = getattr(getattr(module, "backend", None), "_name", None)
    return Path(name) if name else None


def describe() -> list[tuple[str, str]]:
    """libmpv's location and versions, for ``tarkka --system-info``.

    Raises OSError when libmpv cannot be loaded.
    """
    module = import_mpv()
    lines = [("libmpv", str(loaded_library(module) or "?"))]
    # A handle without video or audio output, only to ask for versions.
    handle = module.MPV(vo="null", ao="null")
    try:
        lines.append(("mpv version", str(handle.mpv_version)))
        lines.append(("FFmpeg in libmpv", str(handle.ffmpeg_version)))
    finally:
        handle.terminate()
    return lines
