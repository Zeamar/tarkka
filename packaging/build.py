#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a Tarkka release package for this platform (docs/decisions/0018-release-builds.md).

    python packaging/build.py                     # build, check and package
    python packaging/build.py --expect-tag v0.4.0 # also require this version
    python packaging/build.py --fetch windows     # only put the Windows media files in build/native
    python packaging/build.py --release-notes notes.md  # download guide and CHANGELOG section

Results in dist/:

- Windows: ``tarkka-<version>-windows-x64.zip``, a folder with ``tarkka.exe``
- Linux: ``Tarkka-<version>-x86_64.AppImage``

plus ``SHA256SUMS-<platform>.txt``. Run it with a Python that has
packaging/requirements.txt installed, from anywhere. libmpv and FFmpeg come
from build/media/<platform>/out, built from pinned sources by
packaging/build_media.py (ADR 0024, ADR 0031).
"""

from __future__ import annotations

import argparse
import filecmp
import hashlib
import importlib.metadata
import os
import re
import shutil
import struct
import subprocess
import sys
import textwrap
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
#: Snowball's stop word lists, bundled as program files (ADR 0040).
STOP_WORDS = ROOT / "src" / "tarkka" / "resources" / "stopwords"
BUILD = ROOT / "build"
DOWNLOADS = BUILD / "downloads"
NATIVE = BUILD / "native"
NOTICES = BUILD / "licenses"
MEDIA = BUILD / "media"  # from build_media.py (ADR 0024, ADR 0031)
#: The folder of ggml's Vulkan backend next to FFmpeg, as build_media.py makes it
#: and Tarkka looks for it (ADR 0037).
VULKAN_FOLDER = "ggml-vulkan"
DIST = ROOT / "dist"
BUNDLE = DIST / "tarkka"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--expect-tag", metavar="TAG", help="fail unless TAG is v<version>")
    parser.add_argument(
        "--release-notes",
        metavar="FILE",
        type=Path,
        help="write the release notes (download guide and this version's CHANGELOG "
        "section) to FILE and exit",
    )
    parser.add_argument(
        "--fetch",
        choices=["windows", "linux"],
        help="only put that platform's libmpv and FFmpeg files into build/native",
    )
    args = parser.parse_args()

    version = tarkka_version()
    if args.expect_tag is not None and args.expect_tag != f"v{version}":
        print(f"Tag {args.expect_tag} does not match the version {version} in the source.")
        return 1
    if args.release_notes is not None:
        args.release_notes.write_text(release_notes(version), encoding="utf-8")
        return 0
    if args.fetch:
        prepare_native(args.fetch)
        return 0

    platform_name = "windows" if sys.platform == "win32" else "linux"
    print(f"== Building Tarkka {version} for {platform_name}")
    for path in (NATIVE, NOTICES, BUILD / "pyinstaller", BUNDLE, DIST / "AppDir"):
        shutil.rmtree(path, ignore_errors=True)
    prepare_native(platform_name)
    make_icons()
    if platform_name == "windows":
        write_windows_version_info(version)
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"),
         str(PACKAGING / "tarkka.spec")])  # fmt: skip
    if platform_name == "linux":
        strip_symbols(BUNDLE / "_internal")
    add_licences(platform_name)
    write_readme(version)
    check_bundle(platform_name)
    package = package_windows(version) if platform_name == "windows" else package_appimage(version)
    write_checksums(package, platform_name)
    print(f"== Done: {package} ({package.stat().st_size / 1e6:.0f} MB)")
    return 0


# -- version ---------------------------------------------------------------------


def tarkka_version() -> str:
    text = (ROOT / "src" / "tarkka" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__ = "([^"]+)"', text, re.MULTILINE)
    if match is None:
        raise SystemExit("No __version__ in src/tarkka/__init__.py")
    return match.group(1)


def windows_zip_name(version: str) -> str:
    return f"tarkka-{version}-windows-x64.zip"


def appimage_name(version: str) -> str:
    return f"Tarkka-{version}-x86_64.AppImage"


def media_sources_name(version: str) -> str:
    """The release's source archive of the media libraries (ADR 0024, ADR 0031)."""
    return f"tarkka-{version}-media-sources.tar"


def release_notes(version: str) -> str:
    """The release page's text: which file to download, then the CHANGELOG section."""
    return download_guide(version) + "\n---\n\n" + changelog_section(version)


def download_guide(version: str) -> str:
    """Which of the release's files to download, and what the others are."""
    return f"""\
**Download** the file for your system. It includes everything Tarkka needs
beyond the operating system itself; nothing has to be installed.

- **Windows (64-bit):** `{windows_zip_name(version)}`. Unzip it anywhere and
  run `tarkka.exe` in the unzipped folder. The build is not signed, so
  Windows SmartScreen may warn before the first start ("More info" → "Run
  anyway").
- **Linux (x86-64):** `{appimage_name(version)}`. Make it executable and run
  it. It runs on glibc 2.39 or newer (Ubuntu 24.04, Linux Mint 22, Debian 13,
  Fedora 40 or later). It mounts itself with FUSE, which most desktop
  systems have; the [README](https://github.com/Zeamar/tarkka#download)
  says how to start it without FUSE.

You do not need the other files to run Tarkka. `{media_sources_name(version)}`
is the source code of libmpv, FFmpeg and the libraries built into the
packages, published as their licences require. `SHA256SUMS.txt` lists the
files' checksums, and "Source code" is Tarkka's own source.
"""


def changelog_section(version: str) -> str:
    """The section of CHANGELOG.md for ``version``, without its heading."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    match = re.search(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.MULTILINE | re.DOTALL
    )
    if match is None:
        raise SystemExit(f"CHANGELOG.md has no section for {version}")
    return match.group(1).strip() + "\n"


def numeric_version(version: str) -> tuple[int, int, int, int]:
    parts = [int(part) for part in re.findall(r"^\d+|(?<=\.)\d+", version)[:4]]
    return tuple(parts + [0] * (4 - len(parts)))  # type: ignore[return-value]


# -- native files ----------------------------------------------------------------


def dependencies(platform_name: str) -> dict[str, dict]:
    with (PACKAGING / "dependencies.toml").open("rb") as file:
        return tomllib.load(file).get(platform_name, {})


def download(entry: dict) -> Path:
    """Download a pinned file into build/downloads (once) and check its SHA256."""
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    target = DOWNLOADS / entry["url"].rsplit("/", 1)[1]
    if not target.exists() or sha256(target) != entry["sha256"]:
        print(f"Downloading {entry['url']}")
        partial = target.with_name(target.name + ".part")
        with (
            urllib.request.urlopen(entry["url"], timeout=120) as response,
            partial.open("wb") as out,
        ):
            shutil.copyfileobj(response, out, 1 << 20)
        partial.replace(target)
    actual = sha256(target)
    if actual != entry["sha256"]:
        target.unlink()
        raise SystemExit(f"Checksum of {target.name} is {actual}, expected {entry['sha256']}")
    return target


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def media_out(platform_name: str) -> Path:
    """Where packaging/build_media.py puts the platform's libmpv and FFmpeg."""
    return MEDIA / platform_name / "out"


def prepare_native(platform_name: str) -> None:
    """Put libmpv, ffmpeg, ffprobe and their libraries for the platform into build/native."""
    NATIVE.mkdir(parents=True, exist_ok=True)
    NOTICES.mkdir(parents=True, exist_ok=True)
    out = media_out(platform_name)
    libmpv = "libmpv-2.dll" if platform_name == "windows" else "libmpv.so.2"
    if not (out / libmpv).is_file():
        raise SystemExit(
            f"No media libraries in {out}: build them with packaging/build_media.py "
            f"{platform_name}, or unpack the {platform_name}-media artifact there"
        )
    for path in out.iterdir():
        if path.is_file() and path.suffix != ".txt":
            shutil.copy2(path, NATIVE / path.name)
            if platform_name == "linux":  # workflow artifacts lose the executable bit
                (NATIVE / path.name).chmod(0o755)
    # ggml's Vulkan backend, in a folder of its own (ADR 0037)
    vulkan = NATIVE / VULKAN_FOLDER
    shutil.rmtree(vulkan, ignore_errors=True)
    if (out / VULKAN_FOLDER).is_dir():
        shutil.copytree(out / VULKAN_FOLDER, vulkan)
        if platform_name == "linux":
            for path in vulkan.iterdir():
                path.chmod(0o755)
    for path in (out / "LICENSES").iterdir():
        shutil.copy2(path, NOTICES / path.name)
    print("Native files:", ", ".join(sorted(path.name for path in NATIVE.iterdir())))


# -- icons -----------------------------------------------------------------------


def make_icons() -> None:
    """Render the SVG icon to PNGs and a Windows .ico (PNG-compressed entries)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    renderer = QSvgRenderer(str(ROOT / "src" / "tarkka" / "resources" / "tarkka.svg"))
    images: list[tuple[int, bytes]] = []
    for size in ICON_SIZES:
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        renderer.render(painter)
        painter.end()
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        images.append((size, bytes(data.data())))
    (NATIVE / "tarkka.png").write_bytes(images[-1][1])
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, blobs = b"", b""
    for size, png in images:
        dimension = 0 if size >= 256 else size  # 0 means 256 in the ICO format
        entries += struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(png), offset)
        blobs += png
        offset += len(png)
    (NATIVE / "tarkka.ico").write_bytes(header + entries + blobs)


def write_windows_version_info(version: str) -> None:
    numbers = numeric_version(version)
    strings = {
        "CompanyName": "Tarkka",
        "FileDescription": "Tarkka video player",
        "FileVersion": version,
        "InternalName": "tarkka",
        "LegalCopyright": "GPL-3.0-or-later",
        "OriginalFilename": "tarkka.exe",
        "ProductName": "Tarkka",
        "ProductVersion": version,
    }
    table = ", ".join(f"StringStruct({key!r}, {value!r})" for key, value in strings.items())
    (NATIVE / "version-info.txt").write_text(
        "VSVersionInfo(\n"
        f"  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0,\n"
        "                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n"
        f"  kids=[StringFileInfo([StringTable('040904B0', [{table}])]),\n"
        "        VarFileInfo([VarStruct('Translation', [1033, 1200])])]\n"
        ")\n",
        encoding="utf-8",
    )


# -- symbols ---------------------------------------------------------------------


def strip_symbols(folder: Path) -> None:
    """Strip the bundled shared libraries that still have a symbol table (ADR 0032).

    The Python from actions/setup-python keeps its symbols and debug information
    in libpython and its extension modules, and PySide6's ICU libraries keep
    their symbols. Every other library is left as it is: libmpv, FFmpeg and
    their libraries, which build_media.py strips before patchelf sets their
    RUNPATH, and Ubuntu's, which the notices identify by their content.
    """
    libraries = [
        path
        for path in sorted(folder.rglob("*.so*"))
        if path.is_file() and not path.is_symlink() and ".symtab" in elf_section_names(path)
    ]
    if not libraries:
        return
    if shutil.which("strip") is None:
        raise SystemExit(f"strip (GNU binutils) is needed: {libraries[0].name} has symbols")
    before = sum(path.stat().st_size for path in libraries)
    subprocess.run(["strip", "--strip-unneeded", *map(str, libraries)], check=True)
    after = sum(path.stat().st_size for path in libraries)
    print(f"Stripped {len(libraries)} libraries: {before / 1e6:.1f} MB -> {after / 1e6:.1f} MB")


def elf_section_names(path: Path) -> set[str]:
    """The section names of a 64-bit little-endian ELF file; empty for any other file."""
    with path.open("rb") as file:
        header = file.read(64)
        if len(header) < 64 or header[:6] != b"\x7fELF\x02\x01":
            return set()
        (table_offset,) = struct.unpack_from("<Q", header, 0x28)
        entry_size, count, names_index = struct.unpack_from("<HHH", header, 0x3A)
        file.seek(table_offset)
        table = file.read(entry_size * count)
        # Each section header starts with sh_name, then sh_offset and sh_size at 24.
        sections = [struct.unpack_from("<I20xQQ", table, i * entry_size) for i in range(count)]
        if names_index >= count:
            return set()
        _, names_offset, names_size = sections[names_index]
        file.seek(names_offset)
        names = file.read(names_size)
    return {names[start : names.index(b"\0", start)].decode() for start, _, _ in sections}


# -- licences --------------------------------------------------------------------


def add_licences(platform_name: str) -> None:
    """Fill the bundle's LICENSES folder and write THIRD-PARTY-NOTICES.txt."""
    licences = BUNDLE / "LICENSES"
    licences.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "LICENSE", licences / "GPL-3.0.txt")
    for path in sorted((PACKAGING / "licenses").iterdir()):
        shutil.copy2(path, licences / path.name)
    for path in sorted(NOTICES.iterdir()):
        shutil.copy2(path, licences / path.name)
    python_licence = find_python_licence()
    if python_licence is not None:
        shutil.copy2(python_licence, licences / "Python-LICENSE.txt")
    for distribution, prefix in (
        ("python-mpv", "python-mpv"),
        ("snowballstemmer", "snowballstemmer"),
        ("pyinstaller", "PyInstaller"),
    ):
        for file in importlib.metadata.distribution(distribution).files or []:
            if file.parts[-2:-1] == ("licenses",):
                shutil.copy2(file.locate(), licences / f"{prefix}-{file.name}")
    shutil.copy2(STOP_WORDS / "LICENSE.txt", licences / "Snowball-stop-words-LICENSE.txt")

    components = component_list(platform_name)
    if platform_name == "linux":
        components += debian_packages(licences / "debian")
    template = (PACKAGING / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")
    (BUNDLE / "THIRD-PARTY-NOTICES.txt").write_text(
        template.replace("{components}", "\n".join(components)), encoding="utf-8"
    )


def write_readme(version: str) -> None:
    """README.txt for the bundle, with this version in its file names."""
    text = (PACKAGING / "README-bundle.txt").read_text(encoding="utf-8")
    (BUNDLE / "README.txt").write_text(text.replace("<version>", version), encoding="utf-8")


def same_file_content(bundled: Path, installed: Path) -> bool:
    """Whether ``installed`` (a package's file) has the content of ``bundled``."""
    try:
        return installed.resolve().is_file() and filecmp.cmp(bundled, installed, shallow=False)
    except OSError:
        return False


def find_python_licence() -> Path | None:
    stdlib = f"python{sys.version_info.major}.{sys.version_info.minor}"
    for base in {Path(sys.base_prefix), Path(sys.prefix)}:
        for candidate in (base / "LICENSE.txt", base / "lib" / stdlib / "LICENSE.txt"):
            if candidate.is_file():
                return candidate
    print("warning: Python's LICENSE.txt not found")
    return None


def component_list(platform_name: str) -> list[str]:
    lines = [
        f"- Python {sys.version.split()[0]}: PSF-2.0 (LICENSES/Python-LICENSE.txt), "
        "https://www.python.org/downloads/source/",
    ]
    for name, licence, source in (
        ("PySide6-Essentials", "LGPL-3.0-only (LICENSES/LGPL-3.0.txt)",
         "https://code.qt.io/cgit/pyside/pyside-setup.git/ and https://download.qt.io/official_releases/qt/"),
        ("shiboken6", "LGPL-3.0-only (LICENSES/LGPL-3.0.txt)",
         "https://code.qt.io/cgit/pyside/pyside-setup.git/"),
        ("python-mpv", "GPL-2.0-or-later or LGPL-2.1-or-later (LICENSES/python-mpv-*)",
         "https://github.com/jaseg/python-mpv"),
        ("snowballstemmer", "BSD-3-Clause (LICENSES/snowballstemmer-COPYING)",
         "https://github.com/snowballstem/snowball"),
        ("pyinstaller",
         "GPL-2.0-or-later with the bootloader exception (LICENSES/PyInstaller-COPYING.txt)",
         "https://github.com/pyinstaller/pyinstaller"),
    ):  # fmt: skip
        version = importlib.metadata.version(name)
        lines.append(f"- {name} {version}: {licence}, {source}")
    lines.append(
        "- Snowball's stop word lists (tarkka/resources/stopwords): BSD-3-Clause "
        "(LICENSES/Snowball-stop-words-LICENSE.txt), https://github.com/snowballstem/snowball-website"
    )
    lines += media_components(platform_name)
    for entry in dependencies(platform_name).values():
        if entry["name"].startswith("AppImage type 2 runtime"):
            lines.append(
                f"- {entry['name']} {entry['version']}: {entry['licence']}\n"
                f"  Binaries: {entry['url']}\n  Source: {entry['source']}"
            )
    return lines


#: Licences of the toolchain's runtime DLLs, from Ubuntu's copyright files.
MINGW_RUNTIME_LICENCES = {
    "libgcc_s_seh-1.dll": "GPL-3.0-or-later with the GCC Runtime Library Exception",
    "libstdc++-6.dll": "GPL-3.0-or-later with the GCC Runtime Library Exception",
    "libwinpthread-1.dll": "MIT and BSD-3-Clause",
}


def media_components(platform_name: str) -> list[str]:
    """libmpv, FFmpeg and their libraries, built from the sources attached to the release."""
    sources = media_sources_name(tarkka_version())
    built = (
        "libmpv, FFmpeg and the libraries they use"
        if platform_name == "windows"
        else "libmpv, FFmpeg and the libraries listed here"
    )
    intro = (
        f"{built} were built from the source archives in {sources}, attached to the release "
        f"next to this package, with the script and dependency list in it (ADR 0024, "
        f"ADR 0031). Each archive is also available from the location given:"
    )
    lines = ["", textwrap.fill(intro, width=79, break_on_hyphens=False)]
    for entry in dependencies("media").values():
        if platform_name in entry["platforms"] and not entry.get("build_only"):
            name, version, licence = entry["name"], entry["version"], entry["licence"]
            lines.append(f"- {name} {version}: {licence}\n  Source: {entry['url']}")
            if entry.get("patches"):
                changes = ", ".join(f"patches/{patch}" for patch in entry["patches"])
                lines.append(f"  Changed by Tarkka with {changes} in {sources}")
    if platform_name != "windows":
        return lines
    runtime = media_out("windows") / "runtime.txt"
    for line in runtime.read_text(encoding="utf-8").splitlines() if runtime.is_file() else []:
        dll, package, version = [*line.split("\t"), "", ""][:3]
        licence = MINGW_RUNTIME_LICENCES.get(dll, "see the copyright file")
        lines.append(
            f"- {dll} (mingw-w64 runtime, {licence}): from the "
            f"Ubuntu 24.04 package {package} {version} (apt-get source {package}={version}; "
            f"licence in LICENSES/{package}.copyright.txt)"
        )
    return lines


def debian_packages(directory: Path) -> list[str]:
    """Copyright files and versions of the Ubuntu packages the bundled libraries come from."""
    directory.mkdir(parents=True, exist_ok=True)
    # A bundled file belongs to a package only if the package installed a file
    # with the same content. Matching names alone listed wrong packages: GitHub's
    # runner has a web browser under /opt with its own libvulkan.so.1, and the
    # Python from actions/setup-python has files named like Ubuntu's.
    bundled: dict[str, Path] = {}
    for path in sorted((BUNDLE / "_internal").rglob("*")):
        if path.is_file() and ".so" in path.name:
            bundled.setdefault(path.name, path)
    packages: dict[str, str] = {}
    for name, path in bundled.items():
        result = subprocess.run(
            ["dpkg-query", "-S", f"*/{name}"], capture_output=True, text=True, check=False
        )
        for line in result.stdout.splitlines():
            # "libaom3:amd64: /usr/lib/x86_64-linux-gnu/libaom.so.3"
            owner, _, file = line.partition(": ")
            package = owner.split(",")[0].strip()
            if package.startswith("diversion") or not same_file_content(path, Path(file)):
                continue
            packages.setdefault(package, name)
            break
    lines = [
        "",
        "Other libraries, which Qt and the libraries above use, from Ubuntu 24.04 packages",
        "(source: apt-get source <package>=<version>, or",
        "https://launchpad.net/ubuntu/+source/<source package>):",
    ]
    for package in sorted(packages):
        query = subprocess.run(
            ["dpkg-query", "-W", "-f=${Version}\t${source:Package}\t${source:Version}\n", package],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        first = query.stdout.splitlines()[0] if query.stdout else ""
        version, source, source_version = [*first.split("\t"), "", ""][:3]
        base = package.split(":", 1)[0]
        copyright_file = Path("/usr/share/doc") / base / "copyright"
        if copyright_file.is_file():
            shutil.copy2(copyright_file, directory / f"{base}.copyright")
        lines.append(f"- {base} {version} (source package {source} {source_version})")
    return lines


# -- checks and packages ---------------------------------------------------------


def check_bundle(platform_name: str) -> None:
    """Run the built program's --system-info: it must find its own libmpv and FFmpeg."""
    program = BUNDLE / ("tarkka.exe" if platform_name == "windows" else "tarkka")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [str(program), "--system-info"], capture_output=True, text=True, env=env, check=False,
        timeout=120,
    )  # fmt: skip
    print(result.stdout, result.stderr, sep="\n")
    if result.returncode != 0:
        raise SystemExit(f"--system-info failed with exit status {result.returncode}")
    report = result.stdout
    if report:  # a windowed Windows build may print nothing when its output is a pipe
        internal = str((BUNDLE / "_internal").resolve())
        problems = []
        if "(bundled)" not in report:
            problems.append("FFmpeg programs not taken from the bundle")
        if internal not in report.split("libmpv:", 1)[-1].splitlines()[0]:
            problems.append("libmpv not loaded from the bundle")
        for line in report.splitlines():
            if line.startswith("libavcodec:") and internal not in line:
                problems.append(f"system FFmpeg library loaded: {line}")
        if problems:
            raise SystemExit("Bundle check failed: " + "; ".join(problems))


def package_windows(version: str) -> Path:
    target = DIST / windows_zip_name(version)
    target.unlink(missing_ok=True)
    top = f"tarkka-{version}"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
        for path in sorted(BUNDLE.rglob("*")):
            if path.is_file():
                zipped.write(path, f"{top}/{path.relative_to(BUNDLE).as_posix()}")
    return target


def package_appimage(version: str) -> Path:
    tools = dependencies("linux")
    appimagetool = download(tools["appimagetool"])
    appimagetool.chmod(0o755)
    runtime = download(tools["runtime"])

    appdir = DIST / "AppDir"
    shutil.copytree(BUNDLE, appdir / "usr" / "lib" / "tarkka", symlinks=True)
    shutil.copy2(PACKAGING / "linux" / "AppRun", appdir / "AppRun")
    (appdir / "AppRun").chmod(0o755)
    shutil.copy2(PACKAGING / "linux" / "tarkka.desktop", appdir / "tarkka.desktop")
    shutil.copy2(ROOT / "src" / "tarkka" / "resources" / "tarkka.svg", appdir / "tarkka.svg")
    shutil.copy2(NATIVE / "tarkka.png", appdir / ".DirIcon")

    target = DIST / appimage_name(version)
    target.unlink(missing_ok=True)
    env = dict(os.environ, ARCH="x86_64", APPIMAGE_EXTRACT_AND_RUN="1", VERSION=version)
    run([str(appimagetool), "--no-appstream", "--runtime-file", str(runtime),
         str(appdir), str(target)], env=env)  # fmt: skip
    return target


def write_checksums(package: Path, platform_name: str) -> None:
    (DIST / f"SHA256SUMS-{platform_name}.txt").write_text(
        f"{sha256(package)}  {package.name}\n", encoding="utf-8"
    )


def run(command: list[str], env: dict[str, str] | None = None) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, check=True, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
