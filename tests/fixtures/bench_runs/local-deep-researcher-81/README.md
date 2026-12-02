# local-deep-researcher-81 keep-runs (hashed)

T289 hashed pair (`base.json` / `head.json` / `*-nodes.json`). Mac `RUN_DIR` stayed off this
tree. Live After vs Before: root P 1/1, R 1/3, found root `finalize_summary` only.

Same scheme as `open_deep_research-163/` (`tests/fixtures/bench_runs/README.md`): each step's
`input`, `output` and `goto` is the first 16 hex digits of the SHA-256 of
`lgcov.normalize.normalize` dumped with sorted keys; the run's `inputs` are `{}`. Node names
and `code` fingerprints are kept. This pair also keeps `router` / `routed` (node names) and
hashes `router_state` the same way as `input` (163 had none; it would otherwise keep the
model's summary text). `base-nodes.json` / `head-nodes.json` are the T242 name lists as saved.

`--from-runs` can score this row without a live call (`--from-runs` cannot `--live-probe`).
