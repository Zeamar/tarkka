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
from typing import TextIO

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
