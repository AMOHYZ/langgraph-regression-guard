# local-deep-researcher-81 keep-runs (hashed)

Hashed from the Mac `--keep-runs` directory (30 Nov 2026, one case):

`lgcov-bench/ldr-81/runs-20261130-071823/local-deep-researcher-81`

Same scheme as `open_deep_research-163/` (`tests/fixtures/bench_runs/README.md`): each step's
`input`, `output` and `goto` is the first 16 hex digits of the SHA-256 of
`lgcov.normalize.normalize` dumped with sorted keys; the run's `inputs` are `{}`. Node names
and `code` fingerprints are kept. This pair also keeps `router` / `routed` (node names) and
hashes `router_state` the same way as `input` (163 had none; it would otherwise keep the
model's summary text). `base-nodes.json` / `head-nodes.json` are the T242 name lists as saved.

`--from-runs` can score this row without a live call.
