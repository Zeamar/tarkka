# SPDX-License-Identifier: GPL-3.0-or-later
"""Build libmpv and the FFmpeg programs for Windows from pinned sources (ADR 0024).

Runs on Linux (Ubuntu 24.04) and cross-compiles with mingw-w64:

    sudo apt install mingw-w64 nasm make pkgconf
    pip install --require-hashes -r packaging/requirements-windows-media.txt
    python packaging/build_windows_media.py

The sources, their versions and checksums are the ``windows-media`` entries
of packaging/dependencies.toml, built in that order. Only what Tarkka needs
is built: no Lua, JavaScript, network protocols or Vulkan.

Results in build/windows-media/:

- ``out/``: libmpv-2.dll, ffmpeg.exe, ffprobe.exe and every DLL they need,
  ``out/LICENSES/`` with the licence texts, and ``out/runtime.txt`` naming
  the Ubuntu packages the mingw-w64 runtime DLLs come from
- ``windows-sources.tar``: every source archive, this script, the
  dependency list and the requirements, i.e. the complete corresponding
  source of ``out/``
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
WORK = ROOT / "build" / "windows-media"
DOWNLOADS = WORK / "downloads"
SOURCES = WORK / "src"
BUILD = WORK / "build"
PREFIX = WORK / "prefix"
OUT = WORK / "out"
SOURCES_TAR = WORK / "windows-sources.tar"

HOST = "x86_64-w64-mingw32"
CC = f"{HOST}-gcc-posix"
CXX = f"{HOST}-g++-posix"
JOBS = str(os.cpu_count() or 2)

# DLLs that every Windows has; anything else a built file imports must be in out/.
# Windows' own DLLs are not bundled. mingw-w64 has an import library for each
# of them (lib<name>.a); the API sets (api-ms-win-*) are resolved by Windows.
MINGW_LIB = Path("/usr") / HOST / "lib"
SYSTEM_DLL_PREFIXES = ("api-ms-win-", "ext-ms-win-")

MESON_CROSS_FILE = f"""\
[binaries]
c = '{CC}'
cpp = '{CXX}'
ar = '{HOST}-ar'
nm = '{HOST}-nm'
strip = '{HOST}-strip'
windres = '{HOST}-windres'
dlltool = '{HOST}-dlltool'
pkg-config = 'pkg-config'
nasm = 'nasm'

[host_machine]
system = 'windows'
cpu_family = 'x86_64'
cpu = 'x86_64'
endian = 'little'

[properties]
needs_exe_wrapper = true

[built-in options]
# For libiconv and zlib, which come without (usable) pkg-config files.
c_args = ['-I{PREFIX}/include']
cpp_args = ['-I{PREFIX}/include']
c_link_args = ['-L{PREFIX}/lib']
cpp_link_args = ['-L{PREFIX}/lib']
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--keep", action="store_true", help="reuse unpacked sources and builds")
    args = parser.parse_args()

    entries = media_entries()
    archives = {key: download(entry) for key, entry in entries.items()}
    write_sources_tar(entries, archives)
    if not args.keep:
        for path in (SOURCES, BUILD, PREFIX, OUT):
            shutil.rmtree(path, ignore_errors=True)
    for key, entry in entries.items():
        unpack(key, entry, archives[key])

    env = build_env()
    (WORK / "cross.ini").write_text(MESON_CROSS_FILE, encoding="utf-8")
    build_zlib(env)
    build_autotools("libiconv", env, "--disable-nls")
    build_meson(
        "dav1d", env, "-Denable_tools=false", "-Denable_tests=false", "-Denable_examples=false"
    )
    build_meson("lcms2", env, "-Dtests=disabled", "-Djpeg=disabled", "-Dtiff=disabled")
    build_meson(
        "freetype", env,
        "-Dharfbuzz=disabled", "-Dbrotli=disabled", "-Dbzip2=disabled", "-Dpng=disabled",
        "-Dzlib=internal", "-Dtests=disabled",
    )  # fmt: skip
    build_meson("fribidi", env, "-Ddocs=false", "-Dbin=false", "-Dtests=false")
    build_meson(
        "harfbuzz", env, "-Dfreetype=enabled",
        *(f"-D{name}=disabled" for name in (
            "glib", "gobject", "cairo", "chafa", "png", "zlib", "icu", "graphite", "graphite2",
            "fontations", "gdi", "directwrite", "coretext", "harfrust", "kbts", "wasm", "raster",
            "vector", "gpu", "gpu_demo", "subset", "tests", "introspection", "docs", "utilities",
            "benchmark",
        )),
    )  # fmt: skip
    build_meson(
        "libass", env,
        "-Ddirectwrite=enabled", "-Dfontconfig=disabled", "-Dcoretext=disabled",
        "-Dlibunibreak=disabled", "-Dtest=disabled", "-Dcompare=disabled", "-Dprofile=disabled",
        "-Dfuzz=disabled", "-Dcheckasm=disabled",
    )  # fmt: skip
    build_ffmpeg(env)
    build_meson(
        "libplacebo", env,
        "-Dopengl=enabled", "-Dlcms=enabled", "-Dvulkan=disabled", "-Dd3d11=disabled",
        "-Dglslang=disabled", "-Dshaderc=disabled", "-Dlibdovi=disabled", "-Dunwind=disabled",
        "-Dxxhash=disabled", "-Ddemos=false", "-Dtests=false", "-Dbench=false", "-Dfuzz=false",
    )  # fmt: skip
    build_meson(
        "mpv", env,
        "-Dlibmpv=true", "-Dcplayer=false", "-Dtests=false", "-Dbuild-date=false",
        "-Dauto_features=disabled",
        # No d3d-hwaccel: its vf_d3d11vpp needs the D3D11 renderer's helpers,
        # which need shaderc and SPIRV-Cross. Software decoding is the default
        # anyway (ADR 0005).
        *(f"-D{name}=enabled" for name in (
            "gl", "plain-gl", "gl-win32", "wasapi", "iconv", "lcms2", "zlib", "win32-threads",
        )),
    )  # fmt: skip
    collect(entries)
    print(f"== Done: {OUT}, {SOURCES_TAR} ({SOURCES_TAR.stat().st_size / 1e6:.0f} MB)")
    return 0


# -- sources ---------------------------------------------------------------------


def media_entries() -> dict[str, dict]:
    with open(PACKAGING / "dependencies.toml", "rb") as file:
        return tomllib.load(file)["windows-media"]


def download(entry: dict) -> Path:
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    target = DOWNLOADS / entry["url"].rsplit("/", 1)[-1]
    if not (target.is_file() and sha256(target) == entry["sha256"]):
        print(f"Downloading {entry['url']}")
        partial = target.with_name(target.name + ".part")
        with urllib.request.urlopen(entry["url"], timeout=120) as response:
            partial.write_bytes(response.read())
        partial.replace(target)
    checksum = sha256(target)
    if checksum != entry["sha256"]:
        raise SystemExit(f"Checksum mismatch for {target.name}: {checksum}")
    return target


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def unpack(key: str, entry: dict, archive: Path) -> None:
    """Unpack ``archive`` without its top folder into src/<key> (or src/<into>)."""
    target = SOURCES / entry.get("into", key)
    if target.is_dir() and any(target.iterdir()):
        return  # --keep
    staging = SOURCES / f".{key}"
    shutil.rmtree(staging, ignore_errors=True)
    with tarfile.open(archive) as tar:
        tar.extractall(staging, filter="data")
    (top,) = staging.iterdir()
    shutil.rmtree(target, ignore_errors=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    top.rename(target)
    staging.rmdir()


def write_sources_tar(entries: dict[str, dict], archives: dict[str, Path]) -> None:
    """The complete corresponding source of out/: archives, script, lists."""
    WORK.mkdir(parents=True, exist_ok=True)
    readme = (
        "Complete corresponding source of the Windows media libraries in Tarkka's\n"
        "Windows package: libmpv, FFmpeg (ffmpeg.exe, ffprobe.exe and its DLLs)\n"
        "and the libraries they use.\n\n"
        "sources/ holds the original source archives, unchanged; their URLs and\n"
        "SHA256 checksums are in dependencies.toml (section windows-media).\n"
        "build_windows_media.py is the script that built them, with the\n"
        "mingw-w64 cross compilers of Ubuntu 24.04 and the meson and ninja\n"
        "versions in requirements-windows-media.txt. Tarkka's own source is at\n"
        "https://github.com/Zeamar/tarkka, at the tag of the release.\n\n"
        "Components:\n"
        + "".join(f"- {entry['name']} {entry['version']}: {entry['licence']}\n"
                  for entry in entries.values())
    )  # fmt: skip
    readme_path = WORK / "README-windows-sources.txt"
    readme_path.write_text(readme, encoding="utf-8")
    with tarfile.open(SOURCES_TAR, "w", format=tarfile.PAX_FORMAT) as tar:
        tar.add(readme_path, "tarkka-windows-sources/README.txt")
        for path in (
            PACKAGING / "build_windows_media.py",
            PACKAGING / "dependencies.toml",
            PACKAGING / "requirements-windows-media.txt",
        ):
            tar.add(path, f"tarkka-windows-sources/{path.name}")
        for archive in archives.values():
            tar.add(archive, f"tarkka-windows-sources/sources/{archive.name}")


# -- building --------------------------------------------------------------------


def build_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PKG_CONFIG_LIBDIR"] = str(PREFIX / "lib" / "pkgconfig")
    env.pop("PKG_CONFIG_PATH", None)
    return env


def run(command: list[str], env: dict[str, str], cwd: Path | None = None) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, env=env, cwd=cwd, check=True)


def fresh_build_dir(key: str) -> Path:
    path = BUILD / key
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def build_meson(key: str, env: dict[str, str], *options: str) -> None:
    print(f"== {key}", flush=True)
    build = fresh_build_dir(key)
    run(
        ["meson", "setup", str(build), str(SOURCES / key),
         "--cross-file", str(WORK / "cross.ini"), f"--prefix={PREFIX}", "--libdir=lib",
         "--buildtype=release", "--default-library=shared", "--wrap-mode=nodownload",
         *options],
        env,
    )  # fmt: skip
    run(["meson", "install", "-C", str(build)], env)


def build_autotools(key: str, env: dict[str, str], *options: str) -> None:
    print(f"== {key}", flush=True)
    build = fresh_build_dir(key)
    run(
        [str(SOURCES / key / "configure"), f"--host={HOST}", f"--prefix={PREFIX}",
         "--enable-shared", "--disable-static", f"CC={CC}", *options],
        env, cwd=build,
    )  # fmt: skip
    run(["make", f"-j{JOBS}"], env, cwd=build)
    run(["make", "install"], env, cwd=build)


def build_zlib(env: dict[str, str]) -> None:
    print("== zlib", flush=True)
    source = SOURCES / "zlib"
    make = ["make", "-f", "win32/Makefile.gcc", f"PREFIX={HOST}-", f"CC={CC}"]
    run([*make, f"-j{JOBS}"], env, cwd=source)
    run(
        [*make, "install", "SHARED_MODE=1", f"BINARY_PATH={PREFIX}/bin",
         f"INCLUDE_PATH={PREFIX}/include", f"LIBRARY_PATH={PREFIX}/lib"],
        env, cwd=source,
    )  # fmt: skip
    version = media_entries()["zlib"]["version"]
    pkgconfig = PREFIX / "lib" / "pkgconfig"
    pkgconfig.mkdir(parents=True, exist_ok=True)
    (pkgconfig / "zlib.pc").write_text(
        f"prefix={PREFIX}\nlibdir=${{prefix}}/lib\nincludedir=${{prefix}}/include\n\n"
        f"Name: zlib\nDescription: zlib compression library\nVersion: {version}\n"
        "Libs: -L${libdir} -lz\nCflags: -I${includedir}\n",
        encoding="utf-8",
    )


def build_ffmpeg(env: dict[str, str]) -> None:
    print("== ffmpeg", flush=True)
    build = fresh_build_dir("ffmpeg")
    run(
        [str(SOURCES / "ffmpeg" / "configure"), f"--prefix={PREFIX}",
         "--target-os=mingw32", "--arch=x86_64", "--enable-cross-compile",
         f"--cross-prefix={HOST}-", f"--cc={CC}", f"--cxx={CXX}", "--pkg-config=pkg-config",
         "--enable-shared", "--disable-static", "--disable-doc", "--disable-debug",
         "--disable-ffplay", "--disable-network", "--disable-autodetect",
         # The only device is lavfi: the tests make their media with -f lavfi.
         "--disable-indevs", "--disable-outdevs", "--enable-indev=lavfi",
         "--enable-w32threads", "--enable-d3d11va", "--enable-dxva2",
         "--enable-zlib", "--enable-iconv", "--enable-libdav1d",
         f"--extra-cflags=-I{PREFIX}/include", f"--extra-ldflags=-L{PREFIX}/lib",
         # configure finds iconv_open through GNU libiconv's header alone and
         # then links without the library.
         "--extra-libs=-liconv"],
        env, cwd=build,
    )  # fmt: skip
    run(["make", f"-j{JOBS}"], env, cwd=build)
    run(["make", "install"], env, cwd=build)


# -- results ---------------------------------------------------------------------


def collect(entries: dict[str, dict]) -> None:
    """Copy the programs, libmpv and every DLL they need into out/, with licences."""
    OUT.mkdir(parents=True, exist_ok=True)
    bin_dir = PREFIX / "bin"
    wanted = [bin_dir / "libmpv-2.dll", bin_dir / "ffmpeg.exe", bin_dir / "ffprobe.exe"]
    runtime_dirs = toolchain_dll_dirs()
    copied: dict[str, Path] = {}
    system: set[str] = set()
    missing: list[str] = []
    while wanted:
        path = wanted.pop()
        if path.name.lower() in copied:
            continue
        copied[path.name.lower()] = path
        shutil.copy2(path, OUT / path.name)
        for name in imported_dlls(path):
            lowered = name.lower()
            if lowered in copied:
                continue
            if is_system_dll(lowered):
                system.add(lowered)
                continue
            found = next((d / name for d in (bin_dir, *runtime_dirs) if (d / name).is_file()), None)
            if found is None:
                missing.append(f"{path.name} needs {name}")
            else:
                wanted.append(found)
    if missing:
        raise SystemExit("Not built and not part of Windows:\n  " + "\n  ".join(missing))
    print("Windows DLLs used:", ", ".join(sorted(system)))
    for path in OUT.iterdir():
        if path.suffix in (".dll", ".exe"):
            run([f"{HOST}-strip", "--strip-unneeded", str(path)], os.environ.copy())
    licences = OUT / "LICENSES"
    licences.mkdir(exist_ok=True)
    for key, entry in entries.items():
        for inside, name in entry.get("licences", {}).items():
            shutil.copy2(SOURCES / entry.get("into", key) / inside, licences / name)
    runtime = [path for path in copied.values() if path.parent != bin_dir]
    (OUT / "runtime.txt").write_text(runtime_notice(runtime, licences), encoding="utf-8")
    print("Windows media files:", ", ".join(sorted(p.name for p in OUT.iterdir())))


def imported_dlls(path: Path) -> list[str]:
    output = subprocess.run(
        [f"{HOST}-objdump", "-p", str(path)], capture_output=True, text=True, check=True
    ).stdout
    return [
        line.split("DLL Name:", 1)[1].strip() for line in output.splitlines() if "DLL Name:" in line
    ]


def is_system_dll(name: str) -> bool:
    if name.startswith(SYSTEM_DLL_PREFIXES):
        return True
    return (MINGW_LIB / f"lib{Path(name).stem}.a").is_file()


def toolchain_dll_dirs() -> list[Path]:
    """Where the mingw-w64 runtime DLLs (libgcc, libstdc++, winpthreads) are."""
    dirs = []
    for name in ("libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll"):
        found = subprocess.run(
            [CC, f"-print-file-name={name}"], capture_output=True, text=True, check=True
        ).stdout.strip()
        if os.path.isabs(found) and Path(found).is_file():
            dirs.append(Path(found).resolve().parent)
    return list(dict.fromkeys(dirs))


def runtime_notice(runtime: list[Path], licences: Path) -> str:
    """Name the Ubuntu packages of the runtime DLLs and copy their copyright files."""
    lines = []
    for path in sorted(runtime):
        owner = subprocess.run(
            ["dpkg-query", "-S", str(path.resolve())], capture_output=True, text=True, check=False
        ).stdout.split(":", 1)[0]
        version = subprocess.run(
            ["dpkg-query", "-W", "-f=${Version}", owner],
            capture_output=True, text=True, check=False,
        ).stdout  # fmt: skip
        copyright_file = Path("/usr/share/doc") / owner / "copyright"
        if copyright_file.is_file():
            shutil.copy2(copyright_file, licences / f"{owner}.copyright.txt")
        lines.append(f"{path.name}\t{owner}\t{version}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
