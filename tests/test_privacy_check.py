# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for scripts/privacy_check.py (the pre-push privacy check)."""

import importlib.util
import re
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "privacy_check.py"
spec = importlib.util.spec_from_file_location("privacy_check", SCRIPT)
assert spec is not None and spec.loader is not None
privacy_check = importlib.util.module_from_spec(spec)
sys.modules["privacy_check"] = privacy_check
spec.loader.exec_module(privacy_check)

PERSONAL = [re.compile("jane", re.IGNORECASE)]

# Sample "bad" values are assembled at run time, so that this file does not
# itself trip the privacy check when it is committed.
AT = "@"
SAMPLE_EMAIL = "someone" + AT + "mail.fi"
SAMPLE_HOME_PATH = "/" + "home/someone/videos/a.mkv"
SAMPLE_SECRET = "api_key" + ' = "abcdef123456"'
SAMPLE_KEY = "-----BEGIN RSA " + "PRIVATE KEY-----"


def labels(text: str) -> list[str]:
    return privacy_check.scan_text(text, PERSONAL)


def test_clean_line_passes() -> None:
    assert labels("def format_time(seconds: float) -> str:") == []


def test_decorators_are_not_emails() -> None:
    assert labels("@pytest.fixture(scope='session')") == []


def test_email_is_found() -> None:
    assert labels(f"Contact: {SAMPLE_EMAIL}") == ["e-mail address"]


def test_noreply_and_example_emails_are_allowed() -> None:
    assert labels("Co-Authored-By: Claude <noreply@anthropic.com>") == []
    assert labels("123+someone@users.noreply.github.com") == []
    assert labels("user@example.com") == []


def test_dependabots_sign_off_is_allowed_but_other_github_addresses_are_not() -> None:
    assert labels("Signed-off-by: dependabot[bot] <support@github.com>") == []
    assert labels("someone" + AT + "github.com") == ["e-mail address"]
    assert labels("not-support" + AT + "github.com") == ["e-mail address"]


def test_personal_pattern_is_found_case_insensitively() -> None:
    assert labels("Jane prefers option B") == ["personal data (.privacy-patterns)"]


def test_home_path_is_found() -> None:
    assert labels(f"open('{SAMPLE_HOME_PATH}')") == ["home directory path"]


def test_secrets_are_found() -> None:
    assert "hard-coded secret" in labels(SAMPLE_SECRET)
    assert "private key" in labels(SAMPLE_KEY)


def test_patterns_file(tmp_path: Path) -> None:
    patterns = tmp_path / "patterns"
    patterns.write_text("# comment\n\nalice\n[unclosed\n", encoding="utf-8")
    loaded = privacy_check.load_personal_patterns(patterns)
    assert [p.pattern for p in loaded] == ["alice", re.escape("[unclosed")]
    assert privacy_check.load_personal_patterns(tmp_path / "missing") == []
