# Saved bench runs (T162)

`lgcov bench --from-runs` reads `<benchmark>/{base,head}.json`, the layout `--keep-runs` saves.

Each step's input, output and goto is replaced by the first 16 hex digits of the
SHA-256 of its normalised JSON (`lgcov.normalize.normalize`, sorted keys), and the run's inputs by
`{}`. Node names and code fingerprints are kept. Scoring makes no call.

`open_deep_research-163/` is the #163 pair stage 1 kept (`lgcov-bench/stage1/runs`, 5 Nov 2026,
one case). It drifts at `final_report_generation`, `research_supervisor`, `write_research_brief`.

`local-deep-researcher-81/` is the T289 hashed #81 pair (Mac `--keep-runs`,
`RUN_DIR` not in this tree), plus T242 `base-nodes.json` / `head-nodes.json`.
`router_state` is hashed the same way as `input`. Live After vs Before: P 1/1 R 1/3,
`finalize_summary` only.
