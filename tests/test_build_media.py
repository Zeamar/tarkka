# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for packaging/build_media.py, which builds libmpv and FFmpeg (ADR 0024, ADR 0031)."""

from __future__ import annotations

import importlib.util
import sys
import tarfile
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


def test_every_patch_is_named_once_and_exists() -> None:
    named = [
        name for entry in build_media.media_entries().values() for name in entry.get("patches", ())
    ]
    assert len(named) == len(set(named))
    assert sorted(named) == sorted(path.name for path in build_media.PATCHES.glob("*"))


def test_the_sources_archive_holds_the_patches(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(build_media, "MEDIA", tmp_path)
    monkeypatch.setattr(build_media, "SOURCES_TAR", tmp_path / "media-sources.tar")
    entries = build_media.media_entries()
    archives = {}
    for key, entry in entries.items():
        archive = tmp_path / entry["url"].rsplit("/", 1)[-1]
        archive.write_bytes(key.encode())
        archives[key] = archive
    build_media.write_sources_tar(entries, archives)
    with tarfile.open(tmp_path / "media-sources.tar") as tar:
        names = set(tar.getnames())
    assert "tarkka-media-sources/patches/ffmpeg-whisper-skip-non-speech.patch" in names
    assert all(f"tarkka-media-sources/sources/{a.name}" in names for a in archives.values())


@pytest.mark.parametrize(
    ("platform", "relative"),
    [("linux", "bin/libggml-cpu-haswell.so"), ("windows", "bin/ggml-cpu-haswell.dll")],
)
def test_ggml_backends_are_found_in_bin(
    tmp_path: Path, monkeypatch, platform: str, relative: str
) -> None:
    monkeypatch.setattr(build_media, "MEDIA", tmp_path)
    build = build_media.Build(platform)
    with pytest.raises(SystemExit, match="No ggml CPU backends"):
        build_media.ggml_backends(build)
    backend = make_library(build.prefix, relative, b"")
    make_library(build.prefix, "bin/ffmpeg", b"")
    assert build_media.ggml_backends(build) == [backend]


def test_the_vulkan_import_library_names_what_ggml_imports() -> None:
    # mingw-w64 has no vulkan-1 import library; ggml's Vulkan backend calls
    # these four itself and finds the rest through vkGetInstanceProcAddr (ADR 0037).
    definition = build_media.vulkan_loader_def()
    assert definition.startswith("LIBRARY vulkan-1.dll\nEXPORTS\n")
    names = definition.split("EXPORTS\n", 1)[1].split()
    assert names == list(build_media.VULKAN_LOADER_IMPORTS)
    assert "vkGetInstanceProcAddr" in names


@pytest.mark.parametrize(
    ("platform", "relative"),
    [("linux", "bin/libggml-vulkan.so"), ("windows", "bin/ggml-vulkan.dll")],
)
def test_the_ggml_vulkan_backend_must_be_built(
    tmp_path: Path, monkeypatch, platform: str, relative: str
) -> None:
    monkeypatch.setattr(build_media, "MEDIA", tmp_path)
    build = build_media.Build(platform)
    with pytest.raises(SystemExit):
        build_media.ggml_vulkan_backend(build)
    backend = make_library(build.prefix, relative, b"")
    assert build_media.ggml_vulkan_backend(build) == backend


def test_ffmpeg_with_tesseract_is_built_and_licensed_as_lgpl_3(tmp_path: Path, monkeypatch) -> None:
    # Tesseract's Apache licence is compatible with version 3 of the LGPL
    # only, and FFmpeg's configure does not enforce that (ADR 0038).
    monkeypatch.setattr(build_media, "MEDIA", tmp_path)
    commands: list[list[str]] = []
    monkeypatch.setattr(build_media, "run", lambda command, env, cwd=None: commands.append(command))
    build_media.build_ffmpeg(build_media.Build("linux"))
    configure = commands[0]
    assert configure[0].endswith("configure")
    assert {"--enable-libtesseract", "--enable-version3"} <= set(configure)
    entries = build_media.media_entries()
    assert entries["tesseract"]["licence"] == "Apache-2.0"
    assert entries["ffmpeg"]["licence"] == "LGPL-3.0-or-later"
    assert "COPYING.LGPLv3" in entries["ffmpeg"]["licences"]
    order = list(entries)
    assert order.index("leptonica") < order.index("tesseract") < order.index("ffmpeg")
