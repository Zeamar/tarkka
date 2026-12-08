# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for packaging/build_media.py, which builds libmpv and FFmpeg (ADR 0024, ADR 0031)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "tarkka_build_media", ROOT / "packaging" / "build_media.py"
)
assert spec is not None and spec.loader is not None
build_media = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = build_media  # for its dataclass
spec.loader.exec_module(build_media)


def make_library(prefix: Path, relative: str, content: bytes) -> Path:
    path = prefix / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@pytest.mark.parametrize("relative", ["lib/libarchive.so.13.8.11", "bin/libarchive-13.dll"])
def test_a_libarchive_with_all_filter_libraries_passes(tmp_path: Path, relative: str) -> None:
    make_library(tmp_path, relative, b"\x7fELF ... lzma_stream_decoder ... BZ2_bzDecompress")
    build_media.check_no_external_filters(tmp_path)


@pytest.mark.parametrize("command", [b"gzip -d", b"bzip2 -d", b"xz -d -qq"])
def test_a_libarchive_that_would_run_a_program_fails(tmp_path: Path, command: bytes) -> None:
    make_library(tmp_path, "lib/libarchive.so.13.8.11", b"\x7fELF\0" + command + b"\0")
    with pytest.raises(SystemExit, match="would run the external"):
        build_media.check_no_external_filters(tmp_path)


def test_the_built_libarchive_runs_no_programs() -> None:
    """The library build_media.py left in build/media, if it has been run here."""
    prefixes = [
        prefix
        for platform in build_media.PLATFORMS
        if any((prefix := build_media.MEDIA / platform / "prefix").glob("*/libarchive*"))
    ]
    if not prefixes:
        pytest.skip("build_media.py has not been run here")
    for prefix in prefixes:
        build_media.check_no_external_filters(prefix)
