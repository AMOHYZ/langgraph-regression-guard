# Why lgcov

lgcov is a regression guard for LangGraph agent PRs that says which node caused a drift
(root) vs which only inherited it (propagated). That node-cause claim is not yet proven at
scale: [two real PRs](benchmark.md#real-prs) (scored n=1 live; #163 abstained offline), agent
labels, and a [base-against-base run](benchmark.md#aa-noise-floor) that gave the same root as
the earlier #163 pilot; synthetic scores are in [benchmark.md](benchmark.md). Each KPI still
gets a paired test, and a judge can block only once it has earned that against human labels —
a standard technique; ours is per node and per KPI, with the override loop in the repo. The
gate can weigh head against base's recorded `samples` when the baseline was recorded with
`--samples K`; without them a model node is still inconclusive. First report in 2 minutes
(L1 only, measured 27 Oct 2026). Other tools as of 31 Oct 2026; Kitaru and LangSmith as of
5 Nov; the tools added on 11 Nov and on 13 Nov as of those days; Holdout as of its README
read 9 Dec 2026 (repo created 28 Nov); Send-sibling attribution and the A/A false-alarm
footer as of Dec 2026. lgcov's place is the OSS node-level check that LangSmith Engine– and
Braintrust Loop–authored PRs must pass.

## What's still open

Every piece of lgcov exists somewhere else on its own. The claim left is the bundle: (1) a
sticky PR comment, (2) a three-way statistical verdict, (3) node cause that holds up under
replay and (4) the judge's TPR and TNR inside the gate. [evalgate-ci](#related-tools) ships
(1), a paired test against a baseline with exit 0 or 1, and (4) in one Action;
[statgate](#related-tools) ships (1) and (2). (2) and (4) are table stakes, not
differentiators: agentgate, agentstats, evalproof, statgate and assay-evals each ship a verdict
that can say it cannot decide, and evalgate-ci, evalproof, agentstats, assay-evals, holdline
and [Holdout](#related-tools) check the judge against human labels. No tool found ships (3),
so the claim rests entirely on (3), which is unvalidated (see (a) below). Lead with root vs
propagated ((a)) and the in-repo override loop ((e)); calibrated judges ((c)) are a standard
technique — ours is per node and per KPI.

What could close it: teams already assemble (1), (2) and (4) from public recipes, such as
OpenRouter's tutorial on gating pull requests on evals (1 Oct 2026), and nothing durable
stops LangSmith or Braintrust shipping the bundle within a quarter. Distribution is lopsided
too: `@evalgate/sdk` had 1,724 npm downloads from 11 Oct to 9 Nov, against 6 a month on PyPI
for the step-attribution package below (both read 11 Nov).

## The problem

A PR that changes one node gets tested for what it set out to change, and the rest of
the graph can get worse without anyone looking.
[open_deep_research#163](https://github.com/langchain-ai/open_deep_research/pull/163)
rewrote the supervisor's system prompt and the researcher's, in a PR that also added a
think tool and changed defaults. The repo had a six-evaluator suite in `tests/`
(`evaluators.py`: overall quality, relevance, structure, correctness, groundedness and
completeness), run by hand with `run_evaluate.py`. No workflow ran it on the PR, so
nothing checked what the new prompts did to the nodes downstream.

## What lgcov does differently

**(a) Root vs propagated drift, per node.** When a PR changes an agent, the PR comment calls a
node root when its own code changed and it drifts on its recorded input, and the nodes that
drift only because their input did propagated. A node whose router changed is root too, when a
node drifts after it: the comment says `routing change at <node>`. That router rule is measured
on synthetic edits only. A changed model node is inconclusive in the gate; `lgcov bench
--noise-repeats K` checks one against base's own spread, measured on a seeded-noise fixture
only. On [open_deep_research #163](benchmark.md#real-prs) **today** the offline multi-root
fill is **abstained (precision undefined, recall 0/6)** — it names no root on the saved runs
(model nodes need a live probe or recorded `samples`; inner subgraph roots need units in the
baseline). An **earlier version** (first-drift pilot) named `write_research_brief` root and
`final_report_generation` propagated, matching [the human labels](benchmark/open_deep_research-163.yaml)
on that run, and also called `research_supervisor` propagated though that subgraph holds the
other labelled roots. On [local-deep-researcher #81](benchmark.md#real-prs) the scored
with-search After is root precision/recall **1.00 (3 of 3; 0.44–1.00)** (scored n=1; labels:
3-agent panel, not human-reviewed); earlier version root recall was 1/3.
*Status: built; two real PRs, not proven at scale.* The [replay audit](validation/replay-audit.md)
checks the replay this rests on, not these labels, and a change replay can't see can give no
drift, so no root. `diff_cassettes` classifies by each node's recorded input, but only tests
call it so far. A noise check, base against base on a real model, gave the same root as the
earlier #163 pilot, so that 1 of 1 can't be told apart from model noise without samples. With
`lgcov bench --noise-repeats 3`, one later base-against-base run gave no false alarm
([A/A at K=3](benchmark.md#aa-at-k3)): one trial, and it doesn't show the rule catches a real
change. The PR comment prints an A/A false-alarm line under the gate table (built; v0 shows
**not measured** — the rate itself is unmeasured). Cassettes recorded on LangGraph 1.2.25
replay with 0 drift on 1.3.2 and 1.3.3 (built; see README known replay limits).
**Planned:** provider-side Gemini Search grounding on the bench — refuse with
`Unsupported(..., "provider_grounding")` first (B now), hashes-and-replay later (A); design
stamped, nothing built yet ([design note](design/t310-gemini-grounding.md)).
Reenact records each LangGraph node boundary in its trajectory and shows them to its judges,
but it gates per scenario, at the first call that diverges from the recording; lgcov's rule is the same
first-divergence idea, labelled per graph node. EvalView names a root tool call.
Several tools try node cause; none found ships it replay-proof in a sticky PR Action.
[SCIPE](https://github.com/garg-ankush/scipe) (Berkeley, 2024) runs an LLM judge on each
node of a compiled LangGraph graph and separates a node's own failures from those it
inherits upstream, on one version, with no base-against-PR run and no CI step.
[trajectory-causal-attribution](https://pypi.org/project/trajectory-causal-attribution/)
ablates recorded trajectory steps one at a time to find the culprit step, not a graph node.
None of the tools below labels graph nodes root or propagated between base and PR.
A plain baseline does as well on some axes: on single-node edits in the [synthetic
benchmark](benchmark.md#synthetic), the edited node from the diff ties lgcov on recall
(**1.00 (20 of 20)** each) and trails on precision (**0.35 (20 of 57)** against lgcov's
**0.45 (20 of 44)**); first divergence recall is **0.85 (17 of 20)**. On all edits, lgcov
root recall is **1.00 (31 of 31)** against the diff's **1.00 (31 of 31)**; per node, root
precision is **0.56 (31 of 55)** (one vote per edit: **0.57 (12 of 21)**).

**(e) Calibration that lives in the repo.** A reviewer's override is a label versioned in
git, and the next PR re-estimates the judge's κ, TPR and TNR from those labels and moves
the judge between advising and blocking. No hosted service. A human **accept** of drift
(`review approve`, `cassette accept`, `/lgcov accept`) stamps a shared expiry-bound record
and shows gray **accepted, not proven** (who + expires `YYYY-MM-DD`) — never a green pass;
plain `approved-by` still changes no verdict.
*Status: built ([PR #33](https://github.com/AMOHYZ/langgraph-regression-guard/pull/33)):
`lgcov review override` saves a label, the judge's band moves on the next PR, and saved
cases re-judge the judge.* Partial: Kitaru also calibrates evaluators from human judgments,
on a Kitaru server you run, and the tools under (c) calibrate from labels too. The loop as
one piece (override a verdict, save the label and a regression case, move the band, all
through git) was not found as a whole in the tools read on 13 Nov 2026. Pieces of it were:
assay-evals keeps its golden labels in the repo (`golden.jsonl`), as graphtrace, holdline and
evalgate-ci keep label or anchor files, but none of those overrides a PR's verdict.
LangSmith, Braintrust, Confident AI and LangWatch were not checked. Holdout (read 9 Dec)
calibrates judges and gates on Inspect AI; it does not claim this in-repo override loop.

**(c) Judges that earn the right to block — standard technique; ours is per node and per KPI.**
A KPI's judge may block a PR only once the lower bounds of the 95% intervals of its TPR and
TNR against human labels both clear 0.80. Below that it flags or advises: the PR comment shows
its band, and `lgcov calibrate` prints how many labels it needs to pin κ within ±0.10.
*Status: built ([PR #32](https://github.com/AMOHYZ/langgraph-regression-guard/pull/32)):
`lgcov calibrate` gives TPR and TNR with Wilson intervals, and a judge's band follows their
lower bounds.* Standard technique, not a differentiator: graphtrace reports Cohen's kappa per
criterion and judgegate gives kappa with confidence intervals, evalgate-ci reports TPR and
TNR and blocks a run when the judge's kappa drops, and llm-evalgate corrects pass rates
with the judge's sensitivity and specificity. Reenact sets a criterion blocking or advisory
from its raw agreement with human labels. Of the tools added on 13 Nov, evalproof reports a
confusion matrix, TPR, FPR and kappa on a gold set and corrects the pass rate, agentstats
exits 1 on a broken judge, assay-evals calibrates on a golden set, and holdline has
`calibrate --strict` against human labels. [Holdout](https://github.com/bhaskarjha-dev/Holdout)
(README, created 28 Nov 2026) ships calibrated-or-silent judges: it refuses to score or gate
on a judged metric unless Cohen's κ ≥ 0.70 and a 95% cluster-bootstrap lower bound ≥ 0.60,
alongside TPR, TNR and bias probes, with a paired CI gate on Inspect AI. What remains ours is
that labels are per KPI and per node and kept in the repo, so overrides under (e) move the
band. In the tools read up to 11 Nov, none found gates on interval bounds of TPR and TNR; the
13 Nov sources don't say either way for the newer four.

**(f) A PR can't grade itself.** On a pull request the gate's policy (`lgcov.yaml`, the
taxonomy, the bands and saved cases) is read from the base commit, never from the PR. Each
result is bound to the base and head SHAs and the policy's hashes, and `lgcov verify-result`
checks that before a comment is posted. With the Action's two-job mode, the PR's code runs in
a job with no secrets and the verdict is decided in another.
*Status: built ([PR #83](https://github.com/AMOHYZ/langgraph-regression-guard/pull/83) to
[PR #85](https://github.com/AMOHYZ/langgraph-regression-guard/pull/85)); what it does not
cover is listed in [trust-boundary.md](trust-boundary.md#what-is-not-covered).* The default
is still one job, where the PR's code runs beside the verdict, and a forged `candidate.json`
or an edited workflow file can still mislead it. The combination was not found as a whole in
the tools read on 13 Nov 2026. assay-evals is the closest: its checks come from the base
branch by default, and it compares tests the PR removed or loosened against the base, in one
job and with no result bound to the two SHAs. evalproof verifies a committed run file against
its suite. LangSmith, Braintrust, Confident AI and LangWatch were not checked.

**Paired statistics, done properly.** This is table stakes, not a differentiator:
statgate, agentgate, agentstats, evalproof and assay-evals each ship a paired test with a
verdict that can say it cannot decide, evalgate-ci and holdline ship a paired test with pass
or fail only, and AgentAssay gives three-valued verdicts. evalproof applies Holm across its
gated metrics too.
Each case's base and PR scores are paired: an exact McNemar test for binary KPIs, a
sign-flip test otherwise. Δ gets Tango's score CI for binary KPIs and a BCa bootstrap CI for graded ones, a non-inferiority margin δ decides
SHIP, BLOCK or INCONCLUSIVE, and an INCONCLUSIVE KPI shows the cases it needs to detect Δ
(N*, from Kotawala 2026, Eq. 6).
*Status: built ([PR #26](https://github.com/AMOHYZ/langgraph-regression-guard/pull/26),
[PR #27](https://github.com/AMOHYZ/langgraph-regression-guard/pull/27)).* The design
follows [statgate](https://github.com/yashchimata/statgate) (see [NOTICE](../NOTICE)),
and [AgentAssay](https://github.com/qualixar/agentassay) also gives three-valued
verdicts. What lgcov adds: one test per taxonomy KPI, each tied to the graph node it
reads, with the root drift node next to its verdict, and Holm across the blocking KPIs
with Benjamini–Hochberg across the advisory ones. Per-slice scores are built
([PR #34](https://github.com/AMOHYZ/langgraph-regression-guard/pull/34)): the report has a
table per node, one row per slice.

**Node-level memoization.** Seconds per PR is not a differentiator either. A node whose code fingerprint and masked input both match the
recording is served from the cassette, so changed nodes run live, and so do nodes whose input
changed in a part the mask leaves in. A change only to a masked value, such as a message's id
or usage, doesn't re-run the nodes below it, so they can be served stale
([known replay limits](../README.md#known-replay-limits)). A comment, a reformat or an edit to a
node function's own docstring isn't a change. A docstring something could read still
is: a decorated function's, a `ToolNode` tool's, a helper's.
*Status: built ([PR #18](https://github.com/AMOHYZ/langgraph-regression-guard/pull/18));
measured on the demo in [benchmark-speed.md](benchmark-speed.md).* Not novel: Reenact, graphtrace,
[docker-agent](https://github.com/docker/docker-agent) and LangSmith's pytest cache
replay recorded calls too. lgcov's unit is the graph node.

## Related tools

LangSmith, Opik, Kitaru, Langfuse, Braintrust, promptfoo and DeepEval, scored column by
column against lgcov: [bake-off.md](bake-off.md).

ReplayGate 0.1.0 vs lgcov, on the axes ReplayGate's README claims. ReplayGate column as of
2 Dec 2026, v0.1.0, at commit
[`edd74ef8`](https://github.com/surajjunni/replaygate/blob/edd74ef8/README.md). lgcov cells
cite the function or test that proves them.

| | ReplayGate (as of 2 Dec 2026, v0.1.0) | lgcov |
|---|---|---|
| Where the change comes from | User writes `--intervention change.json` (which step's prompt or model, and the new value). [Try it](https://github.com/surajjunni/replaygate/blob/edd74ef8/README.md#try-it) | Recorded node fingerprints vs the loaded graph (`cassette.py:changed_nodes`, `fingerprint.py:fingerprint`). No `change.json` input. |
| Graph shape | "Agents whose steps run in a simple one-way order (no loops)… Loops and hidden-state agents are turned away." [What it supports](https://github.com/surajjunni/replaygate/blob/edd74ef8/README.md#what-it-supports) | Command loops are recorded and served, not turned away (`tests/test_cassette_command.py::test_a_loop_of_command_nodes_holding_messages_is_served`). |
| Dependencies | User declares `deps=[...]`. A missing edge can reuse a stale result. LangGraph recordings with missed links are marked "unverified" and will not give a confident PASS (NOT SURE) unless `--accept-unverified-deps`. [Record your runs](https://github.com/surajjunni/replaygate/blob/edd74ef8/README.md#record-your-runs) | No declared-deps API (`src/` has no `deps=`). Serve when fingerprint and masked input match (`cassette.py:replay`). |
| Miss rate on a synthetic test | Hidden-edge frequency 10% → false-negative rate 0.10, 50% → 0.50. "The headline benchmark is synthetic." [`docs/substack_launch.md`](https://github.com/surajjunni/replaygate/blob/edd74ef8/docs/substack_launch.md). README itself only says it measures misses via `replaygate benchmark` (no numbers). [It tells you when it might be wrong](https://github.com/surajjunni/replaygate/blob/edd74ef8/README.md#it-tells-you-when-it-might-be-wrong) | Real-PR served-node miss rate ([benchmark-speed.md](benchmark-speed.md#served-node-miss-rate-t284)): Demo #7 — 0/3 comparable, Wilson [0.000, 0.561]; LDR-81 #81 — 0/2, [0.000, 0.658]. **demo #7 + LDR-81 #81 only**; not ReplayGate's synthetic hidden-edge curve. |
| Output per node | One verdict and impact for the declared change (`change: responder` in the sample report). No root vs propagated label found in the README. [Try it](https://github.com/surajjunni/replaygate/blob/edd74ef8/README.md#try-it) | Root vs propagated per node (`attribution.py:classify`; PR table `cli.py:_replay_markdown`). |
| Shared state / parallel siblings | unknown | Differently named co-writers: changed sibling = root, merge sink = propagated ([PR #279](https://github.com/AMOHYZ/langgraph-regression-guard/pull/279) Rule A; `tests/test_parallel_siblings.py::test_changed_sibling_is_root_and_merged_key_reader_is_propagated`). Send fan-out siblings (**on main**): pair base↔head by normalised payload hash first (fan-out position only as a tie-break), never force a pair; unmatched = added/removed; `operator.add` and `add_messages` supported; root only if a single-swap fold restores the base channel; custom reducers, cross-sibling id collisions, `RemoveMessage`/`REMOVE_ALL_MESSAGES` and missing ids return `unsupported` with a reason code (`tests/test_send_siblings.py`, [PR #313](https://github.com/AMOHYZ/langgraph-regression-guard/pull/313), [PR #315](https://github.com/AMOHYZ/langgraph-regression-guard/pull/315)). Credit: [capitaharlock](https://forum.langchain.com) (forum 5392/9), [BlameGraph](https://forum.langchain.com) (5392/10). |

Where ReplayGate is ahead: it publishes a false-negative rate against hidden-edge frequency
on a synthetic test (0.10 at 10% hidden edges). lgcov now publishes a **real-PR** served-node
miss table in [benchmark-speed.md](benchmark-speed.md#served-node-miss-rate-t284) — Demo #7
0/3 comparable (Wilson [0.000, 0.561]) and LDR-81 #81 0/2 ([0.000, 0.658]), **demo #7 +
LDR-81 #81 only** — not a synthetic FN-vs-hidden-edge curve. Its input is a declared prompt
or model `change.json`, so a prompt swap can be gated without a node-function fingerprint.
The sample report includes a 95% CI vs a margin and exit 0 / 1 / 2 on that declared change.
It is explicit that loops are turned away.

**ReplayGate 0.1.1 refuses the standard ReAct loop.** [react-agent @ `1aed783`](https://github.com/langchain-ai/react-agent/blob/1aed783f714f37ede61c78101438775e2203a191/src/react_agent/graph.py#L99-L116) has `call_model → tools → call_model` and exited 2 at ingest. The [README](https://github.com/surajjunni/replaygate#what-it-supports) calls for “a simple one-way order (no loops)”.

- [open_deep_research #163](https://github.com/langchain-ai/open_deep_research/pull/163) (base `f95d200`, head `6e312ee`): top-level ingest loaded 0 trajectories (exit 0). Ingest “loads that recording so ReplayGate can use it” per [Try it](https://github.com/surajjunni/replaygate#try-it). With the supervisor expanded, ingest printed “graph is cyclic; ReplayGate v1 supports DAG agents only” (exit 2).
- [Demo PR #7](https://github.com/AMOHYZ/langgraph-regression-guard/pull/7) — **lgcov's own demo (home turf)**. Base `7f8b35e` and head `f629f59` are DAGs. Both tools used the same two cassette inputs and demo fake responses. Times are wall-clock medians of three runs on the same scratch Python, after setup.
- ReplayGate returned **INCONCLUSIVE** (exit 2, **1.167 s**) with two usable trajectories against the default minimum of three. Its report named the declared change `respond`. Both answers differed under the scratch harness's exact-baseline-text evaluator.
- lgcov returned **FAIL** on root drift (exit 1, **1.558 s**), naming `respond` as root in both cases. The run measured output drift.
- ReplayGate used `trajectories.json` with declared dependencies (including initial `question` and optional lookup) and `change.json` with the target and new prompt. lgcov used a graph entry point and a base cassette. It located the changed node from cassette fingerprints.
- ReplayGate commands in scratch: `python capture_topology.py` and `python prepare-demo.py` produced the JSON inputs. Then `replaygate ingest react-agent.json --db react-agent.db`, `replaygate ingest odr-163.json --db odr-163.db`, `replaygate ingest odr-163-expanded.json --db odr-163-expanded.db`, `replaygate ingest trajectories.json --db demo7.db`, then `python replaygate-demo.py` with its in-process backend contract and the demo fake.
- lgcov commands: from base, `lgcov record --config ../lgcov.yaml --inputs ../inputs.json`. From head, `lgcov ci --config ../lgcov.yaml --base-dir ../base --report ../lgcov-N.md --metrics-out ../lgcov-N.jsonl --fail-on root-drift` for runs `N=1,2,3`.
- Initial setup took 8.37 s for `pip install replaygate` and 38.74 s for `pip install langgraph==1.2.16 'langchain>=1.3.17' langchain-tavily langchain-mcp-adapters tavily-python aiohttp`. The shared venv also used `pip install markdownify` for lgcov. Keys were unset and the runs cost $0.

- [Reenact](https://github.com/Manas-33/Reenact) (0.2.0, MIT): records model, tool and
  MCP calls once and replays the current code against them offline. On divergence it
  fails, flags or re-runs live (capped by `--max-live`), with blocking and advisory
  criteria and a PR comment. Records LangGraph node boundaries.
- [graphtrace](https://github.com/devbyanoop/graphtrace) (0.1.0, Apache-2.0): a pytest
  plugin that records LangGraph trajectories, subgraphs included, to YAML cassettes and
  asserts on paths, state and tool calls; `graphtrace calibrate` reports Cohen's kappa
  per criterion against human labels.
- [EvalView](https://github.com/hidai25/eval-view) (0.8.1, Apache-2.0): snapshot testing
  for agents. Diffs tool names, parameters and order against a baseline, with
  deterministic root-cause categories, thresholds and pass@k runs, across frameworks.
- [AgentAssay](https://github.com/qualixar/agentassay) (0.2.3, AGPL-3.0;
  [arXiv:2603.02601](https://arxiv.org/abs/2603.02601)): stochastic testing with PASS /
  FAIL / INCONCLUSIVE verdicts, confidence intervals and SPRT, five-dimension coverage
  and mutation testing; a LangGraph adapter among ten.
- [statgate](https://github.com/yashchimata/statgate) (0.1.1, MIT): paired verdicts
  against a non-inferiority margin, SHIP / BLOCK / INCONCLUSIVE, power analysis and
  sequential early stopping, as a GitHub Action with a sticky comment, for any eval
  results. lgcov's `stats.py` follows its design.
- [Kitaru](https://github.com/zenml-io/kitaru) (ZenML, 0.27.6, Apache-2.0): records or
  imports production runs as sessions and replays them against a change. A replay
  [re-runs the agent from the top](https://github.com/zenml-io/kitaru/blob/1501489c92b4fe34dc644e0b653684f66aff13c5/docs/book/concepts/replay.md):
  tool results alone are served from the recording, model calls run live, and its
  [LangGraph adapter](https://github.com/zenml-io/kitaru/blob/1501489c92b4fe34dc644e0b653684f66aff13c5/docs/book/adapters/langgraph.md)
  lists node-boundary replay as deferred (docs read 13 Nov 2026). Human judgments calibrate
  evaluators, and experiments on frozen cohorts gate in CI by exit code. Self-hosted server, with a paid
  [hosted AI engineer](https://www.zenml.io/product/kitaru) on top.
- [LangSmith](https://docs.langchain.com/langsmith/pytest) (LangChain): a pytest plugin
  whose `LANGSMITH_TEST_CACHE` replays recorded HTTP calls, a
  [CI example](https://github.com/langchain-ai/cicd-pipeline-example) that runs evals on each
  PR against fixed thresholds, and
  [Engine](https://docs.langchain.com/langsmith/engine), which turns production traces
  into issues, evaluators and offline examples. Engine's
  [fix validation](https://docs.langchain.com/langsmith/engine-fix-validation) (private beta)
  replays an issue's traces on a baseline deployment and on a PR preview, with a verdict per
  trace. Engine also [diagnoses a root cause](https://docs.langchain.com/langsmith/engine-overview)
  from traces and connected source code and opens the fix as a pull request; not per node.
- [SCIPE](https://github.com/garg-ankush/scipe) (Berkeley; no licence file; last pushed
  Nov 2024; [LangChain's write-up](https://www.langchain.com/blog/scipe-systematic-chain-improvement-and-problem-evaluation)):
  an LLM judge on each node of a LangGraph graph, needing no ground truth, names the node
  whose independent failures hurt the final answer most. One version at a time.
- [trajectory-causal-attribution](https://pypi.org/project/trajectory-causal-attribution/)
  (1.0.0, MIT; imports as `agent_replay`): counterfactual step ablation over a recorded
  trajectory, with Shapley values and Wilson intervals, names the culprit step. No PR Action.
- [evalgate-ci](https://pypi.org/project/evalgate-ci/) (0.1.0, MIT): a GitHub Action that
  posts a sticky PR comment, reads a Wilson lower bound on the pass rate, compares with a
  baseline by McNemar's test, and checks the judge's kappa, TPR and TNR against human
  anchors. Exit 0 or 1. One of several unrelated projects named EvalGate.
- [Holdout](https://github.com/bhaskarjha-dev/Holdout) (created 28 Nov 2026; README read
  9 Dec 2026): "Evaluation harness, calibrated LLM judges, and paired statistical CI gate
  built on Inspect AI." Calibrated-or-silent judges refuse to score or gate unless Cohen's
  κ ≥ 0.70 and a 95% cluster-bootstrap lower bound ≥ 0.60, alongside TPR, TNR and bias
  probes; paired one-sided 5% CI gate with exit 0 / 1 / 2. No LangGraph node root/propagated
  claim in that README.

Added on 13 Nov 2026, from a research memo's reads of that day (not re-read here, not run):

- [agentgate](https://github.com/athish-shubhan/agentgate) (Go; last commit 8 Nov 2026): a
  paired, task-clustered t-test with pass^k, O'Brien-Fleming sequential bounds and Cohen's
  kappa. PASS / FAIL / INCONCLUSIVE, and its Action's PR comment names the tasks that got
  worse. Not the PyPI package of the same name.
- [evalproof](https://pypi.org/project/evalproof/0.5.1/) (0.5.1, 13 Nov 2026): a judge
  confusion matrix, TPR, FPR and kappa on a gold set, a corrected pass rate, exact McNemar,
  a paired bootstrap and Holm across gated metrics. Exit 1 is a regression and exit 4 is
  "cannot gate".
- [agentstats](https://pypi.org/project/agentstats/0.14.0/) (0.14.0, 6 Nov 2026): Wilson
  intervals, exact McNemar, cluster-robust errors, pass@k and pass^k, and judge agreement
  (Cohen, Fleiss, Krippendorff). Pass, fail, inconclusive or unhealthy; an under-powered run
  is inconclusive, with an estimate of the runs that would settle it. `init-ci` writes PR,
  nightly and release workflows.
- [holdline](https://pypi.org/project/holdline/0.2.2/) (0.2.2, 3 Nov 2026): a GitHub Action
  that fails the PR on trajectory checks, pass^k, exact McNemar and a paired bootstrap, with
  `calibrate --strict` against human labels. It documents PASS or FAIL only.
- [assay-evals](https://github.com/tap222/assay-evals) (last commit 30 Oct 2026): exact
  McNemar against the base, golden-set judge calibration with `assay rejudge`, and an Action
  that posts a PR comment. Exit 0, 1, or 6 for inconclusive. Its checks come from the base
  branch by default; see (f) above.
- [Plumloom Autoeval](https://github.com/AlchemyInCode/plumloom-autoeval-oss) (CLI 0.1.7,
  6 Nov 2026): a hosted evaluation service with a CLI, where several judges score each answer
  and one report comment is posted per suite. Its README names no paired test and publishes
  no statistical method. Its INCONCLUSIVE means no threshold is configured, not an
  under-powered test, and exits 1 like FAIL.

## What lgcov does not do (yet)

- Agents not built on LangGraph.
- A hosted dashboard: the report lives in the PR comment, the job summary and files.
- A taxonomy without human review: KPIs come from failure modes a person has checked.
- Serve a subgraph from a schema-1 cassette: it runs live, and drift inside it is blamed on
  the subgraph node. A recording made now is schema 2, and replay serves the nodes inside a
  subgraph from their units; the subgraph container still runs live. A secret-named key is
  stored as `<redacted>`. A tool call is served whole when its code and arguments match; a
  tool whose code changed runs live, and the tools-node container still runs live. A
  crash inside a subgraph names the inner node (`sub.inner`).
- Tell an added node from a newly reached one without a trusted baseline `graph`: when the
  recording isn't stale, ci reads base's node names and a node only the PR ran is root
  if base's graph doesn't have it, propagated if it does. A recording with no `graph`
  or a stale one still leaves that case inconclusive.
- Name a model node as root without samples: a probe with the network blocked can't run it, so
  it is inconclusive unless the baseline holds `samples` or `lgcov bench --noise-repeats
  K` shows drift above base's spread. Both miss a shift smaller than the spread.
- See a change that reaches a node only through a message's id, usage or other metadata, or a
  `Store` read, or replay a graph with a checkpointer or an `interrupt`:
  [known replay limits](../README.md#known-replay-limits).
- See a router edit when the cassette was recorded before routers were fingerprinted: re-record
  first. Labels name a changed router only when the route differed.
- Tell root drift from model noise without recorded samples: a base-against-base run on a real
  model gave the same root as the earlier #163 pilot. With `samples` on the baseline the gate
  applies the noise rule; without them it does not. `lgcov bench --noise-repeats` gave no false
  alarm on one real-model A/A at K=3: one trial, and no run has tested it on a real change.
- Judge a real PR: the judge gate is built, but no judge has run on one yet.
- See a node function that is also passed to `bind_tools`: its docstring is the tool's
  description, and an edit to it leaves the node served. `--live` runs it.
- Replay provider-side Gemini Search grounding on the bench: **planned** (B now =
  `Unsupported(..., "provider_grounding")`; A later = hashes-and-replay). Design stamped;
  nothing built yet ([design note](design/t310-gemini-grounding.md)).

## How this was checked

On 31 Oct 2026, from each tool's README and, where named, its source:

- reenact 0.2.0: `record/langchain.py` (reads `langgraph_node` into a `GraphNodeEvent`),
  `evals/judge.py` (node boundaries in the judge's transcript), `evals/baseline.py`
  (`DEFAULT_SCORE_TOLERANCE = 0.05`) and `evals/calibration.py` (agreement with human
  labels sets blocking or advisory).
- evalview 0.8.1: `core/root_cause.py` (deterministic root-tool attribution) and
  `core/types.py` (`VarianceConfig`: 10 runs, 0.8 pass rate).
- graphtrace 0.1.0, agentassay 0.2.3 and statgate 0.1.1: their READMEs. docker-agent: its
  record and replay docs.
- open_deep_research at PR #163's merge commit (`6532a41`): `tests/evaluators.py`,
  `tests/run_evaluate.py` and `.github/workflows/` (two Claude review workflows, no test
  run).
- lgcov: `cassette.py` (`replay_steps`), `fingerprint.py`, `stats.py`
  (`paired_test`, `holm`), `sampling.py` (`gate_kpis`) and `review.py`
  (`apply_decision`).
- Re-read on 5 Nov 2026: kitaru 0.27.6's README; LangSmith's pytest, Engine and fix validation
  docs and its CI example; open_deep_research's `deep_researcher.py` at `6532a41`
  (`write_research_brief` builds the supervisor's prompt); and lgcov's `cli.py` (`_run_root`)
  and `fingerprint.py`.
- Read on 11 Nov 2026, not run: SCIPE's repo and LangChain's post on it;
  trajectory-causal-attribution's, evalgate-ci's and llm-evalgate's PyPI pages and
  pypistats; `@evalgate/sdk` on npm and evalgate.com; LangSmith Engine's overview. Sources
  for the claims under "What's still open": the author's claim matrix of 7 Nov and a
  competitor report of 6 Nov, checked against those pages. judgegate is from that report,
  not re-read. Culprit and maida-assert, named in the claim matrix, weren't found and are
  left out.
- 13 Nov 2026: agentgate, evalproof, agentstats, holdline, assay-evals and Plumloom, and the
  "not found as a whole" findings under (e) and (f), come from a research brief and a
  follow-up memo of that day, which read each tool's README, docs or PyPI page. Only what those sources mark as read on the page is used. They did not check
  LangSmith, Braintrust, Confident AI or LangWatch for (e) and (f). Kitaru's replay and
  LangGraph adapter docs were re-read here at commit `1501489`.
- 2 Dec 2026: ReplayGate 0.1.0 README and `docs/substack_launch.md` at `edd74ef8`
  (https://github.com/surajjunni/replaygate); lgcov cells from `fingerprint.py:fingerprint`,
  `cassette.py` (`changed_nodes`, `replay`), `attribution.py:classify`, `cli.py:_replay_markdown`,
  `tests/test_cassette_command.py::test_a_loop_of_command_nodes_holding_messages_is_served`,
  `tests/test_parallel_siblings.py::test_changed_sibling_is_root_and_merged_key_reader_is_propagated`,
  `tests/test_send_siblings.py` (payload-first pairing + single-swap root; on main via
  [PR #313](https://github.com/AMOHYZ/langgraph-regression-guard/pull/313),
  [PR #315](https://github.com/AMOHYZ/langgraph-regression-guard/pull/315)).
- Dec 2026 ([PR #297](https://github.com/AMOHYZ/langgraph-regression-guard/pull/297)):
  served-node miss-rate rows for Demo #7 (0/3 comparable, Wilson [0.000, 0.561]) and
  LDR-81 #81 (0/2, [0.000, 0.658]) from [benchmark-speed.md](benchmark-speed.md#served-node-miss-rate-t284)
  and `lgcov bench --miss-rate` / `miss_rate.py` — **demo #7 + LDR-81 #81 only**; not
  ReplayGate's synthetic hidden-edge FN curve. Synthetic numbers in
  [benchmark.md](benchmark.md) still score root precision/recall of named nodes.
- 9 Dec 2026: Holdout README at https://github.com/bhaskarjha-dev/Holdout (created 28 Nov);
  facts cited above only. Weekly landscape / competitive canvases of 4 Dec 2026 pointed to
  the same README quotes for calibrated-or-silent judges and Inspect AI.
- lgcov's synthetic and #163 numbers: [benchmark.md](benchmark.md) at this commit.
- Not compared live: Reenact records LangChain chat-model and tool calls through
  callbacks, and the demo agent's fake LLM is plain Python, so Reenact would record
  nothing on demo PR #7. A fair run needs the demo to call a LangChain chat model.
