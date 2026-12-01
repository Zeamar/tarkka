# SPDX-License-Identifier: GPL-3.0-or-later
import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import qWarning

from tarkka.diagnostics import (
    APP_DIR_NAME,
    LOG_FILE_NAME,
    Diagnostics,
    default_log_dir,
    setup_diagnostics,
)


@pytest.fixture
def diagnostics(qapp, tmp_path: Path) -> Iterator[Diagnostics]:
    # crash_dumps=False: pytest uses faulthandler itself.
    installed = setup_diagnostics(log_dir=tmp_path / "logs", crash_dumps=False)
    yield installed
    installed.close()


def log_text(diagnostics: Diagnostics) -> str:
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert diagnostics.log_path is not None
    return diagnostics.log_path.read_text(encoding="utf-8")


def test_log_file_is_created(diagnostics: Diagnostics, tmp_path: Path) -> None:
    assert diagnostics.log_path == tmp_path / "logs" / LOG_FILE_NAME
    logging.getLogger("tarkka.test").info("hello from the test")
    assert "hello from the test" in log_text(diagnostics)


def test_qt_messages_go_to_the_log(diagnostics: Diagnostics) -> None:
    qWarning("a warning from Qt")
    assert "a warning from Qt" in log_text(diagnostics)


def test_uncaught_exceptions_are_logged(diagnostics: Diagnostics) -> None:
    try:
        raise ValueError("something broke")
    except ValueError as exc:
        sys.excepthook(type(exc), exc, exc.__traceback__)
    text = log_text(diagnostics)
    assert "Uncaught exception" in text
    assert "something broke" in text


def test_close_restores_state(qapp, tmp_path: Path) -> None:
    hook_before = sys.excepthook
    handlers_before = list(logging.getLogger().handlers)
    installed = setup_diagnostics(log_dir=tmp_path, crash_dumps=False)
    installed.close()
    assert sys.excepthook is hook_before
    assert logging.getLogger().handlers == handlers_before


def test_unwritable_log_dir_is_not_fatal(qapp, tmp_path: Path) -> None:
    blocker = tmp_path / "file-in-the-way"
    blocker.write_text("x")
    installed = setup_diagnostics(log_dir=blocker / "logs", crash_dumps=False)
    try:
        assert installed.log_path is None
    finally:
        installed.close()


def test_default_log_dir_ends_with_app_name() -> None:
    assert default_log_dir().name == APP_DIR_NAME


windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows exception handling")

# Runs in a child process, so that a real crash can be tested.
_CRASH_CHILD = r"""
import ctypes, sys
from pathlib import Path
from tarkka.diagnostics import setup_diagnostics

diagnostics = setup_diagnostics(log_dir=Path(sys.argv[1]))
kernel32 = ctypes.WinDLL("kernel32")
kernel32.SetErrorMode(0x0002)  # SEM_NOGPFAULTERRORBOX: no crash dialog
# An exception that is raised and handled, as LuaJIT does for every script
# error (ctypes handles exceptions in the functions it calls).
try:
    kernel32.RaiseException(0xE24C4A02, 0, 0, None)
except OSError:
    pass
if sys.argv[2] == "crash":
    kernel32.CreateThread.restype = ctypes.c_void_p
    kernel32.CreateThread.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.c_void_p,
    ]
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    # A thread that starts at an invalid address: nobody handles that.
    thread = kernel32.CreateThread(None, 0, 16, None, 0, None)
    kernel32.WaitForSingleObject(thread, 20000)
diagnostics.close()
"""


def _run_crash_child(tmp_path: Path, mode: str) -> tuple[int, str]:
    result = subprocess.run(
        [sys.executable, "-c", _CRASH_CHILD, str(tmp_path), mode],
        capture_output=True,
        timeout=120,
        check=False,
    )
    return result.returncode, (tmp_path / "crash.log").read_text(encoding="utf-8")


@windows_only
def test_handled_windows_exceptions_are_not_crashes(tmp_path: Path) -> None:
    status, crash_log = _run_crash_child(tmp_path, "handled")
    assert status == 0
    assert "fatal exception" not in crash_log
    assert crash_log.startswith("=== Tarkka started")


@windows_only
def test_unhandled_windows_exception_writes_tracebacks(tmp_path: Path) -> None:
    status, crash_log = _run_crash_child(tmp_path, "crash")
    assert status != 0
    assert crash_log.count("Windows fatal exception") == 1
    assert "Windows fatal exception: access violation" in crash_log
    assert "most recent call first" in crash_log
