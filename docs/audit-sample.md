# Audit sampler (T138)

A short human-label budget (about 20–30 labels) cannot do two jobs at once.
**Diagnostic** sampling finds the stress cases: controls, judge/human
disagreements, and abstentions. **Representative** sampling is a seeded random
draw for like-for-like rates. Keep the two modes separate; do not mix them in
one draw and call the result a rate.

```text
lgcov audit sample --mode diagnostic --n 20 --seed 0 \
  --labels calibration/labels/rows.csv --controls ctl-a,ctl-b
lgcov audit sample --mode representative --n 25 --seed 0 \
  --labels calibration/labels/rows.csv --lineage lineage.json
```

`lgcov audit sample` is read-only for diagnostic draws. A representative draw
may stamp `audit_draw: [mode, seed]` onto the named cases in `lineage.json`
when `--write-lineage` is set. It does not auto-label, call an LLM, or change
gate exit codes.

## Classes

| Class | Source |
|---|---|
| control | T123 `control: true` case ids |
| disagreement | calibration row where `judge_label ≠ human_label` |
| abstention | case ids the judge did not commit on |
| other | remaining labelled cases |

Empty classes print as `kind: 0 (empty)` so a missing stratum is visible.

## Eligibility (like-for-like)

Sensitivity is counted like TPR: agreed failures over human-fail positives.
Specificity is counted like TNR: agreed passes over human-pass negatives.
A rate is **not eligible** when its Wilson lower bound is under 0.80 (the same
floor calibration uses for a blocking band). At a 20-label budget, only
perfect agreement clears that floor.

## Label-budget Wilson intervals

Every width and bound below is computed with `lgcov.stats.wilson` via
`lgcov.audit_sample.budget_table_markdown()`. Do not hand-type these figures.

| agreed / labelled | Wilson lo | Wilson hi | width | clears 0.80 lo |
|---|---:|---:|---:|---|
| 16/16 | 0.806 | 1.000 | 0.194 | yes |
| 20/20 | 0.839 | 1.000 | 0.161 | yes |
| 25/25 | 0.867 | 1.000 | 0.133 | yes |
| 30/30 | 0.886 | 1.000 | 0.114 | yes |
| 16/20 | 0.584 | 0.919 | 0.335 | no |
| 20/25 | 0.609 | 0.911 | 0.303 | no |
| 24/30 | 0.627 | 0.905 | 0.278 | no |

16/20 is about 0.34 wide and does not clear 0.80. At n = 20, only 20/20
clears the lower bound. A 20–30 label budget therefore cannot claim a 0.80
Wilson lower bound unless nearly every label agrees (16/16 is the smallest
perfect set that clears, matching calibration's `MIN_AGREED`).

## What this doesn't do

- Auto-labelling or LLM judges.
- A UI for reviewing draws.
- Changing `lgcov ci` / `lgcov propose` defaults.
