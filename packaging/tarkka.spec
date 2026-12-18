# SPDX-License-Identifier: GPL-3.0-or-later
# PyInstaller build of Tarkka as one folder (docs/decisions/0018-release-builds.md).
#
# Run through packaging/build.py, which first puts the platform's native files
# (libmpv, ffmpeg, ffprobe, the icon) into build/native/.

import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
NATIVE = ROOT / "build" / "native"
WINDOWS = sys.platform == "win32"

# libmpv and FFmpeg come with the libraries built for them (ADR 0024, ADR 0031).
NATIVE_FILES = sorted(
    path.name
    for path in NATIVE.glob("*")
    if path.suffix in (".dll", ".exe") or ".so" in path.name or path.name in ("ffmpeg", "ffprobe")
)
# ggml's Vulkan backend, in a folder where ggml does not look by itself (ADR 0037).
VULKAN_FOLDER = "ggml-vulkan"
VULKAN_FILES = sorted((NATIVE / VULKAN_FOLDER).glob("*"))
REQUIRED = (
    ["libmpv-2.dll", "ffmpeg.exe", "ffprobe.exe"]
    if WINDOWS
    else ["libmpv.so.2", "ffmpeg", "ffprobe"]
)

# Libraries every Linux desktop has and that must match the rest of the system
# (graphics drivers, sound servers, fonts), taken from the AppImage project's
# exclude list: https://github.com/AppImageCommunity/pkg2appimage/blob/master/excludelist
# (as of commit 15a64c2, 2024-11-03). PyInstaller already leaves out glibc and
# the GL libraries itself. The bundled libraries are built on Ubuntu 24.04, so
# a system new enough to run them (glibc 2.39) has these in a compatible
# version. libmpv, FFmpeg and libass are built against them (ADR 0031).
LINUX_SYSTEM_LIBRARIES = re.compile(
    r"^(libstdc\+\+\.so|libgcc_s\.so|libglapi\.so|libgbm\.so|libxcb\.so|libX11\.so"
    r"|libX11-xcb\.so|libxcb-dri[23]\.so|libwayland-client\.so|libasound\.so|libjack\.so"
    r"|libpipewire-0\.3\.so|libfontconfig\.so|libfreetype\.so|libharfbuzz\.so|libfribidi\.so"
    r"|libcom_err\.so|libexpat\.so|libgpg-error\.so|libICE\.so|libSM\.so|libusb-1\.0\.so"
    r"|libuuid\.so|libz\.so|libgmp\.so|libmvec\.so"
    # The Vulkan loader belongs with the graphics drivers (ADR 0037).
    r"|libvulkan\.so)"
)

missing = [name for name in REQUIRED if not (NATIVE / name).is_file()]
if missing:
    raise SystemExit(f"Missing in {NATIVE}: {', '.join(missing)} (run packaging/build.py)")

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=[(str(NATIVE / name), ".") for name in NATIVE_FILES]
    + [(str(path), VULKAN_FOLDER) for path in VULKAN_FILES],
    datas=[
        (str(ROOT / "src" / "tarkka" / "resources" / "tarkka.svg"), "tarkka/resources"),
        # Snowball's stop word lists for the word statistics (ADR 0040).
        (str(ROOT / "src" / "tarkka" / "resources" / "stopwords"), "tarkka/resources/stopwords"),
    ],
    hiddenimports=[],
    excludes=["tkinter", "unittest", "pydoc", "PySide6.QtNetwork", "PySide6.QtQml"],
    noarchive=False,
)

# Qt's own translations: Tarkka's interface is in English only.
a.datas = [entry for entry in a.datas if "/translations/" not in entry[0].replace("\\", "/")]
if WINDOWS:
    # The Vulkan loader comes with the graphics driver (ADR 0037).
    a.binaries = [entry for entry in a.binaries if Path(entry[0]).name.lower() != "vulkan-1.dll"]
else:
    a.binaries = [
        entry for entry in a.binaries if not LINUX_SYSTEM_LIBRARIES.match(Path(entry[0]).name)
    ]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="tarkka",
    console=not WINDOWS,  # a windowed program on Windows: no console window
    icon=str(NATIVE / "tarkka.ico") if WINDOWS else None,
    version=str(NATIVE / "version-info.txt") if WINDOWS else None,
    upx=False,
    strip=False,
    debug=False,
)

# No strip here: on Linux, build.py strips only the libraries that still have
# symbols (Python's, ICU's) and leaves the media libraries as built (ADR 0032).
coll = COLLECT(exe, a.binaries, a.datas, name="tarkka", upx=False, strip=False)
