# Speed benchmark

Measured 2026-10-31 on macOS-26.7.1 (x86_64), Python 3.12.4, lgcov 0.1.0: 5 served, 5 --live runs of `lgcov ci` on the demo PR (PR #7's prompt change, which makes `respond` drift), alternating, after one warm-up run that isn't counted. Median (min–max):

| mode | wall-clock | agent | judges | live / served nodes | judge calls | tokens |
|---|---|---|---|---|---|---|
| served | 591.3 ms (583.1 ms–606.0 ms) | 3.3 ms (3.2 ms–3.5 ms) | 0.3 ms (0.3 ms–0.3 ms) | 2 / 3 | 8 | — |
| --live | 594.0 ms (585.2 ms–622.8 ms) | 3.4 ms (3.4 ms–3.9 ms) | 0.3 ms (0.3 ms–0.3 ms) | 5 / 0 | 8 | — |

- served: nodes whose code and input match the cassette return the recorded output; `--live`: every node runs.
- wall-clock is measured around each `lgcov ci` process, so it includes Python start-up and imports. agent (replaying the runs) and judges (the KPI gate) come from the run's own timing (`--timing-out`).
- The demo's LLM is a deterministic fake that answers at once, and its judges are a code check and an offline fake, which report no tokens. So these numbers measure lgcov itself, not model calls.

Reproduce:

```bash
make bench-speed
```

## Served-node miss rate (T284)

For each PR, record the base once and run the same cases on head with serving on and with
serving off twice. Pair invocations by case, node name, and occurrence within that node.
A miss is a served output that differs after normalization from the two agreeing live
outputs. The denominator excludes served invocations with a missing counterpart or with
disagreeing live outputs. The noisy column shows served exclusions and all paired live
disagreements, in that order. A zero denominator gives `N/A`. These are separate accuracy
runs from the timings above.

| PR | Cases | Served nodes | Comparable | Misses | Noisy (served / live) | Unmatched served | Served-node miss rate (Wilson 95%) |
|---|---:|---:|---:|---:|---:|---:|---|
| [Demo #7](https://github.com/AMOHYZ/langgraph-regression-guard/pull/7) | 2 | 3 | 3 | 0 | 0 / 0 | 0 | 0.000 [0.000, 0.561] |
| [LDR-81 #81](https://github.com/langchain-ai/local-deep-researcher/pull/81) | 1 | 2 | 2 | 0 | 0 / 0 | 0 | 0.000 [0.000, 0.658] |

Demo #7 used its original base `7f8b35ecb59d`, head `f629f5964ab3`, and the two
cases in the base demo cassette. LDR-81 #81 used the refs and case in its
[benchmark spec](benchmark/local-deep-researcher-81.yaml), pinned search, and the #295 page
fixture and local cache. Grounding checks covered the served run and both live runs,
with zero live searches and zero live page GETs. One of seven pinned pages was marked
unstable, so the report labels LDR partially grounded.
The demo uses a deterministic fake. LDR used local Ollama `llama3.2`. All 35 local chat
requests used temperature 0 and seed 0. API spend was $0.

With two demo cases and one LDR case, the Wilson intervals describe the observed
invocations only, including correlated visits within the LDR loop. ReplayGate's published
0.10 at 10% hidden edges is context. These rows use the original PR edits, with no added
hidden edges, and LDR-81 exercises loops outside ReplayGate's supported scope.
[ReplayGate comparison](why-us.md#related-tools)

#163 is excluded because the published setup uses hosted models and live search and has no
verified $0 full-live reference.

To reproduce, point scratch benchmark specs at the local checkouts at those refs, with
the same cases. For `demo-pr-7.yaml` use `examples/demo_agent/graph.py:graph` and
`expected: {root: [respond], propagated: []}`. Clear `status` in the scratch LDR spec and set
`LGCOV_PAGE_CACHE_DIR` to the populated #295 cache. Use Ollama and pinned DuckDuckGo.

```bash
unset LGCOV_SEARCH_RECORD LGCOV_PAGE_RECORD
LLM_PROVIDER=ollama LOCAL_LLM=llama3.2 SEARCH_API=duckduckgo LGCOV_OLLAMA_SEED=0 \
  uv run --no-sync lgcov bench /path/to/scratch-specs \
  --only demo-pr-7 --only local-deep-researcher-81 --miss-rate \
  --out /tmp/miss-rate.md --json /tmp/miss-rate.json
```

## open_deep_research #163 — served vs `--live` (T194 runbook)

**Not measured in this ladder.** Do not run from an agent session. Estimates below reuse the
pilot Cost / Time rows in [benchmark.md](benchmark.md#real-prs). Caps match that pilot:
clarification off, 1 research unit, 2 researcher iterations, 3 tool calls per researcher;
`gpt-6-luna` also used 32k where applicable.

| mode | expected wall (estimate) | expected spend (estimate) | basis |
|---|---|---|---|
| served (default cassette serve for unchanged fingerprints) | Often close to live wall on this graph: changed model nodes still re-run live when fingerprints move | Lower tool/search cost than full live if upstream nodes serve; still pays for every live model node | #163 rewrote supervisor / researcher prompts — several roots live |
| `--live` (every node live both sides) | ~216 s both sides (`gpt-4.1`) or ~538 s (`gpt-6-luna`) | ~$0.52 (`gpt-4.1`) or ~$0.16 (`gpt-6-luna`) | Recorded pilot rows in benchmark.md |

### How to time it (maintainer only; paid)

```bash
# Clone open_deep_research at the locked SHAs, install its deps, set model keys.
# Case file: docs/benchmark/open_deep_research-163.yaml (EU AI Act question only).
# Prefer --from-runs / keep-runs over a fresh live pair when you only need attribution.

# Served path (unchanged nodes from cassette; changed fingerprints still live):
uv run lgcov bench docs/benchmark --only open_deep_research-163 \
  --timing-out /tmp/163-served-timing.json
# Stop if projected spend > $1; pilot target was ≤ $0.60.

# Full live both sides (expensive; same caps as the pilot):
uv run lgcov bench docs/benchmark --only open_deep_research-163 --live \
  --timing-out /tmp/163-live-timing.json
```

Record wall-clock around the process, plus agent / judges from `--timing-out`, and the
provider usage page for tokens. Append a measured row here only after a real run — do not
treat the estimate table as data.
