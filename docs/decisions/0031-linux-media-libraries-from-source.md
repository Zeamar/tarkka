# 0031. Linux media libraries built from pinned sources

- Status: accepted
- Date: 2026-12-07

## Context

Since [ADR 0018](0018-release-builds.md) the AppImage bundles Ubuntu
24.04's `libmpv2` and `ffmpeg` with every library they load, except the
ones every Linux desktop has (`LINUX_SYSTEM_LIBRARIES` in
`packaging/tarkka.spec`). Ubuntu builds them for every use FFmpeg and mpv
have: they pull in 202 libraries, about 242 MB unpacked, and the 0.4.3
AppImage is 151 MB. Most of it is never used by Tarkka: encoders (x265
16 MB, SVT-AV1 7 MB, aom, rav1e, vpx, x264), codec2 (17 MB), the flite
speech voices (19 MB), LAPACK and gfortran, librsvg, SDL2, slang,
Berkeley DB, and a second ICU (Ubuntu's 74, 31 MB) next to the ICU 73 of
PySide6's Qt.

The Windows zip shrank from 184 MB to 55 MB when its libmpv and FFmpeg
were built from pinned sources with only what Tarkka needs
([ADR 0024](0024-source-code-of-bundled-binaries.md)). Tarkka uses
libmpv's OpenGL render API, mpv's audio filters (the equalizer and the
clean-up filters, ADR 0025 and 0027), and the FFmpeg programs to list
streams, convert text subtitles to SRT, and measure loudness for the
waveform (`astats`, `aresample`, `asetnsamples`, `asettb`, `ametadata`;
ADR 0029).

## Decision

**The AppImage's libmpv and FFmpeg are built by the release workflow from
the pinned sources the Windows build uses**, with the same versions (mpv
0.42.0, FFmpeg 9.1, libplacebo, libass, dav1d, Little CMS), natively on
Ubuntu 24.04, so the glibc 2.39 baseline stays. One script builds both
platforms: `packaging/build_media.py windows|linux`, with the sources in
`[media.*]` of `packaging/dependencies.toml` and a `platforms` field on
each, which the report of upstream releases (ADR 0030) also shows as the
package.

- **Against the system's libraries.** Libraries that are already left to
  the system (FreeType, FriBidi, HarfBuzz, Fontconfig, zlib, ALSA,
  PipeWire, libdrm, libstdc++) are used through Ubuntu's development
  packages and not built; nothing changes for users there.
- **FFmpeg** has its own decoders, demuxers and filters (as on Windows),
  dav1d, and no encoders from outside FFmpeg. The only device is `lavfi`.
  Hardware decoding: VA-API (with libdrm) and NVDEC; NVIDIA's driver is
  loaded at run time, so only nv-codec-headers 12.1 are built in, which
  need driver 530.41 or newer (newer headers would need 570).
- **libmpv** has the OpenGL render API (`gl`, `plain-gl`), PipeWire,
  PulseAudio and ALSA output, Little CMS, and the hardware decoding
  Linux users have: `vaapi-copy` through a DRM render node (mpv's
  `drm` and `vaapi-drm` features), and NVDEC with CUDA–OpenGL interop
  (`nvdec`, `nvdec-copy`). Tarkka's render context gives mpv no X11 or
  Wayland display, so VA-API without copying back would not work anyway.
  No Lua, JavaScript, network protocols, Vulkan, DVD/Blu-ray, archives or
  libuchardet, as on Windows.
- **libva is built from source** (2.24.1) and bundled. Ubuntu's libva
  looks for VA-API drivers only where Debian keeps them; the bundled one
  searches the folders of Debian/Ubuntu, Fedora/openSUSE, Arch, Gentoo and
  NixOS (`LIBVA_DRIVERS_PATH` still overrides it). A libva loads drivers
  built for its own VA-API version or older, so a newer libva also loads
  more drivers. libva is not left to the system: libavutil links it, and
  FFmpeg would not start without it.
- **Every built file finds the others next to it** (RUNPATH `$ORIGIN`, set
  with patchelf), so PyInstaller and the tests pick the built copies over
  any installed ones with the same name.
- PulseAudio's client library and libdisplay-info stay Ubuntu's and are
  bundled; the notices still list the Ubuntu packages the remaining
  libraries come from.
- **One source archive for both packages**, `tarkka-<version>-media-sources.tar`,
  made by its own job: the archives of both platforms, the script, the
  dependency list and the requirements.
- **The release workflow tests what it packages.** The Linux job runs the
  whole suite against the built libmpv and FFmpeg (`TARKKA_TEST_LIBMPV`,
  `PATH`); `tests.yml` keeps testing Ubuntu's, which running from source
  uses. Test media is still made by Ubuntu's FFmpeg (`TARKKA_TEST_FFMPEG`),
  since the tests need H.264 from libx264.

## Consequences

- The AppImage built by the release workflow is 69 MB instead of 151 MB
  (0.4.3); unpacked, its `_internal` folder is 191 MB instead of 402 MB.
  libmpv, FFmpeg and the libraries built for them are 37 MB. Most of what
  remains is Qt (100 MB unpacked), Python, and GTK 3 with its libraries,
  which Qt's GTK platform theme plugin loads; PulseAudio's client library
  brings libsndfile with a few small codec libraries. The workflow's
  Python (actions/setup-python) is not stripped, which made the first
  build 81 MB; since [ADR 0032](0032-stripped-libraries-in-the-appimage.md)
  `packaging/build.py` strips it.
- Linux gets the same mpv 0.42 and FFmpeg 9.1 as Windows, while running
  from source keeps the system's (0.37 and 6.1 on the development
  machine). Behaviour that depends on the libmpv version, such as the
  scalers with software OpenGL ([ADR 0019](0019-bilinear-scaling-with-software-opengl.md)),
  differs between the two; both are tested.
- Ubuntu's security updates no longer reach the bundled libmpv and FFmpeg
  at each build; they come from raising the pins in
  `packaging/dependencies.toml` by hand, as for Windows. Fewer libraries
  are bundled, so there is less to update.
- The Linux build takes about four minutes on the 32-thread development
  machine and five on GitHub's runner (under seven with installing the
  tools); it is cached until the pinned sources or the script change, like
  the Windows one.
- With libmpv 0.42 a new scaler takes a few hundred milliseconds to apply
  through the asynchronous setter (ADR 0021), against about 10 ms with
  0.37, so a change of the scaling mode shows slightly later; playback
  does not stall. This was already so on Windows.
- Formats that FFmpeg decodes only through an external library, such as
  teletext subtitles (libzvbi), codec2, tracker music (libopenmpt) or SVG
  images, no longer play on Linux, as on Windows. Common formats use
  FFmpeg's own decoders; AV1 uses dav1d. DVD and Blu-ray folders and
  images, and media inside archives, no longer open (archives open again
  since [ADR 0033](0033-media-inside-archives.md)).
- VA-API stops working when a distribution's drivers are built for a
  newer VA-API than the bundled libva knows, until the pin is raised;
  software decoding is the default ([ADR 0005](0005-software-decoding-by-default.md)).

Alternatives considered:

- **Keep Ubuntu's packages and leave out what is unused.** The libraries
  are linked to each other (libavcodec links x265, codec2 and the rest),
  so they cannot be left out without the loader failing.
- **Leave libva to the system.** Its drivers would always match it, but a
  system without libva could not start FFmpeg or libmpv at all.
- **Build FreeType, HarfBuzz and the other system libraries too.** They
  are left to the system on purpose (graphics, fonts and sound must match
  the rest of the desktop; ADR 0018), so building them would change
  nothing in the package.
