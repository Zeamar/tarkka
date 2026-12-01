# SPDX-License-Identifier: GPL-3.0-or-later
"""Files that ship with the program, such as the application icon."""

from __future__ import annotations

from pathlib import Path

_DIRECTORY = Path(__file__).resolve().parent


def path(name: str) -> Path:
    """Location of a bundled resource file."""
    return _DIRECTORY / name
