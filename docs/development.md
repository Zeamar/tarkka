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
python3 scripts/check_upstream.py                # newer releases of the bundled components (ADR 0030)
```

The privacy check scans the commits about to be pushed for secrets, e-mail
addresses, home directory paths and any personal patterns listed in an
untracked `.privacy-patterns` file (one regular expression per line).

Sample media is synthetic (FFmpeg test patterns and subtitle text written for
this project) and is not stored in the repository.

## Release builds

Release builds (see [ADR 0018](decisions/0018-release-builds.md)) are made
by GitHub Actions on version tags and on demand. Both packages bundle libmpv
and FFmpeg built by the workflow itself from the source archives pinned in
`packaging/dependencies.toml` (`[media.*]`, each with a SHA256 checksum and
the platforms that use it): `packaging/build_media.py` cross-compiles them
for Windows with mingw-w64
([ADR 0024](decisions/0024-source-code-of-bundled-binaries.md)) and builds
them natively for Linux against the libraries every Linux desktop has
([ADR 0031](decisions/0031-linux-media-libraries-from-source.md)), both on
Ubuntu 24.04. FFmpeg includes whisper.cpp for speech recognition; both
have small patches of Tarkka's own in `packaging/patches/`
([ADR 0034](decisions/0034-speech-recognition.md)). It also includes
Tesseract with its image library Leptonica, for the `ocr` filter that
recognises the text of image subtitles
([ADR 0038](decisions/0038-text-recognition-of-image-subtitles.md));
Tesseract's Apache licence makes the bundled FFmpeg LGPL version 3
(`--enable-version3`). Every release attaches
those archives, the patches and the script as
`tarkka-<version>-media-sources.tar`. To update a library, change its
version, URL and checksum there; the jobs' caches are keyed on those files
and the patches. A patch that no longer applies stops the build; update it
together with the library.

The script needs the CMake, meson and ninja pinned in
`packaging/requirements-media.txt`, and Ubuntu packages: for Windows
`mingw-w64 nasm make patch pkgconf glslc`, for Linux the list in the
script's docstring (compilers' helpers, `glslc` and `libvulkan1` for ggml's
Vulkan backend, and the headers of the system libraries). The backend goes
into `out/ggml-vulkan/`
([ADR 0037](decisions/0037-speech-recognition-on-the-graphics-card.md)).
To build the AppImage locally:

```bash
uv venv --python 3.12 build/media-venv
uv pip install --python build/media-venv/bin/python --require-hashes -r packaging/requirements-media.txt
PATH="$PWD/build/media-venv/bin:$PATH" python3 packaging/build_media.py linux   # → build/media/linux/out

uv venv --python 3.12 build/venv
uv pip install --python build/venv/bin/python --require-hashes -r packaging/requirements.txt
uv pip install --python build/venv/bin/python --no-deps .
build/venv/bin/python packaging/build.py      # → dist/Tarkka-<version>-x86_64.AppImage
```

`python3 packaging/build_media.py windows` builds the Windows libraries into
`build/media/windows/out`; `packaging/build.py` on Windows takes them from
there.

Running from source uses the system's libmpv and FFmpeg. Speech
recognition needs FFmpeg 8 or newer built with whisper.cpp, and text
recognition of image subtitles an FFmpeg built with Tesseract; Ubuntu
24.04's FFmpeg 6.1 has neither. To run the program with the FFmpeg built for
the AppImage (it finds its libraries next to itself):

```bash
PATH="$PWD/build/media/linux/out:$PATH" .venv/bin/tarkka
```

To run the tests against the libmpv and FFmpeg built for the AppImage, as
the release workflow does:

```bash
TARKKA_TEST_LIBMPV="$PWD/build/media/linux/out/libmpv.so.2" \
TARKKA_TEST_FFMPEG=/usr/bin/ffmpeg \
PATH="$PWD/build/media/linux/out:$PATH" .venv/bin/python -m pytest
```

The test media is made by `TARKKA_TEST_FFMPEG`, which needs libx264; the
built FFmpeg has no encoders from outside FFmpeg. The speech recognition
test also needs `TARKKA_TEST_WHISPER_MODEL` and `TARKKA_TEST_WHISPER_VAD`,
the paths of a Whisper model and the Silero voice model (the release
workflow downloads `ggml-tiny.bin` and `ggml-silero-v6.2.0.bin` at the
revisions pinned in `src/tarkka/core/speech/models.py`). It copies them
into a folder named `Tärkeä`: Windows keeps the models in the user's
profile, whose path can have letters outside ASCII. It synthesises its
speech with `TARKKA_TEST_FFMPEG`'s libflite, which Ubuntu's FFmpeg has;
`TARKKA_TEST_SPEECH_CLIP` names a clip made beforehand instead
(`python3 -m tests.speech_clip OUTPUT`), as in the Windows job, whose
bundled FFmpeg has no libflite.

The text recognition test (`tests/test_ocr_filter.py`) needs an FFmpeg
with the `ocr` filter, which Ubuntu's does not have, and
`TARKKA_TEST_TESSDATA`, a folder with Tesseract's `fin.traineddata` and
`eng.traineddata` from tessdata_fast. Ubuntu's `tesseract-ocr-fin` and
`tesseract-ocr-eng` packages install the same files as the release workflow
downloads, so locally:

```bash
TARKKA_TEST_TESSDATA=/usr/share/tesseract-ocr/5/tessdata \
PATH="$PWD/build/media/linux/out:$PATH" .venv/bin/python -m pytest tests/test_ocr_filter.py
```

It copies the models into a folder named `Tärkeä`, as the speech test does.

A release: set the version in `src/tarkka/__init__.py`, date its section in
`CHANGELOG.md`, commit, and push a tag `v<version>`; the workflow then creates
a draft release with both packages. Its notes are a short guide to the
files (`packaging/build.py --release-notes`) followed by the version's
CHANGELOG section. Right after the release, set the version
to the next minor version with `.dev0` (after 0.4.1: `0.5.0.dev0`) and add an
empty `[Unreleased]` section, so that the source between releases does not
claim to be the last release.

## Keeping the bundled components up to date

The release packages bundle FFmpeg, mpv, Qt and other libraries. A bundled
copy gets no security updates from the user's system, so Tarkka has to
release new packages with fixed versions
([ADR 0030](decisions/0030-notice-of-upstream-updates.md)). Three things
announce updates by e-mail, provided GitHub's notification settings send
e-mail (Settings → Notifications; on by default):

- **The Upstream updates issue.** On the 2nd of each month,
  `.github/workflows/upstream-updates.yml` runs `scripts/check_upstream.py`,
  which compares the pins in `packaging/dependencies.toml` with the
  upstream releases. Newer releases are listed in an issue titled "Newer
  upstream releases of bundled components", point releases first. The
  workflow comments on the issue when it finds something new and closes it
  when every pin is current. A new issue is assigned to the repository's
  owner and gets such a comment at once: the e-mail about the assignment
  names only the issue, the comment's e-mail lists the releases. To run it
  now: Actions → Upstream updates →
  Run workflow, or `gh workflow run upstream-updates.yml`. Locally,
  `python3 scripts/check_upstream.py` prints the same report without
  touching the issue.
- **Dependabot pull requests**, on the 1st of each month: one for the
  Python packages in `packaging/` (PySide6, python-mpv, snowballstemmer,
  PyInstaller, and CMake, meson and ninja for the media libraries), one for
  the workflows' actions, and every three months one for ruff. A security
  update comes as soon as GitHub knows of the vulnerability.
- **Dependabot alerts**, when a pinned Python package or action has a
  known vulnerability.

When the issue lists a component:

1. Start with the point releases; they usually fix security issues. The
   issue links each release's notes (for FFmpeg, its security page).
2. In `packaging/dependencies.toml` change the entry's `version`, `url`,
   `mirrors` (if it has any) and `sha256` together. The checksum is on the
   release page for GitHub releases; otherwise download the archive and run
   `sha256sum` on it. A
   new libplacebo also needs its submodules (glad, fast_float,
   Vulkan-Headers, Jinja, MarkupSafe) at the commits it names:

   ```bash
   gh api "repos/haasn/libplacebo/contents/3rdparty?ref=v<version>" --jq '.[] | "\(.name) \(.sha)"'
   ```

3. Add a line to `CHANGELOG.md`, for example "FFmpeg 9.1.1, with its
   security fixes". The issue's Package column says which packages bundle
   the component.
4. Open a pull request. The Release builds workflow builds the media
   libraries of both packages from the new sources (the Windows build
   takes about 16 minutes), checks the checksums and runs the tests on
   both packages. A new major or minor version of FFmpeg or mpv can change
   behaviour; try the AppImage and the Windows zip from the workflow's
   artifacts by hand before releasing.
5. Merge, and release a new version (see Release builds above).

The next monthly run closes the issue; run the workflow by hand to close it
at once. To skip an update, close the issue: it stays closed until a newer
release appears. A component listed under "Could not check" month after
month has probably moved or renamed its tags; fix its `upstream` settings
(described in `scripts/check_upstream.py`). A new entry in
`dependencies.toml` needs them too, or the tests fail.

When a Dependabot pull request arrives, the Tests workflow runs on it, and
for `packaging/` also Release builds. If they pass, merge it locally like
any pull request (`git fetch origin`, then
`git merge --no-ff origin/dependabot/<branch>`, the privacy check, push).
Do not squash it: Dependabot's commits are already on GitHub, so the
privacy check skips them, but a squashed commit would carry Dependabot's
sign-off address into a new commit, which the check rejects. An update of
the packages in `packaging/` reaches users only with a new release. For a
ruff update, install the same ruff locally
(`uv pip install --python .venv/bin/python ruff==<version>`), run
`ruff format src tests` and commit any changes to the pull request's
branch. If a pull request cannot be built, comment `@dependabot recreate`
on it, or close it and update the pin by hand.

Keeping the automation running when nothing else happens:

- GitHub disables a scheduled workflow in a public repository after 60
  days without activity in the repository. A merged Dependabot pull
  request counts as activity. If the Actions tab shows Upstream updates as
  disabled, open it and choose "Enable workflow" (or run
  `gh workflow enable upstream-updates.yml`), then run it by hand.
- Dependabot pauses, security updates included, when its pull requests
  have been left untouched for 90 days, and shows a banner on them.
  Merging or closing one resumes it. Alerts continue meanwhile.
- A failed scheduled run is e-mailed to whoever last changed the
  workflow's schedule.

## Documentation

- [User guide](user-guide.md)
- [Requirements and roadmap](requirements.md)
- [Architecture](architecture.md)
- [Bookmark file format](bookmark-format.md)
- [Decision records](decisions/)
- [Changelog](../CHANGELOG.md)
