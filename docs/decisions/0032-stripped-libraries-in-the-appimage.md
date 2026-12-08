# 0032. Stripped libraries in the AppImage

- Status: accepted
- Date: 2026-12-07

## Context

The release workflow builds the AppImage with the Python from
`actions/setup-python` (3.12.16 at the time), the same 3.12 release the
Windows job bundles. That Python is built with debug information and is
not stripped: its `libpython3.12.so.1.0` is 29.8 MB, and its 47 extension
modules in `python3.12/lib-dynload` are 14.2 MB. PyInstaller bundles them
as they are. Ubuntu's Python has the same code in less: Debian's
packaging strips its libraries, and several of those modules (`_sha2`,
`unicodedata`, `pyexpat`, `_datetime`, `_pickle` and others) are built
into its libpython of 9 MB. With libmpv and FFmpeg built from source
([ADR 0031](0031-linux-media-libraries-from-source.md)), the workflow's
AppImage was 81 MB, and the same build with Ubuntu 24.04's Python 69 MB.

Besides Python, the ICU libraries in PySide6's Qt keep their symbol table
(1.4 MB), without debug information. Every other library in the bundle is
stripped already.

## Decision

**`packaging/build.py` strips every shared library in the Linux bundle
that still has a symbol table**, right after PyInstaller and before the
notices are written, with `strip --strip-unneeded`, as Debian strips its
libraries. The workflow keeps setup-python's Python.

- The files are found by their ELF section headers: those with a
  `.symtab` section. Today these are libpython, its extension modules and
  PySide6's ICU libraries.
- Every other file stays as it was, byte for byte: libmpv, FFmpeg and the
  libraries built for them, which `packaging/build_media.py` strips before
  patchelf sets their RUNPATH `$ORIGIN`, and Ubuntu's libraries, which the
  notices identify by comparing their content with the installed
  packages' files.
- A missing `strip` or a failing one stops the build.

## Consequences

- The workflow's AppImage is 69 MB instead of 81 MB; unpacked, its
  `_internal` folder is 191 MB instead of 225 MB. libpython is 6.9 MB and
  its extension modules 4.6 MB. Built with Ubuntu's Python, the AppImage
  changes only in the ICU libraries.
- A native backtrace of a crash in Python's or ICU's C code (gdb, a core
  dump) names only the exported functions. The Python stacks that
  faulthandler writes to `crash.log` do not use these symbols.
- Both packages keep the same Python release from setup-python, and its
  security releases reach the AppImage the same way as the Windows zip.

Alternatives considered:

- **PyInstaller's `strip=True`** for Linux in `packaging/tarkka.spec`.
  It runs `strip` on every collected binary and only warns when that
  fails, so a build machine without the tool would make a package 12 MB
  larger without notice. It also rewrites the 16 media files that
  patchelf has changed: their RUNPATH survives, but the files change
  (some grow by 2 KB) for no gain.
- **Ubuntu's `python3.12` in the Linux job** instead of setup-python.
  The package would be the same size, but the AppImage would bundle
  Ubuntu's 3.12.3 with the fixes Ubuntu backports, while the Windows zip
  has the newest 3.12 release; the job would also need Ubuntu's
  `libpython3.12t64` for PyInstaller, a virtual environment and its own
  pip cache.
- **`strip --strip-debug`**, which keeps the symbol tables: 1.3 MB more
  for Python, and ICU, which has no debug information, unchanged.
