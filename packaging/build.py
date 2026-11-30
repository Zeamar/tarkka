#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a Tarkka release package for this platform (docs/decisions/0017-release-builds.md).

    python packaging/build.py                     # build, check and package
    python packaging/build.py --expect-tag v0.4.0 # also require this version
    python packaging/build.py --fetch windows     # only download and unpack the Windows files
    python packaging/build.py --release-notes notes.md  # this version's CHANGELOG section

Results in dist/:

- Windows: ``tarkka-<version>-windows-x64.zip``, a folder with ``tarkka.exe``
- Linux: ``Tarkka-<version>-x86_64.AppImage``

plus ``SHA256SUMS-<platform>.txt``. Run it with a Python that has
packaging/requirements.txt installed, from anywhere. On Linux, libmpv and
FFmpeg must be installed (``apt install libmpv2 ffmpeg``); they are bundled
together with the libraries they need. Windows gets them from the pinned
downloads in packaging/dependencies.toml.
"""

from __future__ import annotations

import argparse
import ctypes.util
import hashlib
import importlib.metadata
import os
import re
import shutil
import struct
import subprocess
import sys
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
BUILD = ROOT / "build"
DOWNLOADS = BUILD / "downloads"
NATIVE = BUILD / "native"
NOTICES = BUILD / "licenses"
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
        help="write this version's section of CHANGELOG.md to FILE and exit",
    )
    parser.add_argument(
        "--fetch",
        choices=["windows", "linux"],
        help="only download, check and unpack that platform's files into build/native",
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
    add_licences(platform_name)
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


def release_notes(version: str) -> str:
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


def extract_by_name(archive: Path, wanted: dict[str, str], directory: Path) -> None:
    """Copy archive members, found by base name, to ``directory`` under new names."""
    directory.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zipped:
        files = [item for item in zipped.infolist() if not item.is_dir()]
        members = {Path(item.filename).name: item for item in files}
        for name, new_name in wanted.items():
            if name not in members:
                raise SystemExit(f"{archive.name} has no {name}")
            with zipped.open(members[name]) as source, (directory / new_name).open("wb") as out:
                shutil.copyfileobj(source, out)


def prepare_native(platform_name: str) -> None:
    """Put libmpv, ffmpeg and ffprobe for the platform into build/native."""
    NATIVE.mkdir(parents=True, exist_ok=True)
    NOTICES.mkdir(parents=True, exist_ok=True)
    if platform_name == "windows":
        for entry in dependencies("windows").values():
            archive = download(entry)
            extract_by_name(archive, entry.get("files", {}), NATIVE)
            extract_by_name(archive, entry.get("licences", {}), NOTICES)
    else:
        libmpv = system_library("libmpv.so.2")
        shutil.copy2(libmpv, NATIVE / "libmpv.so.2")
        for program in ("ffmpeg", "ffprobe"):
            found = shutil.which(program)
            if found is None:
                raise SystemExit(f"{program} is not installed (apt install ffmpeg)")
            shutil.copy2(found, NATIVE / program)
    print("Native files:", ", ".join(sorted(path.name for path in NATIVE.iterdir())))


def system_library(soname: str) -> Path:
    """Path of an installed shared library, from the dynamic loader's cache."""
    output = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, check=True).stdout
    for line in output.splitlines():
        name, _, path = line.strip().partition(" => ")
        if name.split(" ", 1)[0] == soname and "x86-64" in name:
            return Path(path).resolve()
    if ctypes.util.find_library(soname.split(".so")[0].removeprefix("lib")) is None:
        raise SystemExit(f"{soname} is not installed (apt install libmpv2)")
    raise SystemExit(f"Cannot locate {soname}")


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
    for distribution, prefix in (("python-mpv", "python-mpv"), ("pyinstaller", "PyInstaller")):
        for file in importlib.metadata.distribution(distribution).files or []:
            if file.parts[-2:-1] == ("licenses",):
                shutil.copy2(file.locate(), licences / f"{prefix}-{file.name}")

    components = component_list(platform_name)
    if platform_name == "linux":
        components += debian_packages(licences / "debian")
    template = (PACKAGING / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")
    (BUNDLE / "THIRD-PARTY-NOTICES.txt").write_text(
        template.replace("{components}", "\n".join(components)), encoding="utf-8"
    )
    shutil.copy2(PACKAGING / "README-bundle.txt", BUNDLE / "README.txt")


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
        ("pyinstaller",
         "GPL-2.0-or-later with the bootloader exception (LICENSES/PyInstaller-COPYING.txt)",
         "https://github.com/pyinstaller/pyinstaller"),
    ):  # fmt: skip
        version = importlib.metadata.version(name)
        lines.append(f"- {name} {version}: {licence}, {source}")
    for entry in dependencies(platform_name).values():
        if "files" in entry or entry["name"].startswith("AppImage type 2 runtime"):
            lines.append(
                f"- {entry['name']} {entry['version']}: {entry['licence']}\n"
                f"  Binaries: {entry['url']}\n  Source: {entry['source']}"
            )
    return lines


def debian_packages(directory: Path) -> list[str]:
    """Copyright files and versions of the Ubuntu packages the bundled libraries come from."""
    directory.mkdir(parents=True, exist_ok=True)
    names = sorted({path.name for path in (BUNDLE / "_internal").rglob("*") if path.is_file()})
    packages: dict[str, str] = {}
    for name in names:
        if not (".so" in name or name in ("ffmpeg", "ffprobe")):
            continue
        result = subprocess.run(
            ["dpkg-query", "-S", f"*/{name}"], capture_output=True, text=True, check=False
        )
        for line in result.stdout.splitlines():
            # "libaom3:amd64: /usr/lib/x86_64-linux-gnu/libaom.so.3"
            package = line.split(": ", 1)[0].split(",")[0].strip()
            if package and not package.startswith("diversion"):
                packages.setdefault(package, name)
                break
    lines = [
        "",
        "Libraries and programs from Ubuntu packages (source: apt-get source <package>=<version>,",
        "or https://launchpad.net/ubuntu/+source/<source package>):",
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
    target = DIST / f"tarkka-{version}-windows-x64.zip"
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

    target = DIST / f"Tarkka-{version}-x86_64.AppImage"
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
