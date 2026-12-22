# SPDX-License-Identifier: GPL-3.0-or-later
"""Download a file pinned in packaging/dependencies.toml (ADR 0018, follow-up 2026-12-22).

A host can fail for hours: download.savannah.gnu.org once answered every
file with 504 while its pages still answered. Each address is therefore
tried :data:`ATTEMPTS` times, with a pause between tries, first the entry's
``url``, then its ``mirrors`` in order. A mirror needs no trust: whichever
address answers, the file must have the entry's SHA256 before it is used.
"""

from __future__ import annotations

import hashlib
import http.client
import shutil
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

#: How many times each address is tried.
ATTEMPTS = 3
#: Seconds to wait before the second and the third try of an address.
PAUSES = (10, 30)
#: Seconds a connection may stay silent.
TIMEOUT = 120
#: HTTP errors below 500 that can pass: a timeout, too early, too many requests.
PASSING_ERRORS = frozenset({408, 425, 429})


def addresses(entry: dict) -> list[str]:
    """Where the entry's file is downloaded from, in order: its url, then its mirrors."""
    return [entry["url"], *entry.get("mirrors", ())]


def file_name(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def fetch(entry: dict, folder: Path, sleep: Callable[[float], object] = time.sleep) -> Path:
    """The entry's file in ``folder``, downloaded unless it is there with its SHA256.

    Raises SystemExit, naming every failed try, when no address gives the file.
    """
    folder.mkdir(parents=True, exist_ok=True)
    expected = entry["sha256"]
    target = folder / file_name(entry["url"])
    if target.is_file() and sha256(target) == expected:
        return target
    partial = target.with_name(target.name + ".part")
    failures: list[str] = []
    for url in addresses(entry):
        for attempt in range(1, ATTEMPTS + 1):
            if attempt > 1:
                sleep(PAUSES[attempt - 2])
            tries = f" (try {attempt} of {ATTEMPTS})" if attempt > 1 else ""
            print(f"Downloading {url}{tries}", flush=True)
            problem, try_again = _download(url, partial, expected)
            if problem is None:
                partial.replace(target)
                return target
            partial.unlink(missing_ok=True)
            print(f"  failed: {problem}", flush=True)
            failures.append(f"{url}: {problem}")
            if not try_again:
                break  # the next address
    raise SystemExit(f"Could not download {target.name}:\n  " + "\n  ".join(failures))


def _download(url: str, path: Path, expected: str) -> tuple[str | None, bool]:
    """Download ``url`` into ``path``: (what went wrong or None, whether to try it again)."""
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as response, path.open("wb") as out:
            shutil.copyfileobj(response, out, 1 << 20)
    except urllib.error.HTTPError as error:
        passing = error.code >= 500 or error.code in PASSING_ERRORS
        return f"HTTP {error.code} {error.reason}", passing
    except (OSError, http.client.HTTPException) as error:  # refused, timed out, cut short
        return str(error) or type(error).__name__, True
    actual = sha256(path)
    if actual != expected:  # another file: the address will not give the right one
        return f"SHA256 is {actual}, expected {expected}", False
    return None, False


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()
