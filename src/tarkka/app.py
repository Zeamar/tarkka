# SPDX-License-Identifier: GPL-3.0-or-later
"""Application entry point."""

from __future__ import annotations

import argparse
import io
import locale
import logging
import os
import signal
import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from tarkka import __version__, resources
from tarkka.backends import create_player
from tarkka.core import bundle
from tarkka.core.subtitles.cache import SubtitleCache
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.diagnostics import setup_diagnostics
from tarkka.features import builtin_features
from tarkka.garbage_collector import GarbageCollector
from tarkka.ui.main_window import MainWindow
from tarkka.ui.opengl_check import failure_box, opengl_failure

log = logging.getLogger(__name__)

#: How often Python gets control while Qt's event loop runs, so that signal
#: handlers (Ctrl+C) are executed promptly.
SIGNAL_POLL_MS = 200


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="tarkka",
        description="A video player for close inspection.",
    )
    parser.add_argument("file", nargs="?", type=Path, help="video file to open")
    parser.add_argument(
        "--hwdec",
        default="no",
        metavar="MODE",
        help="hardware decoding mode passed to mpv, e.g. 'auto-safe' (default: 'no', "
        "software decoding, which gives the most reliable frames)",
    )
    parser.add_argument("--debug", action="store_true", help="enable debug logging")
    parser.add_argument(
        "--system-info",
        action="store_true",
        help="show versions, where libmpv and FFmpeg were found and where files are kept, "
        "then exit",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


#: Options that only print something and exit.
_PRINTING_OPTIONS = frozenset({"-h", "--help", "--version", "--system-info"})


def attach_parent_console(argv: list[str]) -> None:
    """Let a windowed Windows build print ``--help``, ``--version`` and ``--system-info``.

    Such a program has no terminal of its own (``sys.stdout`` is None). When it
    was started from one, its output goes there instead.
    """
    if os.name != "nt" or sys.stdout is not None or not _PRINTING_OPTIONS & set(argv):
        return
    import ctypes

    attach_parent_process = -1
    if not ctypes.windll.kernel32.AttachConsole(attach_parent_process):  # type: ignore[attr-defined]
        return
    encoding = windows_console_encoding() or "utf-8"
    console = open("CONOUT$", "w", encoding=encoding, errors="replace")  # noqa: SIM115
    sys.stdout = sys.stderr = console


def windows_console_encoding() -> str | None:
    """The code page a Windows terminal reads Tarkka's output with; None elsewhere.

    Python writes to a pipe in the ANSI code page, but PowerShell and the
    console decode with the console's (OEM) code page, which garbles ä and ö.
    """
    if os.name != "nt":
        return None
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    return f"cp{kernel32.GetConsoleOutputCP() or kernel32.GetOEMCP()}"


def install_interrupt_handler(app: QApplication, window: MainWindow) -> None:
    """Make Ctrl+C in the terminal close the window cleanly; a second Ctrl+C kills."""

    def on_interrupt(_signum: int, _frame: object) -> None:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        log.info("Interrupted: closing. Press Ctrl+C again to quit immediately.")
        # Python runs this handler between any two bytecodes of the main
        # thread, e.g. in the middle of painting a video frame. Closing right
        # here would shut mpv down under the painter's feet, so only schedule
        # the close for the next event loop iteration.
        QTimer.singleShot(0, window.close)

    signal.signal(signal.SIGINT, on_interrupt)
    # Python runs signal handlers only when the interpreter has control; a
    # periodic no-op timer gives it that chance while Qt's event loop runs.
    timer = QTimer(app)
    timer.timeout.connect(lambda: None)
    timer.start(SIGNAL_POLL_MS)


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    attach_parent_console(arguments)
    args = parse_args(arguments)
    # Programs started from here on (FFmpeg, a file manager) get the user's
    # library path back, not the one a release build's launcher set.
    bundle.restore_environment()

    QCoreApplication.setOrganizationName("tarkka")
    QCoreApplication.setApplicationName("tarkka")
    QCoreApplication.setApplicationVersion(__version__)
    if args.system_info:
        return print_system_info()
    # Lets OpenGL widgets be re-parented (e.g. into dock widgets) without losing state.
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    # Note: QGuiApplication.setDesktopFileName() is deliberately not called.
    # Qt then registers the app with the desktop portal, which fails with a
    # warning unless a tarkka.desktop file is installed. Set it (before the
    # QApplication is created) once packaging installs a desktop file.
    app = QApplication(sys.argv[:1])
    app.setWindowIcon(QIcon(str(resources.path("tarkka.svg"))))
    # Cyclic garbage is collected on the GUI thread only, never on python-mpv's
    # or a worker's thread (ADR 0028).
    GarbageCollector(app).start()

    diagnostics = setup_diagnostics(debug=args.debug)
    log.info("Tarkka %s starting; log file: %s", __version__, diagnostics.log_path)
    failure = opengl_failure()
    if failure:
        # The window would open black, with only the sound working.
        log.error("Cannot show video: %s", failure)
        failure_box().exec()
        diagnostics.close()
        return 1

    # libmpv requires the C numeric locale; QApplication has just reset it
    # from the environment (e.g. a decimal comma on Finnish systems).
    locale.setlocale(locale.LC_NUMERIC, "C")

    player = create_player(hardware_decoding=args.hwdec)
    subtitles = SubtitleStore(player, cache=SubtitleCache())
    if not subtitles.ffmpeg_available:
        log.warning("FFmpeg not found: subtitles inside videos cannot be listed or searched")
    from tarkka import system_info

    window = MainWindow(
        player,
        subtitles=subtitles,
        features=builtin_features(),
        system_report=system_info.report,
        log_folder=diagnostics.log_path.parent if diagnostics.log_path is not None else None,
    )
    install_interrupt_handler(app, window)
    window.show()
    if args.file is not None:
        window.open_path(args.file.expanduser().resolve())
    try:
        return app.exec()
    finally:
        log.info("Tarkka exiting")
        diagnostics.close()


def print_system_info() -> int:
    from tarkka import system_info

    # No window is needed, so this works without a display (release build checks).
    app = QCoreApplication(sys.argv[:1])  # noqa: F841 (must exist while reporting)
    locale.setlocale(locale.LC_NUMERIC, "C")
    encoding = windows_console_encoding()
    if encoding is not None and isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding=encoding, errors="replace")
    return system_info.write_report(sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
