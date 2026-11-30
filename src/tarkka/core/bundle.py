# SPDX-License-Identifier: GPL-3.0-or-later
"""Running from a frozen release build.

Release builds are made with PyInstaller as one folder (ADR 0018): the
executable sits next to an ``_internal`` folder that holds Python, Qt,
libmpv, the FFmpeg programs and their libraries. Nothing here is needed
when Tarkka runs from source; every function then does nothing or returns
None.

On Linux, PyInstaller's bootloader points ``LD_LIBRARY_PATH`` at the bundle
so that the bundled libraries are found, and keeps the user's value in
``LD_LIBRARY_PATH_ORIG``. The dynamic loader reads the variable once, when
the process starts, so Tarkka can put the user's value back right away
(:func:`restore_environment`): libraries loaded later still come from the
bundle, while programs Tarkka starts (a file manager, a system FFmpeg) get
the environment the user had. Bundled programs get the bundle's library
path explicitly (:func:`program_env`).
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import MutableMapping
from pathlib import Path

#: Library path variables PyInstaller's bootloader changes (Linux, BSD; AIX).
_LIBRARY_PATH_VARIABLES = ("LD_LIBRARY_PATH", "LIBPATH")
_ORIGINAL_SUFFIX = "_ORIG"

#: ``creationflags`` that keep a console program from opening a console window
#: when started from a windowed (non-console) Windows program.
NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dirs() -> list[Path]:
    """Folders of a frozen build that may hold bundled files; empty from source.

    The executable's folder comes first, then PyInstaller's ``_internal``
    folder (``sys._MEIPASS``), where the libraries are.
    """
    if not is_frozen():
        return []
    directories = [Path(sys.executable).resolve().parent]
    internal = getattr(sys, "_MEIPASS", None)
    if internal is not None and Path(internal).resolve() not in directories:
        directories.append(Path(internal).resolve())
    return directories


def find_bundled(*names: str) -> Path | None:
    """The first of the given file names found in the bundle folders."""
    for directory in bundle_dirs():
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def is_bundled(path: str | os.PathLike[str]) -> bool:
    """Whether a file belongs to the frozen build Tarkka runs from."""
    resolved = Path(path).resolve()
    return any(resolved.is_relative_to(directory) for directory in bundle_dirs())


def restore_environment(environ: MutableMapping[str, str] = os.environ) -> None:
    """Give programs started from now on the library path the user had.

    Call once, early. Does nothing when not frozen or when the bootloader
    changed nothing.
    """
    if not is_frozen():
        return
    for name in _LIBRARY_PATH_VARIABLES:
        original = environ.pop(name + _ORIGINAL_SUFFIX, None)
        if original is not None:
            environ[name] = original
        elif name in environ and _points_into_bundle(environ[name]):
            del environ[name]


def program_env(program: str | os.PathLike[str]) -> dict[str, str] | None:
    """Environment for running ``program``; None means inherit Tarkka's own.

    A program from the bundle on Linux needs the bundle's library folder on
    its library path, because its libraries are bundled next to it.
    """
    if os.name != "posix" or sys.platform == "darwin" or not is_bundled(program):
        return None
    library_dir = str(Path(program).resolve().parent)
    env = dict(os.environ)
    current = env.get("LD_LIBRARY_PATH")
    env["LD_LIBRARY_PATH"] = library_dir + (os.pathsep + current if current else "")
    return env


def _points_into_bundle(value: str) -> bool:
    parts = [part for part in value.split(os.pathsep) if part]
    return bool(parts) and all(is_bundled(part) for part in parts)
