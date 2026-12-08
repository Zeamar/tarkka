# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for scripts/check_upstream.py (the monthly check for newer upstream releases).

The upstream answers in tests/upstream_answers/ were recorded from the real
sources (`git ls-remote --tags --refs`, the GNU download page) and trimmed.
No test uses the network.
"""

from __future__ import annotations

import datetime
import importlib.util
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_upstream.py"
spec = importlib.util.spec_from_file_location("check_upstream", SCRIPT)
assert spec is not None and spec.loader is not None
check_upstream = importlib.util.module_from_spec(spec)
sys.modules["check_upstream"] = check_upstream
spec.loader.exec_module(check_upstream)

Component = check_upstream.Component
Release = check_upstream.Release
Finding = check_upstream.Finding
Report = check_upstream.Report
Issue = check_upstream.Issue

ANSWERS = Path(__file__).resolve().parent / "upstream_answers"
TODAY = datetime.date(2026, 12, 7)


def answer(name: str) -> str:
    return (ANSWERS / name).read_text()


def tags(*names: str) -> str:
    """Extra tags in the form `git ls-remote` prints them."""
    return "".join(f"{'0' * 40}\trefs/tags/{name}\n" for name in names)


def versions(releases: list[Any]) -> list[str]:
    return sorted((r.version for r in releases), key=check_upstream.parse_version)


def component(key: str = "media.ffmpeg", version: str = "9.1", **upstream: str) -> Any:
    if not upstream:
        upstream = {
            "github": "FFmpeg/FFmpeg",
            "tag": "n{version}",
            "notes": "https://ffmpeg.org/security.html",
        }
    return Component(key, f"{key.split('.')[-1]} (test entry)", version, upstream, ("windows",))


FFMPEG = component()
LIBICONV = component(
    "media.libiconv",
    "1.18",
    listing="https://ftp.gnu.org/pub/gnu/libiconv/",
    file="libiconv-{version}.tar.gz",
)
LIBPLACEBO = component("media.libplacebo", "7.360.0", github="haasn/libplacebo", tag="v{version}")
GLAD = component("media.glad", "73db193f853e (submodule)", follows="libplacebo")


# The repository's own configuration --------------------------------------


def test_every_pinned_component_says_where_its_releases_are() -> None:
    components = check_upstream.load_components()
    keys = {c.key for c in components}
    assert {"media.ffmpeg", "media.mpv", "linux.runtime"} <= keys
    checked = [c for c in components if not c.follows]
    assert all(check_upstream.source(c)[1].startswith("https://") for c in checked)
    followers = {c.key for c in components if c.follows == "media.libplacebo"}
    assert "media.vulkan_headers" in followers


def test_the_package_comes_from_the_platforms() -> None:
    packages = {c.key: c.package for c in check_upstream.load_components()}
    assert packages["media.ffmpeg"] == "Windows, Linux"
    assert packages["media.zlib"] == "Windows"
    assert packages["media.libva"] == "Linux"
    assert packages["linux.runtime"] == "Linux"


def test_the_configuration_is_checked() -> None:
    problems = check_upstream.config_problems(
        [
            component("a.none", "1.0", notes="https://example.org"),
            component("a.both", "1.0", github="o/r", listing="https://example.org/"),
            component("a.unknown", "1.0", github="o/r", tags="v{version}"),
            component("a.tag", "1.0", github="o/r", tag="v"),
            component("a.file", "1.0", listing="https://example.org/", file="a.tar.gz"),
            component("a.version", "1.0 (beta)", github="o/r"),
            component("a.follows", "abc", follows="nothing"),
        ]
    )
    text = "\n".join(problems)
    assert "a.none: needs exactly one" in text
    assert "a.both: needs exactly one" in text
    assert "a.unknown: unknown upstream settings: tags" in text
    assert "a.tag: upstream.tag needs {version}" in text
    assert "a.file: upstream.file needs {version}" in text
    assert "a.version: version '1.0 (beta)'" in text
    assert "a.follows: follows 'nothing'" in text


def test_an_entry_without_upstream_settings_stops_the_script(tmp_path: Path) -> None:
    path = tmp_path / "dependencies.toml"
    path.write_text('[linux.tool]\nname = "tool"\nversion = "1.0"\n')
    with pytest.raises(check_upstream.ConfigError, match=r"linux\.tool"):
        check_upstream.load_components(path)
    assert check_upstream.main(["--dependencies", str(path)]) == 2


# Finding the releases ------------------------------------------------------


def test_ffmpeg_tags_without_development_markers() -> None:
    releases = check_upstream.releases_from_tags(answer("ffmpeg-tags.txt"), "n{version}")
    assert versions(releases) == ["8.1.4", "9.0", "9.0.3", "9.1"]  # not n9.2-dev, not v0.5
    assert {r.tag for r in releases} >= {"n9.1"}


def test_freetype_tags_with_dashes() -> None:
    releases = check_upstream.releases_from_tags(answer("freetype-tags.txt"), "VER-{version}")
    assert versions(releases) == ["2.14.3", "2.15.0"]
    assert releases[-1].tag in {"VER-2-14-3", "VER-2-15-0"}


def test_release_candidates_are_not_releases() -> None:
    lcms2 = check_upstream.releases_from_tags(answer("lcms2-tags.txt"), "lcms{version}")
    assert versions(lcms2) == ["2.19", "2.19.1", "2.20"]
    placebo = check_upstream.releases_from_tags(answer("libplacebo-tags.txt"), "v{version}")
    assert versions(placebo) == ["7.349.0", "7.360.0", "7.360.1", "7.387.0"]


def test_versions_of_four_numbers_and_dates() -> None:
    zlib = check_upstream.releases_from_tags(answer("zlib-tags.txt"), "v{version}")
    assert versions(zlib) == ["1.3", "1.3.1", "1.3.1.2", "1.4"]
    runtime = check_upstream.releases_from_tags(answer("type2-runtime-tags.txt"), "{version}")
    assert versions(runtime) == ["20251108"]  # not continuous, old or previous


def test_peeled_annotated_tags_count_once() -> None:
    text = tags("v1.0") + f"{'1' * 40}\trefs/tags/v1.0^{{}}\n"
    assert versions(check_upstream.releases_from_tags(text, "v{version}")) == ["1.0"]


def test_archives_on_a_download_page() -> None:
    html = answer("libiconv-listing.html")
    releases = check_upstream.releases_from_listing(html, "libiconv-{version}.tar.gz")
    assert versions(releases) == ["1.7", "1.17", "1.18", "1.19", "1.19.1"]  # no .sig, .zip


# Comparing with the pin ------------------------------------------------------


def ffmpeg_releases(*extra: str) -> list[Any]:
    return check_upstream.releases_from_tags(answer("ffmpeg-tags.txt") + tags(*extra), "n{version}")


def test_a_current_pin() -> None:
    finding = check_upstream.compare(FFMPEG, ffmpeg_releases())
    assert finding == Finding(FFMPEG)
    assert finding.reported is None


def test_a_point_release_is_told_apart_from_the_newest_release() -> None:
    finding = check_upstream.compare(FFMPEG, ffmpeg_releases("n9.1.1", "n9.1.2", "n10.0"))
    assert finding.point == Release("9.1.2", "n9.1.2")
    assert finding.newest == Release("10.0", "n10.0")
    assert finding.reported == ["9.1.2", "10.0"]


def test_an_older_series_gets_its_point_release() -> None:
    finding = check_upstream.compare(component(version="9.0"), ffmpeg_releases())
    assert finding.point == Release("9.0.3", "n9.0.3")
    assert finding.newest == Release("9.1", "n9.1")


def test_a_new_version_without_a_point_release() -> None:
    finding = check_upstream.compare(FFMPEG, ffmpeg_releases("n10.0"))
    assert finding.point is None
    assert finding.newest == Release("10.0", "n10.0")
    assert finding.reported == ["10.0"]


def test_trailing_zeros_do_not_make_a_release_newer() -> None:
    releases = check_upstream.releases_from_tags(tags("v1.4", "v1.4.0"), "v{version}")
    zlib = component("media.zlib", "1.4", github="madler/zlib", tag="v{version}")
    assert check_upstream.compare(zlib, releases) == Finding(zlib)


def test_a_date_version_has_no_point_releases() -> None:
    runtime = component("linux.runtime", "20251108", github="AppImage/type2-runtime")
    releases = check_upstream.releases_from_tags(tags("20251108", "20260301"), "{version}")
    finding = check_upstream.compare(runtime, releases)
    assert (finding.point, finding.newest) == (None, Release("20260301", "20260301"))


def libva_releases(*extra: str) -> list[Any]:
    return check_upstream.releases_from_tags(answer("libva-tags.txt") + tags(*extra), "{version}")


def test_old_tags_named_after_a_date_are_not_newer_releases() -> None:
    releases = libva_releases()
    # The tags read as versions (2010's 20101216_5.3.0.0033) ...
    assert versions(releases) == [
        "1.8.3",
        "2.23.0",
        "2.24.0",
        "2.24.1",
        "04032009",
        "20090306",
        "20090625.5.1.0.0111",
        "20090820.5.1.0.0120.1",
        "20101216.5.3.0.0033",
        "20110104.5.3.0.0035",
    ]
    # ... but not for a pin that is no date.
    libva = component("media.libva", "2.24.1", github="intel/libva")
    assert check_upstream.compare(libva, releases) == Finding(libva)
    finding = check_upstream.compare(libva, libva_releases("2.24.2", "2.25.0"))
    assert finding.point == Release("2.24.2", "2.24.2")
    assert finding.newest == Release("2.25.0", "2.25.0")


def test_a_date_pin_still_compares_dates() -> None:
    assert check_upstream.is_date("20251108")
    assert check_upstream.is_date("04032009")
    assert check_upstream.is_date("20110104.5.3.0.0035")
    assert not check_upstream.is_date("2.24.1")
    assert not check_upstream.is_date("2026.1")
    runtime = component("linux.runtime", "20090306", github="AppImage/type2-runtime")
    finding = check_upstream.compare(runtime, libva_releases())
    assert finding.newest == Release("20110104.5.3.0.0035", "20110104_5.3.0.0035")


def test_a_pin_missing_upstream_means_the_settings_are_wrong() -> None:
    finding = check_upstream.compare(component(version="9.1.5"), ffmpeg_releases())
    assert finding.error is not None
    assert "9.1.5 is not among the 4 releases" in finding.error
    assert finding.reported == ["not checked"]


# Checking ------------------------------------------------------------------


def fake_fetch(answers: dict[str, str]) -> Any:
    calls: list[tuple[str, str]] = []

    def fetch(kind: str, url: str) -> str:
        calls.append((kind, url))
        if url not in answers:
            raise OSError("HTTP Error 502: Bad Gateway")
        return answers[url]

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


def test_check_reads_each_source_once_and_skips_followers() -> None:
    fetch = fake_fetch(
        {
            "https://github.com/FFmpeg/FFmpeg.git": answer("ffmpeg-tags.txt") + tags("n9.1.1"),
            "https://ftp.gnu.org/pub/gnu/libiconv/": answer("libiconv-listing.html"),
        }
    )
    findings = check_upstream.check([FFMPEG, LIBICONV, GLAD], fetch)
    assert fetch.calls == [
        ("git", "https://github.com/FFmpeg/FFmpeg.git"),
        ("listing", "https://ftp.gnu.org/pub/gnu/libiconv/"),
    ]
    assert [f.reported for f in findings] == [["9.1.1"], ["1.19.1"]]


def test_a_source_that_fails_is_reported_and_the_rest_are_checked() -> None:
    fetch = fake_fetch({"https://ftp.gnu.org/pub/gnu/libiconv/": answer("libiconv-listing.html")})
    findings = check_upstream.check([FFMPEG, LIBICONV], fetch)
    assert findings[0].error == "https://github.com/FFmpeg/FFmpeg.git: HTTP Error 502: Bad Gateway"
    assert findings[1].reported == ["1.19.1"]


def test_fetching_is_tried_again_after_a_failure() -> None:
    attempts: list[str] = []
    slept: list[float] = []

    def flaky(kind: str, url: str) -> str:
        attempts.append(url)
        if len(attempts) < 3:
            raise OSError("timed out")
        return "tags"

    fetch = check_upstream.with_retries(flaky, delays=(1, 2), sleep=slept.append)
    assert fetch("git", "https://example.org/a.git") == "tags"
    assert slept == [1, 2]

    attempts.clear()
    always = check_upstream.with_retries(fake_fetch({}), delays=(1,), sleep=slept.append)
    with pytest.raises(OSError):
        always("git", "https://example.org/a.git")


def test_release_notes_links() -> None:
    freetype = component(
        "media.freetype",
        "2.15.0",
        github="freetype/freetype",
        tag="VER-{version}",
        notes="https://gitlab.freedesktop.org/freetype/freetype/-/blob/{tag}/docs/CHANGES",
    )
    release = Release("2.15.1", "VER-2-15-1")
    assert check_upstream.notes_url(freetype, release) == (
        "https://gitlab.freedesktop.org/freetype/freetype/-/blob/VER-2-15-1/docs/CHANGES"
    )
    mpv = component("media.mpv", "0.42.0", github="mpv-player/mpv", tag="v{version}")
    assert check_upstream.notes_url(mpv, Release("0.42.1", "v0.42.1")) == (
        "https://github.com/mpv-player/mpv/releases/tag/v0.42.1"
    )
    assert check_upstream.notes_url(LIBICONV, Release("1.19", "libiconv-1.19.tar.gz")) is None


# The report ----------------------------------------------------------------

POINT = Finding(FFMPEG, point=Release("9.1.1", "n9.1.1"), newest=Release("10.0", "n10.0"))
NEWER = Finding(LIBPLACEBO, newest=Release("7.387.0", "v7.387.0"))
FAILED = Finding(LIBICONV, error="https://ftp.gnu.org/pub/gnu/libiconv/: HTTP Error 502")


def report(*findings: Any) -> Any:
    return Report(list(findings), [FFMPEG, LIBICONV, LIBPLACEBO, GLAD], "owner/repo", TODAY)


def test_the_report_lists_point_releases_first() -> None:
    body = report(NEWER, POINT, FAILED).body()
    assert body.startswith("<!-- check-upstream ")
    assert check_upstream.recorded_state(body) == {
        "media.ffmpeg": ["9.1.1", "10.0"],
        "media.libplacebo": ["7.387.0"],
        "media.libiconv": ["not checked"],
    }
    assert body.index("### Point releases") < body.index("### New versions")
    assert body.index("### New versions") < body.index("### Could not check")
    assert (
        "| ffmpeg | Windows | 9.1 | **9.1.1** | 10.0 | "
        "[release notes](https://ffmpeg.org/security.html) |"
    ) in body
    assert (
        "| libplacebo | Windows | 7.360.0 | 7.387.0 | "
        "[release notes](https://github.com/haasn/libplacebo/releases/tag/v7.387.0) |"
    ) in body
    assert "libplacebo's submodules (glad) are pinned" in body
    assert "- **libiconv**: https://ftp.gnu.org/pub/gnu/libiconv/: HTTP Error 502" in body
    assert "https://github.com/owner/repo/blob/main/packaging/dependencies.toml" in body
    assert "Checked on 2026-12-07" in body


def test_a_report_with_nothing_newer_records_an_empty_state() -> None:
    body = report(Finding(FFMPEG)).body()
    assert check_upstream.recorded_state(body) == {}
    assert "###" not in body


def test_the_news_comment_names_only_what_is_new() -> None:
    news = report(POINT, NEWER, FAILED).news(["media.ffmpeg", "media.libiconv"])
    assert "- ffmpeg 9.1.1 (point release)" in news
    assert "- libiconv could not be checked" in news
    assert "libplacebo" not in news


# The issue -----------------------------------------------------------------


class FakeIssues:
    def __init__(self, issue: Any = None) -> None:
        self.issue = issue
        self.calls: list[tuple[Any, ...]] = []

    def latest(self) -> Any:
        return self.issue

    def create(self, title: str, body: str, assignee: str | None) -> int:
        self.calls.append(("create", title, assignee))
        return 7

    def edit(self, number: int, **fields: Any) -> None:
        self.calls.append(("edit", number, *sorted(fields)))
        self.last_fields = fields

    def comment(self, number: int, body: str) -> None:
        self.calls.append(("comment", number, body))


def issue_with(*findings: Any, open: bool = True) -> Any:
    return Issue(3, report(*findings).body(), open)


OPENED = "opened #7 and commented on what is new"


def test_a_new_issue_is_assigned_and_its_list_commented() -> None:
    issues = FakeIssues()
    assert check_upstream.sync_issue(issues, report(POINT, NEWER), "maintainer") == OPENED
    assert issues.calls[0] == ("create", check_upstream.TITLE, "maintainer")
    # The assignment's e-mail shows no list; the comment's e-mail does.
    kind, number, comment = issues.calls[1]
    assert (kind, number) == ("comment", 7)
    assert "- ffmpeg 9.1.1 (point release)" in comment
    assert "- libplacebo 7.387.0" in comment
    assert len(issues.calls) == 2


def test_no_issue_when_every_pin_is_current() -> None:
    issues = FakeIssues()
    assert check_upstream.sync_issue(issues, report(Finding(FFMPEG))) == "every pin is current"
    assert issues.calls == []


def test_the_open_issue_is_updated_quietly_when_nothing_is_new() -> None:
    issues = FakeIssues(issue_with(POINT))
    check_upstream.sync_issue(issues, report(POINT))
    assert issues.calls == [("edit", 3, "body")]


def test_something_new_is_commented_on() -> None:
    issues = FakeIssues(issue_with(POINT))
    newer_point = Finding(FFMPEG, point=Release("9.1.2", "n9.1.2"), newest=POINT.newest)
    check_upstream.sync_issue(issues, report(newer_point, NEWER))
    assert issues.calls[0] == ("edit", 3, "body")
    kind, number, comment = issues.calls[1]
    assert (kind, number) == ("comment", 3)
    assert "- ffmpeg 9.1.2 (point release)" in comment
    assert "- libplacebo 7.387.0" in comment


def test_an_updated_pin_alone_is_not_news() -> None:
    issues = FakeIssues(issue_with(POINT, NEWER))
    check_upstream.sync_issue(issues, report(POINT, Finding(LIBPLACEBO)))
    assert issues.calls == [("edit", 3, "body")]


def test_the_issue_is_closed_when_every_pin_is_current() -> None:
    issues = FakeIssues(issue_with(POINT))
    assert check_upstream.sync_issue(issues, report(Finding(FFMPEG))) == "closed #3"
    assert [c[0] for c in issues.calls] == ["comment", "edit"]
    assert issues.last_fields["state"] == "closed"
    assert check_upstream.recorded_state(issues.last_fields["body"]) == {}


def test_an_issue_closed_by_hand_stays_closed_until_something_is_new() -> None:
    issues = FakeIssues(issue_with(POINT, open=False))
    assert check_upstream.sync_issue(issues, report(POINT)) == "nothing new to report"
    assert issues.calls == []
    assert check_upstream.sync_issue(issues, report(POINT, NEWER)) == OPENED
    # The comment lists only what is new since the issue was closed.
    comment = issues.calls[-1][2]
    assert "libplacebo" in comment
    assert "ffmpeg" not in comment


def test_after_an_issue_closed_as_current_the_next_update_opens_one() -> None:
    issues = FakeIssues(Issue(3, report(Finding(FFMPEG)).body(), False))
    assert check_upstream.sync_issue(issues, report(POINT)) == OPENED


class FakeResponse(io.BytesIO):
    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def test_the_github_api_calls() -> None:
    requests: list[Any] = []
    marked = report(POINT).body()
    pages = [
        [
            {"number": 9, "state": "open", "body": marked, "pull_request": {}},
            {"number": 8, "state": "open", "body": "An ordinary issue"},
            {"number": 5, "state": "closed", "body": None},
            {"number": 4, "state": "closed", "body": marked},
        ],
    ]

    def urlopen(request: Any, timeout: float) -> FakeResponse:
        requests.append(request)
        if request.get_method() == "GET":
            return FakeResponse(json.dumps(pages[0]).encode())
        return FakeResponse(json.dumps({"number": 12}).encode())

    github = check_upstream.GitHubIssues("owner/repo", "token", urlopen=urlopen)
    assert github.latest() == Issue(4, marked, False)
    assert github.create("Title", "Body", "maintainer") == 12
    github.edit(4, state="closed")
    github.comment(4, "Text")

    get, create, edit, comment = requests
    assert get.full_url.startswith("https://api.github.com/repos/owner/repo/issues?state=all")
    assert get.get_header("Authorization") == "Bearer token"
    assert (create.get_method(), create.full_url) == (
        "POST",
        "https://api.github.com/repos/owner/repo/issues",
    )
    assert json.loads(create.data) == {
        "title": "Title",
        "body": "Body",
        "assignees": ["maintainer"],
    }
    assert (edit.get_method(), json.loads(edit.data)) == ("PATCH", {"state": "closed"})
    assert comment.full_url.endswith("/issues/4/comments")
