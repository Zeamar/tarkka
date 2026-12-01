# SPDX-License-Identifier: GPL-3.0-or-later
"""Logging and crash diagnostics.

Messages go to the terminal and to a log file, so that a problem can still be
investigated after the terminal has been closed:

- Python logging, including mpv's messages forwarded by the backend
- Qt's own messages (warnings from Qt plugins and the like)
- uncaught Python exceptions, also those raised inside Qt slots
- tracebacks of all threads on a hard crash, and on demand with
  ``kill -USR1 <pid>`` when the program seems to hang (written to the crash
  file by :mod:`faulthandler`)

On Windows, :mod:`faulthandler` is not enabled: its handler sees every
Windows exception before anyone handles it, including the ones libraries
raise and catch on purpose (LuaJIT, graphics drivers), and dumps all
threads each time while they keep running. That stalled playback and could
crash the dump itself (ADR 0018). Instead, an unhandled-exception filter
writes the tracebacks only when an exception would really end the program.

On Linux the files are in ``~/.local/state/tarkka/``; elsewhere in Qt's
generic state location (``tarkka --system-info`` shows where).
"""

from __future__ import annotations

import faulthandler
import logging
import logging.handlers
import os
import signal
import sys
import types
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from PySide6.QtCore import QMessageLogContext, QStandardPaths, QtMsgType, qInstallMessageHandler

APP_DIR_NAME = "tarkka"
LOG_FILE_NAME = "tarkka.log"
CRASH_FILE_NAME = "crash.log"
MAX_LOG_BYTES = 1_000_000
LOG_BACKUPS = 3

CONSOLE_FORMAT = "%(levelname)s %(name)s: %(message)s"
FILE_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

_QT_LEVELS: dict[QtMsgType, int] = {
    QtMsgType.QtDebugMsg: logging.DEBUG,
    QtMsgType.QtInfoMsg: logging.INFO,
    QtMsgType.QtWarningMsg: logging.WARNING,
    QtMsgType.QtCriticalMsg: logging.ERROR,
    QtMsgType.QtFatalMsg: logging.CRITICAL,
}

log = logging.getLogger(__name__)


def default_log_dir() -> Path:
    """Directory for log files: ``$XDG_STATE_HOME/tarkka`` on Linux."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericStateLocation)
    if not base:
        base = str(Path.home() / ".local" / "state")
    return Path(base) / APP_DIR_NAME


@dataclass
class Diagnostics:
    """Installed diagnostics. Call :meth:`close` to undo everything."""

    log_path: Path | None = None
    crash_path: Path | None = None
    _handlers: list[logging.Handler] = field(default_factory=list)
    _crash_file: TextIO | None = None
    #: Windows: the installed exception filter (kept alive) and the one before it.
    _crash_filter: Any = None
    _previous_excepthook: object = None
    _previous_level: int = logging.WARNING

    def close(self) -> None:
        root = logging.getLogger()
        for handler in self._handlers:
            root.removeHandler(handler)
            handler.close()
        self._handlers.clear()
        root.setLevel(self._previous_level)
        qInstallMessageHandler(None)
        if self._previous_excepthook is not None:
            sys.excepthook = self._previous_excepthook  # type: ignore[assignment]
            self._previous_excepthook = None
        if self._crash_file is not None:
            if self._crash_filter is not None:
                _restore_unhandled_exception_filter(self._crash_filter)
                self._crash_filter = None
            else:
                if hasattr(signal, "SIGUSR1"):
                    faulthandler.unregister(signal.SIGUSR1)
                faulthandler.disable()
            self._crash_file.close()
            self._crash_file = None


def setup_diagnostics(
    *,
    debug: bool = False,
    log_dir: Path | None = None,
    crash_dumps: bool = True,
) -> Diagnostics:
    """Install logging to terminal and file, Qt message routing and crash dumps.

    Failing to create the log directory is not fatal: logging then goes to
    the terminal only.
    """
    root = logging.getLogger()
    diagnostics = Diagnostics(_previous_level=root.level)
    root.setLevel(logging.DEBUG if debug else logging.INFO)

    # A windowed Windows build has no terminal: sys.stderr is None there.
    if sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(logging.Formatter(CONSOLE_FORMAT))
        root.addHandler(console)
        diagnostics._handlers.append(console)

    directory = log_dir if log_dir is not None else default_log_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        log_path = directory / LOG_FILE_NAME
        file_handler = logging.handlers.RotatingFileHandler(
            log_path, maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter(FILE_FORMAT))
        root.addHandler(file_handler)
        diagnostics._handlers.append(file_handler)
        diagnostics.log_path = log_path
        if crash_dumps:
            diagnostics.crash_path = directory / CRASH_FILE_NAME
            diagnostics._crash_file = _open_crash_file(diagnostics.crash_path)
            if os.name == "nt":
                diagnostics._crash_filter = _install_unhandled_exception_filter(
                    diagnostics._crash_file
                )
            else:
                faulthandler.enable(diagnostics._crash_file, all_threads=True)
                if hasattr(signal, "SIGUSR1"):
                    faulthandler.register(signal.SIGUSR1, diagnostics._crash_file, all_threads=True)
    except OSError as exc:
        log.warning("Could not create log files in %s: %s", directory, exc)

    qInstallMessageHandler(_qt_message_handler)
    diagnostics._previous_excepthook = sys.excepthook
    sys.excepthook = _log_uncaught_exception
    return diagnostics


def _open_crash_file(path: Path) -> TextIO:
    # Keep earlier dumps (the user may not have read them yet), but do not
    # let the file grow without limit.
    if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
        path.unlink()
    crash_file = path.open("a", encoding="utf-8")
    crash_file.write(f"=== Tarkka started {datetime.now().isoformat(timespec='seconds')}, ")
    crash_file.write(f"pid {os.getpid()}\n")
    crash_file.flush()
    return crash_file


#: Names of common fatal Windows exception codes, as faulthandler prints them.
_WINDOWS_EXCEPTIONS = {
    0xC0000005: "access violation",
    0xC0000094: "int divide by zero",
    0xC00000FD: "stack overflow",
    0xC000001D: "illegal instruction",
    0xC0000409: "stack buffer overrun",
}


def _install_unhandled_exception_filter(crash_file: TextIO) -> tuple[Any, int | None]:
    """Write all threads' tracebacks to ``crash_file`` when an exception is not handled.

    Windows only. Returns what :func:`_restore_unhandled_exception_filter` needs.
    """
    import ctypes
    from ctypes import wintypes

    class ExceptionRecord(ctypes.Structure):
        _fields_ = [
            ("ExceptionCode", wintypes.DWORD),
            ("ExceptionFlags", wintypes.DWORD),
            ("ExceptionRecord", ctypes.c_void_p),
            ("ExceptionAddress", ctypes.c_void_p),
        ]

    class ExceptionPointers(ctypes.Structure):
        _fields_ = [
            ("ExceptionRecord", ctypes.POINTER(ExceptionRecord)),
            ("ContextRecord", ctypes.c_void_p),
        ]

    filter_type = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(ExceptionPointers))

    def on_unhandled_exception(pointers: Any) -> int:
        try:
            code = pointers.contents.ExceptionRecord.contents.ExceptionCode
            name = _WINDOWS_EXCEPTIONS.get(code, f"code 0x{code:08x}")
            crash_file.write(f"Windows fatal exception: {name}\n\n")
            crash_file.flush()
            faulthandler.dump_traceback(crash_file, all_threads=True)
        except BaseException:  # nothing more can be done while crashing
            pass
        return 0  # EXCEPTION_CONTINUE_SEARCH: Windows ends the program as usual

    callback = filter_type(on_unhandled_exception)
    kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
    kernel32.SetUnhandledExceptionFilter.restype = ctypes.c_void_p
    kernel32.SetUnhandledExceptionFilter.argtypes = [ctypes.c_void_p]
    previous = kernel32.SetUnhandledExceptionFilter(ctypes.cast(callback, ctypes.c_void_p))
    return callback, previous


def _restore_unhandled_exception_filter(installed: tuple[Any, int | None]) -> None:
    import ctypes

    _callback, previous = installed
    kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
    kernel32.SetUnhandledExceptionFilter.restype = ctypes.c_void_p
    kernel32.SetUnhandledExceptionFilter.argtypes = [ctypes.c_void_p]
    kernel32.SetUnhandledExceptionFilter(previous)


def _qt_message_handler(msg_type: QtMsgType, context: QMessageLogContext, message: str) -> None:
    category = context.category or "default"
    name = category if category.startswith("qt") else f"qt.{category}"
    logging.getLogger(name).log(_QT_LEVELS.get(msg_type, logging.WARNING), "%s", message)


def _log_uncaught_exception(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: types.TracebackType | None,
) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    logging.getLogger("tarkka").critical("Uncaught exception", exc_info=(exc_type, exc, tb))
