"""T080: lgcov.yaml -> a typed Config. Precedence: CLI flag > file > default."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

DEFAULT_PATH = "lgcov.yaml"


@dataclass(frozen=True)
class Thresholds:
    min_node_coverage: float = 0.0  # percent, 0..100; under it `lgcov ci` exits 1 (0 = off)


@dataclass(frozen=True)
class GateConfig:
    """T091: the L2 gate's paired test. Every KPI blocks unless it is advisory."""

    alpha: float = 0.05
    power: float = 0.8
    margin: float = 0.05  # non-inferiority margin δ; a KPI's own margin in taxonomy.yaml wins
    blocking_kpis: tuple[str, ...] | None = None  # None: every KPI not in advisory_kpis
    advisory_kpis: tuple[str, ...] = ()
    inconclusive_blocks: bool = False  # True: an INCONCLUSIVE blocking KPI exits 1, not 0
    uncalibrated: Literal["advisory", "flag"] = "advisory"  # T063: a model judge with no labels

    def advisory(self, kpis: Collection[str]) -> frozenset[str]:
        """The advisory KPIs among a taxonomy's. A name the taxonomy doesn't have is an error."""
        unknown = sorted((set(self.advisory_kpis) | set(self.blocking_kpis or ())) - set(kpis))
        if unknown:
            raise ValueError(
                f"lgcov.yaml: gate names KPIs {unknown} that the taxonomy doesn't have "
                f"(it has {sorted(kpis)})"
            )
        if self.blocking_kpis is None:
            return frozenset(self.advisory_kpis)
        return frozenset(k for k in kpis if k not in self.blocking_kpis)


@dataclass(frozen=True)
class LangSmithConfig:
    """T103: the LangSmith dataset whose experiment on this commit the PR report links."""

    dataset: str | None = None  # None: `lgcov ci` makes no LangSmith call
    link: bool = True  # False: no link, and no LangSmith call at all


# T089: pr runs on every push, cheap and within a budget; nightly runs everything, live.
Tier = Literal["pr", "nightly"]
TIERS: tuple[Tier, ...] = ("pr", "nightly")


@dataclass(frozen=True)
class TierPolicy:
    serve: bool  # serve unchanged nodes from the cassette
    k: int  # judge samples per case
    budget: float | None  # seconds for live node calls; None: no budget
    llm_judges: bool  # run `judge: llm` KPIs


def tier_policy(tier: Tier, samples_per_case: int | None) -> TierPolicy:
    """pr: unchanged nodes served, k = 1, 90 s, no general LLM judges. nightly: every node
    live, every judge, k from samples_per_case (3 if unset), no budget."""
    if tier == "pr":
        return TierPolicy(serve=True, k=1, budget=90.0, llm_judges=False)
    return TierPolicy(serve=False, k=samples_per_case or 3, budget=None, llm_judges=True)


@dataclass(frozen=True)
class AcceptanceConfig:
    """Human accept TTL: default 30 days, never more than 90."""

    expires_days: int = 30


@dataclass(frozen=True)
class Config:
    graph_entrypoint: str  # "<module or file.py>:<attr>"
    cassette_dir: str = "cassettes"
    taxonomy_path: str | None = None
    thresholds: Thresholds = field(default_factory=Thresholds)
    ignore_paths: tuple[str, ...] = ()  # JSON pointers into node I/O, e.g. /meta/nonce
    mask_volatile_in_key: bool = False  # T177: the key masks `id`s, UUIDs and date-times too
    samples_per_case: int | None = None  # T073: k verdicts per case; None: the tier's (T089)
    gate: GateConfig = field(default_factory=GateConfig)
    tier: Tier = "pr"
    jev_model: str | None = None  # T063: the Jev model judges use; labels are only good for it
    jev_timeout_s: float = 10.0  # T195: seconds a Jev judge waits for each attempt
    llm_model: str | None = None  # T188: OpenAI-compatible model for judge: llm
    llm_base_url: str | None = None  # T188: base URL (…/v1); both or neither with llm_model
    gate_judge_family: str | None = None  # T127: gate_judge.family
    optimised_model_family: str | None = None  # T127: optimised_model.family

    group_by: tuple[str, ...] = ("node", "slice")  # T090: report.group_by
    langsmith: LangSmithConfig = field(default_factory=LangSmithConfig)  # T103
    aa_false_alarms: str = "docs/benchmark/aa-false-alarms.json"  # gate-footer A/A counts file
    acceptance: AcceptanceConfig = field(default_factory=AcceptanceConfig)

    @property
    def acceptance_expires_days(self) -> int:
        return self.acceptance.expires_days


_KEYS = (
    "aa_false_alarms",
    "acceptance",
    "cassette_dir",
    "gate",
    "gate_judge",
    "graph_entrypoint",
    "ignore_paths",
    "jev_model",
    "jev_timeout_s",
    "langsmith",
    "llm_base_url",
    "llm_model",
    "mask_volatile_in_key",
    "optimised_model",
    "report",
    "samples_per_case",
    "taxonomy",  # alias for taxonomy_path
    "taxonomy_path",
    "thresholds",
    "tier",
)
_THRESHOLD_KEYS = ("min_node_coverage",)
# T080 keys no command ever read; a file that still sets one is told what does that job.
_REMOVED_THRESHOLD_KEYS = {
    "fail_on": "a blocking KPI's BLOCK always fails; gate.inconclusive_blocks fails INCONCLUSIVE",
    "max_drifted_nodes": "--fail-on (root-drift, any-drift or never) picks the drift that fails",
}
_GATE_KEYS = (
    "advisory_kpis",
    "alpha",
    "blocking_kpis",
    "inconclusive_blocks",
    "margin",
    "power",
    "uncalibrated",
)


def _check_keys(d: Mapping[str, object], valid: tuple[str, ...], where: str) -> None:
    unknown = sorted(set(d) - set(valid))
    if unknown:
        raise ValueError(f"{where}: unknown keys {unknown}, valid keys: {list(valid)}")


def _str(value: object, key: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"lgcov.yaml: '{key}' must be a non-empty string")
    return value


def _str_list(value: object, key: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"lgcov.yaml: '{key}' must be a list of strings")
    return tuple(value)


def _positive_seconds(value: object, key: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not 0 < value < float("inf")
    ):
        raise ValueError(f"lgcov.yaml: '{key}' must be a positive number of seconds")
    return float(value)


def _positive_int(value: object, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"lgcov.yaml: '{key}' must be a positive integer")
    return value


def _thresholds(raw: object) -> Thresholds:
    if not isinstance(raw, dict):
        raise ValueError("lgcov.yaml: 'thresholds' must be a mapping")
    for key, instead in _REMOVED_THRESHOLD_KEYS.items():
        if key in raw:
            raise ValueError(
                f"lgcov.yaml: 'thresholds.{key}' was removed, as no command read it: {instead}"
            )
    _check_keys(raw, _THRESHOLD_KEYS, "lgcov.yaml: thresholds")
    cov = raw.get("min_node_coverage", 0.0)
    if isinstance(cov, bool) or not isinstance(cov, int | float) or not 0 <= cov <= 100:
        raise ValueError("lgcov.yaml: 'min_node_coverage' must be a number in 0..100")
    return Thresholds(min_node_coverage=float(cov))


def _probability(value: object, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value < 1:
        raise ValueError(f"lgcov.yaml: 'gate.{key}' must be a number between 0 and 1")
    return float(value)


def _gate(raw: object) -> GateConfig:
    if not isinstance(raw, dict):
        raise ValueError("lgcov.yaml: 'gate' must be a mapping")
    _check_keys(raw, _GATE_KEYS, "lgcov.yaml: gate")
    margin = raw.get("margin", 0.05)
    if isinstance(margin, bool) or not isinstance(margin, int | float) or not 0 <= margin <= 1:
        raise ValueError("lgcov.yaml: 'gate.margin' must be a number in 0..1")
    blocking = raw.get("blocking_kpis")
    blocking_kpis = None if blocking is None else _str_list(blocking, "gate.blocking_kpis")
    advisory_kpis = _str_list(raw.get("advisory_kpis", []), "gate.advisory_kpis")
    both = sorted(set(blocking_kpis or ()) & set(advisory_kpis))
    if both:
        raise ValueError(f"lgcov.yaml: gate KPIs {both} are both blocking and advisory")
    inconclusive_blocks = raw.get("inconclusive_blocks", False)
    if not isinstance(inconclusive_blocks, bool):
        raise ValueError("lgcov.yaml: 'gate.inconclusive_blocks' must be true or false")
    uncalibrated = raw.get("uncalibrated", "advisory")
    if uncalibrated not in ("advisory", "flag"):
        raise ValueError("lgcov.yaml: 'gate.uncalibrated' must be advisory or flag")
    return GateConfig(
        alpha=_probability(raw.get("alpha", 0.05), "alpha"),
        power=_probability(raw.get("power", 0.8), "power"),
        margin=float(margin),
        blocking_kpis=blocking_kpis,
        advisory_kpis=advisory_kpis,
        inconclusive_blocks=inconclusive_blocks,
        uncalibrated="flag" if uncalibrated == "flag" else "advisory",
    )


def _family_block(raw: object, key: str) -> str | None:
    """T127: gate_judge / optimised_model → optional family string."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"lgcov.yaml: '{key}' must be a mapping")
    _check_keys(raw, ("family",), f"lgcov.yaml: {key}")
    if "family" not in raw:
        return None
    return _str(raw["family"], f"{key}.family")


def _group_by(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, dict):
        raise ValueError("lgcov.yaml: 'report' must be a mapping")
    _check_keys(raw, ("group_by",), "lgcov.yaml: report")
    by = _str_list(raw.get("group_by", ["node", "slice"]), "report.group_by")
    if not set(by) <= {"node", "slice"}:
        raise ValueError("lgcov.yaml: 'report.group_by' takes node and slice only")
    return tuple(g for g in ("node", "slice") if g in by)


def _acceptance(raw: object) -> AcceptanceConfig:
    if not isinstance(raw, dict):
        raise ValueError("lgcov.yaml: 'acceptance' must be a mapping")
    _check_keys(raw, ("expires_days",), "lgcov.yaml: acceptance")
    days = raw.get("expires_days", 30)
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("lgcov.yaml: 'acceptance.expires_days' must be an integer of 1..90")
    if days > 90:
        raise ValueError(f"lgcov.yaml: acceptance expiry cannot exceed 90 days (got {days})")
    return AcceptanceConfig(expires_days=days)


def _langsmith(raw: object) -> LangSmithConfig:
    if not isinstance(raw, dict):
        raise ValueError("lgcov.yaml: 'langsmith' must be a mapping")
    _check_keys(raw, ("dataset", "link"), "lgcov.yaml: langsmith")
    link = raw.get("link", True)
    if not isinstance(link, bool):
        raise ValueError("lgcov.yaml: 'langsmith.link' must be true or false")
    dataset = raw.get("dataset")
    return LangSmithConfig(None if dataset is None else _str(dataset, "langsmith.dataset"), link)


def _tier(value: object) -> Tier:
    for tier in TIERS:
        if value == tier:
            return tier
    raise ValueError(f"lgcov.yaml: 'tier' must be one of {list(TIERS)}, got {value!r}")


def _taxonomy_path(d: Mapping[str, object]) -> str | None:
    path = d.get("taxonomy_path")
    alias = d.get("taxonomy")
    if path is not None and alias is not None and path != alias:
        raise ValueError(
            "lgcov.yaml: 'taxonomy_path' and 'taxonomy' both set and disagree; "
            "use taxonomy_path only"
        )
    chosen = path if path is not None else alias
    return None if chosen is None else _str(chosen, "taxonomy_path")


def parse_config(raw: object, overrides: Mapping[str, str | None] | None = None) -> Config:
    """Validate a parsed lgcov.yaml (pure). Overrides whose value is None are ignored."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or not all(isinstance(k, str) for k in raw):
        raise ValueError("lgcov.yaml: top level must be a mapping")
    _check_keys(raw, _KEYS, "lgcov.yaml")
    d = dict(raw) | {k: v for k, v in (overrides or {}).items() if v is not None}
    if "graph_entrypoint" not in d:
        raise ValueError("lgcov.yaml: 'graph_entrypoint' is required ('<file.py>:<attr>')")
    entry = _str(d["graph_entrypoint"], "graph_entrypoint")
    target, _, attr = entry.rpartition(":")
    if not target or not attr:
        raise ValueError(
            f"lgcov.yaml: 'graph_entrypoint' must be '<file.py>:<attr>', got {entry!r}"
        )
    ignore = _str_list(d.get("ignore_paths", []), "ignore_paths")
    if not all(p.startswith("/") for p in ignore):
        raise ValueError("lgcov.yaml: 'ignore_paths' must be JSON pointers starting with '/'")
    mask_volatile = d.get("mask_volatile_in_key", False)
    if not isinstance(mask_volatile, bool):
        raise ValueError("lgcov.yaml: 'mask_volatile_in_key' must be true or false")
    llm_model = None if "llm_model" not in d else _str(d["llm_model"], "llm_model")
    llm_base_url = None if "llm_base_url" not in d else _str(d["llm_base_url"], "llm_base_url")
    if (llm_model is None) ^ (llm_base_url is None):
        raise ValueError(
            "lgcov.yaml: 'llm_model' and 'llm_base_url' must both be set for judge: llm (T188)"
        )
    return Config(
        graph_entrypoint=entry,
        cassette_dir=_str(d.get("cassette_dir", "cassettes"), "cassette_dir"),
        taxonomy_path=_taxonomy_path(d),
        thresholds=_thresholds(d.get("thresholds", {})),
        ignore_paths=ignore,
        mask_volatile_in_key=mask_volatile,
        samples_per_case=(
            None
            if "samples_per_case" not in d
            else _positive_int(d["samples_per_case"], "samples_per_case")
        ),
        gate=_gate(d.get("gate", {})),
        tier=_tier(d.get("tier", "pr")),
        jev_model=None if "jev_model" not in d else _str(d["jev_model"], "jev_model"),
        jev_timeout_s=_positive_seconds(d.get("jev_timeout_s", 10.0), "jev_timeout_s"),
        llm_model=llm_model,
        llm_base_url=llm_base_url,
        gate_judge_family=_family_block(d.get("gate_judge"), "gate_judge"),
        optimised_model_family=_family_block(d.get("optimised_model"), "optimised_model"),
        group_by=_group_by(d.get("report", {})),
        langsmith=_langsmith(d.get("langsmith", {})),
        aa_false_alarms=_str(
            d.get("aa_false_alarms", "docs/benchmark/aa-false-alarms.json"), "aa_false_alarms"
        ),
        acceptance=_acceptance(d.get("acceptance", {})),
    )


def load_config(
    path: Path | str = DEFAULT_PATH, overrides: Mapping[str, str | None] | None = None
) -> Config:
    """Read lgcov.yaml; a missing file means all defaults (graph_entrypoint still required)."""
    path = Path(path)
    raw: object = None
    if path.is_file():
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ValueError(f"{path}: malformed YAML: {exc}") from None
    return parse_config(raw, overrides)
