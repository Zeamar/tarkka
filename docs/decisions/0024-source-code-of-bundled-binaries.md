# 0024. Source code of the bundled binaries: build the Windows media libraries ourselves

- Status: accepted
- Date: 2026-12-05

## Context

The release packages ([ADR 0018](0018-release-builds.md)) contain binaries
under the GPL and LGPL. Whoever distributes them must make their complete
corresponding source available: the source of everything in the binary, at
the version that was built, and the scripts used to build it. GPLv3 section
6(d) allows the source to be on someone else's server, given clear
directions next to the binaries, but the distributor stays responsible for
it remaining available. Up to 0.4.1 the packages point to upstream
locations. Distribution starts when the repository and its releases become
public, so this has to be settled before then (PK.5).

What each package contains, checked on the 0.4.1 packages:

- **Linux AppImage.** Python from actions/setup-python, PySide6 and Qt from
  their wheels, and libmpv, FFmpeg and their libraries from Ubuntu 24.04:
  about 160 Ubuntu source packages. The notices list each package and its
  exact version; Ubuntu's archive and Launchpad keep the source of every
  published version. A copy of all of them would be several hundred
  megabytes per release (estimate; gcc-14, icu, gtk+3.0, systemd and
  python3.12 alone are large).
- **Qt and PySide6** (LGPL-3.0) are separate library files that can be
  replaced, and their sources are on download.qt.io and code.qt.io for every
  release. Python, python-mpv and PyInstaller have their sources on
  python.org, PyPI and GitHub.
- **Windows libmpv 0.42.0**, the build published by mpv. mpv's CI builds it
  in the `latest` image of FFmpeg-Builds (`ghcr.io/btbn/ffmpeg-builds`,
  dozens of static libraries) and clones FFmpeg, LuaJIT, libsixel,
  libarchive and others at the head of their default branches
  (`ci/build-mingw64-full.sh` in the v0.42.0 tree). Which commits and which
  image went into the published file is recorded only in CI logs, which
  expire. Its complete source cannot be identified.
- **Windows ffmpeg and ffprobe 9.1**, the gyan.dev "essentials" build. Its
  README names the FFmpeg commit and 38 statically linked libraries with
  `git describe` versions, but not the build scripts, the configuration of
  each library or any patches. Its complete source cannot be identified
  either.

Tarkka needs little of this. libmpv plays the media through its OpenGL
render API; Tarkka disables mpv's Lua scripts and plays local files. The
FFmpeg programs only list subtitle streams (ffprobe) and convert text
subtitles to SRT (ffmpeg; [ADR 0008](0008-subtitle-text-with-ffmpeg.md)).
The two Windows builds also each contain their own static FFmpeg; libmpv
alone is 160 MB unpacked.

Checking the Linux notices also showed wrong entries. The build matched
bundled files to Ubuntu packages by file name only, so `libvulkan.so.1` was
listed as part of the `microsoft-edge-stable` package installed on GitHub's
runner (whose copyright file was copied into the package), and Python's
files as Ubuntu's python3.12 packages, although that Python comes from
actions/setup-python.

## Decision

1. **Linux, Qt and the Python packages keep exact pointers.** The notices
   name every component at its exact version and where its source is; the
   upstream archives keep old versions. No copies are attached to releases.
   A bundled file is attributed to an Ubuntu package only if the package
   installed a file with the same content (done in `packaging/build.py`).
2. **The Windows media libraries are built by the release workflow** from
   pinned source archives, each with a SHA256 checksum in
   `packaging/dependencies.toml`, cross-compiled with mingw-w64 on Linux:
   FFmpeg as shared libraries used by both libmpv and `ffmpeg.exe` /
   `ffprobe.exe`, libmpv, and only the libraries playback needs (dav1d;
   libass with FreeType, FriBidi and HarfBuzz; libplacebo; Little CMS;
   zlib; libiconv). libmpv has the OpenGL output (`gl`, `gl-win32`) that
   the render API needs and WASAPI audio; FFmpeg has its own decoders,
   D3D11VA and DXVA2, and of the devices only `lavfi`, with which the tests
   make their media. No Lua, JavaScript, network protocols, Vulkan or
   Direct3D renderer. The script is `packaging/build_windows_media.py`.
3. **Each release has a source archive for Windows**,
   `tarkka-<version>-windows-sources.tar`: the exact source archives that
   were built and the build script. The Windows notices point to it.

## Consequences

- The complete source of every binary in the Windows package is known and
  attached to the release, independent of what upstream projects keep.
- The Windows package is much smaller, since FFmpeg is included once and
  without the external libraries of the full builds: the first build's
  zip was 59 MB instead of 184 MB for 0.4.1.
- Formats that only an external library decodes, and that are not in the
  list above, no longer play on Windows. Common formats are decoded by
  FFmpeg itself; AV1 needs dav1d, which is included.
- Hardware decoding on Windows is limited to the copy-back modes
  (`d3d11va-copy`, `dxva2-copy`), which FFmpeg provides by itself. mpv's
  `d3d-hwaccel` feature links a filter that needs the helpers of mpv's
  Direct3D 11 renderer, and that renderer needs shaderc and SPIRV-Cross.
  Software decoding is the default ([ADR 0005](0005-software-decoding-by-default.md)).
- libmpv has no Lua, so it has none of the options that load scripts, not
  even `load-scripts`. Tarkka sets only the options a libmpv knows.
- The libraries take about 16 minutes to build on GitHub's Linux runner;
  the result is cached until the pinned sources or the script change.
  Keeping the libraries up to date, security fixes included, is Tarkka's
  job.
- The new Windows build has to be tested by hand again on Windows,
  including the renderer behaviour of [ADR 0021](0021-renderer-options-without-waiting.md).
  The first build was tried on two Windows 11 machines, one of them a
  low-power office PC: four videos including AV1, seeking, zooming,
  screenshots, `--system-info` and `--hwdec auto-safe` worked.
- Until it is in place, the repository stays private. 0.4.2 is the first
  release built this way. The Windows zips of 0.4.0 and 0.4.1 were removed
  from their releases before the repository became public; their release
  notes say why and point to 0.4.2. Their AppImages stay.

Alternatives considered:

- **Keep pointing to the upstream builds.** Common practice, but the
  complete source of those two builds is not available anywhere, so the
  obligation could not be met on request.
- **Attach copies of what can be identified** for the upstream builds. The
  unpinned parts of the libmpv build and the gyan.dev build scripts cannot
  be recovered.
- **MSYS2 packages** for Windows. MSYS2 publishes a source package for
  every binary package, so copying the source would be mechanical. Its
  FFmpeg and mpv pull in well over a hundred DLLs, the package would grow,
  and its rolling versions are hard to pin.
- **FFmpeg-Builds releases for ffmpeg.exe**, whose scripts pin every
  dependency. That covers the FFmpeg programs but not libmpv.
- **Copies of the Ubuntu sources** with every release. Several hundred
  megabytes per release, for sources that Ubuntu keeps anyway.

## Follow-up 2026-12-07: one script and one source archive for both packages

The Linux AppImage's libmpv and FFmpeg are now built from pinned sources
too ([ADR 0031](0031-linux-media-libraries-from-source.md)). The script
became `packaging/build_media.py` (`windows`, `linux` or `sources`), the
pins moved to `[media.*]` in `packaging/dependencies.toml`, and each
release attaches one archive for both packages,
`tarkka-<version>-media-sources.tar`, instead of
`tarkka-<version>-windows-sources.tar`. The Windows build itself is
unchanged.
