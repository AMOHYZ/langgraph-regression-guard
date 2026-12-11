"""T294: temp-repo fixtures commit and tag whatever signing the machine's git config asks for."""

import subprocess
from pathlib import Path

from fixtures.git_repo import git


def test_temp_repo_commits_and_tags_with_signing_forced_on(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    for key, value in (
        ("commit.gpgsign", "true"),
        ("tag.gpgsign", "true"),
        ("gpg.format", "openpgp"),
        ("gpg.program", "/bin/false"),  # any signature would fail
        ("user.name", "t"),
        ("user.email", "t@t"),
    ):
        git(tmp_path, "config", key, value)
    plain = ["git", "-C", str(tmp_path), "commit", "-q", "--allow-empty", "-m", "signed"]
    assert subprocess.run(plain, capture_output=True).returncode != 0
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "base")
    git(tmp_path, "tag", "base")
    assert git(tmp_path, "rev-parse", "base") == git(tmp_path, "rev-parse", "HEAD")
