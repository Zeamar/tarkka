# SPDX-License-Identifier: GPL-3.0-or-later
"""Help → System information: the ``--system-info`` report in a window (with a fake player)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QApplication, QLabel

from tarkka import system_info
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.ui.main_window import MainWindow
from tarkka.ui.system_info_window import COLLECTING_TEXT, SystemInfoWindow
from tests.fakes import FakePlayer

TIMEOUT_MS = 5000
REPORT = "Tarkka: 9.9\nlibmpv: /somewhere/libmpv.so.2\n"


class FakeReport:
    """Stands for ``system_info.report``: records the threads it is called in."""

    def __init__(self, result: Callable[[], str] = lambda: REPORT) -> None:
        self._result = result
        self.threads: list[threading.Thread] = []
        self.release = threading.Event()
        self.release.set()

    def __call__(self) -> str:
        self.threads.append(threading.current_thread())
        assert self.release.wait(TIMEOUT_MS / 1000)
        return self._result()


def make_window(
    qtbot, tmp_path: Path, report: Callable[[], str] | None, log_folder: Path | None = None
) -> MainWindow:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = FakePlayer()
    win = MainWindow(
        player,
        settings=settings,
        subtitles=SubtitleStore(player, tools=None),
        system_report=report,
        log_folder=log_folder,
    )
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    return win


@pytest.fixture
def report() -> FakeReport:
    return FakeReport()


@pytest.fixture
def window(qtbot, tmp_path: Path, report: FakeReport) -> Iterator[MainWindow]:
    win = make_window(qtbot, tmp_path, report)
    yield win
    report.release.set()
    win.close()


def help_texts(window: MainWindow) -> list[str]:
    return [action.text() for action in window.menu("Help").actions()]


def open_system_info(qtbot, window: MainWindow) -> SystemInfoWindow:
    """Choose Help → System information and wait until the report is shown."""
    (action,) = [a for a in window.menu("Help").actions() if a.text() == "&System information…"]
    action.trigger()
    (shown,) = window.findChildren(SystemInfoWindow)
    assert shown.isVisible()
    qtbot.waitUntil(lambda: bool(shown.text()), timeout=TIMEOUT_MS)
    return shown


def test_shows_the_report_and_copies_it(qtbot, window: MainWindow) -> None:
    shown = open_system_info(qtbot, window)
    assert shown.windowTitle() == "System information"
    assert shown.view.toPlainText() == REPORT
    assert shown.copy_button.isEnabled()

    QGuiApplication.clipboard().clear()
    shown.copy_button.click()
    assert QGuiApplication.clipboard().text() == REPORT


def test_the_report_is_collected_in_a_worker_while_the_window_says_so(
    qtbot, window: MainWindow, report: FakeReport
) -> None:
    report.release.clear()  # the report takes its time
    window.show_system_info()
    (shown,) = window.findChildren(SystemInfoWindow)
    assert shown.isVisible()
    assert shown.view.toPlainText() == ""
    assert shown.view.placeholderText() == COLLECTING_TEXT
    assert not shown.copy_button.isEnabled()

    with qtbot.waitSignal(shown.report_shown, timeout=TIMEOUT_MS):
        report.release.set()
    assert shown.view.toPlainText() == REPORT
    assert report.threads and report.threads[0] is not threading.main_thread()


def test_one_window_that_does_not_block_and_collects_once(
    qtbot, window: MainWindow, report: FakeReport
) -> None:
    shown = open_system_info(qtbot, window)
    assert not shown.isModal()
    assert QApplication.activeModalWidget() is None
    shown.close()
    assert not shown.isVisible()

    assert open_system_info(qtbot, window) is shown
    assert shown.isVisible()
    assert len(report.threads) == 1


def test_open_log_folder_shows_the_folder_of_the_logs(
    qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[QUrl] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    folder = tmp_path / "logs"
    win = make_window(qtbot, tmp_path, FakeReport(), folder)
    shown = open_system_info(qtbot, win)
    assert shown.log_folder_button is not None
    assert shown.log_folder_button.text() == "Open log &folder"
    shown.log_folder_button.click()
    assert opened == [QUrl.fromLocalFile(str(folder))]
    win.close()


def test_without_a_log_folder_there_is_no_button(qtbot, window: MainWindow) -> None:
    shown = open_system_info(qtbot, window)
    assert shown.log_folder_button is None
    assert "Open log folder" not in " ".join(label.text() for label in shown.findChildren(QLabel))


def test_a_report_that_fails_is_said_so(qtbot, tmp_path: Path) -> None:
    def broken() -> str:
        raise OSError("no such thing")

    win = make_window(qtbot, tmp_path, FakeReport(broken))
    shown = win.show_system_info()
    qtbot.waitUntil(lambda: "no such thing" in shown.view.placeholderText(), timeout=TIMEOUT_MS)
    assert shown.text() == ""
    assert not shown.copy_button.isEnabled()
    win.close()


def test_no_menu_item_without_a_report(qtbot, tmp_path: Path) -> None:
    win = make_window(qtbot, tmp_path, None)
    assert "&System information…" not in help_texts(win)
    assert "&Keyboard shortcuts" in help_texts(win)
    win.close()


def test_report_lines_are_aligned() -> None:
    text = system_info.format_report([("Tarkka", "1.0"), ("Log file", "/x/tarkka.log")])
    assert text == "Tarkka:   1.0\nLog file: /x/tarkka.log\n"


@pytest.mark.integration
def test_the_real_report_while_a_video_plays(
    qtbot, c_numeric_locale, tmp_path: Path, video_clip: Path
) -> None:
    # The report starts a second libmpv instance in a worker thread; the
    # player's own instance must keep playing meanwhile.
    pytest.importorskip("mpv")
    from tarkka.backends.mpv import MpvPlayer

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    player = MpvPlayer(audio_output="null")
    win = MainWindow(player, settings=settings, system_report=system_info.report)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    with qtbot.waitSignal(player.file_loaded, timeout=TIMEOUT_MS * 2):
        win.open_path(video_clip)
    player.play()

    shown = win.show_system_info()
    qtbot.waitUntil(lambda: bool(shown.text()), timeout=TIMEOUT_MS * 2)
    labels = {line.split(":", 1)[0] for line in shown.text().splitlines()}
    assert {"Tarkka", "libmpv", "mpv version", "Log file"} <= labels

    start = player.position
    qtbot.waitUntil(lambda: player.position > start + 0.2, timeout=TIMEOUT_MS)
    win.close()
