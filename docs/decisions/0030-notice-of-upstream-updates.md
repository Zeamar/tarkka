# 0030. Notice of upstream updates to the bundled components

- Status: accepted
- Date: 2026-12-07

## Context

A library installed by a Linux distribution gets the distribution's
security updates. A copy bundled in an application does not: it stays at
the version it was built from until the application releases a new
package. Since 0.4.2 the Windows package contains libmpv, FFmpeg and their
libraries built from source archives pinned in
`packaging/dependencies.toml` ([ADR 0024](0024-source-code-of-bundled-binaries.md)).
Several of them read untrusted input: FFmpeg and dav1d decode the media
files, libass, FreeType, FriBidi and HarfBuzz render their subtitles and
fonts. Their point releases (FFmpeg 9.1 → 9.1.1) are where security fixes
usually arrive; FFmpeg lists them on its security page. The Linux AppImage
takes libmpv and FFmpeg from Ubuntu 24.04 when it is built, so it gets
Ubuntu's fixes only with a new release. If it is built from pinned sources
too, it is in the same position as the Windows package. The Python
packages that every package bundles (PySide6 with Qt, python-mpv,
PyInstaller) are pinned with hashes in `packaging/requirements.txt`, and
the workflows' actions are pinned to commits.

The project may go months without development, and the maintainer does
not follow security news. Updates therefore have to announce themselves
through what GitHub sends by e-mail: issues, pull requests and alerts.
Until now Dependabot was off and nothing watched the native components.

## Decision

1. **Dependabot** (`.github/dependabot.yml`) opens monthly pull requests
   for the pinned Python packages and the actions, grouped, so that a
   month brings one or two: one for `packaging/`, one for the actions.
   ruff, which is not bundled, comes quarterly. Dependabot alerts and
   security updates are switched on in the repository's settings; a
   security update comes as soon as GitHub knows of the vulnerability.
   The requirement files are compiled with `uv pip compile --universal
   --generate-hashes`. Dependabot's `uv` ecosystem compiles them again
   with the same options and keeps their header; its `pip` ecosystem
   would run pip-tools, which drops the platform markers. Version updates
   wait seven days after a release (`cooldown`), so that a compromised
   release has time to be found before it reaches the packages; security
   updates do not wait.
2. **A monthly workflow** (`.github/workflows/upstream-updates.yml`) runs
   `scripts/check_upstream.py`. Each entry in `dependencies.toml` names
   where its releases are found: the tags of the upstream repository or
   its official GitHub mirror, or for GNU libiconv the download page. The
   script compares the newest releases with the pins and lists the newer
   ones in one GitHub issue, point releases first, with links to their
   release notes. It opens the issue, assigned to the repository's owner,
   and comments on it only when something new appears; it closes the
   issue when every pin is current. An issue closed by hand stays closed
   until a newer release appears. The workflow has only its
   `GITHUB_TOKEN`, with `contents: read` and `issues: write`.
3. **Every entry needs upstream settings**: the tests fail for an entry
   without them, so that a component added later is not silently
   unwatched. libplacebo's submodules follow libplacebo and are listed
   with it.

## Consequences

- The maintainer is e-mailed when a bundled component has a newer
  release, when a pinned Python package or action has a new version, and
  when one has a known vulnerability, as long as GitHub's notification
  settings send e-mail (they do by default). A failed scheduled run is
  e-mailed to whoever last changed the workflow's schedule.
- Acting on a notice means a new release: change the pin and its
  checksum, let the Release builds workflow build and test both packages,
  and release (`docs/development.md`, "Keeping the bundled components up
  to date").
- In a public repository GitHub disables a scheduled workflow after 60
  days without activity in the repository. Commits to `main`, such as a
  merged Dependabot pull request, keep it active; whether Dependabot's own
  branches count is not documented. A disabled workflow is enabled again
  in the Actions tab or with `gh workflow enable upstream-updates.yml`.
  Dependabot itself pauses when its pull requests have been left
  untouched for 90 days, security updates included, and resumes when one
  is merged or closed; alerts continue meanwhile.
- The check reads tags, not the archives: a release can be tagged before
  its archive is on the download page. A project that moves its
  repository or changes its tag names shows up under "Could not check"
  until its settings are updated.
- Not covered: the Ubuntu packages in the Linux AppImage (libmpv, FFmpeg
  and about 160 others) are not pinned in `dependencies.toml`, so nothing
  announces their security fixes; a new release picks them up. The same
  holds for the Python interpreter, the newest 3.12 release when the
  package is built. Qt's security fixes reach the alerts only if the
  advisory names the PySide6 package.
- A security release can wait up to a month for the next check. The
  schedule is one line to change if that turns out too slow.

Alternatives considered:

- **Renovate**, whose custom managers can bump any version string. It
  needs a GitHub App with write access to the repository, and it would
  leave the archive checksums to be updated by hand anyway.
- **Watching releases on GitHub** (Watch → Custom → Releases). It
  notifies about every release of every project without comparing it
  with the pins, and FFmpeg, dav1d, FreeType and libplacebo publish only
  tags on their GitHub mirrors, no releases.
- **Vulnerability databases** (OSV, CVE feeds) for the C libraries. Their
  version data for libraries built from release archives is incomplete,
  and the action to take is the same: update to the point release.
- **Keeping the scheduled workflow alive** with a commit or an API call
  from the workflow itself. A commit adds noise to the history; the API
  call needs `actions: write` and relies on undocumented behaviour.

## Follow-up 2026-12-07: a comment on the new issue

The first run opened the issue and assigned it to the owner. The owner was
e-mailed only "Assigned #13 to @…", without the list; there was no e-mail
about the new issue itself, presumably because the owner does not watch
all activity in the repository. The assignment subscribes the owner to
the issue, so comments arrive with their text. A new issue therefore gets
a comment at once that lists what is new, as later comments do.

## Follow-up 2026-12-18: ruff's requirement files out of `.github/`

On 2026-12-18 the ruff entry had an update to offer (0.17.6 to
0.17.7), checked at once because a change to `dependabot.yml` had just
reached `main`. Dependabot compiled the update, but GitHub refused to open
the pull request: "The request contains invalid or unauthorized changes",
shown in the run as `dependency_file_not_supported`. The `packaging/`
entry had opened its pull request without trouble (pull request #21).
GitHub documents no limit, but the same refusal is reported for other
ecosystems whose files lie in `.github/`
([dependabot-core#15721](https://github.com/dependabot/dependabot-core/issues/15721),
[dependabot-core#17252](https://github.com/dependabot/dependabot-core/issues/17252)),
presumably because only the actions ecosystem may change files there.

`requirements-lint.in` and `requirements-lint.txt` therefore moved to
`ci/`, and the entry's `directory` with them. Not to the repository's root:
Dependabot would then also update the ranges in `pyproject.toml`. ruff
itself was not updated by hand. The pull request Dependabot opens for
0.17.7 from `ci/` shows that the move works; until it arrives, the cause
above is a likely explanation, not a confirmed one.
