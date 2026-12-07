# SPDX-License-Identifier: GPL-3.0-or-later
"""Running from a frozen release build, simulated in a temporary folder."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from tarkka.core import bundle
from tarkka.core.subtitles.ffmpeg import FfmpegTools

posix_only = pytest.mark.skipif(os.name != "posix", reason="library paths are a POSIX matter")


@pytest.fixture
def frozen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pretend to run from a PyInstaller one-folder build in ``tmp_path/tarkka``."""
    root = tmp_path / "tarkka"
    internal = root / "_internal"
    internal.mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    monkeypatch.setattr(sys, "executable", str(root / "tarkka"))
    return root


def _program(directory: Path, name: str) -> Path:
    path = directory / (name + (".exe" if os.name == "nt" else ""))
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def test_nothing_is_bundled_when_running_from_source() -> None:
    assert not bundle.is_frozen()
    assert bundle.bundle_dirs() == []
    assert bundle.find_bundled("libmpv.so.2") is None
    assert not bundle.is_bundled(__file__)


def test_bundle_folders_and_files(frozen: Path) -> None:
    internal = frozen / "_internal"
    assert bundle.bundle_dirs() == [frozen.resolve(), internal.resolve()]
    (internal / "libmpv.so.2").write_bytes(b"")
    assert bundle.find_bundled("libmpv-2.dll", "libmpv.so.2") == internal.resolve() / "libmpv.so.2"
    assert bundle.is_bundled(internal / "libmpv.so.2")
    assert not bundle.is_bundled(frozen.parent / "elsewhere")


def test_bundled_ffmpeg_comes_first(
    frozen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    system = tmp_path / "bin"
    system.mkdir()
    _program(system, "ffmpeg")
    _program(system, "ffprobe")
    monkeypatch.setenv("PATH", str(system))
    found = FfmpegTools.find()
    assert found is not None and not found.bundled
    assert Path(found.ffmpeg).parent == system

    internal = frozen / "_internal"
    ffmpeg = _program(internal, "ffmpeg")
    _program(internal, "ffprobe")
    found = FfmpegTools.find()
    assert found is not None and found.bundled
    assert Path(found.ffmpeg).resolve() == ffmpeg.resolve()


def test_ffmpeg_needs_both_programs_from_the_same_place(
    frozen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    system = tmp_path / "bin"
    system.mkdir()
    _program(system, "ffprobe")
    _program(frozen / "_internal", "ffmpeg")
    monkeypatch.setenv("PATH", str(system))
    assert FfmpegTools.find() is None


@posix_only
def test_bundled_programs_find_bundled_libraries(
    frozen: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    internal = frozen / "_internal"
    ffmpeg = _program(internal, "ffmpeg")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/user/lib")
    env = bundle.program_env(ffmpeg)
    assert env is not None
    assert env["LD_LIBRARY_PATH"] == f"{internal.resolve()}{os.pathsep}/opt/user/lib"
    assert bundle.program_env("/usr/bin/ffmpeg") is None


@posix_only
def test_restore_environment(frozen: Path) -> None:
    internal = str((frozen / "_internal").resolve())
    environ = {
        "LD_LIBRARY_PATH": internal + ":/opt/user/lib",
        "LD_LIBRARY_PATH_ORIG": "/opt/user/lib",
    }
    bundle.restore_environment(environ)
    assert environ == {"LD_LIBRARY_PATH": "/opt/user/lib"}

    # The user had no library path: the bootloader's own is removed.
    environ = {"LD_LIBRARY_PATH": internal}
    bundle.restore_environment(environ)
    assert environ == {}

    # A path the bootloader did not set is left alone.
    environ = {"LD_LIBRARY_PATH": "/opt/user/lib"}
    bundle.restore_environment(environ)
    assert environ == {"LD_LIBRARY_PATH": "/opt/user/lib"}


def test_restore_environment_from_source_changes_nothing() -> None:
    environ = {"LD_LIBRARY_PATH": "/x", "LD_LIBRARY_PATH_ORIG": "/y"}
    bundle.restore_environment(environ)
    assert environ == {"LD_LIBRARY_PATH": "/x", "LD_LIBRARY_PATH_ORIG": "/y"}


def _loaded_libmpv() -> Path | None:
    maps = Path("/proc/self/maps")
    if not maps.exists():
        return None
    for line in maps.read_text().splitlines():
        path = line.split(maxsplit=5)[-1]
        if "/libmpv.so" in path:
            return Path(path)
    return None


@pytest.mark.integration
def test_python_mpv_loads_the_bundled_libmpv(frozen: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tarkka.backends.mpv import library

    system_library = _loaded_libmpv()
    if system_library is None:
        pytest.skip("cannot tell where libmpv is loaded from on this platform")
    bundled = frozen.resolve() / "_internal" / "libmpv.so.2"
    bundled.symlink_to(system_library)
    # Import python-mpv afresh; the test's own copy is put back afterwards.
    monkeypatch.delitem(sys.modules, "mpv")
    module = library.import_mpv()
    assert library.loaded_library(module) == bundled


@pytest.mark.integration
def test_unknown_mpv_options_are_left_out() -> None:
    from tarkka.backends.mpv import library

    supported = library.supported_options(("pause", "no-such-option", "keep-open"))
    assert supported == ["pause", "keep-open"]
    # Options that are not yes/no are tried with a value of their own.
    assert library.supported_options(("no-such-option", "volume"), "20") == ["volume"]
    # mpv's on-screen controller is one of the built-in Lua scripts. The
    # packages' libmpv is built without scripting (ADR 0024, ADR 0031): it has
    # none of these options, not even load-scripts.
    scripts = library.supported_options(library.BUILTIN_SCRIPT_OPTIONS)
    if library.supported_options(("load-scripts",)):
        assert "osc" in scripts
    else:
        assert scripts == []
