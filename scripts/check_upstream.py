#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Report newer upstream releases of the components that the release packages bundle.

Both packages bundle libmpv and FFmpeg built from source archives pinned
in packaging/dependencies.toml (ADR 0024, ADR 0031), and the Linux build
pins its AppImage tools there. Nothing updates these pins by itself, so this script,
run monthly by .github/workflows/upstream-updates.yml, looks for newer
releases and reports them in a GitHub issue (ADR 0030).

Each entry in dependencies.toml says where its releases are found:

    upstream.github = "owner/repo"            # the tags of a GitHub repository
    upstream.git = "https://host/repo.git"    # or of any Git repository
    upstream.tag = "v{version}"               # a release's tag (default "{version}")
    upstream.listing = "https://host/dir/"    # or a download page listing the archives
    upstream.file = "name-{version}.tar.gz"   # an archive's name on that page
    upstream.notes = "https://..."            # release notes; {version} and {tag} are
                                              # filled in (default: the GitHub release)
    upstream.follows = "libplacebo"           # pinned to what that entry needs; not checked

A version is numbers separated by dots; in tags, dashes and underscores also
separate them (FreeType's VER-2-15-0). Tags with anything else, such as
release candidates (v0.42.0-rc1) and development markers (n9.2-dev), are not
releases. A version whose first number has eight digits is a date (the
AppImage runtime's 20251108). Dates count only for an entry whose pinned
version is a date: some repositories also keep old tags named after a date
(libva's 20110104_5.3.0.0035), which would otherwise rank above every real
release. A newer release with the same first two numbers as the pin (FFmpeg
9.1.1 for 9.1) is a point release; point releases usually carry the security
fixes.

Usage:
    python3 scripts/check_upstream.py           # print the report
    python3 scripts/check_upstream.py --issue   # and open, update or close the issue

--issue needs GITHUB_TOKEN and GITHUB_REPOSITORY, which GitHub Actions sets.
If ISSUE_ASSIGNEE is set, a new issue is assigned to that user, so that its
comments reach them. The issue is found by a marker in its body, which also
records what it reported: a comment (which sends notifications) is added
only when something new appears, an issue closed by hand stays closed until
then, and the open issue is closed when every pin is current. A new issue
gets such a comment too: the e-mail about its assignment does not show
what is new, the comment's e-mail does.

The exit status is 0 also when some component could not be checked (the
report lists it), and non-zero when the configuration is wrong or the
GitHub API fails, so that the workflow run fails and GitHub reports it.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parent.parent
DEPENDENCIES = ROOT / "packaging" / "dependencies.toml"
DEFAULT_REPOSITORY = "Zeamar/tarkka"
WORKFLOW = "upstream-updates.yml"
TITLE = "Newer upstream releases of bundled components"
MARKER = "check-upstream"
MARKER_PATTERN = re.compile(r"<!-- " + MARKER + r" (\{.*?\}) -->", re.DOTALL)
USER_AGENT = "tarkka-check-upstream"
RETRY_DELAYS = (10.0, 30.0)
PACKAGES = {"windows": "Windows", "linux": "Linux"}
UPSTREAM_KEYS = {"github", "git", "tag", "listing", "file", "notes", "follows"}
SOURCE_KEYS = ("github", "git", "listing", "follows")
VERSION = re.compile(r"[0-9]+(?:[._-][0-9]+)*")
SEPARATOR = re.compile(r"[._-]")
DATE = re.compile(r"[0-9]{8}")

# (kind, url) -> text: kind "git" lists a repository's tags, "listing" reads a page.
Fetch = Callable[[str, str], str]


class ConfigError(Exception):
    """packaging/dependencies.toml does not say how to check an entry."""


@dataclass(frozen=True)
class Component:
    key: str  # "media.ffmpeg"
    name: str
    version: str
    upstream: Mapping[str, str]
    platforms: tuple[str, ...] = ()  # the packages that bundle it; default: the section's

    @property
    def title(self) -> str:
        """The name without its explanation in parentheses."""
        return self.name.split(" (", 1)[0]

    @property
    def package(self) -> str:
        names = self.platforms or (self.key.split(".", 1)[0],)
        return ", ".join(PACKAGES.get(name, name) for name in names)

    @property
    def follows(self) -> str | None:
        target = self.upstream.get("follows")
        return f"{self.key.split('.', 1)[0]}.{target}" if target else None


@dataclass(frozen=True)
class Release:
    version: str  # "9.1.1"
    tag: str  # "n9.1.1", or the archive's name for a listing

    @property
    def numbers(self) -> tuple[int, ...]:
        return comparable(self.version)


@dataclass(frozen=True)
class Finding:
    component: Component
    point: Release | None = None  # the newest newer release in the pin's series
    newest: Release | None = None  # the newest newer release
    error: str | None = None

    @property
    def reported(self) -> list[str] | None:
        """What the issue records for this component, or None if it is current."""
        if self.error:
            return ["not checked"]
        versions = [r.version for r in (self.point, self.newest) if r is not None]
        return list(dict.fromkeys(versions)) or None


# Versions ----------------------------------------------------------------


def parse_version(text: str) -> tuple[int, ...]:
    if not VERSION.fullmatch(text):
        raise ValueError(f"not a version: {text!r}")
    return tuple(int(part) for part in SEPARATOR.split(text))


def comparable(text: str) -> tuple[int, ...]:
    """The version's numbers without trailing zeros, so that 9.1 equals 9.1.0."""
    numbers = list(parse_version(text))
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def is_date(version: str) -> bool:
    """Whether the version's first number is a date (20251108, or 04032009)."""
    return DATE.fullmatch(SEPARATOR.split(version, maxsplit=1)[0]) is not None


def version_pattern(template: str) -> re.Pattern[str]:
    before, _, after = template.partition("{version}")
    return re.compile(re.escape(before) + "(" + VERSION.pattern + ")" + re.escape(after))


def _release(name: str, pattern: re.Pattern[str]) -> Release | None:
    match = pattern.fullmatch(name)
    if not match:
        return None
    return Release(".".join(SEPARATOR.split(match.group(1))), name)


def releases_from_tags(ls_remote: str, template: str) -> list[Release]:
    """Releases among the tags that `git ls-remote --tags` printed."""
    pattern = version_pattern(template)
    releases: dict[str, Release] = {}
    for line in ls_remote.splitlines():
        _, _, ref = line.partition("\t")
        tag = ref.removeprefix("refs/tags/").removesuffix("^{}")
        release = _release(tag, pattern)
        if release:
            releases[tag] = release
    return list(releases.values())


def releases_from_listing(html: str, template: str) -> list[Release]:
    """Releases among the files that a download directory's page links to."""
    pattern = version_pattern(template)
    releases: dict[str, Release] = {}
    for href in re.findall(r"""href=["']([^"']+)["']""", html):
        name = urllib.parse.unquote(href.rstrip("/").rsplit("/", 1)[-1])
        release = _release(name, pattern)
        if release:
            releases[name] = release
    return list(releases.values())


def compare(component: Component, releases: Iterable[Release]) -> Finding:
    releases = list(releases)
    if not is_date(component.version):
        # Old tags named after a date, such as libva's 20110104_5.3.0.0035.
        releases = [r for r in releases if not is_date(r.version)]
    pinned = comparable(component.version)
    if not any(r.numbers == pinned for r in releases):
        return Finding(
            component,
            error=f"the pinned version {component.version} is not among the "
            f"{len(releases)} releases found upstream; check its upstream settings",
        )
    newer = [r for r in releases if r.numbers > pinned]
    if not newer:
        return Finding(component)
    newest = max(newer, key=lambda r: r.numbers)
    series = parse_version(component.version)[:2]
    in_series = [r for r in newer if parse_version(r.version)[:2] == series]
    point = max(in_series, key=lambda r: r.numbers) if len(series) == 2 and in_series else None
    return Finding(component, point=point, newest=newest)


# Configuration -----------------------------------------------------------


def load_components(path: Path = DEPENDENCIES) -> list[Component]:
    with path.open("rb") as file:
        data = tomllib.load(file)
    components = [
        Component(
            f"{section}.{key}",
            entry["name"],
            entry["version"],
            dict(entry.get("upstream", {})),
            tuple(entry.get("platforms", ())),
        )
        for section, entries in data.items()
        for key, entry in entries.items()
    ]
    problems = config_problems(components)
    if problems:
        raise ConfigError("\n".join(problems))
    return components


def config_problems(components: list[Component]) -> list[str]:
    keys = {c.key for c in components}
    problems = []
    for c in components:
        upstream = c.upstream
        unknown = sorted(set(upstream) - UPSTREAM_KEYS)
        if unknown:
            problems.append(f"{c.key}: unknown upstream settings: {', '.join(unknown)}")
        sources = [key for key in SOURCE_KEYS if key in upstream]
        if len(sources) != 1:
            problems.append(
                f"{c.key}: needs exactly one of upstream.github, upstream.git, "
                "upstream.listing and upstream.follows"
            )
            continue
        if c.follows:
            if c.follows not in keys:
                problems.append(f"{c.key}: follows {upstream['follows']!r}, which is no entry")
            continue
        template = upstream.get("file", "") if "listing" in upstream else source(c)[2]
        if template.count("{version}") != 1:
            name = "upstream.file" if "listing" in upstream else "upstream.tag"
            problems.append(f"{c.key}: {name} needs {{version}} once")
        if not VERSION.fullmatch(c.version):
            problems.append(f"{c.key}: version {c.version!r} is not numbers separated by dots")
    return problems


def source(component: Component) -> tuple[str, str, str]:
    """(kind, url, template) of where the component's releases are listed."""
    upstream = component.upstream
    if "listing" in upstream:
        return "listing", upstream["listing"], upstream.get("file", "")
    url = upstream.get("git") or f"https://github.com/{upstream.get('github')}.git"
    return "git", url, upstream.get("tag", "{version}")


def notes_url(component: Component, release: Release) -> str | None:
    upstream = component.upstream
    if "notes" in upstream:
        return upstream["notes"].replace("{version}", release.version).replace("{tag}", release.tag)
    if "github" in upstream:
        return f"https://github.com/{upstream['github']}/releases/tag/{release.tag}"
    return None


# Checking ----------------------------------------------------------------


def fetch(kind: str, url: str) -> str:
    if kind == "git":
        result = subprocess.run(
            ["git", "ls-remote", "--tags", "--refs", url],
            capture_output=True,
            text=True,
            timeout=60,
            # A repository that is gone makes GitHub ask for a password.
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if result.returncode != 0:
            message = result.stderr.strip().splitlines()
            raise OSError(message[-1] if message else f"git exited with {result.returncode}")
        return result.stdout
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", "replace")


def with_retries(
    fetch: Fetch,
    delays: Iterable[float] = RETRY_DELAYS,
    sleep: Callable[[float], None] = time.sleep,
) -> Fetch:
    delays = tuple(delays)

    def fetch_with_retries(kind: str, url: str) -> str:
        for delay in delays:
            try:
                return fetch(kind, url)
            except (OSError, subprocess.SubprocessError) as error:
                log(f"  {url}: {error}; trying again in {delay:g} s")
                sleep(delay)
        return fetch(kind, url)

    return fetch_with_retries


def check(components: Iterable[Component], fetch: Fetch) -> list[Finding]:
    findings = []
    for component in components:
        if component.follows:
            continue
        kind, url, template = source(component)
        try:
            text = fetch(kind, url)
        except (OSError, subprocess.SubprocessError) as error:
            finding = Finding(component, error=f"{url}: {error}")
        else:
            parse = releases_from_tags if kind == "git" else releases_from_listing
            finding = compare(component, parse(text, template))
        log(f"{component.title} {component.version}: {describe(finding)}")
        findings.append(finding)
    return findings


def describe(finding: Finding) -> str:
    if finding.error:
        return f"not checked: {finding.error}"
    if finding.point and finding.point != finding.newest:
        return f"point release {finding.point.version}, newest {finding.newest.version}"
    if finding.point:
        return f"point release {finding.point.version}"
    if finding.newest:
        return f"newer release {finding.newest.version}"
    return "current"


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


# The report --------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    findings: list[Finding]
    components: list[Component]
    repository: str
    today: datetime.date

    @property
    def state(self) -> dict[str, list[str]]:
        """What the issue records: the reported versions of each component."""
        return {
            f.component.key: reported for f in self.findings if (reported := f.reported) is not None
        }

    def _link(self, path: str) -> str:
        return f"https://github.com/{self.repository}/{path}"

    def _followers(self, key: str) -> list[str]:
        return [c.title for c in self.components if c.follows == key]

    def body(self) -> str:
        point = [f for f in self.findings if f.point and not f.error]
        newer = [f for f in self.findings if f.newest and not f.point and not f.error]
        failed = [f for f in self.findings if f.error]
        dependencies = self._link("blob/main/packaging/dependencies.toml")
        lines = [
            f"<!-- {MARKER} {json.dumps(self.state, sort_keys=True)} -->",
            "The release packages bundle components built from the sources pinned in "
            f"[`packaging/dependencies.toml`]({dependencies}). "
            "Newer upstream releases of them are listed here.",
        ]
        if point:
            lines += [
                "",
                "### Point releases",
                "",
                "These usually fix bugs and security issues: update them soon.",
                "",
                "| Component | Package | Pinned | Point release | Newest release | Notes |",
                "|---|---|---|---|---|---|",
            ]
            for f in point:
                newest = f.newest.version if f.newest and f.newest != f.point else "–"
                lines.append(
                    f"| {f.component.title} | {f.component.package} | {f.component.version} "
                    f"| **{f.point.version}** | {newest} | {self._notes(f, f.point)} |"
                )
        if newer:
            lines += [
                "",
                "### New versions",
                "",
                "| Component | Package | Pinned | Newest release | Notes |",
                "|---|---|---|---|---|",
            ]
            for f in newer:
                lines.append(
                    f"| {f.component.title} | {f.component.package} | {f.component.version} "
                    f"| {f.newest.version} | {self._notes(f, f.newest)} |"
                )
        for f in point + newer:
            followers = self._followers(f.component.key)
            if followers:
                lines += [
                    "",
                    f"{f.component.title}'s submodules ({', '.join(followers)}) are pinned to "
                    f"the commits that its release names: update them with {f.component.title}.",
                ]
        if failed:
            lines += ["", "### Could not check", ""]
            lines += [f"- **{f.component.title}**: {f.error}" for f in failed]
        guide = self._link(
            "blob/main/docs/development.md#keeping-the-bundled-components-up-to-date"
        )
        workflow = self._link(f"actions/workflows/{WORKFLOW}")
        lines += [
            "",
            "---",
            "",
            f"How to update a component: [Keeping the bundled components up to date]({guide}). "
            f"Checked on {self.today.isoformat()} by the [Upstream updates]({workflow}) "
            "workflow, which comments here when it finds something new and closes this issue "
            "when every pin is current.",
        ]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _notes(finding: Finding, release: Release) -> str:
        url = notes_url(finding.component, release)
        return f"[release notes]({url})" if url else ""

    def news(self, keys: Iterable[str]) -> str:
        """A comment that lists what is new since the issue was last updated."""
        keys = set(keys)
        lines = ["New since the last check:", ""]
        for f in self.findings:
            if f.component.key not in keys:
                continue
            if f.error:
                lines.append(f"- {f.component.title} could not be checked")
            elif f.point:
                lines.append(f"- {f.component.title} {f.point.version} (point release)")
            elif f.newest:
                lines.append(f"- {f.component.title} {f.newest.version}")
        return "\n".join(lines) + "\n"


# The issue ---------------------------------------------------------------


@dataclass(frozen=True)
class Issue:
    number: int
    body: str
    open: bool


def recorded_state(body: str) -> dict[str, list[str]] | None:
    match = MARKER_PATTERN.search(body)
    if not match:
        return None
    try:
        state = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return state if isinstance(state, dict) else None


class Issues(Protocol):
    def latest(self) -> Issue | None: ...
    def create(self, title: str, body: str, assignee: str | None) -> int: ...
    def edit(self, number: int, **fields: Any) -> None: ...
    def comment(self, number: int, body: str) -> None: ...


class GitHubIssues:
    """The few calls of GitHub's REST API that the issue needs."""

    def __init__(
        self,
        repository: str,
        token: str,
        api: str = "https://api.github.com",
        urlopen: Callable[..., Any] = urllib.request.urlopen,
    ) -> None:
        self.repository = repository
        self.token = token
        self.api = api.rstrip("/")
        self.urlopen = urlopen

    def _request(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.api}/repos/{self.repository}{path}", data=data, method=method, headers=headers
        )
        with self.urlopen(request, timeout=60) as response:
            content = response.read()
        return json.loads(content) if content else None

    def latest(self) -> Issue | None:
        """The newest issue, open or closed, that has the marker."""
        page = 1
        while True:
            items = self._request(
                "GET", f"/issues?state=all&sort=created&direction=desc&per_page=100&page={page}"
            )
            for item in items:
                body = item.get("body") or ""
                if "pull_request" not in item and recorded_state(body) is not None:
                    return Issue(item["number"], body, item["state"] == "open")
            if len(items) < 100:
                return None
            page += 1

    def create(self, title: str, body: str, assignee: str | None) -> int:
        fields: dict[str, Any] = {"title": title, "body": body}
        if assignee:
            fields["assignees"] = [assignee]
        return self._request("POST", "/issues", fields)["number"]

    def edit(self, number: int, **fields: Any) -> None:
        self._request("PATCH", f"/issues/{number}", fields)

    def comment(self, number: int, body: str) -> None:
        self._request("POST", f"/issues/{number}/comments", {"body": body})


def sync_issue(issues: Issues, report: Report, assignee: str | None = None) -> str:
    """Open, update or close the issue; returns what was done."""
    state = report.state
    issue = issues.latest()
    previous = recorded_state(issue.body) if issue else None
    new = [key for key, reported in state.items() if (previous or {}).get(key) != reported]
    if issue and issue.open:
        if not state:
            issues.comment(issue.number, "Every pinned component is at its newest release now.")
            issues.edit(issue.number, body=report.body(), state="closed", state_reason="completed")
            return f"closed #{issue.number}"
        issues.edit(issue.number, body=report.body())
        if new:
            issues.comment(issue.number, report.news(new))
            return f"updated #{issue.number} and commented on what is new"
        return f"updated #{issue.number}; nothing new"
    if not new:
        return "nothing new to report" if state else "every pin is current"
    number = issues.create(TITLE, report.body(), assignee)
    # The e-mail about the assignment names only the issue; a comment's
    # e-mail carries its text.
    issues.comment(number, report.news(new))
    return f"opened #{number} and commented on what is new"


# Main --------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument(
        "--issue", action="store_true", help="open, update or close the GitHub issue"
    )
    parser.add_argument("--dependencies", type=Path, default=DEPENDENCIES, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN")
    if args.issue and not (token and os.environ.get("GITHUB_REPOSITORY")):
        log("--issue needs GITHUB_TOKEN and GITHUB_REPOSITORY")
        return 2
    try:
        components = load_components(args.dependencies)
    except ConfigError as error:
        log(f"{args.dependencies}:\n{error}")
        return 2
    repository = os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPOSITORY
    findings = check(components, with_retries(fetch))
    report = Report(findings, components, repository, datetime.date.today())
    body = report.body()
    print(body)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(body)

    if args.issue and token:
        assignee = os.environ.get("ISSUE_ASSIGNEE") or None
        log(sync_issue(GitHubIssues(repository, token), report, assignee))
    return 0


if __name__ == "__main__":
    sys.exit(main())
