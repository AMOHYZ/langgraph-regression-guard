# Saved bench runs (T162)

`lgcov bench --from-runs` reads `<benchmark>/{base,head}.json`, the layout `--keep-runs` saves.

Each step's input, output and goto is replaced by the first 16 hex digits of the
SHA-256 of its normalised JSON (`lgcov.normalize.normalize`, sorted keys), and the run's inputs by
`{}`. Node names and code fingerprints are kept. Scoring makes no call.

`open_deep_research-163/` is the #163 pair stage 1 kept (`lgcov-bench/stage1/runs`, 5 Nov 2026,
one case). It drifts at `final_report_generation`, `research_supervisor`, `write_research_brief`.

`local-deep-researcher-81/` holds the T292 hashed strict replay, the per-side node lists,
and `grounding.json` for offline G6 checks. `router_state` is hashed the same way as `input`.
The [run notes](local-deep-researcher-81/README.md) give the source commit and live-probed scores.

The historical LDR-81 pairs sit beside the current default. [#285](pr-285/local-deep-researcher-81/)
is the original empty-fixture run. [T289 pass 2](runs-20261203-073719/local-deep-researcher-81/)
is the 3 Dec run with the filled search fixture and live full-page fetches. Pass-2 validity and
live-probe measurements come from the [raw local evidence](../../../docs/benchmark.md#pass-2-validity-checks).
