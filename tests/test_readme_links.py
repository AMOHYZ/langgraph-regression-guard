"""Relative links in README.md resolve (or are an allowed missing demo GIF)."""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_README = _ROOT / "README.md"
_LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
# Missing until Ahmed records the GIF; HTML comment placeholder is enough for the fold.
_ALLOW_MISSING = frozenset({"docs/demo.gif"})


def test_readme_relative_links_resolve() -> None:
    text = _README.read_text(encoding="utf-8")
    missing: list[str] = []
    for raw in _LINK.findall(text):
        target = raw.strip()
        if not target or target.startswith(("#", "http://", "https://", "mailto:")):
            continue
        path_part = target.split("#", 1)[0].split("?", 1)[0]
        if not path_part or path_part in _ALLOW_MISSING:
            continue
        if not (_ROOT / path_part).exists():
            missing.append(target)
    assert missing == [], f"broken relative links in README.md: {missing}"
