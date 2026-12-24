# SPDX-License-Identifier: GPL-3.0-or-later
"""``tarkka --system-info``: versions and locations, for bug reports.

Help → System information shows the same report (:func:`report`; the main
window gets it from ``app.py``, since the UI does not import the backend).
Release builds are also checked with it after they are built (ADR 0018): it
loads libmpv and finds FFmpeg the way the player does, without opening a
window, and exits with status 1 when either is missing.
"""

from __future__ import annotations

import platform
import subprocess
import sys
from pathlib import Path
from typing import TextIO

import PySide6
from PySide6.QtCore import QSettings, qVersion

from tarkka import __version__
from tarkka.core import bundle
from tarkka.core.bookmarks import default_data_dir
from tarkka.core.loudness.cache import default_cache_dir as default_loudness_cache_dir
from tarkka.core.speech.models import default_models_dir
from tarkka.core.speech.recognition import has_whisper
from tarkka.core.subtitles.cache import default_cache_dir
from tarkka.core.subtitles.edits import default_edits_dir
from tarkka.core.subtitles.ffmpeg import FfmpegTools
from tarkka.diagnostics import CRASH_FILE_NAME, LOG_FILE_NAME, default_log_dir
from tarkka.features.screenshot.feature import default_folder as default_screenshot_folder

_VERSION_TIMEOUT_S = 10


def collect() -> tuple[list[tuple[str, str]], bool]:
    """Report lines as (label, value), and whether libmpv and FFmpeg were found.

    Needs a ``QCoreApplication`` with the organisation and application names set.
    """
    frozen = bundle.bundle_dirs()
    lines: list[tuple[str, str]] = [
        ("Tarkka", __version__),
        ("Build", f"release build in {frozen[0]}" if frozen else "running from source"),
        ("Python", sys.version.split()[0]),
        ("Platform", platform.platform()),
        ("Qt", f"{qVersion()} (PySide6 {PySide6.__version__})"),
    ]
    complete = True

    try:
        from tarkka.backends.mpv import library

        lines += library.describe()
    except (OSError, AttributeError) as exc:
        lines.append(("libmpv", f"NOT FOUND ({exc})"))
        complete = False
    lines += _shared_library_locations("libavcodec")

    tools = FfmpegTools.find()
    if tools is None:
        lines.append(("FFmpeg programs", "NOT FOUND (no subtitles from inside files, no waveform)"))
        complete = False
    else:
        origin = "bundled" if tools.bundled else "system"
        lines.append(("ffmpeg", f"{tools.ffmpeg} ({origin})"))
        lines.append(("ffprobe", tools.ffprobe))
        lines.append(("ffmpeg version", _first_output_line(tools, tools.ffmpeg)))
        whisper = "available" if has_whisper(tools) else "not available (no whisper filter)"
        lines.append(("Speech recognition", whisper))

    log_dir = default_log_dir()
    lines += [
        ("Log file", str(log_dir / LOG_FILE_NAME)),
        ("Crash log", str(log_dir / CRASH_FILE_NAME)),
        ("Subtitle cache", str(default_cache_dir())),
        ("Waveform cache", str(default_loudness_cache_dir())),
        ("Bookmarks fallback", str(default_data_dir())),
        ("Edited text", str(default_edits_dir())),
        ("Speech models", str(default_models_dir())),
        ("Screenshots (default)", str(default_screenshot_folder())),
        ("Settings", QSettings().fileName()),
    ]
    return lines, complete


def format_report(lines: list[tuple[str, str]]) -> str:
    """The report as text: one "label: value" line each, the values aligned."""
    width = max(len(label) for label, _value in lines)
    return "".join(f"{label + ':':<{width + 1}} {value}\n" for label, value in lines)


def report() -> str:
    """The report as text, for Help → System information.

    Starts libmpv and runs ``ffmpeg -version``, so call it in a worker thread.
    """
    lines, _complete = collect()
    return format_report(lines)


def write_report(stream: TextIO | None) -> int:
    """Write the report; the exit status is 1 when libmpv or FFmpeg is missing."""
    lines, complete = collect()
    if stream is not None:
        stream.write(format_report(lines))
        stream.flush()
    return 0 if complete else 1


def _first_output_line(tools: FfmpegTools, program: str) -> str:
    try:
        result = subprocess.run(
            [program, "-version"],
            capture_output=True,
            timeout=_VERSION_TIMEOUT_S,
            env=tools.env,
            creationflags=bundle.NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"could not run it ({exc})"
    text = result.stdout.decode("utf-8", errors="replace").strip()
    if result.returncode != 0 or not text:
        return f"could not run it (exit status {result.returncode})"
    return text.splitlines()[0]


def _shared_library_locations(prefix: str) -> list[tuple[str, str]]:
    """Where a shared library was loaded from (Linux only, from /proc/self/maps).

    Shows whether a release build uses its own FFmpeg libraries or the system's.
    """
    maps = Path("/proc/self/maps")
    if not maps.exists():
        return []
    found: set[str] = set()
    try:
        for line in maps.read_text().splitlines():
            parts = line.split(maxsplit=5)
            if len(parts) == 6 and Path(parts[5]).name.startswith(prefix + "."):
                found.add(parts[5])
    except OSError:
        return []
    return [(prefix, path) for path in sorted(found)]
