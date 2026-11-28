# SPDX-License-Identifier: GPL-3.0-or-later
import logging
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
