# 0033. Media inside archives

- Status: accepted
- Date: 2026-12-08

## Context

mpv plays media inside ZIP, RAR, 7z and ISO files through libarchive: an
archive opens as a playlist of the media files in it, and an archive named
like a video plays as that video. mpv tries its archive reader on every
file except Matroska before FFmpeg's demuxers, so libarchive reads the
start of each file to see whether it is an archive.

Both packages used to have this. Until 0.4.1 the Windows package bundled
the libmpv published by mpv, and until 0.4.3 the AppImage bundled Ubuntu's,
both with libarchive. When the packages' libmpv came to be built from
pinned sources with only what Tarkka uses ([ADR 0024](0024-source-code-of-bundled-binaries.md)
for Windows in 0.4.2, [ADR 0031](0031-linux-media-libraries-from-source.md)
for Linux), libarchive was left out. For Windows this went unnoticed; for
Linux ADR 0031 lists it among the consequences. Nothing about Tarkka needed
it gone, and users lost something that worked: a ZIP file named like a
video that played with 0.4.3 would not open at all with the next release.

mpv asks libarchive for the RAR, RAR5, 7-Zip, ISO 9660 and ZIP formats and
for the gzip, bzip2 and xz filters. A libarchive built without a filter's
library runs an external program for it instead (`gzip -d`, `bzip2 -d`,
`xz -d -qq`), looked up on the search path. On Windows that search
includes the current folder, so a program of that name next to a file
could run when a file starting with the filter's signature is opened.

## Decision

**The release packages bundle libarchive again, built from pinned sources
for both platforms, with the libraries of every filter mpv uses linked
in.**

- libarchive 3.8.11 is built by `packaging/build_media.py` as a shared
  library next to libmpv, and mpv's `libarchive` feature is on.
- liblzma (XZ Utils 5.8.5) and libbz2 (bzip2 1.0.8) are built as static
  libraries and linked into libarchive. zlib is the bundled one on Windows
  and the system's on Linux, as for FFmpeg and mpv. No filter mpv uses
  falls back to an external program; the build checks the built library
  for those commands and stops if one is there.
- Everything else is off: the command-line tools, ACLs and extended
  attributes, encryption, zstd, lz4, XML (xar) and regular expressions.
- All three are entries in `packaging/dependencies.toml` with upstream
  notices ([ADR 0030](0030-notice-of-upstream-updates.md)). libarchive has
  frequent point releases, most of them fixes for malformed archives;
  they are worth taking promptly, since every opened file passes through
  it.
- `test_media_inside_a_zip_archive_plays` opens a ZIP file named like a
  video, stored and deflated. It runs with Ubuntu's libmpv in the Tests
  workflow, against the built libmpv in the AppImage job, and with the
  bundled one in the Windows job.

## Consequences

- Media inside ZIP, RAR (also split into volumes), 7z and ISO files plays
  on both platforms: on Linux as in 0.4.3, on Windows for the first time
  since 0.4.1. Encrypted archives do not open.
- The packages grow by about a megabyte (libarchive with liblzma and libbz2
  is 1.0 MB on Linux).
- More code reads untrusted input: libarchive looks at the start of every
  file mpv opens, as it did in 0.4.3 on Linux.
- FFmpeg cannot read inside archives, so what Tarkka reads with FFmpeg is
  missing for media inside an archive: the embedded subtitle tracks in the
  transcript and search, and the waveform. The picture, the sound and
  everything mpv does work. The user guide says to extract such files.
- The media build takes about half a minute longer.
