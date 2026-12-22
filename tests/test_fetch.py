# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for packaging/fetch.py: pinned downloads tried again and at mirrors (ADR 0018)."""

from __future__ import annotations

import hashlib
import http.client
import io
import tomllib
import urllib.error
from pathlib import Path

import pytest

from tests.packaging_scripts import PACKAGING, load

fetch = load("fetch")

CONTENT = b"the pinned archive"
ENTRY = {
    "url": "https://primary.example/pub/tool-1.0.tar.xz",
    "mirrors": ["https://mirror.example/tool/tool-1.0.tar.xz"],
    "sha256": hashlib.sha256(CONTENT).hexdigest(),
}
PRIMARY, MIRROR = fetch.addresses(ENTRY)


def http_error(url: str, code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, http.client.responses[code], {}, None)  # type: ignore[arg-type]


class Network:
    """Answers each address from a list of answers: bytes, or an exception to raise."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, **answers: list) -> None:
        self.answers = {PRIMARY: answers.get("primary", []), MIRROR: answers.get("mirror", [])}
        self.asked: list[str] = []
        self.pauses: list[float] = []
        monkeypatch.setattr(fetch.urllib.request, "urlopen", self.urlopen)

    def urlopen(self, url: str, timeout: float) -> io.BytesIO:
        assert timeout == fetch.TIMEOUT
        self.asked.append(url)
        answer = self.answers[url].pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return io.BytesIO(answer)

    def get(self, folder: Path) -> Path:
        return fetch.fetch(ENTRY, folder, sleep=self.pauses.append)


def test_a_file_is_downloaded_once(tmp_path: Path, monkeypatch) -> None:
    network = Network(monkeypatch, primary=[CONTENT])
    path = network.get(tmp_path)
    assert path == tmp_path / "tool-1.0.tar.xz" and path.read_bytes() == CONTENT
    assert network.get(tmp_path) == path  # there with its checksum: not asked again
    assert network.asked == [PRIMARY] and network.pauses == []


def test_a_failed_download_is_tried_again_after_a_pause(tmp_path: Path, monkeypatch) -> None:
    network = Network(
        monkeypatch,
        primary=[http_error(PRIMARY, 504), TimeoutError("timed out"), CONTENT],
    )
    assert network.get(tmp_path).read_bytes() == CONTENT
    assert network.asked == [PRIMARY] * 3
    assert network.pauses == list(fetch.PAUSES)


def test_a_failing_host_gives_way_to_a_mirror(tmp_path: Path, monkeypatch, capsys) -> None:
    failures = [
        http_error(PRIMARY, 504),
        ConnectionResetError("reset by peer"),
        http.client.IncompleteRead(b"the pin"),
    ]
    network = Network(monkeypatch, primary=failures, mirror=[CONTENT])
    assert network.get(tmp_path).read_bytes() == CONTENT
    assert network.asked == [PRIMARY] * 3 + [MIRROR]
    assert network.pauses == list(fetch.PAUSES)
    out = capsys.readouterr().out
    assert f"Downloading {PRIMARY} (try 3 of 3)" in out and f"Downloading {MIRROR}\n" in out


def test_a_missing_file_goes_to_the_mirror_at_once(tmp_path: Path, monkeypatch) -> None:
    network = Network(monkeypatch, primary=[http_error(PRIMARY, 404)], mirror=[CONTENT])
    assert network.get(tmp_path).read_bytes() == CONTENT
    assert network.asked == [PRIMARY, MIRROR] and network.pauses == []


def test_a_wrong_file_is_never_kept(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "tool-1.0.tar.xz").write_bytes(b"an old version")
    network = Network(monkeypatch, primary=[b"another file"], mirror=[CONTENT])
    assert network.get(tmp_path).read_bytes() == CONTENT  # the mirror's, at once
    assert network.asked == [PRIMARY, MIRROR] and network.pauses == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["tool-1.0.tar.xz"]


def test_when_every_address_fails_the_build_stops_naming_each(tmp_path: Path, monkeypatch) -> None:
    network = Network(
        monkeypatch,
        primary=[http_error(PRIMARY, 503)] * 3,
        mirror=[b"another file"],
    )
    with pytest.raises(SystemExit) as stop:
        network.get(tmp_path)
    message = str(stop.value)
    assert message.startswith("Could not download tool-1.0.tar.xz:")
    assert message.count(f"{PRIMARY}: HTTP 503") == 3
    assert f"{MIRROR}: SHA256 is {hashlib.sha256(b'another file').hexdigest()}" in message
    assert list(tmp_path.iterdir()) == []  # no partial file left behind


def test_every_mirror_names_the_same_file_as_its_url() -> None:
    # Updating an entry means changing url and mirrors together; a mirror
    # left at the old version would only fail its checksum in the build.
    with (PACKAGING / "dependencies.toml").open("rb") as file:
        dependencies = tomllib.load(file)
    entries = [entry for section in dependencies.values() for entry in section.values()]
    mirrored = [entry for entry in entries if entry.get("mirrors")]
    assert mirrored
    for entry in mirrored:
        urls = fetch.addresses(entry)
        assert len(set(urls)) == len(urls), entry["url"]
        for url in urls:
            assert url.startswith("https://"), url
            assert fetch.file_name(url) == fetch.file_name(entry["url"]), url
            assert entry["version"] in url, url
