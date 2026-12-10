# local-deep-researcher-81 keep-runs (hashed)

T292 replaces the T289 pair with the 5 Dec 2026 strict replay from lgcov
`889221ceaba2e476b66bcbc7dea160af227d2593`. The live-probed run reproduced Dec pass 2
with root and propagated P/R/F1 1.00/1.00/1.00. A/A named no root, and both phases used
pinned search and cached pages with zero live page GETs. `grounding.json` carries the
observed statuses and hashes for offline G6 checks against the `f42625fd` page fixture.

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
Strict replay re-verified VALID on 7122d34, 10 Dec 2026, 0 live GETs (runs-20261210-063522).
