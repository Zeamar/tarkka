# Development

Running Tarkka from source, testing it, and building and releasing the
packages. Tarkka is written in Python with PySide6 (Qt) and plays media
through libmpv; the [architecture](architecture.md) describes its layers.

## Requirements

These steps are for Linux. The Windows package is built from the same
source by `packaging/build.py` (see [ADR 0018](decisions/0018-release-builds.md)).

- Python 3.11 or newer
- libmpv (Debian/Ubuntu/Mint: `sudo apt install libmpv2`)
- FFmpeg (`sudo apt install ffmpeg`), for reading subtitles inside videos,
  generating sample media and running the tests. Without it, videos still
  play, but only external `.srt` files appear in the transcript.

## Running from source

```bash
git clone https://github.com/Zeamar/tarkka.git
cd tarkka
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/tarkka [video-file]      # or: .venv/bin/python -m tarkka
```

The [user guide](user-guide.md) lists the command-line options.

## Tests and checks

```bash
.venv/bin/python -m pytest          # tests (run offscreen, no window appears)
.venv/bin/ruff check src tests      # lint
.venv/bin/ruff format src tests     # format
.venv/bin/python scripts/make_sample_media.py   # sample videos into samples/
python3 scripts/privacy_check.py --install-hook  # check for secrets/personal data before each push
.venv/bin/python scripts/measure_loop_gap.py     # A–B loop audio dropout (Linux, PipeWire; ADR 0026)
```

The privacy check scans the commits about to be pushed for secrets, e-mail
addresses, home directory paths and any personal patterns listed in an
untracked `.privacy-patterns` file (one regular expression per line).

Sample media is synthetic (FFmpeg test patterns and subtitle text written for
this project) and is not stored in the repository.

## Release builds

Release builds (see [ADR 0018](decisions/0018-release-builds.md)) are made
by GitHub Actions on version tags and on demand. To build the package for the
current platform locally (on Linux, with `libmpv2` and `ffmpeg` installed):

```bash
uv venv --python 3.12 build/venv
uv pip install --python build/venv/bin/python --require-hashes -r packaging/requirements.txt
uv pip install --python build/venv/bin/python --no-deps .
build/venv/bin/python packaging/build.py      # → dist/Tarkka-<version>-x86_64.AppImage
```

The Windows package bundles libmpv and FFmpeg built by the workflow itself
([ADR 0024](decisions/0024-source-code-of-bundled-binaries.md)):
`packaging/build_windows_media.py` cross-compiles them on Ubuntu 24.04 with
mingw-w64 from the source archives pinned in `packaging/dependencies.toml`
(`[windows-media.*]`, each with a SHA256 checksum), and every release
attaches those archives with the script as
`tarkka-<version>-windows-sources.tar`. To update a library, change its
version, URL and checksum there; the job's cache is keyed on those files.
The script needs `mingw-w64`, `nasm`, `make`, `pkgconf` and the meson and
ninja pinned in `packaging/requirements-windows-media.txt`:

```bash
python3 packaging/build_windows_media.py      # → build/windows-media/out
```

A release: set the version in `src/tarkka/__init__.py`, date its section in
`CHANGELOG.md`, commit, and push a tag `v<version>`; the workflow then creates
a draft release with both packages. Right after the release, set the version
to the next minor version with `.dev0` (after 0.4.1: `0.5.0.dev0`) and add an
empty `[Unreleased]` section, so that the source between releases does not
claim to be the last release.

## Documentation

- [User guide](user-guide.md)
- [Requirements and roadmap](requirements.md)
- [Architecture](architecture.md)
- [Bookmark file format](bookmark-format.md)
- [Decision records](decisions/)
- [Changelog](../CHANGELOG.md)
