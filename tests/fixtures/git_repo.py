"""T294: git for temp-repo fixtures, which must commit and tag on any machine."""

import subprocess
from pathlib import Path

# A signing config (global or the repo's own) would fail with no key, or wait on a passphrase.
NO_SIGN = ("-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false")


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *NO_SIGN, "-C", str(repo), *args], check=True, capture_output=True
    )
    return done.stdout.decode().strip()
