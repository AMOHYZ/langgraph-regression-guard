# Propose dry run: local-deep-researcher #81 (rung 0, n=1, $0)

Offline dogfood of `lgcov propose --node reflect_on_summary --prompt …` on gate
case `a8f6c7e79f462515` (`research_topic: "What is the capital of France?"`).

## Q2 cassette source

Searched this VM for a serveable full-I/O LDR baseline (Mac paths under
`/Users/a.hussein/...`, uploads, `/tmp`, committed `cassettes/`, hashed
`tests/fixtures/bench_runs/`). **Not found within 5 minutes.** Only hashed
keep-runs are committed; Mac trees are not mounted; **Ollama is not available**
on this cloud VM. Re-recorded the single France case as an in-tree schema-2
serveable cassette under `tests/fixtures/propose_dogfood_ldr81/cassettes/` using
a deterministic $0 stand-in graph (exact base `reflection_instructions` string
from LDR `@24db21f…`, declared prompt binding for dogfood only — real agent
code untouched).

## Proposal

| Field | Value |
|---|---|
| Agent | local-deep-researcher #81 (dogfood stand-in) |
| Node | `reflect_on_summary` |
| Prompt file | `docs/benchmark/proposals/ldr81-reflect-on-summary.prompt.txt` |
| Edit | EXAMPLE block → Task block (same wording as #81 head `@6ca0d46…`) |
| Cases | 1 — `a8f6c7e79f462515` |
| Judges | `code` + `fake` only ($0) |
| Command | `lgcov propose --node reflect_on_summary --prompt <file>` |

## Result

Raw JSON: [`propose-dry-run-ldr81.json`](propose-dry-run-ldr81.json).

| Field | Value |
|---|---|
| Overlay state | `needs_human` |
| Reasons | root drift on `reflect_on_summary`; candidate not locked |
| Drifted nodes | `reflect_on_summary` (root) |
| `exposure_recorded` | false |
| Wall time | 0.759 s |
| Prompt size | before 984 chars → after 1107 chars |

### Verdict per KPI (honest INCONCLUSIVE)

| KPI | Verdict | δ̂ | CI | MDE | N\* | q | p_adj |
|---|---|---|---|---|---|---|---|
| `reflect_runs` | **INCONCLUSIVE** | 0.0 | [0.0, 0.0] | 0.0 | **74** | 0.014 | 1.0 |
| `reflection_mentions_topic` | **INCONCLUSIVE** | 0.0 | [0.0, 0.0] | 0.0 | **74** | 0.014 | 1.0 |

With **n=1**, the gate correctly prints **INCONCLUSIVE** and required **N\* = 74**
(MDE 0.0 at the locked `delta_1`). Rung 0 proves the propose path end-to-end
offline; expanding cases is rung 1.

## Before / after numbers

| Surface | Before (base cassette) | After (prompt overlay) |
|---|---|---|
| Declared prompt | EXAMPLE block in `reflection_instructions` | Task block (hand-edited file) |
| Gate KPIs | n=1 pair, no drop | same pair; both KPIs INCONCLUSIVE |
| Node labels | — | root drift on `reflect_on_summary` |

Guard stays lock/check only; propose never records exposure.
