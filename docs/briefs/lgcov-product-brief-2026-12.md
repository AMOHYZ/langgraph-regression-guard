# lgcov product brief — December 2026

**Audience:** maintainers and evaluators deciding whether lgcov belongs in a LangGraph CI
path. **Sources:** `README.md`, `CHANGELOG.md`, `docs/benchmark.md`,
`docs/benchmark-speed.md`, `docs/why-us.md` on `main` at `79b091a` (2026-12-08). Claims
below are facts from those files or are marked **unverified**. This replaces the stale
November brief cited in competitive notes (`lgcov-product-brief-2026-11-06.md`, not in
repo).

## What it is

[`lgcov`](https://pypi.org/project/lgcov/) is a CI gate for LangGraph agents that a pull
request can't grade itself. **Early:** cassette replay names which node's output changed
first (root) and which changed after it (propagated). Each taxonomy KPI gets a paired test;
a judge can block only once it has earned that against human labels. GitHub Action; first
report in about 2 minutes (L1 only, measured 27 Oct 2026).

Layers (README): **L1** cassettes / serve unchanged nodes; **L2** judge gate
(SHIP / BLOCK / INCONCLUSIVE); **L3** review loop (accept / reject / override → calibration).

## Release / install (verified)

| Fact | Source |
|---|---|
| Latest release **0.7.0** on PyPI (CHANGELOG dated 2026-11-25; landscape notes PyPI 29 Nov) | `CHANGELOG.md` §0.7.0; README `pip install lgcov` |
| Action examples pin `@v0.7.0` | README workflow blocks |
| Moving tag `@v0` still points at **0.6.0** (not 0.7.0) | Git tags on origin; CHANGELOG / weekly landscape |
| Python ≥ 3.12 | README |

**Unverified here:** current monthly PyPI download count; star count.

## Differentiation (measured vs table stakes)

| Claim | Status on main | Caveat |
|---|---|---|
| **(a) Root vs propagated per node** | Built; multi-root rule (T162): a node is root when its own code changed and it drifts on recorded input; routing change can make a node root (T175) | Real-PR scored evidence **n=1** (#81). #163 abstained offline under multi-root. Synthetic tables in `docs/benchmark.md` |
| **Schema 2 serving** | Default `lgcov record`: serves inner subgraph nodes and matching tool calls as units; subgraph / tools-node **containers still run live** | Demo harness may record without units; product default does not |
| **Noise rule (T229)** | Deciding job reads base's recorded `samples`: unchanged under spread → no label; changed above spread → root (else inconclusive) | Without `--samples K` at record, model nodes stay inconclusive; A/A on #163 matched PR labels without samples |
| **Served-node miss rate (T284 / #297)** | Demo #7: 0/3 comparable, Wilson [0.000, 0.561]; LDR-81 #81: 0/2, [0.000, 0.658] | **demo #7 + LDR-81 #81 only** — not ReplayGate's synthetic hidden-edge FN curve |
| **ReplayGate row (T283 / #298)** | `docs/why-us.md` table vs ReplayGate 0.1.0 (declared `change.json`, DAG-only, declared deps, published synthetic miss rates) | Demo #7 home-turf comparison recorded in why-us |
| **Calibrated judges / paired gate** | Built (T063 / T102); override loop in git | Standard technique; Holdout and others ship similar gates — ours is per node / per KPI in-repo |
| **Judge on a real PR** | **Not done** | Judge client / grounding experimental (T195); nightly path |

## Real-PR evidence (n=1)

From `docs/benchmark.md`:

- **Two real PRs listed; scored n=1.** `#81` (local-deep-researcher) is the scored live row.
  `#163` (open_deep_research) is **abstained** (precision undefined, recall 0/6 under offline
  T162), not a failed 0/0.
- **#81 with-search After** (pass 2, VALID): root P/R/F1 1.00/1.00/1.00 (3/3), propagated
  1.00 (1/1). One PR — **not** precision evidence against an 80% kill line.
- gemini-fullstack-90 / -35: labelled, **run not recorded**.

## Grounding G1–G6 (pinned search/page benches)

Pinned rows (today: LDR-81) can be **INVALID** (not scored) when replay is ungrounded.
Current INVALID triggers on main (`docs/benchmark.md` §Invalid rows + CHANGELOG):

| Id | Meaning (short) |
|---|---|
| **G1** | Search fixture miss (ledger survives agent `except`) → INVALID |
| **G2** | Persisted search failure / error (even when agent catches it); follow-on G1 can remain |
| **G3** | Live `DDGS()` with `LGCOV_SEARCH_RECORD` unset → INVALID |
| **G4** | Historical pass-2 check (query outside fixture); empty `[]` in fixture is grounded (G4 dropped as INVALID) |
| **G5** | Historical pass-2 check: missing A/A or base/head row, or a run error |
| **G6** | Page body hashes (`markdownify` text); status 0 / 403 / unstable pins; local cache serves zero live page GETs on replay → INVALID on hash/status disagreement |

G4/G5 above as pass-2 validity-script checks are documented in `docs/benchmark.md` under
#81; do not conflate them with the current T291 INVALID set (G1, G3, G6). Reporting also
includes fixture pages never requested this run (T295) — informational, not INVALID.

## Serve / speed (demo #7)

From `docs/benchmark-speed.md` (2026-10-31, fake LLM): served median wall ~591 ms with
**2 live / 3 served** nodes; `--live` ~594 ms with 5 / 0. Miss-rate rows above are separate
accuracy runs.

## What not to claim

- Unique calibrated-judge gate (Holdout and peers exist).
- Precision ≥ 80% on real PRs (n=1; Wilson intervals wide).
- ReplayGate-comparable synthetic FN-vs-hidden-edge curve (lgcov publishes real-PR miss
  rows only for demo #7 + LDR-81 #81).
- Checkpointer / interrupt replay; hosted dashboard; non-LangGraph agents
  (`docs/why-us.md` “does not do yet”).

## Positioning line

lgcov is the OSS **node-level** check that vendor agents (LangSmith Engine, Braintrust Loop)
opening fix PRs should still pass — root vs propagated from cassette replay, with serve for
unchanged units under schema 2.

## Open hygiene (ops, not product claims)

- `@v0` still → 0.6.0 while docs show `@v0.7.0` (**unverified consumer impact**).
- Lockfile still resolves langgraph 1.2.16 / langchain-core 1.6.13; T300 CI probes 1.2.25 /
  1.9.0 with `--with` (**lock bump is a separate PR**).
