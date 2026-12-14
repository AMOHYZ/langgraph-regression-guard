"""T063: how far each judge agrees with human labels (pure).

Rows come from a labels CSV (case_id, judge_id, judge_label, human_label, and optionally
judge_confidence, question_form, labeller, labeller_id) and from the overrides
`review.apply_decision` saves. The positive class is a failure, a label scoring under 0.5
in the KPI's score_map: TPR is the share of human-failed cases the judge also failed, TNR
the share of human-passed cases it passed. A judge's band (PR B) is what it may do to a PR:
block, flag or advise. Calibration stats default to human labellers only.
"""

from __future__ import annotations

import csv
import io
import json
import math
import random
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import fmean
from typing import Literal

from lgcov.stats import wilson

BINARY: Mapping[str, float] = {"pass": 1.0, "fail": 0.0}
Band = Literal["blocking", "flag", "advisory"]
BANDS: tuple[Band, ...] = ("blocking", "flag", "advisory")
Labeller = Literal["human", "agent", "blind-pack", "unknown"]
LabelsUsed = Literal["human-only", "all"]
WRITTEN_LABELLERS: frozenset[str] = frozenset({"human", "agent", "blind-pack"})
COLUMNS = ("case_id", "judge_id", "judge_label", "human_label")
OPTIONAL = ("judge_confidence", "question_form", "labeller_id")
_Z = 1.959963984540054


@dataclass(frozen=True)
class Row:
    case_id: str
    judge_id: str
    judge_label: str
    human_label: str
    judge_confidence: float | None = None  # the judge's confidence in its own label
    question_form: str = ""  # Jev's confidence shifts between question forms
    labeller: Labeller = "unknown"  # who produced human_label; unknown = old file, never written
    labeller_id: str = ""  # optional; never inferred


def _parse_labeller(raw: object, *, line: int, required: bool) -> Labeller:
    """Schema 2 requires a written labeller; old files omit the field and load as unknown."""
    if not isinstance(raw, str) or not raw.strip():
        if required:
            raise ValueError(f"labels CSV line {line}: labeller must be human|agent|blind-pack")
        return "unknown"
    value = raw.strip()
    if value == "human":
        return "human"
    if value == "agent":
        return "agent"
    if value == "blind-pack":
        return "blind-pack"
    if required:
        raise ValueError(f"labels CSV line {line}: labeller must be human|agent|blind-pack")
    return "unknown"


def read_labels(text: str) -> list[Row]:
    """A labels CSV. Every row needs the four COLUMNS; confidence, if given, is in 0..1.

    Schema 2: a `labeller` column is present; each cell must be human|agent|blind-pack.
    Old files (no labeller column) load each row as labeller=unknown — never guessed.
    """
    reader = csv.DictReader(io.StringIO(text))
    fields = reader.fieldnames or []
    missing = [c for c in COLUMNS if c not in fields]
    if missing:
        raise ValueError(f"labels CSV: missing columns {missing}; it needs {list(COLUMNS)}")
    schema2 = "labeller" in fields
    rows = []
    for line, raw in enumerate(reader, start=2):  # the header is line 1
        v = {c: (raw.get(c) or "").strip() for c in (*COLUMNS, *OPTIONAL)}
        empty = [c for c in COLUMNS if not v[c]]
        if empty:
            raise ValueError(f"labels CSV line {line}: empty {empty}")
        confidence = None
        if v["judge_confidence"]:
            try:
                confidence = float(v["judge_confidence"])
            except ValueError:
                confidence = math.nan
            if not 0 <= confidence <= 1:
                raise ValueError(f"labels CSV line {line}: judge_confidence must be in 0..1")
        cell = raw.get("labeller") if schema2 else None
        labeller = _parse_labeller(cell, line=line, required=schema2)
        rows.append(
            Row(
                v["case_id"],
                v["judge_id"],
                v["judge_label"],
                v["human_label"],
                confidence,
                v["question_form"],
                labeller,
                v["labeller_id"],
            )
        )
    return rows


def rows_from_overrides(
    lines: Iterable[str], score_maps: Mapping[str, Mapping[str, float]]
) -> tuple[list[Row], int]:
    """One row per override that names its KPI and the judge's label, with the human's
    score mapped back to the KPI's label of that score. Others are counted, never guessed.
    T102: one label per case and reviewer; a reviewer's later override of a case wins.
    A missing labeller loads as unknown; never invent human."""
    rows: dict[tuple[str, str, object], Row] = {}
    skipped = 0
    for i, line in enumerate(text for text in lines if text.strip()):
        raw: object = json.loads(line)
        record = raw if isinstance(raw, dict) else {}
        kpi, judged, score = record.get("kpi"), record.get("judge_label"), record.get("human_label")
        if not (isinstance(kpi, str) and kpi and isinstance(judged, str) and judged):
            skipped += 1
            continue
        labels = score_maps.get(kpi, BINARY)
        human = next((label for label, s in labels.items() if s == score), None)
        if human is None or isinstance(score, bool):
            skipped += 1
            continue
        case = record.get("case_id")
        case_id = case if isinstance(case, str) and case else f"override-{i}"
        labeller = _parse_labeller(record.get("labeller"), line=i + 1, required=False)
        labeller_id = record.get("labeller_id")
        lid = labeller_id if isinstance(labeller_id, str) else ""
        rows.pop((kpi, case_id, record.get("reviewer")), None)  # re-inserted last: newest
        rows[(kpi, case_id, record.get("reviewer"))] = Row(
            case_id, kpi, judged, human, labeller=labeller, labeller_id=lid
        )
    return list(rows.values()), skipped


def filter_label_rows(rows: Sequence[Row], *, include_agent_labels: bool = False) -> list[Row]:
    """Human-only by default; with the flag, also agent and blind-pack. Unknown always out."""
    allowed: frozenset[str] = WRITTEN_LABELLERS if include_agent_labels else frozenset({"human"})
    return [r for r in rows if r.labeller in allowed]


def unknown_labeller_hint(rows: Sequence[Row]) -> str | None:
    """One-line migration hint when any row loaded without a labeller. Never rewrite files."""
    n = sum(1 for r in rows if r.labeller == "unknown")
    if n == 0:
        return None
    return (
        f"{n} labels have no labeller (loaded as unknown); "
        "add labeller=human|agent|blind-pack — never guessed."
    )


def _agreement(pairs: Sequence[tuple[str, str]]) -> tuple[float, float]:
    # p_o, observed agreement, and p_e, the agreement two raters with these margins expect
    n = len(pairs)
    judge, human = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    p_o = sum(1 for a, b in pairs if a == b) / n
    return p_o, sum(judge[k] * human[k] for k in judge) / (n * n)


def cohen_kappa(pairs: Sequence[tuple[str, str]]) -> float | None:
    """(judge label, human label) pairs. None when p_e is 1: both sides used one label."""
    p_o, p_e = _agreement(pairs)
    return None if p_e >= 1 else (p_o - p_e) / (1 - p_e)


def kappa_ci(
    pairs: Sequence[tuple[str, str]], resamples: int = 2000, seed: int = 0
) -> tuple[float, float] | None:
    """Seeded percentile bootstrap 95% CI for kappa, over cases."""
    rng = random.Random(seed)
    boot = sorted(
        k
        for k in (cohen_kappa(rng.choices(pairs, k=len(pairs))) for _ in range(resamples))
        if k is not None
    )
    if not boot:
        return None
    return boot[int(0.025 * len(boot))], boot[min(len(boot) - 1, int(0.975 * len(boot)))]


@dataclass(frozen=True)
class LabelsNeeded:
    half_width: float  # of kappa's 95% CI at this n
    n_for_010: int  # labels for a half-width of 0.10


def labels_needed(p_o: float, p_e: float, n: int) -> LabelsNeeded | None:
    """Kappa's 95% CI half-width ~ 1.96 sqrt(p_o (1 - p_o) / (n (1 - p_e)^2)). None where
    the approximation says nothing: agreement of 0 or 1, or p_e of 1."""
    if p_e >= 1 or not 0 < p_o < 1:
        return None
    spread = p_o * (1 - p_o) / (1 - p_e) ** 2
    return LabelsNeeded(_Z * math.sqrt(spread / n), math.ceil(_Z * _Z * spread / 0.01))


@dataclass(frozen=True)
class Bin:
    confidence: float  # one operating point, on the 0.01 grid
    n: int
    accuracy: float  # share where the judge's label matched the human's


def _log_sigmoid(x: float) -> float:
    return -math.log1p(math.exp(-x)) if x >= 0 else x - math.log1p(math.exp(x))


def fit_temperature(scored: Sequence[tuple[float, bool]]) -> float:
    """T for p = sigmoid(logit(confidence) / T) with the least log loss on whether the judge
    was right. Confidence is clamped off 0 and 1, so a pile-up at 1.00 stays finite."""
    logits = [math.log(c / (1 - c)) for c in (min(max(c, 0.005), 0.995) for c, _ in scored)]

    def loss(log_t: float) -> float:
        t = math.exp(log_t)
        return -sum(
            _log_sigmoid(z / t) if right else _log_sigmoid(-z / t)
            for z, (_, right) in zip(logits, scored, strict=True)
        )

    lo, hi = math.log(0.05), math.log(20.0)
    golden = (math.sqrt(5) - 1) / 2
    for _ in range(80):  # golden-section search on log T; the loss is unimodal in it
        a, b = hi - golden * (hi - lo), lo + golden * (hi - lo)
        if loss(a) < loss(b):
            hi = b
        else:
            lo = a
    return math.exp((lo + hi) / 2)


@dataclass(frozen=True)
class Threshold:
    cutoff: float  # call it a failure when P(fail) >= cutoff
    cv_balanced_accuracy: float  # 5-fold cross-validated


def _balanced_accuracy(scored: Sequence[tuple[float, bool]], cutoff: float) -> float:
    caught = [s >= cutoff for s, failed in scored if failed]
    cleared = [s < cutoff for s, failed in scored if not failed]
    rates = [fmean(r) for r in (caught, cleared) if r]
    return fmean(rates) if rates else 0.0


def _best_cutoff(scored: Sequence[tuple[float, bool]]) -> float:
    cutoffs = sorted({s for s, _ in scored})
    return max(cutoffs, key=lambda t: _balanced_accuracy(scored, t))  # ties: the lowest


def tune_threshold(
    scored: Sequence[tuple[float, bool]], folds: int = 5, seed: int = 0, min_n: int = 50
) -> Threshold | None:
    """(P(fail) from the judge, whether a human failed the case). The cutoff with the best
    balanced accuracy, and that choice's seeded 5-fold CV score. None below min_n labels."""
    if len(scored) < min_n:
        return None
    order = list(range(len(scored)))
    random.Random(seed).shuffle(order)
    parts = [order[k::folds] for k in range(folds)]
    held_out = []
    for k, test in enumerate(parts):
        train = [scored[i] for j, part in enumerate(parts) if j != k for i in part]
        held_out.append(_balanced_accuracy([scored[i] for i in test], _best_cutoff(train)))
    return Threshold(_best_cutoff(scored), fmean(held_out))


@dataclass(frozen=True)
class Fold:
    fit: tuple[int, ...]  # row indexes whose labels a fit may read
    validate: tuple[int, ...]  # the held-out rows: every row of the fold's cases


def case_folds(case_ids: Sequence[str], folds: int = 5, seed: int = 0) -> tuple[Fold, ...]:
    """T125: seeded folds split by case, so every row of a case (one per judge, question form
    or sample) is held out together and no label is on both sides of a fold. `case_ids` has
    one id per row; which cases share a fold doesn't depend on the rows' order."""
    cases = sorted(set(case_ids))
    if folds < 2:
        raise ValueError(f"cross-fitting needs at least 2 folds, got {folds}")
    if len(cases) < folds:
        raise ValueError(f"{folds} folds need {folds} cases or more: {len(cases)} cases")
    random.Random(seed).shuffle(cases)
    fold_of = {case: k for k in range(folds) for case in cases[k::folds]}
    rows = range(len(case_ids))
    return tuple(
        Fold(
            fit=tuple(i for i in rows if fold_of[case_ids[i]] != k),
            validate=tuple(i for i in rows if fold_of[case_ids[i]] == k),
        )
        for k in range(folds)
    )


def cross_fit[R, M](
    case_ids: Sequence[str],
    rows: Sequence[R],
    fit: Callable[[Sequence[R]], M],
    estimate: Callable[[M, Sequence[R]], float],
    folds: int = 5,
    seed: int = 0,
) -> list[float]:
    """T125: one estimate per fold, each from a model fitted on the other folds' rows only, so
    a label never reaches both a fit and the estimate that fit is scored by."""
    if len(case_ids) != len(rows):
        raise ValueError(f"{len(case_ids)} case ids for {len(rows)} rows")
    return [
        estimate(fit([rows[i] for i in fold.fit]), [rows[i] for i in fold.validate])
        for fold in case_folds(case_ids, folds, seed)
    ]


@dataclass(frozen=True)
class JudgeStats:
    judge_id: str
    n: int
    positives: int  # cases a human failed
    negatives: int  # cases a human passed
    caught: int  # agreed failures: the judge and a human both failed the case
    cleared: int  # agreed passes
    tpr: float | None  # catches human-failed cases; None with no such case
    tpr_ci: tuple[float, float] | None  # Wilson 95%
    tnr: float | None  # clears human-passed cases
    tnr_ci: tuple[float, float] | None
    prevalence: float  # share of cases a human failed
    agreement: float  # share where the labels match exactly
    kappa: float | None
    kappa_ci: tuple[float, float] | None
    needed: LabelsNeeded | None
    brier: float | None = None  # None: no confidences
    reliability: tuple[Bin, ...] = ()
    temperatures: tuple[tuple[str, float], ...] = ()  # one per question_form, never pooled
    threshold: Threshold | None = None  # None: no confidences, or under 50 labels


def judge_stats(
    judge_id: str, rows: Sequence[Row], score_map: Mapping[str, float] = BINARY, seed: int = 0
) -> JudgeStats:
    """One judge's agreement with human labels. Labels must be in the KPI's score_map."""
    for r in rows:
        bad = {r.judge_label, r.human_label} - set(score_map)
        if bad:
            raise ValueError(
                f"judge '{judge_id}': labels {sorted(bad)} not in its labels {sorted(score_map)}"
            )
    failed = [(score_map[r.judge_label] < 0.5, score_map[r.human_label] < 0.5) for r in rows]
    caught = sum(1 for j, h in failed if j and h)
    cleared = sum(1 for j, h in failed if not j and not h)
    positives = sum(1 for _, h in failed if h)
    negatives = len(rows) - positives
    pairs = [(r.judge_label, r.human_label) for r in rows]
    p_o, p_e = _agreement(pairs)
    sure = [r for r in rows if r.judge_confidence is not None]
    right = [(r.judge_confidence or 0.0, r.judge_label == r.human_label) for r in sure]
    bins: dict[float, list[bool]] = defaultdict(list)
    forms: dict[str, list[tuple[float, bool]]] = defaultdict(list)
    for r, (c, ok) in zip(sure, right, strict=True):
        bins[round(c, 2)].append(ok)
        forms[r.question_form].append((c, ok))
    p_fail = [
        (c if score_map[r.judge_label] < 0.5 else 1 - c, score_map[r.human_label] < 0.5)
        for r, (c, _) in zip(sure, right, strict=True)
    ]
    return JudgeStats(
        judge_id=judge_id,
        n=len(rows),
        positives=positives,
        caught=caught,
        cleared=cleared,
        negatives=negatives,
        tpr=caught / positives if positives else None,
        tpr_ci=wilson(caught, positives) if positives else None,
        tnr=cleared / negatives if negatives else None,
        tnr_ci=wilson(cleared, negatives) if negatives else None,
        prevalence=positives / len(rows),
        agreement=p_o,
        kappa=cohen_kappa(pairs),
        kappa_ci=kappa_ci(pairs, seed=seed),
        needed=labels_needed(p_o, p_e, len(rows)),
        brier=fmean((c - ok) ** 2 for c, ok in right) if right else None,
        reliability=tuple(Bin(c, len(oks), fmean(oks)) for c, oks in sorted(bins.items())),
        temperatures=tuple((f, fit_temperature(s)) for f, s in sorted(forms.items())),
        threshold=tune_threshold(p_fail, seed=seed) if p_fail else None,
    )


def calibrate(
    rows: Sequence[Row], score_maps: Mapping[str, Mapping[str, float]], seed: int = 0
) -> list[JudgeStats]:
    """judge_stats for each judge in the rows, by name; a judge missing from score_maps is
    taken to be binary (pass / fail)."""
    by_judge: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by_judge[r.judge_id].append(r)
    return [
        judge_stats(j, rs, score_maps.get(j, BINARY), seed) for j, rs in sorted(by_judge.items())
    ]


def _rate(p: float | None, ci: tuple[float, float] | None) -> str:
    return "—" if p is None or ci is None else f"{p:.2f} [{ci[0]:.2f}, {ci[1]:.2f}]"


def render_calibration(
    stats: Sequence[JudgeStats],
    kinds: Mapping[str, str] | None = None,
    jev_model: str | None = None,
    written: Mapping[str, Band] | None = None,
) -> list[str]:
    """Markdown: one row per judge with its band, then each judge's operating points,
    temperatures and threshold, in plain words, and the pinned jev_model."""
    lines = [
        "| judge | band | n | TPR: catches human-failed cases | TNR: clears human-passed cases "
        "| κ | agreement | failed by humans | labels for κ ±0.10 | Brier |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in stats:
        kappa = "—" if s.kappa is None else _rate(s.kappa, s.kappa_ci or (s.kappa, s.kappa))
        needed = (
            "—"
            if s.needed is None
            else f"{s.needed.n_for_010} (±{s.needed.half_width:.2f} at {s.n})"
        )
        brier = "—" if s.brier is None else f"{s.brier:.3f}"
        current = (written or {}).get(s.judge_id) or band(s)
        judged = "blocking (code judge)" if (kinds or {}).get(s.judge_id) == "code" else current
        lines.append(
            f"| {s.judge_id} | {judged} | {s.n} | {_rate(s.tpr, s.tpr_ci)} "
            f"| {_rate(s.tnr, s.tnr_ci)} "
            f"| {kappa} | {s.agreement:.0%} | {s.prevalence:.0%} | {needed} | {brier} |"
        )
    lines.append("")
    for s in stats:  # T102: a band held back by the guard says why
        held = (written or {}).get(s.judge_id)
        if held is not None and _RANK[band(s)] > _RANK[held]:
            lines.append(
                f"`{s.judge_id}` earns {band(s)} but stays {held}: a band moves up only with "
                f"{MIN_AGREED} agreed failures and {MIN_AGREED} agreed passes "
                f"({s.caught} and {s.cleared} now)."
            )
    pinned = f"jev_model: {jev_model}" if jev_model else "jev_model: not pinned in lgcov.yaml"
    lines.append(f"{pinned}. Jev judges are only calibrated for the model their labels came from.")
    for s in stats:
        if s.brier is None:
            lines.append(f"No confidences for {s.judge_id}: no Brier, reliability or threshold.")
            continue
        points = [b for b in s.reliability if b.confidence < 1]
        sure = [b for b in s.reliability if b.confidence >= 1]
        shown = ", ".join(f"{b.confidence:.2f} → {b.accuracy:.0%} right (n={b.n})" for b in points)
        pile = f"; at 1.00: {sure[0].accuracy:.0%} right (n={sure[0].n})" if sure else ""
        lines.append(f"Reliability, {s.judge_id}: {shown or 'nothing under 1.00'}{pile}.")
        temps = ", ".join(f"{form or '(no form)'} {t:.2f}" for form, t in s.temperatures)
        lines.append(
            f"Temperature per question form, {s.judge_id}: {temps} (over 1: claims more "
            "confidence than it earns; under 1: right more often than it claims)."
        )
        if s.threshold is None:
            lines.append(f"Threshold, {s.judge_id}: too few labels to tune ({s.n} < 50).")
        else:
            lines.append(
                f"Threshold, {s.judge_id}: call a failure at P(fail) ≥ {s.threshold.cutoff:.2f}"
                f" (5-fold CV balanced accuracy {s.threshold.cv_balanced_accuracy:.2f})."
            )
    return lines


def band(s: JudgeStats | None) -> Band:
    """blocking: the lower bounds of both the TPR and the TNR interval reach 0.80; flag:
    both point rates do; advisory: anything less, or no labels of both kinds."""
    if s is None or s.tpr is None or s.tnr is None or s.tpr_ci is None or s.tnr_ci is None:
        return "advisory"
    if s.tpr_ci[0] >= 0.80 and s.tnr_ci[0] >= 0.80:
        return "blocking"
    return "flag" if s.tpr >= 0.80 and s.tnr >= 0.80 else "advisory"


def _triple(p: float | None, ci: tuple[float, float] | None) -> list[float] | None:
    return None if p is None or ci is None else [round(p, 4), round(ci[0], 4), round(ci[1], 4)]


# T102: a band moves up only on this many agreed failures and as many agreed passes; at
# 16/16 the Wilson lower bound is 0.806, T063's minimum for blocking.
MIN_AGREED = 16
_RANK: dict[Band, int] = {"advisory": 0, "flag": 1, "blocking": 2}


def moved_band(previous: Band, s: JudgeStats) -> Band:
    """The band `s` earns, from `previous`: down at once, up only once the judge has at
    least MIN_AGREED agreed failures and MIN_AGREED agreed passes."""
    earned = band(s)
    if _RANK[earned] <= _RANK[previous]:
        return earned
    return earned if s.caught >= MIN_AGREED and s.cleared >= MIN_AGREED else previous


def bands_document(
    stats: Sequence[JudgeStats],
    jev_model: str | None,
    previous: Mapping[str, Band] | None = None,
    *,
    labels_used: LabelsUsed = "human-only",
) -> str:
    """calibration/bands.json: each labelled judge's band and the numbers behind it, and the
    jev_model its labels were made with. It lives in the repo, so a band moves in a diff.
    `labels_used` records whether κ/TPR/TNR came from human labels only or also agent/blind-pack."""
    judges = {
        s.judge_id: {
            "band": moved_band((previous or {}).get(s.judge_id, "advisory"), s),
            "n": s.n,
            "agreed_failures": s.caught,  # T187: what moved_band's up-guard counts
            "agreed_passes": s.cleared,
            "tpr": _triple(s.tpr, s.tpr_ci),
            "tnr": _triple(s.tnr, s.tnr_ci),
            "kappa": _triple(s.kappa, s.kappa_ci),
            "labels_for_kappa_010": None if s.needed is None else s.needed.n_for_010,
            "brier": None if s.brier is None else round(s.brier, 4),
        }
        for s in stats
    }
    doc = {
        "version": 2,
        "jev_model": jev_model,
        "labels_used": labels_used,
        "judges": judges,
    }
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


@dataclass(frozen=True)
class Bands:
    of: Mapping[str, Band]  # each KPI's band for this run
    uncalibrated: tuple[str, ...] = ()  # model judges bands.json has no labels for
    warnings: tuple[str, ...] = ()


def recorded_bands(document: object) -> tuple[dict[str, Band], str | None]:
    """bands.json's band per judge, and the jev_model its labels came from."""
    if document is None:
        return {}, None
    judges = document.get("judges") if isinstance(document, dict) else None
    if not isinstance(document, dict) or not isinstance(judges, dict):
        raise ValueError("bands.json: needs a 'judges' mapping")
    model = document.get("jev_model")
    if model is not None and not isinstance(model, str):
        raise ValueError("bands.json: 'jev_model' must be a string or null")
    out: dict[str, Band] = {}
    for name, entry in judges.items():
        value = entry.get("band") if isinstance(entry, dict) else None
        found = next((b for b in BANDS if b == value), None)
        if not isinstance(name, str) or found is None:
            raise ValueError(f"bands.json: judge {name!r} needs a band, one of {list(BANDS)}")
        out[name] = found
    return out, model


def judge_bands(
    kinds: Mapping[str, str],
    document: object,
    jev_model: str | None,
    uncalibrated: Band = "advisory",
) -> Bands:
    """kinds: KPI name -> judge kind; document: bands.json, parsed (None: no file). Code
    judges always block. A model judge takes its band from bands.json, or `uncalibrated`
    when it has none; a jev judge whose labels came from another jev_model drops to flag."""
    recorded, labelled_with = recorded_bands(document)
    of: dict[str, Band] = {}
    missing, capped = [], []
    for kpi, kind in sorted(kinds.items()):
        if kind == "code":
            of[kpi] = "blocking"
            continue
        if kpi not in recorded:
            of[kpi] = uncalibrated
            missing.append(kpi)
            continue
        of[kpi] = recorded[kpi]
        if kind == "jev" and labelled_with != jev_model and of[kpi] == "blocking":
            of[kpi] = "flag"
            capped.append(kpi)
    warnings: tuple[str, ...] = ()
    if capped:
        names = ", ".join(f"`{k}`" for k in capped)
        warnings = (
            f"⚠️ jev_model is {jev_model or 'not pinned'} but the labels came from "
            f"{labelled_with or 'an unpinned model'}: {names} can't block until "
            "`lgcov calibrate` runs again.",
        )
    return Bands(of, tuple(missing), warnings)


def uncalibrated_line(bands: Bands, kinds: Mapping[str, str], uncalibrated: Band) -> str:
    """The report's header line, when some model judge has no labels; else empty."""
    if not bands.uncalibrated:
        return ""
    n, m = len(bands.uncalibrated), len(kinds)
    models = sum(1 for kind in kinds.values() if kind != "code")
    if uncalibrated == "flag":
        what = "they can stop this PR only as INCONCLUSIVE"
    else:
        what = "no model judge can block this PR" if n == models else "they can't block this PR"
    return f"⚠️ {n} of {m} judges uncalibrated: {what}. Run `lgcov calibrate`."


def _entry(document: object, judge: str) -> Mapping[str, object] | None:
    judges = document.get("judges") if isinstance(document, dict) else None
    entry = judges.get(judge) if isinstance(judges, dict) else None
    return entry if isinstance(entry, dict) else None


def _lower(entry: Mapping[str, object] | None, rate: str) -> float | None:
    triple = entry.get(rate) if entry else None
    low = triple[1] if isinstance(triple, list) and len(triple) == 3 else None
    return float(low) if isinstance(low, int | float) else None


def _whole(entry: Mapping[str, object], key: str) -> int | None:
    value = entry.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _kappa_gap(entry: Mapping[str, object]) -> str:
    n, target = _whole(entry, "n"), _whole(entry, "labels_for_kappa_010")
    if n is None or target is None or target <= n:
        return ""
    return f"κ ±0.10: {target - n} more labels ({n} of {target})"


def _needs(entry: Mapping[str, object] | None) -> str:
    """What one non-blocking judge's bands.json entry says it still needs."""
    rule = f"{MIN_AGREED} agreed failures and {MIN_AGREED} agreed passes"
    if entry is None:
        return f"no labels yet; needs {rule}"
    counts = (
        (_whole(entry, "agreed_failures"), "agreed failures"),
        (_whole(entry, "agreed_passes"), "agreed passes"),
    )
    known = [(count, what) for count, what in counts if count is not None]
    if len(known) < len(counts):  # written before T187
        tail = "run `lgcov calibrate` to see the agreed counts"
        return "; ".join(part for part in (_kappa_gap(entry), tail) if part)
    short = [
        f"{MIN_AGREED - count} more {what} ({count} of {MIN_AGREED})"
        for count, what in known
        if count < MIN_AGREED
    ]
    if short:
        lead = "needs " + " and ".join(short)
    else:  # more labels alone won't move it, so nothing here says "needs"
        lead = f"has {rule}; held by its TPR and TNR lower bounds, which must both reach 0.80"
    return "; ".join(part for part in (lead, _kappa_gap(entry)) if part)


def labels_needed_lines(bands: Bands, document: object, kinds: Mapping[str, str]) -> list[str]:
    """T187: one line per model judge that can't block: first the rule that holds its band
    (moved_band's MIN_AGREED), then the gap to κ ±0.10. A judge bands.json calls blocking is
    left out: only a jev_model mismatch caps it, and that has its own warning."""
    lines = []
    for kpi, kind in sorted(kinds.items()):
        entry = _entry(document, kpi)
        if kind == "code" or bands.of.get(kpi) == "blocking":
            continue
        if entry is not None and entry.get("band") == "blocking":
            continue
        lines.append(f"- `{kpi}` ({bands.of.get(kpi, 'advisory')}): {_needs(entry)}.")
    return lines


def band_changes(before: object, after: object) -> list[str]:
    """T102: one line per judge whose band differs between two bands.json documents."""
    names = {
        name
        for doc in (before, after)
        if isinstance(doc, dict) and isinstance(doc.get("judges"), dict)
        for name in doc["judges"]
    }
    lines = []
    for judge in sorted(str(n) for n in names):
        old, new = _entry(before, judge), _entry(after, judge)
        was = old.get("band") if old else None
        now = new.get("band") if new else None
        if was == now:
            continue
        details = [f"n {old.get('n', 0) if old else 0} → {new.get('n', 0) if new else 0}"]
        for rate, label in (("tpr", "lower TPR"), ("tnr", "lower TNR")):
            a, b = _lower(old, rate), _lower(new, rate)
            if a is not None and b is not None and f"{a:.2f}" != f"{b:.2f}":
                details.append(f"{label} {a:.2f} → {b:.2f}")
        lines.append(
            f"Judge `{judge}`: {was or 'no labels'} → {now or 'no labels'} ({', '.join(details)})."
        )
    return lines


def upsert_case(text: str, record: Mapping[str, object]) -> str:
    """T102: a cases file, as JSON lines, with `record` in it once: the same case_id is
    replaced, so overriding a case again doesn't add it twice."""
    kept = [
        line
        for line in text.splitlines()
        if line.strip() and json.loads(line).get("case_id") != record.get("case_id")
    ]
    return "".join(f"{line}\n" for line in [*kept, json.dumps(record, sort_keys=True)])


def saved_case_lines(kpi: str, agreed: int, judged: int) -> list[str]:
    """T102: how the judge does on the cases humans overrode it on; a ⚠️ line when it agrees
    with fewer than half of at least 4."""
    lines = [f"`{kpi}`: the judge agrees with the human on {agreed} of {judged} saved cases."]
    if judged >= 4 and agreed * 2 < judged:
        lines.append(
            f"⚠️ `{kpi}`: judge drifting from human labels ({agreed} of {judged} saved cases agree)."
        )
    return lines
