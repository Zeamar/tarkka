# SPDX-License-Identifier: GPL-3.0-or-later
"""Build libmpv and the FFmpeg programs from pinned sources (ADR 0024, ADR 0031).

Runs on Ubuntu 24.04. Windows is cross-compiled with mingw-w64, Linux is
built natively against the libraries every Linux desktop has:

    pip install --require-hashes -r packaging/requirements-media.txt
    sudo apt install mingw-w64 nasm make patch pkgconf glslc    # windows
    sudo apt install nasm make patch pkgconf patchelf glslc libvulkan1 \\
        libfreetype-dev libfribidi-dev libharfbuzz-dev libfontconfig-dev \\
        libasound2-dev libpipewire-0.3-dev libpulse-dev libdrm-dev \\
        libdisplay-info-dev                         # linux
    python packaging/build_media.py windows         # or: linux, sources

The sources, their versions and checksums are the ``media`` entries of
packaging/dependencies.toml; ``platforms`` says which builds use each one,
and ``patches`` names Tarkka's changes in packaging/patches. Only what
Tarkka needs is built: no Lua, JavaScript, network protocols, Vulkan
rendering or encoders from outside FFmpeg. FFmpeg includes whisper.cpp for
its speech recognition filter (ADR 0034), with ggml's Vulkan backend for
recognition on a graphics card (ADR 0037), whose shaders the build
machine's glslc compiles, and Tesseract with Leptonica for its text
recognition filter (ADR 0038), which makes it LGPL version 3.

Results in build/media/:

- ``<platform>/out/``: libmpv, ffmpeg, ffprobe and every library they need
  that is built here, with ``out/LICENSES/`` holding the licence texts. On
  Windows also the mingw-w64 runtime DLLs and ``out/runtime.txt`` naming the
  Ubuntu packages they come from. On Linux every file looks for the others
  in its own folder (RUNPATH ``$ORIGIN``); the system libraries they need
  are listed in ``out/system-libraries.txt``. ggml's Vulkan backend is in
  ``out/ggml-vulkan/``, where ggml does not look for backends by itself:
  Tarkka names it in ``GGML_BACKEND_PATH`` when the user has chosen a
  graphics card (ADR 0037).
- ``media-sources.tar`` (``sources``): every source archive of both
  platforms, the patches, this script, the dependency list and the
  requirements, i.e. the complete corresponding source of both ``out/``
  folders
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
PATCHES = PACKAGING / "patches"
MEDIA = ROOT / "build" / "media"
DOWNLOADS = MEDIA / "downloads"
SOURCES_TAR = MEDIA / "media-sources.tar"
JOBS = str(os.cpu_count() or 2)
PLATFORMS = ("windows", "linux")


@dataclass(frozen=True)
class Build:
    """Folders and environment of one platform's build."""

    platform: str

    @property
    def work(self) -> Path:
        return MEDIA / self.platform

    @property
    def sources(self) -> Path:
        return self.work / "src"

    @property
    def build(self) -> Path:
        return self.work / "build"

    @property
    def prefix(self) -> Path:
        return self.work / "prefix"

    @property
    def out(self) -> Path:
        return self.work / "out"

    def env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.pop("PKG_CONFIG_PATH", None)
        pkgconfig = str(self.prefix / "lib" / "pkgconfig")
        if self.platform == "windows":
            env["PKG_CONFIG_LIBDIR"] = pkgconfig  # nothing from the build machine
        else:
            env["PKG_CONFIG_PATH"] = pkgconfig  # before the system's own
        return env


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("target", choices=[*PLATFORMS, "sources"])
    parser.add_argument("--keep", action="store_true", help="reuse unpacked sources and builds")
    args = parser.parse_args()

    entries = media_entries()
    if args.target == "sources":
        archives = {key: download(entry) for key, entry in entries.items()}
        write_sources_tar(entries, archives)
        print(f"== Done: {SOURCES_TAR} ({SOURCES_TAR.stat().st_size / 1e6:.0f} MB)")
        return 0

    build = Build(args.target)
    entries = {key: e for key, e in entries.items() if args.target in e["platforms"]}
    archives = {key: download(entry) for key, entry in entries.items()}
    if not args.keep:
        for path in (build.sources, build.build, build.prefix, build.out):
            shutil.rmtree(path, ignore_errors=True)
    for key, entry in entries.items():
        unpack(build, key, entry, archives[key])
    if args.target == "windows":
        build_windows(build)
        collect_windows(build, entries)
    else:
        build_linux(build)
        collect_linux(build, entries)
    print(f"== Done: {build.out}")
    return 0


# -- sources ---------------------------------------------------------------------


def media_entries() -> dict[str, dict]:
    with open(PACKAGING / "dependencies.toml", "rb") as file:
        return tomllib.load(file)["media"]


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


def unpack(build: Build, key: str, entry: dict, archive: Path) -> None:
    """Unpack ``archive`` without its top folder into src/<key> (or src/<into>), patched."""
    target = build.sources / entry.get("into", key)
    if target.is_dir() and any(target.iterdir()):
        return  # --keep
    staging = build.sources / f".{key}"
    shutil.rmtree(staging, ignore_errors=True)
    with tarfile.open(archive) as tar:
        tar.extractall(staging, filter="data")
    (top,) = staging.iterdir()
    shutil.rmtree(target, ignore_errors=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    top.rename(target)
    staging.rmdir()
    for name in entry.get("patches", ()):
        run(["patch", "-p1", "--forward", "--batch", "-i", str(PATCHES / name)],
            dict(os.environ), cwd=target)  # fmt: skip


def write_sources_tar(entries: dict[str, dict], archives: dict[str, Path]) -> None:
    """The complete corresponding source of both platforms' out/: archives, script, lists."""
    MEDIA.mkdir(parents=True, exist_ok=True)
    readme = (
        "Complete corresponding source of the media libraries in Tarkka's\n"
        "Windows and Linux packages: libmpv, FFmpeg (the ffmpeg and ffprobe\n"
        "programs and their libraries) and the libraries they use.\n\n"
        "sources/ holds the original source archives, unchanged; their URLs and\n"
        "SHA256 checksums are in dependencies.toml (section media), which also\n"
        "says which platform uses each one. patches/ holds Tarkka's changes to\n"
        "them, which build_media.py applies to the unpacked sources (the\n"
        "patches of an entry). build_media.py is the script that\n"
        "built them on Ubuntu 24.04: for Windows with its mingw-w64 cross\n"
        "compilers, for Linux with its native compilers and the development\n"
        "packages named in the script. The meson and ninja versions are in\n"
        "requirements-media.txt. Tarkka's own source is at\n"
        "https://github.com/Zeamar/tarkka, at the tag of the release.\n\n"
        "Components:\n"
        + "".join(f"- {entry['name']} {entry['version']} ({', '.join(entry['platforms'])}): "
                  f"{entry['licence']}\n"
                  for entry in entries.values())
    )  # fmt: skip
    readme_path = MEDIA / "README-media-sources.txt"
    readme_path.write_text(readme, encoding="utf-8")
    with tarfile.open(SOURCES_TAR, "w", format=tarfile.PAX_FORMAT) as tar:
        tar.add(readme_path, "tarkka-media-sources/README.txt")
        for path in (
            PACKAGING / "build_media.py",
            PACKAGING / "dependencies.toml",
            PACKAGING / "requirements-media.txt",
        ):
            tar.add(path, f"tarkka-media-sources/{path.name}")
        for entry in entries.values():
            for name in entry.get("patches", ()):
                tar.add(PATCHES / name, f"tarkka-media-sources/patches/{name}")
        for archive in archives.values():
            tar.add(archive, f"tarkka-media-sources/sources/{archive.name}")


# -- building --------------------------------------------------------------------


def run(command: list[str], env: dict[str, str], cwd: Path | None = None) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, env=env, cwd=cwd, check=True)


def fresh_build_dir(build: Build, key: str) -> Path:
    path = build.build / key
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def build_meson(build: Build, key: str, *options: str) -> None:
    print(f"== {key}", flush=True)
    directory = fresh_build_dir(build, key)
    cross = ["--cross-file", str(build.work / "cross.ini")] if build.platform == "windows" else []
    run(
        ["meson", "setup", str(directory), str(build.sources / key), *cross,
         f"--prefix={build.prefix}", "--libdir=lib", "--buildtype=release",
         "--default-library=shared", "--wrap-mode=nodownload", *options],
        build.env(),
    )  # fmt: skip
    run(["meson", "install", "-C", str(directory)], build.env())


def build_autotools(build: Build, key: str, *options: str) -> None:
    print(f"== {key}", flush=True)
    directory = fresh_build_dir(build, key)
    run(
        [str(build.sources / key / "configure"), f"--prefix={build.prefix}",
         "--enable-shared", "--disable-static", *options],
        build.env(), cwd=directory,
    )  # fmt: skip
    run(["make", f"-j{JOBS}"], build.env(), cwd=directory)
    run(["make", "install"], build.env(), cwd=directory)


def build_cmake(build: Build, key: str, *options: str) -> None:
    """A CMake project as shared libraries, with ninja; cross-compiled for Windows."""
    print(f"== {key}", flush=True)
    directory = fresh_build_dir(build, key)
    env = build.env()
    # Some projects record the commit of the Git checkout around their
    # source, which would be Tarkka's: the build folder is inside it.
    env["GIT_CEILING_DIRECTORIES"] = str(build.sources)
    toolchain = build.work / "toolchain.cmake"
    cross = [f"-DCMAKE_TOOLCHAIN_FILE={toolchain}"] if build.platform == "windows" else []
    run(
        ["cmake", "-S", str(build.sources / key), "-B", str(directory), "-G", "Ninja",
         "-DCMAKE_BUILD_TYPE=Release", f"-DCMAKE_INSTALL_PREFIX={build.prefix}",
         "-DCMAKE_INSTALL_LIBDIR=lib", "-DBUILD_SHARED_LIBS=ON", *cross, *options],
        env,
    )  # fmt: skip
    run(["cmake", "--build", str(directory), f"-j{JOBS}"], env)
    run(["cmake", "--install", str(directory)], env)


def build_ffmpeg(build: Build, *options: str) -> None:
    """FFmpeg's own decoders, demuxers and filters; only the named external parts.

    whisper.cpp must be built before it, for the whisper filter (ADR 0034),
    and Tesseract for the ocr filter (ADR 0038). Tesseract's Apache licence
    is compatible with version 3 of the LGPL only, which ``--enable-version3``
    chooses; FFmpeg's configure does not ask for it.
    """
    print("== ffmpeg", flush=True)
    directory = fresh_build_dir(build, "ffmpeg")
    run(
        [str(build.sources / "ffmpeg" / "configure"), f"--prefix={build.prefix}",
         "--enable-shared", "--disable-static", "--disable-doc", "--disable-debug",
         "--disable-ffplay", "--disable-network", "--disable-autodetect",
         # The only device is lavfi: the tests make their media with -f lavfi.
         "--disable-indevs", "--disable-outdevs", "--enable-indev=lavfi",
         "--enable-zlib", "--enable-iconv", "--enable-libdav1d", "--enable-whisper",
         "--enable-libtesseract", "--enable-version3",
         f"--extra-cflags=-I{build.prefix}/include", f"--extra-ldflags=-L{build.prefix}/lib",
         *options],
        build.env(), cwd=directory,
    )  # fmt: skip
    run(["make", f"-j{JOBS}"], build.env(), cwd=directory)
    run(["make", "install"], build.env(), cwd=directory)


def build_tesseract(build: Build, flags: str = "") -> None:
    """Leptonica and Tesseract, for FFmpeg's ocr filter (ADR 0038).

    The filter hands Tesseract the frames as pixels, so Leptonica reads and
    writes no image files: it is built without any image format library,
    and without the sw tool, which Leptonica's CMake would use on Windows
    to download them. Tesseract is built without its training tools, the
    ScrollView debugging window, OpenMP, the network (curl), archive
    (libarchive) and TIFF input of its command-line program, and its legacy
    engine, which only models with the legacy data use; tessdata_fast
    models have none. Its SIMD code is built for every x86-64 processor
    and chosen at run time. ``flags`` go to both compilers.

    Leptonica prints no messages. Without those libraries it cannot make
    the bitmap fonts Tesseract asks for at every start (they are stored as
    TIFF), and it keeps each text line that Tesseract passes through it as
    BMP instead of PNG, both losslessly; it would say so on standard error,
    eight lines at every start and one for every line of text.
    """
    leptonica_flags = f"{flags} -DMINIMUM_SEVERITY=6".strip()  # L_SEVERITY_NONE
    build_cmake(
        build, "leptonica", "-DBUILD_PROG=OFF", "-DSW_BUILD=OFF", "-DSTRICT_CONF=OFF",
        *(f"-DENABLE_{name}=OFF" for name in (
            "ZLIB", "PNG", "GIF", "JPEG", "TIFF", "WEBP", "OPENJPEG",
        )),
        f"-DCMAKE_C_FLAGS={leptonica_flags}",
    )  # fmt: skip
    # On Windows Leptonica names its pkg-config file after the build type;
    # Tesseract's requires it as lept, and FFmpeg finds Tesseract by its file.
    pkgconfig = build.prefix / "lib" / "pkgconfig"
    if (pkgconfig / "lept_Release.pc").is_file():
        (pkgconfig / "lept_Release.pc").replace(pkgconfig / "lept.pc")
    build_cmake(
        build, "tesseract", f"-DLeptonica_DIR={build.prefix / 'lib' / 'cmake' / 'leptonica'}",
        "-DBUILD_TRAINING_TOOLS=OFF", "-DBUILD_TESTS=OFF", "-DGRAPHICS_DISABLED=ON",
        "-DDISABLED_LEGACY_ENGINE=ON", "-DOPENMP_BUILD=OFF", "-DDISABLE_CURL=ON",
        "-DDISABLE_ARCHIVE=ON", "-DDISABLE_TIFF=ON", "-DENABLE_NATIVE=OFF",
        "-DENABLE_CCACHE=OFF", "-DINSTALL_CONFIGS=OFF",
        # The answer to Tesseract's check for TIFF in Leptonica (none), which
        # runs a test program and so cannot run when cross-compiling.
        "-DLEPT_TIFF_RESULT=1",
        *((f"-DCMAKE_C_FLAGS={flags}", f"-DCMAKE_CXX_FLAGS={flags}") if flags else ()),
    )  # fmt: skip


def build_whisper(build: Build, vulkan_library: Path, *options: str, cxx_flags: str = "") -> None:
    """whisper.cpp with ggml, for FFmpeg's whisper filter (ADR 0034).

    ggml's CPU backend is built in variants for x86-64 processors from
    SSE 4.2 to AVX-512 as separate libraries; ggml loads the best one the
    processor runs, from the folder of the program (ffmpeg). Without
    OpenMP: libgomp's barriers on Windows sleep on semaphores, which made
    recognition twenty times slower there. ggml's own threads are as fast
    once whisper.cpp keeps a threadpool (patches/whisper-persistent-threadpool.patch);
    without one, ggml starts its threads for every graph.

    The Vulkan backend (ADR 0037) is built against the pinned Vulkan-Headers
    and SPIRV-Headers and linked against ``vulkan_library``, the system's
    Vulkan loader or an import library for it. Its shaders are compiled by
    the build machine's glslc; ggml's CMake builds its shader generator
    with the build machine's compilers when cross-compiling.
    """
    install_spirv_headers(build)
    # ggml includes spirv.hpp without asking CMake where it is, and the build
    # machine may have an older one in /usr/include.
    cxx_flags = f"{cxx_flags} -isystem {build.prefix / 'include'}".strip()
    build_cmake(
        build, "whisper", "-DWHISPER_BUILD_IS_DEV=OFF",
        "-DWHISPER_BUILD_TESTS=OFF", "-DWHISPER_BUILD_EXAMPLES=OFF",
        "-DWHISPER_BUILD_SERVER=OFF", "-DGGML_NATIVE=OFF", "-DGGML_BACKEND_DL=ON",
        "-DGGML_CPU_ALL_VARIANTS=ON", "-DGGML_OPENMP=OFF", "-DGGML_CCACHE=OFF",
        "-DGGML_VULKAN=ON", f"-DVulkan_INCLUDE_DIR={vulkan_headers(build)}",
        f"-DVulkan_LIBRARY={vulkan_library}", f"-DVulkan_GLSLC_EXECUTABLE={glslc()}",
        f"-DSPIRV-Headers_DIR={build.prefix / 'share' / 'cmake' / 'SPIRV-Headers'}",
        f"-DCMAKE_CXX_FLAGS={cxx_flags}", *options,
    )  # fmt: skip


def install_spirv_headers(build: Build) -> None:
    """SPIRV-Headers into the prefix: headers and the CMake package ggml asks for."""
    print("== SPIRV-Headers", flush=True)
    directory = fresh_build_dir(build, "spirv_headers")
    run(
        ["cmake", "-S", str(build.sources / "spirv_headers"), "-B", str(directory), "-G", "Ninja",
         f"-DCMAKE_INSTALL_PREFIX={build.prefix}", "-DSPIRV_HEADERS_ENABLE_TESTS=OFF"],
        build.env(),
    )  # fmt: skip
    run(["cmake", "--install", str(directory)], build.env())


def vulkan_headers(build: Build) -> Path:
    """The pinned Vulkan-Headers, unpacked into libplacebo's tree (its submodule)."""
    entry = media_entries()["vulkan_headers"]
    return build.sources / entry["into"] / "include"


def glslc() -> str:
    """The build machine's GLSL compiler, which compiles ggml's Vulkan shaders (ADR 0037)."""
    found = shutil.which("glslc")
    if found is None:
        raise SystemExit("glslc is needed for ggml's Vulkan shaders: sudo apt install glslc")
    return found


#: Where ggml's Vulkan backend goes in out/: a folder ggml does not search
#: by itself, so that only Tarkka's GGML_BACKEND_PATH loads it (ADR 0037).
VULKAN_FOLDER = "ggml-vulkan"


def ggml_backends(build: Build) -> list[Path]:
    """The CPU backend variants, which ggml loads at run time (nothing links them)."""
    pattern = "ggml-cpu-*.dll" if build.platform == "windows" else "libggml-cpu-*.so"
    backends = sorted(build.prefix.glob(f"bin/{pattern}"))
    if not backends:
        raise SystemExit(f"No ggml CPU backends in {build.prefix / 'bin'}")
    return backends


def ggml_vulkan_backend(build: Build) -> Path:
    """ggml's Vulkan backend, which ggml loads only when told to (ADR 0037)."""
    name = "ggml-vulkan.dll" if build.platform == "windows" else "libggml-vulkan.so"
    path = build.prefix / "bin" / name
    if not path.is_file():
        raise SystemExit(f"No ggml Vulkan backend in {build.prefix / 'bin'}")
    return path


def build_libarchive(build: Build) -> None:
    """libarchive, for media inside ZIP, RAR, 7z and ISO files (ADR 0033).

    liblzma and libbz2 are linked into it statically. mpv asks libarchive
    for the xz and bzip2 filters, and without those libraries libarchive
    runs external ``xz`` and ``bzip2`` programs instead, looked up on the
    search path, which on Windows includes the current folder.
    """
    windows = build.platform == "windows"
    cross = [f"--host={HOST}", f"CC={CC}"] if windows else ["--with-pic"]
    build_autotools(
        build, "xz", *cross, "--disable-shared", "--enable-static",
        "--disable-xz", "--disable-xzdec", "--disable-lzmadec", "--disable-lzmainfo",
        "--disable-lzma-links", "--disable-scripts", "--disable-doc", "--disable-nls",
    )  # fmt: skip

    print("== bzip2", flush=True)
    source = build.sources / "bzip2"
    tools = [f"CC={CC}", f"AR={HOST}-ar", f"RANLIB={HOST}-ranlib"] if windows else []
    # BZ_EXPORT gives plain declarations in bzlib.h on Windows instead of
    # pointers for loading a DLL at run time.
    cflags = "-O2 -D_FILE_OFFSET_BITS=64 " + ("-DBZ_EXPORT" if windows else "-fPIC")
    run(["make", f"-j{JOBS}", "libbz2.a", *tools, f"CFLAGS={cflags}"], build.env(), cwd=source)
    for name, folder in (("bzlib.h", "include"), ("libbz2.a", "lib")):
        (build.prefix / folder).mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, build.prefix / folder / name)

    platform_options = (
        [*cross, "--without-cng", "--without-xmllite", f"--with-libiconv-prefix={build.prefix}",
         # libtool links a DLL only against import libraries unless told otherwise.
         "lt_cv_deplibs_check_method=pass_all"]
        if windows else []
    )  # fmt: skip
    build_autotools(
        build, "libarchive", *platform_options,
        f"CPPFLAGS=-I{build.prefix}/include" + (" -DBZ_EXPORT" if windows else ""),
        f"LDFLAGS=-L{build.prefix}/lib",
        "--disable-bsdtar", "--disable-bsdcat", "--disable-bsdcpio", "--disable-bsdunzip",
        "--disable-acl", "--disable-xattr", "--disable-posix-regex-lib", "--disable-rpath",
        "--with-zlib", "--with-bz2lib", "--with-lzma", "--without-zstd", "--without-lz4",
        "--without-libb2", "--without-openssl", "--without-xml2", "--without-expat",
    )  # fmt: skip
    check_no_external_filters(build.prefix)


#: The programs libarchive runs for the filters mpv asks for when it was built
#: without their library.
EXTERNAL_FILTER_COMMANDS = (b"gzip -d", b"bzip2 -d", b"xz -d")


def check_no_external_filters(prefix: Path) -> None:
    """Fail if the built libarchive would run an external program for a filter.

    libarchive compiles in a filter's command only when the library is missing.
    """
    candidates = (*prefix.glob("bin/libarchive*.dll"), *prefix.glob("lib/libarchive.so.*"))
    library = next(path for path in candidates if not path.is_symlink())
    content = library.read_bytes()
    for command in EXTERNAL_FILTER_COMMANDS:
        if command in content:
            raise SystemExit(f"{library.name} would run the external '{command.decode()}'")


LIBPLACEBO_OPTIONS = (
    "-Dopengl=enabled", "-Dlcms=enabled", "-Dvulkan=disabled", "-Dd3d11=disabled",
    "-Dglslang=disabled", "-Dshaderc=disabled", "-Dlibdovi=disabled", "-Dunwind=disabled",
    "-Dxxhash=disabled", "-Ddemos=false", "-Dtests=false", "-Dbench=false", "-Dfuzz=false",
)  # fmt: skip

LIBASS_OPTIONS = (
    "-Dcoretext=disabled", "-Dlibunibreak=disabled", "-Dtest=disabled", "-Dcompare=disabled",
    "-Dprofile=disabled", "-Dfuzz=disabled", "-Dcheckasm=disabled",
)  # fmt: skip

#: mpv options for both platforms: libmpv only, nothing that is not asked for.
MPV_OPTIONS = (
    "-Dlibmpv=true", "-Dcplayer=false", "-Dtests=false", "-Dbuild-date=false",
    "-Dauto_features=disabled",
)  # fmt: skip


# -- Windows ---------------------------------------------------------------------

HOST = "x86_64-w64-mingw32"
CC = f"{HOST}-gcc-posix"
CXX = f"{HOST}-g++-posix"

# DLLs that every Windows has; anything else a built file imports must be in out/.
# Windows' own DLLs are not bundled. mingw-w64 has an import library for each
# of them (lib<name>.a); the API sets (api-ms-win-*) are resolved by Windows.
MINGW_LIB = Path("/usr") / HOST / "lib"
SYSTEM_DLL_PREFIXES = ("api-ms-win-", "ext-ms-win-")
#: The Vulkan loader, which every current graphics driver installs; only ggml's
#: Vulkan backend imports it, and Tarkka loads that only on request (ADR 0037).
VULKAN_LOADER_DLL = "vulkan-1.dll"
#: The functions ggml's Vulkan backend imports from the loader; it looks up
#: the others at run time. mingw-w64 has no import library for the loader, so
#: one is made from this list. A ggml that imports more fails to link.
VULKAN_LOADER_IMPORTS = (
    "vkCmdCopyBuffer",
    "vkGetDeviceProcAddr",
    "vkGetInstanceProcAddr",
    "vkGetPhysicalDeviceFeatures2",
)
#: For the libraries with AVX code (ggml, Tesseract): GCC cannot align the
#: stack to 32 bytes on 64-bit Windows (GCC bug 54412) yet uses aligned moves
#: for AVX values spilled to it; the assembler turns them into unaligned
#: ones, which are as fast.
UNALIGNED_VECTOR_MOVES = "-Wa,-muse-unaligned-vector-move"


def meson_cross_file(prefix: Path) -> str:
    return f"""\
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
c_args = ['-I{prefix}/include']
cpp_args = ['-I{prefix}/include']
c_link_args = ['-L{prefix}/lib']
cpp_link_args = ['-L{prefix}/lib']
"""


def cmake_toolchain_file(prefix: Path) -> str:
    return f"""\
set(CMAKE_SYSTEM_NAME Windows)
set(CMAKE_SYSTEM_PROCESSOR x86_64)
set(CMAKE_C_COMPILER {CC})
set(CMAKE_CXX_COMPILER {CXX})
set(CMAKE_RC_COMPILER {HOST}-windres)
set(CMAKE_FIND_ROOT_PATH /usr/{HOST} {prefix})
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
"""


def build_windows(build: Build) -> None:
    (build.work / "cross.ini").write_text(meson_cross_file(build.prefix), encoding="utf-8")
    (build.work / "toolchain.cmake").write_text(
        cmake_toolchain_file(build.prefix), encoding="utf-8"
    )
    build_zlib_windows(build)
    build_autotools(build, "libiconv", f"--host={HOST}", f"CC={CC}", "--disable-nls")
    build_meson(
        build, "dav1d", "-Denable_tools=false", "-Denable_tests=false", "-Denable_examples=false"
    )
    build_meson(build, "lcms2", "-Dtests=disabled", "-Djpeg=disabled", "-Dtiff=disabled")
    build_meson(
        build, "freetype",
        "-Dharfbuzz=disabled", "-Dbrotli=disabled", "-Dbzip2=disabled", "-Dpng=disabled",
        "-Dzlib=internal", "-Dtests=disabled",
    )  # fmt: skip
    build_meson(build, "fribidi", "-Ddocs=false", "-Dbin=false", "-Dtests=false")
    build_meson(
        build, "harfbuzz", "-Dfreetype=enabled",
        *(f"-D{name}=disabled" for name in (
            "glib", "gobject", "cairo", "chafa", "png", "zlib", "icu", "graphite", "graphite2",
            "fontations", "gdi", "directwrite", "coretext", "harfrust", "kbts", "wasm", "raster",
            "vector", "gpu", "gpu_demo", "subset", "tests", "introspection", "docs", "utilities",
            "benchmark",
        )),
    )  # fmt: skip
    build_meson(build, "libass", "-Ddirectwrite=enabled", "-Dfontconfig=disabled", *LIBASS_OPTIONS)
    build_whisper(
        build, vulkan_import_library(build), f"-DCMAKE_C_FLAGS={UNALIGNED_VECTOR_MOVES}",
        cxx_flags=UNALIGNED_VECTOR_MOVES,
    )  # fmt: skip
    build_tesseract(build, UNALIGNED_VECTOR_MOVES)
    build_ffmpeg(
        build,
        "--target-os=mingw32", "--arch=x86_64", "--enable-cross-compile",
        f"--cross-prefix={HOST}-", f"--cc={CC}", f"--cxx={CXX}", "--pkg-config=pkg-config",
        "--enable-w32threads", "--enable-d3d11va", "--enable-dxva2",
        # configure finds iconv_open through GNU libiconv's header alone and
        # then links without the library.
        "--extra-libs=-liconv",
    )  # fmt: skip
    build_meson(build, "libplacebo", *LIBPLACEBO_OPTIONS)
    build_libarchive(build)
    build_meson(
        build, "mpv", *MPV_OPTIONS,
        # No d3d-hwaccel: its vf_d3d11vpp needs the D3D11 renderer's helpers,
        # which need shaderc and SPIRV-Cross. Software decoding is the default
        # anyway (ADR 0005).
        *(f"-D{name}=enabled" for name in (
            "gl", "plain-gl", "gl-win32", "wasapi", "iconv", "lcms2", "zlib", "win32-threads",
            "libarchive",
        )),
    )  # fmt: skip


def vulkan_loader_def() -> str:
    """A module definition of the Vulkan loader with the functions ggml imports."""
    return f"LIBRARY {VULKAN_LOADER_DLL}\nEXPORTS\n" + "".join(
        f"    {name}\n" for name in VULKAN_LOADER_IMPORTS
    )


def vulkan_import_library(build: Build) -> Path:
    """An import library for vulkan-1.dll, which mingw-w64 lacks (ADR 0037)."""
    definition = build.work / "vulkan-1.def"
    definition.write_text(vulkan_loader_def(), encoding="utf-8")
    library = build.prefix / "lib" / "libvulkan-1.dll.a"
    library.parent.mkdir(parents=True, exist_ok=True)
    run(
        [f"{HOST}-dlltool", "--input-def", str(definition), "--output-lib", str(library),
         "--dllname", VULKAN_LOADER_DLL],
        build.env(),
    )  # fmt: skip
    return library


def build_zlib_windows(build: Build) -> None:
    print("== zlib", flush=True)
    source = build.sources / "zlib"
    make = ["make", "-f", "win32/Makefile.gcc", f"PREFIX={HOST}-", f"CC={CC}"]
    run([*make, f"-j{JOBS}"], build.env(), cwd=source)
    run(
        [*make, "install", "SHARED_MODE=1", f"BINARY_PATH={build.prefix}/bin",
         f"INCLUDE_PATH={build.prefix}/include", f"LIBRARY_PATH={build.prefix}/lib"],
        build.env(), cwd=source,
    )  # fmt: skip
    version = media_entries()["zlib"]["version"]
    pkgconfig = build.prefix / "lib" / "pkgconfig"
    pkgconfig.mkdir(parents=True, exist_ok=True)
    (pkgconfig / "zlib.pc").write_text(
        f"prefix={build.prefix}\nlibdir=${{prefix}}/lib\nincludedir=${{prefix}}/include\n\n"
        f"Name: zlib\nDescription: zlib compression library\nVersion: {version}\n"
        "Libs: -L${libdir} -lz\nCflags: -I${includedir}\n",
        encoding="utf-8",
    )


def collect_windows(build: Build, entries: dict[str, dict]) -> None:
    """Copy the programs, libmpv and every DLL they need into out/, with licences.

    ggml's Vulkan backend goes into out/ggml-vulkan/; the DLLs it needs
    besides the Vulkan loader are in out/, the folder of the program that
    loads it, where Windows looks first.
    """
    out = build.out
    out.mkdir(parents=True, exist_ok=True)
    bin_dir = build.prefix / "bin"
    vulkan = ggml_vulkan_backend(build)
    wanted = [
        bin_dir / "libmpv-2.dll", bin_dir / "ffmpeg.exe", bin_dir / "ffprobe.exe",
        *ggml_backends(build), vulkan,
    ]  # fmt: skip
    runtime_dirs = toolchain_dll_dirs()
    copied: dict[str, Path] = {}
    targets: list[Path] = []
    system: set[str] = set()
    missing: list[str] = []
    while wanted:
        path = wanted.pop()
        if path.name.lower() in copied:
            continue
        copied[path.name.lower()] = path
        target = out / VULKAN_FOLDER / path.name if path == vulkan else out / path.name
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(path, target)
        targets.append(target)
        for name in imported_dlls(path):
            lowered = name.lower()
            if lowered in copied:
                continue
            if is_system_dll(lowered) or (path == vulkan and lowered == VULKAN_LOADER_DLL):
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
    for target in targets:
        run([f"{HOST}-strip", "--strip-unneeded", str(target)], os.environ.copy())
    licences = copy_licences(build, entries)
    runtime = [path for path in copied.values() if path.parent != bin_dir]
    (out / "runtime.txt").write_text(runtime_notice(runtime, licences), encoding="utf-8")
    print("Windows media files:", ", ".join(sorted(t.relative_to(out).as_posix() for t in targets)))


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


# -- Linux -----------------------------------------------------------------------

#: Where distributions keep their VA-API drivers, searched in this order by the
#: bundled libva: Debian and Ubuntu; Fedora and openSUSE; Arch; Gentoo; NixOS.
#: ``LIBVA_DRIVERS_PATH`` still overrides it.
VA_DRIVER_DIRS = (
    "/usr/lib/x86_64-linux-gnu/dri",
    "/usr/lib64/dri",
    "/usr/lib/dri",
    "/usr/lib64/va/drivers",
    "/run/opengl-driver/lib/dri",
)


def build_linux(build: Build) -> None:
    build_meson(
        build, "dav1d", "-Denable_tools=false", "-Denable_tests=false", "-Denable_examples=false"
    )
    build_meson(build, "lcms2", "-Dtests=disabled", "-Djpeg=disabled", "-Dtiff=disabled")
    # VA-API through a DRM render node only: Tarkka's render context has no
    # X11 or Wayland display for mpv, so the copy-back modes are what works.
    build_meson(
        build, "libva", f"-Ddriverdir={':'.join(VA_DRIVER_DIRS)}", "-Ddisable_drm=false",
        "-Dwith_x11=no", "-Dwith_glx=no", "-Dwith_wayland=no", "-Dwith_win32=no",
        "-Denable_docs=false",
    )  # fmt: skip
    print("== nv-codec-headers", flush=True)
    run(["make", f"PREFIX={build.prefix}", "install"], build.env(), cwd=build.sources / "nvcodec")
    # FreeType, FriBidi, HarfBuzz and Fontconfig are the system's (they are not
    # bundled; packaging/tarkka.spec).
    build_meson(build, "libass", "-Dfontconfig=enabled", "-Ddirectwrite=disabled", *LIBASS_OPTIONS)
    build_whisper(build, system_vulkan_loader())
    build_tesseract(build)
    build_ffmpeg(
        build,
        "--enable-pthreads", "--enable-libdrm", "--enable-vaapi",
        # NVDEC loads NVIDIA's driver at run time; only headers are built in.
        "--enable-ffnvcodec", "--enable-nvdec",
        # Tesseract's pkg-config file names Leptonica only as a private
        # requirement, and the installed libraries have no RUNPATH, so the
        # linker needs to be told where libtesseract finds libleptonica.
        f"--extra-ldflags=-Wl,-rpath-link,{build.prefix / 'lib'}",
    )  # fmt: skip
    build_meson(build, "libplacebo", *LIBPLACEBO_OPTIONS)
    build_libarchive(build)
    build_meson(
        build, "mpv", *MPV_OPTIONS,
        # vaapi-drm needs mpv's drm feature (libdrm and libdisplay-info).
        *(f"-D{name}=enabled" for name in (
            "gl", "plain-gl", "iconv", "lcms2", "zlib", "vector", "libarchive",
            "pipewire", "pulse", "alsa",
            "drm", "vaapi", "vaapi-drm", "cuda-hwaccel", "cuda-interop",
        )),
    )  # fmt: skip


def system_vulkan_loader() -> Path:
    """The build machine's Vulkan loader, which ggml's Vulkan backend links against.

    It is not bundled: it comes with the graphics drivers (ADR 0037).
    """
    found = subprocess.run(
        ["cc", "-print-file-name=libvulkan.so.1"], capture_output=True, text=True, check=True
    ).stdout.strip()
    if not os.path.isabs(found):
        raise SystemExit("The Vulkan loader is needed: sudo apt install libvulkan1")
    return Path(found).resolve()


def collect_linux(build: Build, entries: dict[str, dict]) -> None:
    """Copy libmpv, the programs, ggml's backends and the built libraries they need into out/.

    Each file is copied under its soname, stripped, and given the RUNPATH
    ``$ORIGIN`` so that it finds the others next to it without
    ``LD_LIBRARY_PATH``; ggml's Vulkan backend goes into out/ggml-vulkan/
    with the RUNPATH ``$ORIGIN/..``. Libraries that were not built here are
    the system's; they are listed in ``out/system-libraries.txt``.
    """
    out = build.out
    out.mkdir(parents=True, exist_ok=True)
    lib_dir = build.prefix / "lib"
    wanted = [
        ("libmpv.so.2", lib_dir / "libmpv.so.2"),
        ("ffmpeg", build.prefix / "bin" / "ffmpeg"),
        ("ffprobe", build.prefix / "bin" / "ffprobe"),
        *((path.name, path) for path in ggml_backends(build)),
        (f"{VULKAN_FOLDER}/{ggml_vulkan_backend(build).name}", ggml_vulkan_backend(build)),
    ]
    copied: set[str] = set()
    system: dict[str, set[str]] = {}
    while wanted:
        name, path = wanted.pop()
        if name in copied:
            continue
        copied.add(name)
        (out / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(path.resolve(), out / name)
        (out / name).chmod(0o755)
        for needed in needed_libraries(path):
            if (lib_dir / needed).exists():
                wanted.append((needed, lib_dir / needed))
            else:
                system.setdefault(needed, set()).add(name)
    for name in sorted(copied):
        # The Vulkan backend, in its own folder, finds the others one level up.
        runpath = "$ORIGIN/.." if "/" in name else "$ORIGIN"
        run(["strip", "--strip-unneeded", str(out / name)], os.environ.copy())
        run(["patchelf", "--set-rpath", runpath, str(out / name)], os.environ.copy())
    (out / "system-libraries.txt").write_text(
        "".join(f"{lib}\t{', '.join(sorted(users))}\n" for lib, users in sorted(system.items())),
        encoding="utf-8",
    )
    copy_licences(build, entries)
    print("Linux media files:", ", ".join(sorted(copied)))
    print("System libraries used:", ", ".join(sorted(system)))


def needed_libraries(path: Path) -> list[str]:
    output = subprocess.run(
        ["readelf", "--dynamic", str(path)], capture_output=True, text=True, check=True
    ).stdout
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", output)


# -- licences --------------------------------------------------------------------


def copy_licences(build: Build, entries: dict[str, dict]) -> Path:
    licences = build.out / "LICENSES"
    licences.mkdir(parents=True, exist_ok=True)
    for key, entry in entries.items():
        for inside, name in entry.get("licences", {}).items():
            shutil.copy2(build.sources / entry.get("into", key) / inside, licences / name)
    return licences


if __name__ == "__main__":
    sys.exit(main())
