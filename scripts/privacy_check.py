#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that commits about to be pushed contain no secrets or personal data.

The check looks at the lines each commit adds and at the commit metadata
(author, committer, message) for:

- secrets: private keys, common API key and token formats, hard-coded
  passwords and keys
- e-mail addresses, except no-reply and example addresses and GitHub's
  support address, which Dependabot signs its commits with
- absolute home directory paths (``/home/<user>/``, ``C:\\Users\\<user>\\``)
- personal patterns listed in the untracked file ``.privacy-patterns`` at the
  repository root: one case-insensitive regular expression per line, ``#``
  starts a comment. Keeping them in an untracked file means the check does
  not reveal what it protects.

Usage:
    python3 scripts/privacy_check.py                 # commits not yet on any remote
    python3 scripts/privacy_check.py --all           # the whole history
    python3 scripts/privacy_check.py --install-hook  # run before every git push

Exit status is 0 when nothing was found and 1 otherwise.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

PATTERNS_FILE = ".privacy-patterns"
ZERO_SHA = "0" * 40
HOOK_MARKER = "Installed by scripts/privacy_check.py"

GENERIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "API key or token": re.compile(
        r"\b(sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
        r"|AIza[0-9A-Za-z_-]{30,}|xox[abpr]-[A-Za-z0-9-]{10,})"
    ),
    "hard-coded secret": re.compile(
        r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token)\b\s*[:=]\s*"
        r"['\"][^'\"]{6,}['\"]"
    ),
    "home directory path": re.compile(
        r"(/home/[a-z_][a-z0-9_-]*/|/Users/[A-Za-z][^/\s]*/|[A-Za-z]:\\Users\\[^\\\s]+\\)"
    ),
}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ALLOWED_EMAIL = re.compile(
    r"(@users\.noreply\.github\.com|^noreply@[a-z0-9.-]+|^support@github\.com"
    r"|@example\.(com|org|net))$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Finding:
    commit: str
    where: str
    label: str
    text: str

    def __str__(self) -> str:
        excerpt = self.text.strip()
        if len(excerpt) > 120:
            excerpt = excerpt[:117] + "..."
        return f"{self.commit[:8]} {self.where}: {self.label}: {excerpt}"


def git(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True, input=stdin
    ).stdout


def load_personal_patterns(path: Path) -> list[re.Pattern[str]]:
    """Read ``.privacy-patterns``; invalid regular expressions are taken literally."""
    if not path.is_file():
        return []
    patterns = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            patterns.append(re.compile(line, re.IGNORECASE))
        except re.error:
            patterns.append(re.compile(re.escape(line), re.IGNORECASE))
    return patterns


def scan_text(text: str, personal: list[re.Pattern[str]]) -> list[str]:
    """Labels of everything suspicious in one line of text."""
    labels = [label for label, pattern in GENERIC_PATTERNS.items() if pattern.search(text)]
    for match in EMAIL.finditer(text):
        if not ALLOWED_EMAIL.search(match.group(0)):
            labels.append("e-mail address")
            break
    if any(pattern.search(text) for pattern in personal):
        labels.append("personal data (.privacy-patterns)")
    return labels


def scan_commit(sha: str, personal: list[re.Pattern[str]]) -> list[Finding]:
    findings: list[Finding] = []
    meta = git("show", "-s", "--format=%an%n%ae%n%cn%n%ce%n%B", sha).splitlines()
    names = ["author name", "author e-mail", "committer name", "committer e-mail"]
    for index, line in enumerate(meta):
        where = names[index] if index < len(names) else "commit message"
        findings += [Finding(sha, where, label, line) for label in scan_text(line, personal)]

    current_file = "?"
    diff = git("show", "--format=", "--unified=0", "--no-color", "--no-ext-diff", sha)
    for line in diff.splitlines():
        if line.startswith("+++ "):
            current_file = line[6:] if line.startswith("+++ b/") else line[4:]
        elif line.startswith("+"):
            for label in scan_text(line[1:], personal):
                findings.append(Finding(sha, current_file, label, line[1:]))
    return findings


def commits_to_check(all_history: bool) -> list[str]:
    if all_history or not git("remote").strip():
        return git("rev-list", "--all").split()
    return git("rev-list", "--branches", "--not", "--remotes").split()


def commits_from_pre_push(stdin_text: str) -> list[str]:
    """Commits being pushed, from the lines git gives a pre-push hook."""
    commits: list[str] = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        _local_ref, local_sha, _remote_ref, remote_sha = parts
        if local_sha == ZERO_SHA:  # deleting a remote branch
            continue
        if remote_sha == ZERO_SHA:
            commits += git("rev-list", local_sha, "--not", "--remotes").split()
        else:
            commits += git("rev-list", f"{remote_sha}..{local_sha}").split()
    return list(dict.fromkeys(commits))


def _write_hook(path: Path, body: str) -> bool:
    """Write an executable hook, but never replace one this script did not write."""
    if path.exists() and HOOK_MARKER not in path.read_text(encoding="utf-8", errors="replace"):
        print(f"{path} already exists and was not installed by this script; not replacing it.")
        return False
    path.write_text(f"#!/bin/sh\n# {HOOK_MARKER}.\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return True


def install_hook(root: Path) -> int:
    """Install the check as a pre-push hook of this repository only.

    If ``core.hooksPath`` points to a shared hooks directory (a global setup
    that runs the same hooks in every repository), nothing is written there.
    Instead this repository gets its own hooks directory with the privacy
    check plus small wrappers that keep running the shared hooks.
    """
    local_dir = Path(git("rev-parse", "--absolute-git-dir").strip()) / "hooks"
    local_dir.mkdir(parents=True, exist_ok=True)
    setting = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], capture_output=True, text=True
    ).stdout.strip()
    shared_dir: Path | None = None
    if setting:
        candidate = Path(setting).expanduser()
        candidate = candidate if candidate.is_absolute() else root / candidate
        if candidate.resolve() != local_dir.resolve():
            shared_dir = candidate

    check = 'python3 "$(git rev-parse --show-toplevel)/scripts/privacy_check.py" --pre-push'
    pre_push = f"input=$(cat)\nprintf '%s\\n' \"$input\" | {check} || exit 1\n"
    if shared_dir is not None:
        for hook in sorted(shared_dir.iterdir()):
            if hook.name == "pre-push" or not hook.is_file() or not os.access(hook, os.X_OK):
                continue
            if not _write_hook(local_dir / hook.name, f'exec "{hook}" "$@"\n'):
                return 1
            print(f"Kept shared hook {hook.name} (wrapper in {local_dir})")
        shared_pre_push = shared_dir / "pre-push"
        if shared_pre_push.is_file():
            pre_push += f'printf \'%s\\n\' "$input" | "{shared_pre_push}" "$@" || exit 1\n'
    if not _write_hook(local_dir / "pre-push", pre_push + "exit 0\n"):
        return 1
    if shared_dir is not None:
        git("config", "--local", "core.hooksPath", str(local_dir))
        print(f"This repository now uses its own hooks directory: {local_dir}")
    print(f"Installed {local_dir / 'pre-push'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--all", action="store_true", help="check the whole history")
    parser.add_argument("--install-hook", action="store_true", help="install as pre-push hook")
    parser.add_argument("--pre-push", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    root = Path(git("rev-parse", "--show-toplevel").strip())
    if args.install_hook:
        return install_hook(root)

    personal = load_personal_patterns(root / PATTERNS_FILE)
    if args.pre_push:
        commits = commits_from_pre_push(sys.stdin.read()) or commits_to_check(False)
    else:
        commits = commits_to_check(args.all)
    if not personal:
        print(f"Note: no {PATTERNS_FILE} file; only generic checks are run.")

    findings = [finding for sha in commits for finding in scan_commit(sha, personal)]
    if findings:
        print("Privacy check failed. Remove these before pushing:", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        print(
            "Fix the files, or for commit metadata amend the commits; then try again.",
            file=sys.stderr,
        )
        return 1
    print(f"Privacy check passed ({len(commits)} commit(s) checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
