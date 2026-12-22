"""T343: input-aware checks on recorded reflect_on_summary steps.

Fields come from local-deep-researcher at 24db21f: step input.research_topic,
input.search_query, and output.search_query. Missing keys fail loudly.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lgcov.input_aware import (
    FALLBACK_PREFIX,
    MAX_SIMILARITY,
    MIN_SHARED_WORDS,
    MissingFieldError,
    format_report,
    main,
    score_recording,
    shared_word_count,
    similarity_ratio,
)

PINNED = "24db21faae75ccceb18b5a048e0416e2da45ab47"
ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "docs" / "benchmark" / "ldr81-reflect" / "t343-checks.md"
CANDIDATE = "candidate (in 10-60%; needs the 10-case read)"
DROP = "DROP (outside 10-60%; thresholds not tuned)"


def _step(
    *,
    topic: str = "How do lithium iron phosphate batteries age?",
    prior: str = "lithium iron phosphate battery degradation",
    query: str = "What causes lithium iron phosphate capacity fade?",
    extra_in: dict[str, object] | None = None,
    extra_out: dict[str, object] | None = None,
    drop_in: tuple[str, ...] = (),
    drop_out: tuple[str, ...] = (),
) -> dict[str, object]:
    inp: dict[str, object] = {
        "research_topic": topic,
        "search_query": prior,
        "running_summary": "summary",
    }
    out: dict[str, object] = {"search_query": query}
    if extra_in:
        inp.update(extra_in)
    if extra_out:
        out.update(extra_out)
    for key in drop_in:
        inp.pop(key, None)
    for key in drop_out:
        out.pop(key, None)
    return {"node": "reflect_on_summary", "input": inp, "output": out}


def _recording(*steps: dict[str, object]) -> dict[str, object]:
    return {"runs": [{"inputs": {"research_topic": "ignored"}, "steps": list(steps)}]}


def test_defaults_stay_one_word_and_point_eight() -> None:
    assert MIN_SHARED_WORDS == 1
    assert MAX_SIMILARITY == 0.8
    assert FALLBACK_PREFIX == "Tell me more about "
    assert PINNED.startswith("24db21f")


def test_shared_words_are_casefolded_alnum_tokens() -> None:
    assert shared_word_count("How do LFP batteries age?", "LFP battery aging causes") == 1
    assert shared_word_count("alpha beta", "gamma") == 0
    assert shared_word_count("one two three four", "one two three") == 3


def test_similarity_ratio_is_sequence_matcher_on_casefold() -> None:
    assert similarity_ratio("abc", "abc") == 1.0
    assert similarity_ratio("abc", "xyz") == 0.0
    assert 0.0 < similarity_ratio("search query one", "search query two") < 1.0


def test_missing_input_research_topic_fails_loudly_with_keys() -> None:
    rec = _recording(_step(drop_in=("research_topic",)))
    with pytest.raises(MissingFieldError, match="research_topic") as caught:
        score_recording(rec)
    assert "search_query" in str(caught.value)
    assert "running_summary" in str(caught.value)


def test_missing_input_search_query_fails_loudly_with_keys() -> None:
    rec = _recording(_step(drop_in=("search_query",)))
    with pytest.raises(MissingFieldError, match="input.search_query") as caught:
        score_recording(rec)
    assert "research_topic" in str(caught.value)


def test_missing_output_search_query_fails_loudly_with_keys() -> None:
    rec = _recording(_step(drop_out=("search_query",), extra_out={"reflection": "x"}))
    with pytest.raises(MissingFieldError, match="output.search_query") as caught:
        score_recording(rec)
    assert "reflection" in str(caught.value)


def test_does_not_guess_topic_from_run_inputs() -> None:
    rec = {
        "runs": [
            {
                "inputs": {"research_topic": "How do lithium iron phosphate batteries age?"},
                "steps": [_step(drop_in=("research_topic",))],
            }
        ]
    }
    with pytest.raises(MissingFieldError, match="research_topic"):
        score_recording(rec)


def test_hashed_step_input_fails_loudly() -> None:
    rec = {
        "runs": [
            {
                "inputs": {},
                "steps": [
                    {
                        "node": "reflect_on_summary",
                        "input": "c2e1ed0f5490cade",
                        "output": "7364d9462b5ede09",
                    }
                ],
            }
        ]
    }
    with pytest.raises(MissingFieldError, match="input"):
        score_recording(rec)


def test_fallback_is_out_of_scope_and_counted_separately() -> None:
    rec = _recording(
        _step(query="Tell me more about How do lithium iron phosphate batteries age?"),
        _step(query="What causes lithium iron phosphate capacity fade?"),
    )
    report = score_recording(rec)
    assert report.fallback == 1
    assert report.first.n_in_scope == 0
    assert report.later.n_in_scope == 1
    assert report.first.n_fallback == 1
    text = format_report(report)
    assert "fallback" in text.lower()
    assert "Tell me more about " in text


def test_topic_check_passes_with_one_shared_word() -> None:
    rec = _recording(_step(query="lithium recycling methods"))
    report = score_recording(rec)
    assert report.first.topic_pass == 1
    assert report.first.topic_fail == 0


def test_topic_check_fails_with_zero_shared_words() -> None:
    rec = _recording(_step(query="unrelated cooking temperatures"))
    report = score_recording(rec)
    assert report.first.topic_fail == 1
    assert report.first.shared_words[0] == 1


def test_repeat_check_fails_when_similarity_is_at_least_point_eight() -> None:
    prior = "lithium iron phosphate battery degradation"
    rec = _recording(_step(prior=prior, query=prior))
    report = score_recording(rec)
    assert report.first.repeat_fail == 1
    assert report.first.repeat_pass == 0


def test_repeat_check_passes_when_similarity_is_below_point_eight() -> None:
    rec = _recording(
        _step(
            prior="lithium iron phosphate battery degradation",
            query="solid electrolyte interface growth on graphite anodes",
        )
    )
    report = score_recording(rec)
    assert report.first.repeat_pass == 1
    assert report.first.repeat_fail == 0


def test_first_vs_later_occurrences_are_split() -> None:
    rec = {
        "runs": [
            {
                "inputs": {},
                "steps": [
                    {"node": "web_research", "input": {}, "output": {}},
                    _step(query="lithium recycling methods"),
                    {"node": "web_research", "input": {}, "output": {}},
                    _step(query="unrelated cooking temperatures"),
                    _step(query="phosphate cathode coatings"),
                ],
            }
        ]
    }
    report = score_recording(rec)
    assert report.first.n_in_scope == 1
    assert report.later.n_in_scope == 2
    assert report.first.topic_pass == 1
    assert report.later.topic_fail == 1
    assert report.later.topic_pass == 1


def test_report_prints_shared_word_buckets_and_similarity_deciles() -> None:
    rec = _recording(
        _step(query="unrelated cooking temperatures"),
        _step(query="lithium recycling methods"),
        _step(query="lithium iron phosphate capacity fade"),
        _step(query="lithium iron phosphate battery aging fade"),
    )
    text = format_report(score_recording(rec))
    assert "shared words 0:" in text
    assert "shared words 1:" in text
    assert "shared words 2:" in text
    assert "shared words 3+:" in text
    assert "similarity 0.0-0.1:" in text
    assert "similarity 0.9-1.0:" in text
    assert "topic_overlap" in text
    assert "query_not_repeat" in text


def _topic_mix(n_fail: int, n_pass: int, *, fallback: bool = False) -> dict[str, object]:
    steps: list[dict[str, object]] = []
    if fallback:
        steps.append(_step(query=f"{FALLBACK_PREFIX}lithium iron phosphate batteries"))
    steps.extend(_step(query=f"unrelated cooking temperatures {i}") for i in range(n_fail))
    steps.extend(_step(query=f"lithium recycling methods {i}") for i in range(n_pass))
    return {"runs": [{"inputs": {}, "steps": steps}]}


def test_drop_when_miss_rate_is_between_ten_and_sixty_percent() -> None:
    # Name kept from the inverted rule; 40% is inside the keep band and is a candidate.
    report = score_recording(_topic_mix(4, 6))
    assert report.topic.miss_rate == pytest.approx(0.4)
    assert report.topic.in_band is True
    text = format_report(report)
    assert CANDIDATE in text
    assert DROP not in text.split("topic_overlap", 1)[1].split("\n", 1)[0]


def test_keep_when_miss_rate_is_outside_ten_to_sixty() -> None:
    # Name kept from the inverted rule; 0% and 100% are outside the band and DROP.
    rec = _recording(*[_step(query="lithium recycling methods") for _ in range(10)])
    report = score_recording(rec)
    assert report.topic.miss_rate == 0.0
    assert report.topic.in_band is False
    rec_fail = _recording(*[_step(query="unrelated cooking temperatures") for _ in range(10)])
    report_fail = score_recording(rec_fail)
    assert report_fail.topic.miss_rate == 1.0
    assert report_fail.topic.in_band is False


def test_band_edges_and_mid_rate_are_candidates_outside_drop() -> None:
    mid = score_recording(_topic_mix(4, 6))
    assert mid.topic.miss_rate == pytest.approx(0.4)
    assert mid.topic.in_band is True
    lo = score_recording(_topic_mix(1, 9))
    assert lo.topic.miss_rate == pytest.approx(0.10)
    assert lo.topic.in_band is True
    hi = score_recording(_topic_mix(6, 4))
    assert hi.topic.miss_rate == pytest.approx(0.60)
    assert hi.topic.in_band is True
    zero = score_recording(_topic_mix(0, 10))
    assert zero.topic.miss_rate == 0.0
    assert zero.topic.in_band is False
    full = score_recording(_topic_mix(10, 0))
    assert full.topic.miss_rate == 1.0
    assert full.topic.in_band is False


def test_report_strings_for_candidate_drop_and_empty() -> None:
    candidate = format_report(score_recording(_topic_mix(4, 6)))
    assert f"topic_overlap: fail 4/10 (40%); {CANDIDATE}" in candidate
    dropped = format_report(score_recording(_topic_mix(0, 10)))
    assert f"topic_overlap: fail 0/10 (0%); {DROP}" in dropped
    empty = format_report(score_recording({"runs": [{"inputs": {}, "steps": []}]}))
    assert "topic_overlap: no in-scope steps" in empty
    assert "query_not_repeat: no in-scope steps" in empty
    topic_line = next(line for line in empty.splitlines() if line.startswith("topic_overlap:"))
    assert "candidate" not in topic_line
    assert "DROP" not in topic_line


def test_fallback_stays_out_of_the_miss_rate() -> None:
    report = score_recording(_topic_mix(0, 1, fallback=True))
    assert report.fallback == 1
    assert report.topic.n == 1
    assert report.topic.fails == 0
    assert report.topic.miss_rate == 0.0


def test_sample_fills_from_the_other_side_when_one_side_is_short() -> None:
    report = score_recording(_topic_mix(2, 20, fallback=True))
    rows = report.topic.sample
    assert len(rows) == 10
    fails = [row for row in rows if row.sampled_as == "fail"]
    passes = [row for row in rows if row.sampled_as == "pass"]
    assert len(fails) == 2
    assert len(passes) == 8
    assert all(row.verdict == row.sampled_as for row in rows)
    assert all(not row.query.startswith(FALLBACK_PREFIX) for row in rows)
    text = format_report(report)
    for row in rows:
        assert f"{row.topic} | {row.prior} | {row.query} | {row.verdict} | {row.sampled_as}" in text


def test_same_seed_returns_the_same_sample_rows() -> None:
    rec = _topic_mix(2, 20)
    first = score_recording(rec)
    second = score_recording(rec)
    assert first.topic.sample == second.topic.sample
    assert first.repeat.sample == second.repeat.sample
    assert first.topic.sample != ()


def test_write_md_writes_per_check_sections(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cassette = tmp_path / "baseline.json"
    cassette.write_text(json.dumps(_topic_mix(2, 20)), encoding="utf-8")
    md_path = tmp_path / "t343-out.md"
    assert main([str(cassette), "--write-md", str(md_path)]) == 0
    _ = capsys.readouterr()
    text = md_path.read_text(encoding="utf-8")
    assert text.index("keep rule") < text.index("topic_overlap")
    topic_at = text.index("topic_overlap")
    repeat_at = text.index("query_not_repeat")
    assert topic_at < repeat_at
    topic_section = text[topic_at:repeat_at]
    repeat_section = text[repeat_at:]
    assert topic_section.count(" | ") >= 10
    assert repeat_section.count(" | ") >= 10
    assert "sampled-as" in topic_section
    assert "sampled-as" in repeat_section


def test_committed_template_has_keep_rule_first_and_empty_sections() -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    lowered = text.casefold()
    keep_at = lowered.index("keep")
    topic_at = text.index("topic_overlap")
    repeat_at = text.index("query_not_repeat")
    assert keep_at < topic_at < repeat_at
    assert "10-60%" in text or "10–60%" in text
    assert "Ahmed" in text
    assert "agree" in lowered
    assert "disagree" in lowered
    topic_section = text[topic_at:repeat_at]
    repeat_section = text[repeat_at:]
    for section in (topic_section, repeat_section):
        assert "count" in section.casefold()
        assert "10" in section
    live_markers = (
        "lithium recycling",
        "unrelated cooking",
        "Tell me more about How",
        '"search_query"',
        "research_topic",
    )
    for marker in live_markers:
        assert marker not in text
    # Empty case tables: header rows only, no filled query cells.
    for line in text.splitlines():
        if line.startswith("|") and "---" not in line and "topic" not in line.casefold():
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            assert all(cell == "" for cell in cells) or "agree" in line.casefold()


def test_cli_scores_a_cassette_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(_recording(_step())), encoding="utf-8")
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "first reflection" in out
    assert "2nd and later" in out


def test_cli_missing_field_exits_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(_recording(_step(drop_in=("search_query",)))), encoding="utf-8")
    assert main([str(path)]) == 1
    err = capsys.readouterr().err
    assert "search_query" in err
    assert "research_topic" in err
