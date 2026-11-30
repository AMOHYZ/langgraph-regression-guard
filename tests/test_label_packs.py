"""T171: agent-panel-3 packs must carry three votes per worksheet node."""

from pathlib import Path

import pytest

from lgcov.label_packs import (
    PACK_DIR,
    PACK_FILES,
    REQUIRED_SOURCE,
    VOTE_LABELS,
    load_label_pack,
)

ROOT = Path(__file__).resolve().parents[1]
PACKS = tuple(ROOT / PACK_DIR / name for name in PACK_FILES)

WORKSHEET_NODES: dict[str, tuple[str, ...]] = {
    "gemini-fullstack-90.md": (
        "generate_query",
        "web_research",
        "reflection",
        "finalize_answer",
    ),
    "gemini-fullstack-35.md": (
        "generate_query",
        "web_research",
        "reflection",
        "finalize_answer",
    ),
    "local-deep-researcher-81.md": (
        "generate_query",
        "web_research",
        "summarize_sources",
        "reflect_on_summary",
        "finalize_summary",
    ),
}


@pytest.mark.parametrize("path", PACKS, ids=[p.name for p in PACKS])
def test_pack_has_agent_panel_votes(path: Path) -> None:
    """Each pack is labelled by a 3-voter panel: source, three votes, reasons."""
    assert path.is_file(), f"missing pack {path}"
    pack = load_label_pack(path)
    assert pack.nodes == WORKSHEET_NODES[path.name]
    assert pack.label_source == REQUIRED_SOURCE, (
        f"{path.name}: label_source must be {REQUIRED_SOURCE!r}, got {pack.label_source!r}"
    )
    for node in pack.nodes:
        votes = pack.votes.get(node, ())
        assert len(votes) == 3, f"{path.name}: {node} needs 3 votes, got {len(votes)}"
        for vote in votes:
            assert vote.label in VOTE_LABELS, (
                f"{path.name}: {node} vote label {vote.label!r} not in {sorted(VOTE_LABELS)}"
            )
            assert vote.reason.strip(), f"{path.name}: {node} vote is missing a reason"
