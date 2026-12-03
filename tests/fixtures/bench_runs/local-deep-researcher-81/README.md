# local-deep-researcher-81 keep-runs (hashed)

T289 hashed pair (`base.json` / `head.json` / `*-nodes.json`). Mac `RUN_DIR` stayed off this
tree. **#285 After was the no-search / empty-fixture path (do not treat as with-search)**
(root P 1/1, R 1/3, `finalize_summary` only). This After is with-search (7-query stub, pass 2
VALID, RECORD unset): root P/R/F1 1.00/1.00/1.00, propagated 1.00; found roots
`finalize_summary`, `reflect_on_summary`, `summarize_sources`. 30 Nov Before remains P 1.00
R 0.33 (`finalize_summary` only).

Same scheme as `open_deep_research-163/` (`tests/fixtures/bench_runs/README.md`): each step's
`input`, `output` and `goto` is the first 16 hex digits of the SHA-256 of
`lgcov.normalize.normalize` dumped with sorted keys; the run's `inputs` are `{}`. Node names
and `code` fingerprints are kept. This pair also keeps `router` / `routed` (node names) and
hashes `router_state` the same way as `input` (163 had none; it would otherwise keep the
model's summary text). `base-nodes.json` / `head-nodes.json` are the T242 name lists as saved.

`--from-runs` can score this row without a live call (`--from-runs` cannot `--live-probe`).
Fixture `misses` lists the 3 queries that were absent from `by_query` and live-fetched in that
record-mode process (call order; any `live()` return, including hits or `[]`); replay uses only
`by_query` — `misses` is last-writer metadata, not unresolved-at-replay.
