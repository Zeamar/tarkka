# 0018. Release builds: PyInstaller, a Windows zip and a Linux AppImage

- Status: accepted
- Date: 2026-11-30

## Context

Tarkka needs packages that run without a Python installation: a portable
zip for Windows and an AppImage for Linux (see the Packaging section of the
[requirements](../requirements.md)). The packaging pipeline is built before
phase 5, while the repository is private, so that the effect of heavy
dependencies such as Whisper on package size and Windows support shows
early. The first builds were test builds; releases keep 0.x versions
until 1.0 (see Versioning and the follow-up of 2026-12-02).

Python bundlers do not cross-compile, so each platform is built on its own
GitHub Actions runner. On private repositories Windows minutes count
double and artifact storage is limited (500 MB on the free plan).

Tarkka itself needs libmpv, and `ffmpeg`/`ffprobe` for subtitle text
([ADR 0008](0008-subtitle-text-with-ffmpeg.md)).

## Decision

**Bundler: PyInstaller, one folder.** PyInstaller has mature PySide6
support, builds in minutes and makes it easy to add native libraries and
programs. Nuitka would start a little faster but takes 10–30 minutes per
build and needs a C compiler on the Windows runner; Briefcase aims at
installers rather than a portable zip and an AppImage. The output is one
folder (`tarkka` or `tarkka.exe` next to `_internal/`), not one file: a
one-file build unpacks some 300 MB on every start, which is slow and
attracts antivirus alarms, and the AppImage is a single file anyway.
Separate Qt libraries also keep LGPL relinking simple.

**Windows: everything bundled, downloads pinned.** libmpv comes from the
mpv project's own Windows build (`libmpv-v0.42.0-x86_64-w64-mingw32-gpl.zip`
from the mpv 0.42.0 release; mpv publishes libmpv builds since 0.42).
`ffmpeg.exe` and `ffprobe.exe` come from the gyan.dev "essentials" build
9.1, linked from ffmpeg.org, whose versioned releases stay available on
GitHub (GyanD/codexffmpeg); BtbN's builds were the alternative, but their
dated builds are removed after a while, which makes them poor to pin. Both
are GPL builds, matching Tarkka's licence. Every download is listed in
`packaging/dependencies.toml` with its version and SHA256 checksum; the
build refuses a file whose checksum differs. The static FFmpeg programs are
large (about 110 MB each, 78 MB of the zip together); a minimal FFmpeg build
with only demuxers and the subtitle codecs could bring that down to a few
megabytes if size becomes a problem.

**Linux: libmpv and FFmpeg bundled too.** The AppImage contains the system
libmpv, `ffmpeg` and `ffprobe` of the build machine (Ubuntu 24.04) with the
libraries they need, so it runs without installing anything and with the
same mpv (0.37) and FFmpeg (6.1) that development and the tests use. Using
the system's libmpv instead would make the AppImage about 60 MB instead of
140 MB and give distribution security updates, but users would have to
install libmpv and FFmpeg first, and the libraries bundled for Qt (GLib,
FreeType, …) would shadow the system's ones that a system libmpv expects.
Libraries that must match the rest of the system are left out, following
the AppImage project's exclude list: glibc, the OpenGL and graphics driver
libraries, libstdc++, X11/xcb basics, Wayland client, ALSA, JACK,
PipeWire, fontconfig, FreeType, HarfBuzz and a few more (see
`packaging/tarkka.spec`). Building on Ubuntu 24.04 means the AppImage needs
glibc 2.39 or newer: Ubuntu 24.04, Linux Mint 22, Debian 13, Fedora 40 or
later. PySide6 6.12 needs glibc 2.34 in any case; building on an older base
(Debian 12) can widen the reach later. Bundled libraries are updated by
rebuilding.

**Frozen-build behaviour in the code** (`tarkka.core.bundle`):

- `FfmpegTools.find()` looks next to the executable and in `_internal`
  before `PATH`; both programs must come from the same place.
- python-mpv finds libmpv with `ctypes.util.find_library`, which does not
  find a bundled copy reliably (on Linux it needs `ldconfig` or a compiler,
  on Windows another copy on `PATH` could come first). While python-mpv is
  imported, `find_library` therefore answers with the bundled file
  (`tarkka.backends.mpv.library`).
- On Linux PyInstaller's launcher sets `LD_LIBRARY_PATH` to the bundle and
  restarts itself; the loader reads the variable only at start-up. Tarkka
  puts the user's value back (from `LD_LIBRARY_PATH_ORIG`) right away, so
  programs it starts (a file manager, a system FFmpeg) get the user's
  environment, and starts bundled programs with the bundle's library
  folder on their path explicitly.
- On Windows `select()` cannot read pipes, so FFmpeg's output is read by
  one thread per pipe there, and FFmpeg is started without a console
  window. `tarkka.exe` is a windowed program: without a terminal, logging
  goes only to the log file, and `--help`, `--version` and
  `--system-info` attach to the terminal they were started from.
- `tarkka --system-info` prints the versions, where libmpv, the FFmpeg
  libraries and programs were loaded from and where Tarkka keeps its
  files, and exits with status 1 if libmpv or FFmpeg is missing. Every
  build runs it as a check that the bundle uses its own copies.

**Versioning.** The version lives only in `src/tarkka/__init__.py`. A release
is a commit that sets the version and dates its CHANGELOG section, and a tag
`vX.Y.Z` on it; the build fails if the tag and the version differ. Before
1.0, the minor version follows the phase (0.4.0 after phases 1–4, 0.5.x for
phase 5 items). Releases with 0.x versions may be public; 1.0.0 comes once
the main phase 5 features are in and the program has proved stable in use
(follow-up 2026-12-02).

**Workflow** (`.github/workflows/release-builds.yml`). A version tag builds
both packages and creates a draft release with them and their SHA256
checksums; publishing it stays a manual step. Release files do not count
against the artifact storage quota. Manual runs, and pull requests that
change the packaging, keep the packages as workflow artifacts for 7 days.
Both jobs run tests first: Linux the whole suite under Xvfb, Windows the
unit tests and the FFmpeg and bundling tests (rendering needs a GPU), to
save double-counted minutes. Downloads and pip packages are cached; build
dependencies are pinned with hashes in `packaging/requirements.txt`, and
actions are pinned to commit SHAs.

**Licences.** Each package has a `LICENSES` folder (GPL-2.0, GPL-3.0,
LGPL-2.1, LGPL-3.0, the mpv copyright notice, FFmpeg's licence and library
list, Python's licence, python-mpv's and PyInstaller's licences, and on
Linux the Debian copyright file of every bundled package) and a
`THIRD-PARTY-NOTICES.txt` that names each component, its version, licence
and where its corresponding source code is.

## Consequences

- The Windows zip is about 190 MB, the AppImage about 140 MB. libmpv's
  Windows build alone is 160 MB unpacked.
- Bundled FFmpeg and libraries do not receive security updates between
  releases; updating means changing `packaging/dependencies.toml` (Windows)
  or rebuilding (Linux).
- The Windows build is tested by hand on a Windows machine; CI checks that
  it starts, loads its libmpv and runs its FFmpeg, but not that it draws.
- Open before the repository and its releases become public: the source of
  the GPL binaries is referenced at their upstream locations (GPLv3 section
  6(d) allows that, but the distributor stays responsible for it remaining
  available). Before then, decide whether to mirror the corresponding source
  next to each release.
  Code signing for Windows (SmartScreen warnings) is also open.

## Follow-up 2026-12-01: Windows crashes in the first test build

The first Windows test build crashed after a few seeks, transcript clicks
or file drops, on two different machines; brightness changes stuttered and
zooming made the audio drop out. The Linux build had none of this.

The crash log explained it. mpv's Windows build runs its built-in Lua
scripts on LuaJIT, which reports every script error as a Windows exception
and catches it again. `faulthandler`'s Windows handler sees such exceptions
before they are caught, logs them as fatal and dumps the stacks of all
threads, while those threads keep running. There were over a hundred such
dumps in one afternoon, each one stalling the thread that raised it (hence
the stutter and audio underruns), and every one of the 13 crashes happened
inside a dump, while it was reading another thread's stack. Ubuntu's mpv
uses plain Lua, which raises no Windows exceptions.

Two changes, both keeping the decision above:

- mpv's built-in scripts are not loaded (`osc`, `ytdl`, stats, console,
  auto profiles and the newer select, positioning, commands and context
  menu scripts), nor user scripts. Tarkka draws its own interface and uses
  none of them. The option names vary between mpv versions, so they are
  first tried on a throwaway handle and unknown ones skipped.
- On Windows `faulthandler` is no longer enabled. An unhandled-exception
  filter writes the tracebacks of all threads to `crash.log` only when an
  exception is about to end the program. The Windows CI job tests both: a
  handled exception leaves the crash log empty, a real crash in a native
  thread is written to it.

Also: `--system-info` writes in the console's code page on Windows, so
folder names with ä and ö show correctly in PowerShell.

Retested on two Windows 11 machines with the fix: no more crashes; picture
adjustments and zoom are smoother than before but still less smooth than on
Linux, with occasional audio underruns while a slider moves. That is
followed up separately (property changes from the render thread) and
fixed by [ADR 0021](0021-renderer-options-without-waiting.md).

## Follow-up 2026-12-02: tests on every pull request

The release workflow runs on pull requests only when they change the
packaging, so a pull request that changed only the interface or the core
got no checks at all, and a regression would have shown only at the next
packaging change. `.github/workflows/tests.yml` runs the whole suite on
Linux under Xvfb, set up like the Linux build job, for every pull request
into `main`, every push to `main` and on demand, and checks the code with
ruff. Ruff is pinned with hashes in `ci/requirements-lint.txt` (in
`.github/` until 2026-12-18; ADR 0030) to the version used locally,
because its formatting changes between versions. The
workflow has no Windows job: Windows minutes count double, and the code
that differs on Windows (FFmpeg processes, bundled files, loading libmpv)
is what the packaging paths of the release workflow cover, so its Windows
job still runs when that code changes. Pull requests that change the
packaging run the Linux tests in both workflows. Such pull requests are
rare, and this way the release workflow stays self-contained: its Linux job
tests the environment it packages, on pull requests as on tags.

## Follow-up 2026-12-02: 0.x versions may be public

The plan above kept 0.x versions for private test builds and made 1.0.0
the first public release. Phases 1–4 are now complete, and the 0.4.0 build
has been used on Linux and on two Windows 11 machines without problems.
Phase 5 (speech recognition, OCR) brings heavy third-party dependencies
that may take several rounds to work on both platforms. Holding back a
working program until then, or calling it 1.0 before the planned phase 5
is in, would both misrepresent it.

So 0.4.0 is the first release, and it may be public. The minor version
keeps following the phases, and 1.0.0 comes when the main phase 5 features
are in and the program has proved stable in use, however many 0.x versions
that takes. A version below 1 also tells users that the program is still
developing. Making the repository public is a separate step with its own
open items (PK.5 in the requirements).

## Follow-up 2026-12-04: development versions, drafts without pre-release

After 0.4.0 the version stayed at 0.4.0 until the next release, so a
program run from the source showed 0.4.0 in About even with later fixes
in it, and an on-demand build would have been named like the release.

Between releases the version is now the next minor version with `.dev0`
(PEP 440), set in the commit right after a release tag: `0.5.0.dev0` after
0.4.1. Python's version ordering puts `0.5.0.dev0` after 0.4.1 and before
0.5.0, and the `.dev0` shows in About, `--version`, the log and package
names. A fix release in between (0.4.2) sets its own number in its release
commit and is followed by `.dev0` of the next minor version again. The
number is not derived from Git (setuptools-scm, hatch-vcs): that would add
a build dependency and fail for source archives without `.git`, and one
edit per release is enough at this pace.

The workflow also stops marking its drafts as pre-releases. That mark was
meant for the private test builds; since 0.x releases may be public, every
release so far had to be switched to "Latest" by hand when it was
published. A draft is still reviewed before it is published, and a test
build can still be marked as a pre-release then.

## Follow-up 2026-12-22: downloads tried again and at mirrors

The first build of 0.10.0 failed because download.savannah.gnu.org answered
every file with HTTP 504 for hours while its pages still answered, so
FreeType's source archive could not be fetched. Neither the Windows media
job nor the media sources job found its cache, so both had to download
the archives, and the build scripts tried each download once: both jobs
stopped. The release was rebuilt after FreeType's `url` was moved to
Savannah's other download host by hand.

Both build scripts now download through `packaging/fetch.py`. Each address
is tried three times, after pauses of 10 and 30 seconds, which covers the
short failures of any host, GitHub included. An entry in
`packaging/dependencies.toml` can name `mirrors`, other addresses of the
same file, tried in order once its `url` has failed; a missing file (an
HTTP 4xx answer) or a file with another checksum goes to the next address
at once. Only the SHA256 checksum decides whether a file is used, so a
mirror needs no more trust than the original host.

Mirrors are named for the archives that are not on GitHub, where the
project or its host runs one: GNU's `ftpmirror.gnu.org` for libiconv,
VideoLAN's mirror network for dav1d, Savannah's other host and SourceForge
for FreeType, and kernel.org's copy of sourceware.org for bzip2. Each was
checked to serve the pinned checksum. FFmpeg's release archives have no
mirror of the same file and rely on the tries alone. A test checks that
every mirror names the same file and version as its `url`, so that an
update cannot leave a mirror at the old version unnoticed.

`fetch.py` goes into the media sources archive with `build_media.py`, as
part of the script that built the libraries, and into the keys of the
media caches beside it.
