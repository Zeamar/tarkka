# SPDX-License-Identifier: GPL-3.0-or-later
"""``tarkka --system-info``."""

from __future__ import annotations

import io

import pytest
from PySide6.QtGui import QIcon

from tarkka import __version__, resources, system_info
from tarkka.app import parse_args
from tarkka.core.subtitles.ffmpeg import FfmpegTools


def test_system_info_option() -> None:
    assert parse_args(["--system-info"]).system_info
    assert not parse_args([]).system_info


@pytest.mark.integration
def test_report_names_versions_and_locations(c_numeric_locale) -> None:
    # libmpv refuses to start with a decimal comma (QApplication sets the
    # locale from the environment); the program sets LC_NUMERIC=C itself.
    stream = io.StringIO()
    status = system_info.write_report(stream)
    report = stream.getvalue()
    labels = {line.split(":", 1)[0] for line in report.splitlines()}
    assert {"Tarkka", "libmpv", "mpv version", "Log file", "Subtitle cache"} <= labels
    assert f"Tarkka: {__version__}" in " ".join(report.split())
    assert status == (0 if FfmpegTools.find() is not None else 1)


def test_application_icon_loads(qapp) -> None:
    icon = QIcon(str(resources.path("tarkka.svg")))
    assert not icon.isNull()
    assert not icon.pixmap(32, 32).isNull()
