# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for packaging/build.py, which builds the release packages (ADR 0018)."""

from __future__ import annotations

import ctypes
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("tarkka_build", ROOT / "packaging" / "build.py")
assert spec is not None and spec.loader is not None
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)

needs_toolchain = pytest.mark.skipif(
    sys.platform != "linux" or not (shutil.which("cc") and shutil.which("strip")),
    reason="needs Linux with a C compiler and GNU binutils",
)


def compile_library(source: Path, target: Path, *flags: str) -> Path:
    command = ["cc", "-shared", "-fPIC", *flags, "-o", str(target), str(source)]
    subprocess.run(command, check=True)
    return target


@needs_toolchain
def test_only_libraries_with_a_symbol_table_are_stripped(tmp_path: Path) -> None:
    source = tmp_path / "answer.c"
    source.write_text("int answer(void) { return 42; }\n", encoding="ascii")
    bundle = tmp_path / "_internal"
    (bundle / "python3.12" / "lib-dynload").mkdir(parents=True)
    # An extension module as actions/setup-python's Python has them.
    module = bundle / "python3.12" / "lib-dynload" / "answer.cpython-312-x86_64-linux-gnu.so"
    compile_library(source, module, "-g")
    # A library as build_media.py leaves it: stripped, with RUNPATH $ORIGIN.
    media = compile_library(source, bundle / "libmedia.so.2", "-s", "-Wl,-rpath,$ORIGIN")
    (bundle / "libmedia.so").symlink_to("libmedia.so.2")
    media_content = media.read_bytes()
    assert {".symtab", ".debug_info"} <= build.elf_section_names(module)
    assert ".symtab" not in build.elf_section_names(media)

    build.strip_symbols(bundle)

    sections = build.elf_section_names(module)
    assert ".symtab" not in sections
    assert not [name for name in sections if name.startswith(".debug")]
    assert ctypes.CDLL(str(module)).answer() == 42
    assert media.read_bytes() == media_content


def test_a_file_that_is_not_elf_has_no_sections(tmp_path: Path) -> None:
    text = tmp_path / "notes.so.txt"
    text.write_text("not a library\n", encoding="ascii")
    assert build.elf_section_names(text) == set()
    build.strip_symbols(tmp_path)  # nothing to strip, so no strip is needed
    assert text.read_text(encoding="ascii") == "not a library\n"


def test_the_release_notes_say_which_file_to_download() -> None:
    notes = build.release_notes("0.4.3")
    guide, _, section = notes.partition("\n---\n")
    for name in (
        "tarkka-0.4.3-windows-x64.zip",
        "Tarkka-0.4.3-x86_64.AppImage",
        "tarkka-0.4.3-media-sources.tar",
    ):
        assert f"`{name}`" in guide
    assert "You do not need the other files" in guide
    assert section.strip() == build.changelog_section("0.4.3").strip()
    assert section.lstrip().startswith("Two Help windows")


def test_release_notes_need_a_changelog_section() -> None:
    with pytest.raises(SystemExit, match=r"no section for 9\.9\.9"):
        build.release_notes("9.9.9")


def test_the_notices_name_the_patches_of_a_media_library() -> None:
    lines = build.media_components("linux")
    ffmpeg = next(i for i, line in enumerate(lines) if line.startswith("- FFmpeg "))
    assert lines[ffmpeg + 1].startswith(
        "  Changed by Tarkka with patches/ffmpeg-whisper-skip-non-speech.patch,"
        " patches/ffmpeg-whisper-beam-search.patch in tarkka-"
    )
    assert any(line.startswith("- whisper.cpp (with ggml)") for line in lines)
